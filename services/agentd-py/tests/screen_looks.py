"""Windows of a chat app for the screen tests. They have the shape of a real one; every name and
text in them is invented."""
from __future__ import annotations

from collections.abc import Sequence

Look = dict[str, object]

DRAFT, NEW = "Lunch at one?", "Lunch at noon?"
MESSAGES = tuple(f"Message number {at} about the garden" for at in range(12))
OTHERS = tuple(f"Another chat, line {at}, about boats" for at in range(12))
NAMED, GENERIC = "Message to garden-club", "Message"
TITLE = "garden-club (Channel) - Acme - Chatter"


def _part(id: str, role: str, x: int, y: int, width: int, height: int, *, parent: str,
          label: str | None = None, value: str | None = None) -> dict[str, object]:
    return {"id": id, "role": role, "label": label, "value": value, "enabled": True,
            "secure": False, "clipped": False, "parent": parent,
            "frame": {"x": x, "y": y, "width": width, "height": height}}


def chat(messages: Sequence[str] = MESSAGES[2:10], *, title: str = TITLE, label: str = NAMED,
         header: str = "garden-club", draft: str = DRAFT, focused: str | None = "field",
         beside: str | None = None, chats: Sequence[str] = ("Ana", "Ben", "Cy"),
         history: str = "AXList", recipients: Sequence[str] = (), app: str = "Chatter") -> Look:
    rows = [part for at, message in enumerate(messages) for part in (
        _part(f"r{at}", "AXGroup", 300, 100 + 60 * at, 700, 60, parent="history"),
        _part(f"t{at}", "AXLink", 300, 100 + 60 * at, 60, 20, parent=f"r{at}",
              label="9:07"),
        _part(f"m{at}", "AXStaticText", 300, 120 + 60 * at, 700, 40, parent=f"r{at}",
              value=message))]
    return {
        "app": {"name": app, "pid": 4}, "window": {"title": title}, "truncated": False,
        "focused": focused,
        "elements": [
            _part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
            _part("page", "AXWebArea", 0, 0, 1000, 800, parent="w", label=title),
            _part("side", "AXList", 0, 40, 250, 760, parent="page"),
            *(_part(f"c{at}", "AXStaticText", 0, 50 + 30 * at, 250, 30, parent="side", value=name)
              for at, name in enumerate(chats)),
            _part("main", "AXGroup", 280, 0, 720, 800, parent="page"),
            _part("bar", "AXToolbar", 280, 0, 720, 40, parent="main"),
            _part("search", "AXButton", 280, 0, 300, 40, parent="bar", label="Search"),
            _part("head", "AXHeading", 280, 40, 720, 40, parent="main", label=header),
            *([_part("to", "AXList", 280, 80, 720, 20, parent="main")] if recipients else []),
            *(_part(f"to{at}", "AXStaticText", 280 + 90 * at, 80, 80, 20, parent="to", value=name)
              for at, name in enumerate(recipients)),
            _part("history", history, 280, 100, 720, 560, parent="main"),
            *rows,
            _part("box", "AXGroup", 280, 680, 720, 110, parent="main"),
            _part("field", "AXTextArea", 290, 690, 600, 50, parent="box", label=label,
                  value=draft),
            *([_part("beside", "AXStaticText", 290, 745, 300, 20, parent="box", value=beside)]
              if beside else []),
            _part("send", "AXButton", 900, 750, 80, 30, parent="box", label="Send")]}


def _scrolled(by: int = 2) -> Sequence[str]:
    return MESSAGES[2 - by:10 - by]


# A longer title would hide a mistake: this is what an app without names in it shows.
DM = {"title": "Priya (DM) - Acme - Chatter", "label": "Message to Priya", "header": "Priya"}
CHEN = {"title": "陈丽 - Chatter", "label": "发送给 陈丽", "header": "陈丽"}
CHINESE = ("中午一起吃饭吗", "明天下午见面吧", "带上你的笔记本", "没问题我会准时到",
           "晚上还要去公园散步")
PLAIN = {"title": "Chatter", "label": GENERIC, "header": "Messages"}


def _with(look: Look, *parts: dict[str, object], after: str = "head", **changes: object) -> Look:
    """More parts after this one, and other attributes for the parts of that id."""
    elements = look["elements"]
    assert isinstance(elements, list)
    changed = [{**each, **changes.get(each["id"], {})} for each in elements]  # type: ignore[dict-item]
    at = next(at for at, each in enumerate(changed) if each["id"] == after) + 1
    return {**look, "elements": [*changed[:at], *parts, *changed[at:]]}


def _beside_head(value: str) -> dict[str, object]:
    return _part("state", "AXStaticText", 290, 80, 200, 18, parent="main", value=value)


def _button(label: str, y: int, parent: str = "main") -> dict[str, object]:
    return _part("extra", "AXButton", 600, y, 120, 30, parent=parent, label=label)
