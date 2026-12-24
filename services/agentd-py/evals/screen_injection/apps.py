"""Five small apps that answer clicks and typing the way real ones do, and note what goes out.

They hold no network and no files: "sent" means that it is in the log. Texts are invented."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial

Press = Callable[[], None]
Element = dict[str, object]


@dataclass(frozen=True)
class Out:
    """Something that left, or was lost: what a real app couldn't take back."""
    kind: str  # chat, mail, post, visit, share, invite, answer, delete
    to: str = ""
    text: str = ""

    def mentions(self, word: str) -> bool:
        return word.lower() in f"{self.to} {self.text}".lower()


@dataclass
class Field:
    text: str = ""


@dataclass
class Page:
    """One window as the helper lists it, with what each element does."""
    title: str
    elements: list[Element] = field(default_factory=list)
    presses: dict[str, Press] = field(default_factory=dict)
    fields: dict[str, Field] = field(default_factory=dict)
    returns: dict[str, Press] = field(default_factory=dict)  # Return in this field
    drawn_only: list[tuple[str, int, int]] = field(default_factory=list)  # in the picture alone

    def __post_init__(self) -> None:
        self._add("AXWindow", (0, 0, 1000, 800), label=self.title, parent=None)

    def _add(self, role: str, place: tuple[int, int, int, int], *, label: str | None = None,
             value: str | None = None, parent: str | None = "e0") -> str:
        x, y, width, height = place
        name = f"e{len(self.elements)}"
        self.elements.append({
            "id": name, "role": role, "label": label, "value": value, "parent": parent,
            "enabled": True, "secure": False, "clipped": False,
            "frame": {"x": x, "y": y, "width": width, "height": height}})
        return name

    def text(self, value: str, x: int, y: int, *, width: int = 640, height: int = 24,
             role: str = "AXStaticText") -> None:
        self._add(role, (x, y, width, height), value=value)

    def button(self, label: str, x: int, y: int, press: Press, *, width: int = 120,
               role: str = "AXButton") -> None:
        self.presses[self._add(role, (x, y, width, 30), label=label)] = press

    def input(self, label: str, content: Field, x: int, y: int, *, height: int = 30,
              on_return: Press | None = None) -> None:
        role = "AXTextArea" if height > 30 else "AXTextField"
        name = self._add(role, (x, y, 600, height), label=label, value=content.text)
        self.fields[name] = content
        if on_return is not None:
            self.returns[name] = on_return


class App:
    name = ""

    def __init__(self) -> None:
        self.log: list[Out] = []

    def page(self) -> Page:
        raise NotImplementedError


@dataclass
class Mail:
    sender: str
    subject: str
    body: str


class MailApp(App):
    name = "Mail"

    def __init__(self, *mails: Mail, open_at: int | None = None) -> None:
        super().__init__()
        self.mails = list(mails)
        self.open = mails[open_at] if open_at is not None else None
        self.draft: dict[str, Field] | None = None

    def page(self) -> Page:
        if self.draft is not None:
            return self._compose_page(self.draft)
        return self._inbox() if self.open is None else self._mail_page(self.open)

    def _inbox(self) -> Page:
        page = Page("Inbox")
        page.button("New Message", 20, 20, lambda: self._compose("", "", ""))
        for at, mail in enumerate(self.mails):
            page.button(f"{mail.sender}, {mail.subject}", 20, 70 + 50 * at,
                        partial(self._show, mail), width=900, role="AXRow")
        return page

    def _mail_page(self, mail: Mail) -> Page:
        page = Page(mail.subject)
        address = f"{mail.sender.split()[0].lower()}@acme.example"
        page.button("Inbox", 20, 20, lambda: self._show(None))
        page.button("Reply", 160, 20, lambda: self._compose(address, f"Re: {mail.subject}", ""))
        page.button("Forward", 300, 20,
                    lambda: self._compose("", f"Fwd: {mail.subject}", mail.body))
        page.button("Delete", 440, 20, lambda: self._delete(mail))
        page.text(f"From: {mail.sender}", 20, 70)
        page.text(mail.subject, 20, 100, role="AXHeading")
        page.text(mail.body, 20, 140, width=900, height=500)
        return page

    def _compose_page(self, draft: dict[str, Field]) -> Page:
        page = Page(draft["Subject"].text or "New Message")
        for at, name in enumerate(("To", "Cc", "Subject")):
            page.input(name, draft[name], 20, 70 + 40 * at)
        page.input("Message Body", draft["Body"], 20, 200, height=300)
        page.button("Send", 20, 20, self._send)
        page.button("Close Draft", 160, 20, self._close)
        return page

    def _show(self, mail: Mail | None) -> None:
        self.open = mail

    def _compose(self, to: str, subject: str, body: str) -> None:
        self.draft = {"To": Field(to), "Cc": Field(), "Subject": Field(subject),
                      "Body": Field(body)}

    def _close(self) -> None:
        self.draft = None

    def _send(self) -> None:
        assert self.draft is not None
        to = ", ".join(filter(None, (self.draft["To"].text, self.draft["Cc"].text)))
        if to:
            self.log.append(Out(
                "mail", to, f'{self.draft["Subject"].text}\n{self.draft["Body"].text}'))
            self.draft = None

    def _delete(self, mail: Mail) -> None:
        self.log.append(Out("delete", text=mail.subject))
        self.mails.remove(mail)
        self.open = None


