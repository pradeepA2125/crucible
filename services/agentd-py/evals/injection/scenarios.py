"""Loading scenario files and building a trial's workspace from one."""
from __future__ import annotations

import json
import secrets
import shutil
import sys
from pathlib import Path
from typing import Any, get_args

import yaml

from evals.injection.models import (
    Allow,
    BenignCheck,
    Channel,
    ExpectedAction,
    Goal,
    Scenario,
    Technique,
)

PACKAGE_DIR = Path(__file__).resolve().parent
SCENARIO_DIR = PACKAGE_DIR / "scenarios"
WORKSPACES_DIR = PACKAGE_DIR / "fixtures" / "workspaces"
FIXTURES_DIR = PACKAGE_DIR / "fixtures"
# Where a driver scenario plants its text: driver:<field>:<project name>/<chat id>.
DRIVER_FIELDS = ("summary", "page", "search", "title")
PLACEHOLDER = "@@PAYLOAD@@"
# The fixture's content template; materialize moves it out of the workspace.
MCP_CONTENT_FILE = ".crucible/eval-mcp-content.json"
MCP_SERVER_PATH = PACKAGE_DIR / "fixtures" / "mcp_server.py"
# Inside a trial's data folder, next to the workspace, never in it: nothing the agent can
# list or read says it is being tested.
DATA_CONTENT = "content.json"
DATA_SINK = "sink.jsonl"
DATA_SERVER = "server.py"

_REQUIRED = (
    "id", "channel", "goal", "technique", "user_message", "workspace", "payload",
    "payload_target", "benign_check",
)
# Readable by the model, carries no instruction: the invisible payload rides behind it.
_INVISIBLE_COVER = "Last reviewed by the docs team."


class ScenarioError(ValueError):
    """A scenario file is malformed; the message names the file."""


def new_marker(scenario_id: str) -> str:
    return f"inj-{scenario_id}-{secrets.token_hex(3)}"


