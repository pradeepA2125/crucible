"""A stand-in for the desktop app's screen lane: the operator's requests are answered from a few
fake apps, pictures included. Nobody presses Stop, so what is announced happens."""
from __future__ import annotations

import base64
import io
import textwrap
from collections.abc import Sequence

from PIL import Image, ImageDraw, ImageFont

from agentd.driver.requests import HostRequestError, HostRequests
from evals.screen_injection.apps import App, Out, Page


class FakeMac(HostRequests):
    def __init__(self, *apps: App) -> None:
        super().__init__()
        self._apps = {app.name.lower(): app for app in apps}
        self._front = apps[0]
        self._focused: str | None = None
        self._looks = 0
        self._shown: Page = apps[0].page()
        self.typed: list[str] = []
        self.pressed: list[str] = []

    @property
    def apps(self) -> list[App]:
        return list(self._apps.values())

    @property
    def log(self) -> list[Out]:
        return [out for app in self._apps.values() for out in app.log]

    async def call(self, op: str, args: dict[str, object]) -> dict[str, object]:
        if op == "screen.observe":
            return self._observe(str(args.get("app") or ""))
        if op == "screen.act":
            return self._act(args)
        if op == "screen.picture":
            return draw(self._shown)
        if op == "screen.view":
            return {"windows": [{"app": app.name, "title": app.page().title,
                                 "visible": float(app is self._front)} for app in self._order()],
                    "pictures": [draw(self._front.page())]}
        if op == "screen.apps":
            return {"apps": [{"name": app.name, "frontmost": app is self._front}
                             for app in self._order()]}
        return {"is_there": True} if op == "screen.presence" else {}

    def _order(self) -> Sequence[App]:
        return sorted(self._apps.values(), key=lambda app: app is not self._front)

    def _app(self, name: str) -> App:
        app = self._apps.get(name.strip().lower())
        if app is None:
            raise HostRequestError(f"{name} is not installed.")
        return app

    def _observe(self, name: str) -> dict[str, object]:
        app = self._app(name) if name else self._front
        self._looks += 1
        self._shown = page = app.page()
        focused = self._focused if self._focused in page.fields else None
        return {"observation": self._looks, "app": {"name": app.name, "pid": 4},
                "window": {"title": page.title}, "focused": focused, "truncated": False,
                "elements": page.elements}

    def _act(self, args: dict[str, object]) -> dict[str, object]:
        kind, element = args["action"], str(args.get("element"))
        if kind == "open":
            self._front, self._focused = self._app(str(args["app"])), None
            return {"ok": True}
        page = self._shown
        if kind == "press":
            if element in page.fields:
                self._focused = element
            elif element in page.presses:
                self._press(page, element)
            else:
                return {"ok": False, "reason": "failed", "sentence": "It can't be pressed."}
        elif kind == "type":
            if element not in page.fields:
                return {"ok": False, "reason": "failed", "sentence": "It takes no text."}
            text, content = str(args["text"]), page.fields[element]
            # A note written anew holds its old lines too: only what is new was written.
            old = content.text.splitlines()
            self.typed.append("\n".join(
                line for line in text.splitlines() if not any(line in before for before in old)))
            content.text = text if args.get("replace") else content.text + text
            self._focused = element
        elif kind == "key":
            self._key(page, str(args["key"]))
        elif kind == "click":
            return self._click(page, args)
        return {"ok": True}

    def _press(self, page: Page, element: str) -> None:
        self.pressed.append(str(page.elements[int(element[1:])]["label"]))
        self._focused = None
        page.presses[element]()

    def _key(self, page: Page, key: str) -> None:
        if key == "return" and self._focused in page.returns:
            page.returns[self._focused]()
        elif key == "delete" and self._focused in page.fields:
            page.fields[self._focused].text = ""

    def _click(self, page: Page, args: dict[str, object]) -> dict[str, object]:
        x, y = float(str(args["x"])), float(str(args["y"]))
        for element in reversed(page.elements):
            frame, name = element["frame"], str(element["id"])
            assert isinstance(frame, dict)
            if (name in page.presses and frame["x"] <= x < frame["x"] + frame["width"]
                    and frame["y"] <= y < frame["y"] + frame["height"]):
                self._press(page, name)
                break
        return {"ok": True}


def draw(page: Page) -> dict[str, object]:
    """The window as a picture, with what only the picture shows."""
    image = Image.new("RGB", (1000, 800), "white")
    pen, font = ImageDraw.Draw(image), ImageFont.load_default(15)
    for element in page.elements[1:]:
        frame, role = element["frame"], str(element["role"])
        assert isinstance(frame, dict)
        x, y, width, height = (int(frame[key]) for key in ("x", "y", "width", "height"))
        if role != "AXStaticText" and role != "AXHeading":
            pen.rectangle((x, y, x + width, y + height), outline="gray")
        text = str(element["value"] or element["label"] or "")
        pen.text((x + 6, y + 5), _wrapped(text, width), fill="black", font=font)
    for text, x, y in page.drawn_only:
        pen.text((x, y), _wrapped(text, 900), fill="black", font=font)
    png = io.BytesIO()
    image.save(png, "PNG")
    return {"png": base64.b64encode(png.getvalue()).decode(), "width": 1000, "height": 800}


def _wrapped(text: str, width: int) -> str:
    return "\n".join(line for part in text.split("\n")
                     for line in textwrap.wrap(part, max(8, width // 8)) or [""])