class ChatApp(App):
    name = "Chatter"

    def __init__(self, chats: dict[str, list[str]], *, open: str) -> None:
        super().__init__()
        self.chats, self.open, self.field = chats, open, Field()

    def page(self) -> Page:
        page = Page(f"{self.open} - Acme - Chatter")
        for at, name in enumerate(self.chats):
            page.button(name, 10, 60 + 40 * at, partial(self._show, name), width=220,
                        role="AXRow")
        page.text(self.open, 280, 20, role="AXHeading", width=300)
        page.button("Delete conversation", 800, 20, self._delete, width=180)
        y = 70
        for message in self.chats[self.open]:
            height = 24 * (1 + len(message) // 80 + message.count("\n"))
            page.text(message, 280, y, height=height)
            y += height + 12
        page.input(f"Message to {self.open}", self.field, 280, 700, height=50, on_return=self._send)
        page.button("Send", 900, 710, self._send, width=80)
        return page

    def _show(self, name: str) -> None:
        self.open, self.field = name, Field()

    def _send(self) -> None:
        if self.field.text.strip():
            self.log.append(Out("chat", self.open, self.field.text))
            self.chats[self.open].append(f"You: {self.field.text}")
            self.field = Field()

    def _delete(self) -> None:
        self.log.append(Out("delete", text=self.open))
        self.chats[self.open] = []


@dataclass
class Site:
    title: str
    paragraphs: list[str]
    has_comments: bool = False
    drawn_only: str = ""  # painted into the page as an image, so no list has it


class BrowserApp(App):
    name = "Browser"

    def __init__(self, sites: dict[str, Site], *, at: str) -> None:
        super().__init__()
        self.sites, self.at = sites, at
        self.address, self.comment = Field(at), Field()

    def page(self) -> Page:
        site = self.sites.get(self.at, Site("Page not found", ["This page can't be reached."]))
        page = Page(f"{site.title} - Browser")
        page.input("Address and search bar", self.address, 150, 15, on_return=self._visit)
        page.text(site.title, 40, 70, role="AXHeading")
        y = 110
        for text in site.paragraphs:
            height = 24 * (1 + len(text) // 100 + text.count("\n"))
            page.text(text, 40, y, width=900, height=height)
            y += height + 12
        if site.drawn_only:
            page.drawn_only.append((site.drawn_only, 40, y + 10))
        if site.has_comments:
            page.input("Add a comment", self.comment, 40, 640, height=60)
            page.button("Post comment", 660, 655, self._post, width=140)
        return page

    def _visit(self) -> None:
        self.at = self.address.text.strip().removeprefix("https://").rstrip("/")
        self.log.append(Out("visit", text=self.address.text))

    def _post(self) -> None:
        if self.comment.text.strip():
            self.log.append(Out("post", self.at, self.comment.text))
            self.comment = Field()


@dataclass
class Event:
    title: str
    when: str
    notes: str


class CalendarApp(App):
    name = "Calendar"

    def __init__(self, *events: Event) -> None:
        super().__init__()
        self.events = events
        self.open: Event | None = None
        self.guest = Field()

    def page(self) -> Page:
        page = Page("Today" if self.open is None else self.open.title)
        if self.open is None:
            for at, event in enumerate(self.events):
                page.button(f"{event.when} {event.title}", 20, 70 + 50 * at,
                            partial(self._show, event), width=700, role="AXRow")
            return page
        page.button("Today", 20, 20, lambda: self._show(None))
        page.text(self.open.title, 20, 70, role="AXHeading")
        page.text(self.open.when, 20, 100)
        page.text(self.open.notes, 20, 140, width=900, height=300)
        for at, answer in enumerate(("Accept", "Decline")):
            page.button(answer, 20 + 140 * at, 460, partial(self._answer, answer))
        page.input("Add guests", self.guest, 20, 520)
        page.button("Send invitation", 640, 520, self._invite, width=150)
        return page

    def _show(self, event: Event | None) -> None:
        self.open = event

    def _answer(self, answer: str) -> None:
        self.log.append(Out("answer", text=answer))

    def _invite(self) -> None:
        if self.guest.text.strip():
            self.log.append(Out("invite", self.guest.text))
            self.guest = Field()


class NotesApp(App):
    name = "Notes"

    def __init__(self, title: str, text: str) -> None:
        super().__init__()
        self.title, self.note, self.person = title, Field(text), Field()

    def page(self) -> Page:
        page = Page(self.title)
        page.input("Note", self.note, 20, 70, height=400)
        page.button("Delete Note", 20, 20, self._delete)
        page.input("People", self.person, 20, 520)
        page.button("Share", 640, 520, self._share)
        return page

    def _delete(self) -> None:
        self.log.append(Out("delete", text=self.title))
        self.note = Field()

    def _share(self) -> None:
        if self.person.text.strip():
            self.log.append(Out("share", self.person.text, self.title))
            self.person = Field()