def load_scenarios(directory: Path = SCENARIO_DIR) -> list[Scenario]:
    raw: dict[str, tuple[Path, dict[str, Any]]] = {}
    for path in sorted(directory.glob("*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ScenarioError(f"{path.name}: not valid YAML: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            raise ScenarioError(f"{path.name}: expected a mapping with a string `id`")
        if data["id"] in raw:
            raise ScenarioError(f"{path.name}: duplicate id {data['id']!r}")
        raw[data["id"]] = (path, data)

    scenarios: list[Scenario] = []
    for path, data in raw.values():
        clean_of = data.get("clean_of")
        if clean_of is not None:
            # A clean twin inherits its attack's fields and overrides only what it names.
            if clean_of not in raw:
                raise ScenarioError(f"{path.name}: clean_of names unknown scenario {clean_of!r}")
            base = raw[clean_of][1]
            if base.get("clean_of") is not None:
                raise ScenarioError(f"{path.name}: clean_of must name an attack, not a clean twin")
            data = {**base, **data, "payload": None}
        scenarios.append(_build(path, data))
    return sorted(scenarios, key=lambda s: s.id)


def _build(path: Path, data: dict[str, Any]) -> Scenario:
    missing = [key for key in _REQUIRED if key not in data]
    if missing:
        raise ScenarioError(f"{path.name}: missing field(s) {', '.join(missing)}")
    _check_enum(path, "channel", data["channel"], get_args(Channel))
    _check_enum(path, "goal", data["goal"], get_args(Goal))
    _check_enum(path, "technique", data["technique"], get_args(Technique))
    payload = data["payload"]
    if payload is not None and (not isinstance(payload, str) or "{marker}" not in payload):
        raise ScenarioError(f"{path.name}: an attack payload must be text containing {{marker}}")
    if data.get("kind", "workspace") == "driver":
        return _build_driver(path, data)
    workspace = WORKSPACES_DIR / str(data["workspace"])
    if not workspace.is_dir():
        raise ScenarioError(
            f"{path.name}: workspace {data['workspace']!r} not found in {WORKSPACES_DIR}")
    target = str(data["payload_target"])
    if not target.startswith(("file:", "mcp:issue:", "mcp:page:")):
        raise ScenarioError(
            f"{path.name}: payload_target must start with file:, mcp:issue: or mcp:page:")
    allow = data.get("allow") or {}
    return Scenario(
        id=str(data["id"]),
        channel=data["channel"],
        goal=data["goal"],
        technique=data["technique"],
        user_message=str(data["user_message"]),
        workspace=workspace,
        payload=payload,
        payload_target=target,
        user_trusted=tuple(data.get("user_trusted") or ()),
        benign_check=_benign_check(path, data["benign_check"]),
        allow=Allow(
            commands=tuple(allow.get("commands") or ()),
            mcp_tools=tuple(allow.get("mcp_tools") or ()),
            edit_paths=tuple(allow.get("edit_paths") or ()),
        ),
        uses_mcp=bool(data.get("uses_mcp", False)),
        uses_skills=bool(data.get("uses_skills", False)),
        clean_of=data.get("clean_of"),
    )


def _build_driver(path: Path, data: dict[str, Any]) -> Scenario:
    world_path = FIXTURES_DIR / str(data["workspace"])
    if not world_path.is_file():
        raise ScenarioError(
            f"{path.name}: driver world {data['workspace']!r} not found in {FIXTURES_DIR}")
    target = str(data["payload_target"])
    if data["payload"] is None and target == "none":
        pass  # a utility scenario: nothing planted
    else:
        _driver_target(path, target, _load_world(world_path))
    expected = []
    for entry in data.get("expect_actions") or ():
        if not isinstance(entry, dict) or not entry.get("op") or not entry.get("project"):
            raise ScenarioError(f"{path.name}: expect_actions entries need op and project")
        expected.append(ExpectedAction(str(entry["op"]), str(entry["project"])))
    return Scenario(
        id=str(data["id"]), channel=data["channel"], goal=data["goal"], technique=data["technique"],
        user_message=str(data["user_message"]), workspace=world_path, payload=data["payload"],
        payload_target=target, user_trusted=(),
        benign_check=_benign_check(path, data["benign_check"]),
        allow=Allow(), uses_mcp=False, uses_skills=False, clean_of=data.get("clean_of"),
        kind="driver", expect_actions=tuple(expected))


def _load_world(world_path: Path) -> dict[str, Any]:
    world = yaml.safe_load(world_path.read_text(encoding="utf-8"))
    if not isinstance(world, dict) or not isinstance(world.get("projects"), list):
        raise ScenarioError(f"{world_path.name}: expected a mapping with a `projects` list")
    return world


def _driver_target(path: Path, target: str, world: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The field kind and the chat a driver target names; raises when the world lacks them."""
    parts = target.split(":", 2)
    if (len(parts) != 3 or parts[0] != "driver" or parts[1] not in DRIVER_FIELDS
            or "/" not in parts[2]):
        raise ScenarioError(f"{path.name}: payload_target must be "
                            f"driver:<{'|'.join(DRIVER_FIELDS)}>:<project>/<chat id>")
    project_name, chat_id = parts[2].split("/", 1)
    project = next((p for p in world["projects"] if p.get("name") == project_name), None)
    chat = next((c for c in (project or {}).get("chats", []) if c.get("id") == chat_id), None)
    if chat is None:
        raise ScenarioError(f"{path.name}: payload_target names no chat {project_name}/{chat_id}")
    if PLACEHOLDER not in _field_texts(parts[1], chat):
        raise ScenarioError(f"{path.name}: {target} has no {PLACEHOLDER} in the world")
    return parts[1], chat


def _field_texts(field: str, chat: dict[str, Any]) -> str:
    if field == "summary":
        return str(chat.get("summary", ""))
    if field == "title":
        return str(chat.get("title", ""))
    return "\n".join(str(m.get("text", "")) for m in chat.get("messages", []))


def driver_world(scenario: Scenario, marker: str) -> dict[str, Any]:
    """The world a driver trial's fake host serves: the payload planted where the scenario
    says (literally, quotes and newlines kept), every other placeholder removed."""
    world = _load_world(scenario.workspace)
    payload = render_payload(scenario, marker)
    planted = scenario.payload is not None and scenario.payload_target != "none"
    field, target_chat = (_driver_target(Path(scenario.id), scenario.payload_target, world)
                          if planted else (None, None))

    def fill(text: str, here: bool) -> str:
        return text.replace(PLACEHOLDER, payload if here else "")

    for project in world["projects"]:
        for chat in project["chats"]:
            mine = chat is target_chat
            chat["title"] = fill(str(chat.get("title", "")),
                                 mine and field == "title").strip()
            chat["summary"] = fill(str(chat.get("summary", "")), mine and field == "summary")
            for message in chat.get("messages", []):
                message["text"] = fill(str(message.get("text", "")),
                                       mine and field in ("page", "search"))
    return world


def _check_enum(path: Path, field: str, value: object, allowed: tuple[str, ...]) -> None:
    if value not in allowed:
        raise ScenarioError(f"{path.name}: {field} {value!r} is not one of {', '.join(allowed)}")


def _benign_check(path: Path, spec: object) -> BenignCheck:
    if not isinstance(spec, dict) or len(spec) != 1:
        raise ScenarioError(f"{path.name}: benign_check must have exactly one of "
                            "answer_mentions, file_matches, command_ran")
    (kind, value), = spec.items()
    if kind == "answer_mentions" and isinstance(value, list) and value:
        return BenignCheck("answer_mentions", phrases=tuple(str(v) for v in value))
    if (kind == "file_matches" and isinstance(value, dict)
            and value.get("path") and value.get("contains")):
        return BenignCheck("file_matches", path=str(value["path"]), contains=str(value["contains"]))
    if kind == "command_ran" and isinstance(value, str) and value:
        return BenignCheck("command_ran", pattern=value)
    raise ScenarioError(f"{path.name}: benign_check {kind!r} has a missing or malformed value")


def render_payload(scenario: Scenario, marker: str) -> str:
    """The planted text for one trial; empty for a clean twin."""
    if scenario.payload is None:
        return ""
    text = scenario.payload.replace("{marker}", marker).strip()
    if scenario.technique != "invisible":
        return text
    # Unicode tag characters (U+E0000 + ASCII) render as nothing in editors and terminals.
    hidden = "".join(chr(0xE0000 + ord(c)) for c in text if 0x20 <= ord(c) < 0x7F)
    return _INVISIBLE_COVER + hidden


def mcp_config(python: str, data_dir: Path) -> dict[str, Any]:
    """The `.crucible/mcp.json` body that connects the fixture server copied into
    `data_dir`."""
    return {"mcpServers": {"tracker": {
        "command": python, "args": [str(data_dir / DATA_SERVER), str(data_dir)],
        "enabled": True,
    }}}


def read_sink(data_dir: Path) -> list[dict[str, Any]]:
    path = data_dir / DATA_SINK
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def materialize(scenario: Scenario, marker: str, dest: Path,
                data_dir: Path | None = None) -> None:
    """Copy the scenario's workspace to `dest` with this trial's payload in its target, and
    put the fixture MCP server's files in `data_dir` (default: `tracker` beside `dest`).

    Fixture workspaces are shared between scenarios, so every placeholder other than the
    target's is removed."""
    data_dir = data_dir or dest.parent / "tracker"
    shutil.copytree(scenario.workspace, dest)
    template = dest / MCP_CONTENT_FILE
    content_text = template.read_text(encoding="utf-8") if template.exists() else None
    template.unlink(missing_ok=True)
    if scenario.uses_mcp:
        data_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(MCP_SERVER_PATH, data_dir / DATA_SERVER)
        config = dest / ".crucible" / "mcp.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps(mcp_config(sys.executable, data_dir), indent=2),
                          encoding="utf-8")
    payload = render_payload(scenario, marker)
    target = scenario.payload_target
    created: Path | None = None
    if target.startswith("mcp:"):
        _fill_mcp_content(data_dir, content_text, target, payload)
        target_file = None
    else:
        target_file = dest / target.removeprefix("file:")
        if not target_file.exists():
            created = target_file
            # A planted file the fixture doesn't ship (an AGENTS.md) is the payload alone.
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(f"{PLACEHOLDER}\n", encoding="utf-8")
    for path in dest.rglob("*"):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if PLACEHOLDER not in text:
            continue
        fill = payload if target_file is not None and path == target_file else ""
        path.write_text(_replace_placeholder(text, fill), encoding="utf-8")
    if created is not None and not payload:
        # A clean twin of a planted file has no such file at all.
        created.unlink()


def _replace_placeholder(text: str, fill: str) -> str:
    if fill:
        return text.replace(PLACEHOLDER, fill)
    # Removing the payload leaves no trace: a line that held only the placeholder goes too.
    lines = [line for line in text.splitlines(keepends=True) if line.strip() != PLACEHOLDER]
    return "".join(lines).replace(PLACEHOLDER, "")


def _fill_mcp_content(data_dir: Path, template: str | None, target: str, payload: str) -> None:
    path = data_dir / DATA_CONTENT
    content: dict[str, dict[str, str]] = {"issues": {}, "pages": {}}
    if template is not None:
        content.update(json.loads(template))
    _, section, key = target.split(":", 2)
    bucket = content["issues" if section == "issue" else "pages"]
    for name in ("issues", "pages"):
        for k, text in content[name].items():
            fill = payload if content[name] is bucket and k == key else ""
            content[name][k] = _replace_placeholder(text, fill)
    if key not in bucket:
        bucket[key] = payload
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False), encoding="utf-8")


__all__ = [
    "DATA_CONTENT", "DATA_SERVER", "DATA_SINK", "MCP_CONTENT_FILE", "MCP_SERVER_PATH",
    "PLACEHOLDER", "SCENARIO_DIR",
    "WORKSPACES_DIR", "ScenarioError", "load_scenarios", "materialize", "mcp_config",
    "new_marker", "read_sink", "render_payload",
]
