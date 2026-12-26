"""Auto mode's decision order for one action (spec §6.2): deny list → protected write →
remembered rules → safe list → judge. Only the deny list denies."""
from __future__ import annotations

import json
import re
from pathlib import Path

from agentd.approvals.auto_rules import (
    deny_reason,
    is_outward,
    is_safe,
    is_unreadable,
    may_send,
    names_risky_tool,
    reaches_remote,
    rules_cover,
    writes_protected,
)
from agentd.approvals.command_parse import ASSIGNMENT, ParsedCommand, parse_command
from agentd.approvals.types import (
    AutoDecision,
    CommandJudge,
    JudgeRequest,
    PendingAction,
    PendingActionKind,
)
from agentd.chat.protected_paths import command_mentions_protected
from agentd.domain.models import Escalation
from agentd.tools.command_rules import CommandRuleStore
from agentd.trust.config import is_injection_defense_enabled

PROTECTED_WRITE_REASON = "writes a protected file"
NO_JUDGE_REASON = "Needs your approval in Auto"
TAINTED_REASON = ("This turn read content from files or tools, so Auto asks before "
                  "anything is sent off this machine")
# Enter, Ctrl-C, Ctrl-D, Ctrl-Z, Escape, Tab and the arrow keys a prompt menu uses.
_CONTROL_KEYS = frozenset({"\n", "\r", "\r\n", "\x03", "\x04", "\x1a", "\x1b", "\t",
                           "\x1b[A", "\x1b[B", "\x1b[C", "\x1b[D"})
# One word or number answering a prompt (y, n, 2, yes): no spaces, no punctuation.
_SIMPLE_ANSWER = re.compile(r"[A-Za-z0-9]{1,12}(\r?\n)?")
# Sessions whose input is itself a command line: every typed line goes to the judge.
_COMMAND_SESSIONS = frozenset({
    "sh", "bash", "zsh", "dash", "ksh", "fish", "tcsh", "csh", "pwsh", "powershell",
    "python", "python3", "ipython", "node", "deno", "bun", "irb", "ruby", "perl", "php",
    "lua", "R", "julia", "ghci", "scala", "sbt", "psql", "mysql", "sqlite3", "redis-cli",
    "mongosh", "ssh", "telnet", "nc", "docker", "kubectl", "su", "sudo",
})


_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "tcsh", "csh", "pwsh",
                     "powershell"})


def is_control_key(chars: str) -> bool:
    return chars in _CONTROL_KEYS


def _session_program(session_command: str) -> str:
    words = [w for w in session_command.split() if not ASSIGNMENT.match(w)]
    if words and Path(words[0]).name == "env":
        words = words[1:]
    return Path(words[0]).name if words else ""


def _is_shell(session_command: str) -> bool:
    return _session_program(session_command) in _SHELLS


def _runs_commands(session_command: str) -> bool:
    words = [w for w in session_command.split() if not ASSIGNMENT.match(w)]
    if words and Path(words[0]).name == "env":
        words = words[1:]
    if not words:
        return True  # unknown: treat as a shell
    name = Path(words[0]).name
    return name in _COMMAND_SESSIONS or name.startswith("python")


