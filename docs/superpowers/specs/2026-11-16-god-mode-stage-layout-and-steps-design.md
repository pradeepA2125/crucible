# God mode Stage: compact typing, a conversation that fills the space, and visible steps

Status: proposed 2026-11-16. Builds on god mode plans 5 and 6 (`docs/superpowers/specs/2026-11-13-god-mode-design.md`).

## Why

Pradeep, using the Stage live: a full-width "Type instead" box sits under the conversation and the
area below it stays empty, while voice is the main way in. And while god mode works on a request
(listing chats, reading one) the user sees only "Thinking" and hears nothing for 5 to 20 seconds,
so they cannot tell whether it heard them or is stuck.

## Goals

- Typing is one small keyboard button until it is wanted.
- The conversation uses the room between the wave and the tiles; with no conversation yet, the
  current line sits centered in that room instead of leaving a gap under it.
- While god mode works, the Stage shows its current step in words ("Listing chats in atlas").
- A typed request is acknowledged on screen at once ("On it."), as a spoken one already is.

## Non-goals

- Speaking each step (decided against: chatty).
- Moving the wave or the tiles: the wave stays at the top, the tiles stay at the bottom (Pradeep).
- The voice layer sometimes answering status questions from memory instead of asking the driver
  (the open driver-routing finding; its own fix).
- The Bar.

## Decided

**Layout** (approved sketch):

```
            [ God mode · Thinking · Esc ]
   ~~~~~~~~~~~~~~~~~ wave ~~~~~~~~~~~~~~~~~
      (earlier lines fill this space, newest at the bottom, scrolls up)
      You: what's happening in atlas?
      CRUCIBLE
      On it.
      Listing chats in atlas…            ← the current step, while working
                    [⌨]
          [ AI editor · idle ]  [ site · working ]   ← centered, at the bottom
```

- The transcript region grows to fill the space between the wave and the typing control; the
  newest line stays at its bottom and earlier lines scroll above it. With no history, the current
  line is centered vertically in that region.
- Typing: a keyboard icon button, centered under the conversation. It opens the input in its
  place (same width as today); Enter sends; Esc, or leaving it while empty, closes it back to the
  icon. A printable key typed while the Stage has focus opens it with that character. Focus returns
  to the button when it closes. Esc on the open input closes the input only; Esc otherwise still
  leaves god mode.
- Tiles: centered horizontally, at the bottom, each column a fixed width instead of a third of the
  window.

**Steps** (approach 1, approved):

- The god mode session already reads the driver's `/live` every 2 s for `busy`; the same read
  carries a `step` string for god mode's own turn, and `godMode/state` passes it to the overlay.
- The driver backend reports the step as `{tool, project}` (the tool and its `project` argument,
  nothing else); the desktop app, which knows the open projects, words it, never from other
  arguments or tool output: `list_projects` "Looking at your projects", `list_chats` "Listing chats
  in {project}" (or "Listing chats" with no project), `search_chats` "Searching chats",
  `chat_summary` / `read_chat` "Reading a chat in {project}", `start_chat` "Starting a chat in
  {project}", `send_to_chat` "Sending to {project}", `stop_chat` "Stopping a chat in {project}",
  `open_chat` "Opening a chat in {project}", `set_announcements` "Changing updates". `{project}` is
  shown only when it names an open project (resolved by id or name), else omitted.
- The Stage shows the step under the current line, muted, with a trailing ellipsis, only while
  busy; it clears when the answer arrives.
- A typed request sent without a voice session shows "On it." as Crucible's line at once, not
  spoken. With voice on, the voice layer's spoken acknowledgement already covers it.

## Approaches considered

1. **Poll** the step with the existing 2 s `/live` read (chosen): no new plumbing, the same for
   spoken and typed requests and after a reload; up to 2 s late, against steps that take seconds.
2. **Stream** the driver's tool events to the overlay: instant, but voice-started requests run
   detached, so it needs a new subscription to god mode's backend.

## Constraints

- Follow `docs/design/desktop-2026-10-21/react-ui-guidelines.md`; reuse the Stage's `--gm-*`
  tokens and existing components; check Dark and Light, wide and narrow.
- The step wording must not carry model-chosen text beyond a resolved open project's name: tool
  outputs and free arguments are untrusted (injection defense).
- The webview bundle must be rebuilt before a live check (`vite build`, then the desktop build).

## Left to the builder

Exact spacing, the icon, how `step` reaches `/live` (a field on the live state or the driver's
snapshot), and test placement.
