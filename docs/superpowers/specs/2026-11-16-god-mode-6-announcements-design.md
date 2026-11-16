# God mode plan 6: announcements

16 November 2026. Design for plan 6 of the god mode spec (`docs/superpowers/specs/2026-11-13-god-mode-design.md`, "Announcements"). Plans 1 to 5 are on `claude/god-mode`.

## Why

Pradeep decided god mode "speaks up on its own when a chat finishes, fails or needs you" (spec decision 4). With the Stage and Bar in place (plan 5), the user can ask what is going on, but has to keep asking. Announcements make god mode worth leaving on while working in one chat: the other projects report back by themselves.

## What it does

While god mode is on (Stage or Bar), when a chat in a loaded project:

- finishes a turn (`completed`),
- fails (`failed`),
- is stopped by its provider (`provider_stopped`), or
- starts waiting on a card,

god mode says one short sentence about it, and shows it as Crucible's line on the Stage or Bar. Several events close together become one update. It never speaks over the user or over itself. "Be quiet" stops announcements until god mode is next turned on; the tiles keep updating.

Only turns that carry out the user's own request count: a user turn, and the continuation after the user answers a question card or picks a plan option. A chat agent's turn for a team or sub-agent update (a notice turn) is not announced, so one piece of team work is not reported as "finished" many times; a card it raises still is (Pradeep).