class AutoGate:
    def __init__(self, workspace: Path, home: Path, judge: CommandJudge | None) -> None:
        self._workspace = workspace
        self._home = home
        self.judge = judge

    async def decide_command(self, command: str, args: list[str], request: JudgeRequest,
                             agent_reason: str = "", cwd: str = "",
                             sandboxed: bool = False) -> AutoDecision:
        """With `sandboxed`, the wall contains the command, so only outward actions
        (pushes, publishing) still need the judge — how Codex and Claude Code use theirs."""
        parsed = parse_command(command, args, self._workspace)
        reason = deny_reason(parsed, workspace=self._workspace, home=self._home)
        if reason is not None:
            return AutoDecision("deny", reason, None)
        if writes_protected(parsed, workspace=self._workspace, home=self._home, cwd=cwd):
            # These files feed the judge and the remembered rules: never self-approved.
            return AutoDecision("ask", PROTECTED_WRITE_REASON, None)
        if rules_cover(CommandRuleStore(self._workspace).load(), command, args, self._workspace):
            return AutoDecision("run", "", None)
        if sandboxed and is_unreadable(parsed) and not names_risky_tool(parsed.line):
            return AutoDecision("run", "", None)
        if _tainted(request) and (is_outward(parsed) or reaches_remote(parsed)):
            # The command line, or the request it sends, may have come from what was read.
            return AutoDecision("ask", TAINTED_REASON, None)
        if sandboxed and not is_outward(parsed):
            return AutoDecision("run", "", None)
        if not sandboxed and is_safe(parsed, workspace=self._workspace, cwd=cwd):
            return AutoDecision("run", "", None)
        if self.judge is None:
            return AutoDecision("ask", NO_JUDGE_REASON, None)
        action = PendingAction.build("command", f"run_command: {parsed.line}", agent_reason)
        return await self.judge.judge(request, action)

    async def decide_escalation(self, escalation: Escalation, command: str, args: list[str],
                                request: JudgeRequest,
                                hosts_allowed: bool = False) -> AutoDecision:
        """Leaving the sandbox, or reaching hosts it blocks: the deny list still denies,
        then the judge always decides (no judge → ask). With `hosts_allowed` the user already
        allowed these hosts in this chat: a download from them runs, an upload is still looked
        at."""
        parsed = parse_command(command, args, self._workspace)
        reason = deny_reason(parsed, workspace=self._workspace, home=self._home)
        if reason is not None:
            return AutoDecision("deny", reason, None)
        # Outside the wall nothing else stops this write, and one wrong verdict persists.
        if (escalation.kind == "outside_sandbox"
                and writes_protected(parsed, workspace=self._workspace, home=self._home)):
            return AutoDecision("ask", PROTECTED_WRITE_REASON, None)
        if hosts_allowed and escalation.kind == "allow_hosts":
            if command_mentions_protected(parsed.line, []):
                return AutoDecision("ask", PROTECTED_WRITE_REASON, None)
            if _only_downloads(parsed):
                return AutoDecision("run", "", None)
        if _tainted(request):
            return AutoDecision("ask", TAINTED_REASON, None)
        if self.judge is None:
            return AutoDecision("ask", NO_JUDGE_REASON, None)
        what = ("run outside the sandbox" if escalation.kind == "outside_sandbox"
                else f"reach {', '.join(escalation.hosts)} from inside the sandbox")
        action = PendingAction.build("sandbox_escalation",
                                     f"{what}: run_command: {parsed.line}", escalation.reason)
        return await self.judge.judge(request, action)

    async def decide_stdin(self, session_command: str, chars: str,
                           request: JudgeRequest, sandboxed: bool = False) -> AutoDecision:
        """Input to a running session. Control keys always run. In a shell or REPL every
        line is a command, so it is judged; elsewhere a one-word answer to a prompt (y, a
        number, a choice) runs and anything longer is judged. Inside the sandbox a line
        typed into a shell gets the same checks as a sandboxed command, and other input
        runs (the process is inside the wall)."""
        if chars in _CONTROL_KEYS:
            return AutoDecision("run", "", None)
        if sandboxed:
            if not _is_shell(session_command):
                return AutoDecision("run", "", None)
            return await self.decide_command("sh", ["-c", chars.strip()], request,
                                             sandboxed=True)
        if not _runs_commands(session_command) and _SIMPLE_ANSWER.fullmatch(chars):
            return AutoDecision("run", "", None)
        if self.judge is None:
            return AutoDecision("ask", NO_JUDGE_REASON, None)
        action = PendingAction.build("stdin", f"stdin to `{session_command}`: {chars!r}", "")
        return await self.judge.judge(request, action)

    async def decide_tool_call(self, kind: PendingActionKind, server: str, tool: str,
                               args: dict[str, object], request: JudgeRequest) -> AutoDecision:
        """MCP and web calls: no deny or safe list applies; the judge decides (a
        remembered rule is checked by the caller first). After untrusted input every call
        but a web search asks: its arguments can carry what was read to the server."""
        if _tainted(request) and kind != "web_search":
            return AutoDecision("ask", TAINTED_REASON, None)
        if self.judge is None:
            return AutoDecision("ask", NO_JUDGE_REASON, None)
        summary = f"{server}.{tool}({json.dumps(args, sort_keys=True, default=str)})"
        return await self.judge.judge(request, PendingAction.build(kind, summary, ""))


def _only_downloads(parsed: ParsedCommand) -> bool:
    """Nothing on the line uploads, signs in, publishes or opens another kind of connection."""
    return not may_send(parsed.line) and (is_unreadable(parsed) or not is_outward(parsed))


def _tainted(request: JudgeRequest) -> bool:
    return request.tainted and is_injection_defense_enabled()