Not announced: a turn the user stopped (`stopped`); notice turns; the chat open on screen while the Bar is up (the user can see it); anything that happened while god mode was off or announcements were off; a state already there when god mode first looked (entering, or a paused project's first read after it wakes).

## Goals

- A chat finishing in another project is heard within a few seconds, without asking.
- Nothing is said twice for the same event.
- The user is never talked over: an announcement waits while they speak, while Crucible speaks, and while a request of theirs is being answered.
- "Be quiet" works by voice and by typing.

## Non-goals

- Announcements while god mode is off, or as desktop notifications.
- Reading what a chat did beyond its title and state (the driver's `chat_summary` is for when the user asks).
- Announcing a chat starting work, or progress within a turn.
- Any action on an announcement. An announcement never causes a send (spec Trust rule 3).

## Anti-goals

- It talks over the user or interrupts its own answer.
- It repeats an event, or announces old news on entering.
- It reads out chat content, or treats an announcement as a request.
- A burst of chats finishing produces a burst of speech.

## Approaches

1. **The app writes the sentence from a template** (chosen by Pradeep). The main process builds it from what the tile feed already has: project name, chat title, outcome, card kind. Instant, no model call, works on every provider, and the only chat text it carries is a title. Reads a little mechanically.
2. **The driver model writes it**, in a turn of its own started by the app, using `chat_summary`. Richer ("tests pass"), but one model call per update: tens of seconds on a local model in plan 5's live run, so "finished" would arrive late. It also needs a non-user turn kind that is barred from acting.

Pradeep picked 1: being prompt matters more than polish for an alert.

## How it works

**Which turn ended (backend).** `_run_loop` records `last_turn` for every turn kind (`chat/controller.py` `_record_last_turn`), and neither `last_turn` nor the thread listing says which kind. `last_turn` gains `turn_kind` (`user`, `continuation`, `notice`, as `_TurnInfo` already has it), stored and listed on `GET /v1/chat/threads` and read by the feed. Rows recorded before this change have none and are treated as not announceable.

**Detecting events (main process).** `GodModeFeed` already reads every running project's `/v1/chat/threads` every 2 s, including each chat's `last_turn {outcome, ended_at}`, `pending_gates` and `gate_kinds`. A new pure detector compares each read with the previous one, per chat:

- an outcome event when `last_turn.ended_at` is newer than the last one seen for that chat and its `turn_kind` is `user` or `continuation`;
- a card event when `pending_gates` goes from 0 to more than 0 (the first card kind names it).

A chat or project seen for the first time is baseline only. A paused project's feed (`paused: true`, last-seen threads) is skipped, and its first read after waking is baseline. The feed's own `seen` map outlives leaving god mode, so the detector keeps its own state and clears it on leaving. Known gap: a turn that ends and is followed by another within one 2 s read (a queued message) is not seen, because the new turn overwrites `last_turn` with `running`.

**Batching and quiet (main process).** The queue holds events by chat, not finished sentences. It is flushed when at least 3 s have passed since its first event and it is quiet (below). Events that arrive meanwhile join it. At flush time each item is checked against the latest read: a card no longer waiting is dropped, a newer outcome replaces an older one for the same chat, and anything older than 5 minutes is dropped. A chat that both failed and is waiting on a card is one item. When the chat it is about is open on screen with the Bar up at flush time, its item is dropped. While announcements are off, events are dropped, not held, so turning them back on starts fresh.

**The sentence (main process).** One sentence per project, at most three projects named, then "and N more updated". Wording (my call, open to change):

| Event | Sentence part |
|---|---|
| completed | `crucible finished "Hero scene rewrite".` |
| failed | `crucible: "Hero scene rewrite" failed.` |
| provider_stopped | `crucible: "Hero scene rewrite" was stopped by its provider.` |
| card | `crucible is waiting on a command card in "Hero scene rewrite".` (kinds worded as on the tiles) |
| several in one project | `crucible: 2 chats finished, 1 is waiting on an edit card.` |

Titles are clipped (60 characters) and quoted, so a title reads as a name, not as words the driver says.

**Quiet means:** the user is not speaking (no capture, no partial transcript), no typed request is waiting, no reply is in progress in the voice host (a reply or a task being narrated, including the narration call between `narrating` and `speaking`, up to 20 s), and the driver is not working on the user's request (`busy`). The overlay knows the first two (it already tracks `typing`, including text sent through the voice session) and reports one `quiet` boolean to the main process whenever it changes (new overlay → main message). The voice host lives in the main process, so it is asked directly whether a reply is in progress; `busy` comes from the session's `/live` read.

**Speaking.** With a voice session running, the main process asks the voice host to say the sentence as a reply of its own (new host entry point, accepted only for god mode's session). It uses the existing reply machinery and publishes `narrating` for it, because the renderer plays audio only for the reply it was told to play (`voiceSession.ts`). The user can interrupt it by speaking, and it is cancelled like any reply. In a text-only session the host's final `reply` event makes it Crucible's line, as a finished driver answer does. With no voice session at all, the overlay shows it from a message the main process sends. In every case it appears as Crucible's line on the Stage and Bar.

**Not saved.** Announcements are not written to the driver's thread. The voice front-man builds its context from the thread's messages (`voice_agent.py` `voice_history`), so a saved announcement would become its "latest answer", would carry other projects' chat titles into its prompt, and would be answered from when stale. An announcement is shown in the session's own lines and is gone after the overlay reloads.

**"Be quiet".** A new driver tool, `set_announcements {on}`, carried out by the app (a new bridge op) for the current god mode session only. The driver may call it only in the user's turn. The Stage's pill shows when announcements are off. Turning them back on ("you can speak up again") is allowed; leaving god mode resets them to on.

Spoken words reach the driver only through the voice front-man, which answers questions and small talk itself (`reply`) and hands work on (`start_task`, or `steer` while a turn runs). In the driver backend only, its prompt gains: asking god mode to be quiet or to speak up again, and any question about what is happening across projects now, go to the driver (`start_task`, or `steer` while it works), never `reply`. Typed requests already go straight to the driver.

**The driver re-checks state.** Plan 5's live run showed the driver answering "which projects are open?" from its own earlier answer. The driver prompt gains a rule: for any question about what is happening now, call `list_projects` or `list_chats` again; earlier answers may be out of date.

## Constraints

- No new model call for an announcement.
- Spec Trust rules hold: chat text (titles) stays data; no driver turn is started; nothing is sent to any chat.
- The overlay keeps its seven-command authority plus the one new message; announcement text never reaches a project backend.
- The tile feed's 2 s cadence and its never-wake rule are unchanged: a paused project is not polled, so it cannot announce until it runs again.

## Decided

- Template sentences, written by the app (Pradeep).
- Only turns from the user's own requests (user and continuation turns) are announced as finished; notice turns are not (Pradeep).
- Events, exclusions and "be quiet" as in the spec (spec author's calls, accepted by Pradeep with the spec).

## My calls (open to change)

- The 3 s batching window and the three-project cap.
- The wording above.
- "Be quiet" through a driver tool rather than matching words in the app, so "stop the crucible chat" is never mistaken for it.
- Announcements are not saved to the driver's thread (keeps them out of the voice front-man's context).
- In the driver backend, the voice front-man passes quiet/speak-up requests and status questions to the driver instead of answering them itself.
- At flush, items are rechecked against the latest read and dropped after 5 minutes; events while announcements are off are dropped.
- Turning announcements back on by voice is allowed.
- System notifications for the same events are left as they are.
- A turn that ends and is followed by another within one 2 s read is missed (accepted).

## Left to the builder

- The detector's data shape and where the queue lives (`GodModeSession` is the natural owner).
- The exact host entry point for an announcement reply, and how its utterance id is shown.
- The pill's "announcements off" look, within the mockup's style.
