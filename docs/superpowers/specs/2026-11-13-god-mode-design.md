# God mode: a voice driver across all chats

13 November 2026. Design for discussion with Pradeep; not yet approved.

Code references are to `main` at v0.9.5 (`6c212e7e`). The desktop app (`apps/desktop`) does not exist on older branches.

## Why

Crucible's voice agent is attached to one chat. It hears you, decides what to do, hands coding work to that chat's agent, and narrates the answer. Pradeep wants a second way to use it: unattached, sitting above every chat in every loaded project, able to tell you what is going on across them and to pass your instructions to the right one.

This is also the foundation for a later, separate product: a personal assistant built on top of Crucible that reads email and Slack, gives a morning brief, works by voice alone and is reachable from a phone. That product is out of scope here. God mode in Crucible stays small on purpose, so the open-source core remains a coding agent.

## What it is

One voice agent with two attachments.

**Attached to a chat (today's voice mode, plus reading).** Unchanged, except the chat's agent gains tools to list, search and read the other chats in the same project. "What did we decide about auth last week?" can be answered from another chat.

**God mode (new, desktop app only).** The voice agent is attached to no project chat. It can:

- say what every loaded project's chats are doing: working, finished, failed, waiting on an approval card
- find and read chats across projects
- start a new chat in a project with your request
- send your request to an existing chat, correct a running one, or stop it
- speak up on its own when a chat finishes, fails or starts waiting on a card

Approval cards are still clicked. God mode names the chat that has one and takes you there.

## Goals

- From the desktop app, by voice, ask what is happening across projects and get a short spoken summary per project.
- By voice, route an instruction to a chat in any loaded project without opening it first.
- Reading other chats never loads a whole conversation into the model's context.
- Content read from a chat keeps its untrusted mark when it crosses to another chat.
- The stage (below) looks and moves like something worth the name.

## Non-goals

- Email, Slack, calendars or any outside account. Those belong to the later product.
- Approving cards by voice. Cards are clicked, as today.
- Reaching Crucible from a phone, or running while the app is closed.
- God mode in the VS Code extension. The extension sees one workspace; it gets only the within-project read tools, which are backend-side.
- A visual refresh of the whole desktop app. Pradeep finds it bland and wants that done, as its own project after this one. He said the mockup's shell (softer surfaces, rounder cards, gentler borders) already looks better than the shipped app, so the mockup is the starting reference for that refresh.
- Answering any gate from god mode, or loosening a project's approval mode. (God mode does tighten Full access to Auto for the work it drives; see Trust.)

## Anti-goals

These would make it a failure even if it works:

- The driver can run a command or edit a file itself.
- A message the driver wrote is treated by a chat as if Pradeep had typed it.
- A status question pulls full transcripts into context.
- It talks over the user.
- It introduces a second approval path beside the existing cards.

## Decisions made with Pradeep

1. **Two attachments of one agent**, not two agents.
2. **God mode only reads and drives chats.** Everything that changes the machine still happens inside a project chat, behind that chat's own approval mode and cards.
3. **Cards stay clicked.** Most use is in auto mode, where there is usually nothing to click; in the other modes god mode points you to the card.
4. **It speaks up on its own** when a chat finishes, fails or needs you. The user can tell it to stop.
5. **Narration is a summary per chat**, never a read-out of output.
6. **Paused projects are woken when needed** to search or drive them.
7. **Trusted and untrusted stay clearly separated**, extending the existing marks; it gets the same injection testing as before.
8. **God mode never drives in Full access; what it drives runs under Auto**, and the driver's reading is marked untrusted whenever it read chat content first. Details under Trust.
9. **The screen is the "Stage" direction** (mockup below). Clicking a project tile opens that project's chat and the stage shrinks to a small floating bar that is still listening; clicking the bar brings the stage back.

## Decisions I made (Claude's calls, open to change)

- **The driver gets its own backend that belongs to no project**, with one reserved thread. The desktop app starts it like any project backend, pointed at a neutral folder under the app's data directory, and never pauses it while god mode is on. Reason: threads live inside a project's backend, so a driver thread stored in project A would stop when A is paused and would inherit A's file and command tools. A separate backend reuses thread storage, the voice agent, memory and auth unchanged.
- **The driver's agent is the normal chat agent with a restricted tool set**: the chat tools below and nothing else. No file, edit, command, MCP, sub-agent or team tools. The voice front-man in front of it works as it does today (`chat/voice_agent.py`: listen, reply, clarify, start a task, correct).
- **The desktop host carries out the driver's tool calls.** The driver backend asks; the host does the work against each project's backend with the credentials and process-identity checks it already holds, waking a paused project first. Reason: the host is the only place that sees every project (`apps/desktop/src/project-pool.ts`), owns backend start/stop, and decides what is on screen. Backends never talk to each other and never hold each other's tokens.
- **Search covers loaded projects** (up to eight). A project in Recents that is not loaded is searched only when the user names it.
- **Announcements are batched and never interrupt speech.** Several chats finishing close together produce one update.
- **The driver has its own provider and model setting**, in a God mode section of Settings. The first time god mode is turned on it offers to copy the setup of the project the user is in. Reason: provider, key and plan sign-in are stored per project in the desktop app, there is no app-wide provider, and one project's credentials are deliberately not given to another backend. Pradeep was asked and did not pick; this was the recommended option.
- **Entering and leaving:** a "God mode" control in the composer turns it on; Esc leaves.
- **God mode is a named exception to the UI guideline** against decorative gradients and glows (`docs/design/desktop-2026-10-21/react-ui-guidelines.md`). Nothing else in the app changes its look as part of this work.

## The chat tools

All results are capped and layered, following what Codex's app-server does (metadata list, then paged turns, then paged items, with tool output deferred) and what Claude Code gives its agent (list, search, get, send).

| Tool | Returns | Notes |
|---|---|---|
| list chats | title, project, last activity, message count, state (working / idle / failed / waiting on a card and which kind) | Metadata only. Built on `GET /v1/chat/threads` and `/v1/chat/attention`. |
| chat summary | a short account of one chat | Composed from what already exists: the compaction summary (only chats long enough to have compacted have one), the last spoken summary, the progress snapshot of a running turn, the last turn's outcome, and otherwise the first request and the last few messages clipped. No new model call in this version. |
| search chats | matching chats with short snippets | New: there is no chat search route today. |
| read chat page | a bounded page of messages, newest first, with a cursor | Tool output is left out and marked as omitted; one item's output can be fetched on its own. |
| start chat | starts a new chat in a project | God mode only. |
| open chat | shows a chat on screen: switches project and chat, and shrinks the stage to the bar | God mode only, and only when the user asks ("take me there"). Never automatic. If the app cannot switch right now (a send is in flight), it says so. |
| send to chat | sends to an idle chat, or corrects a running one | God mode only. Uses `/message` when idle and the existing `/conversation` correction when a turn is running. |
| stop chat | stops a running turn | God mode only. Existing `/stop`. |

In attached mode the agent gets the first four, limited to its own project. In god mode the driver gets all eight across loaded projects.

The chat tools have their own budget of about 4,000 characters per result (my call). The general tool-result cap on `main` is 100,000 characters, which is far too large here. A status round over eight projects should cost a few thousand tokens, not tens of thousands.

**New backend data this needs.** The desktop pool's poll today reports only busy, idle or unknown, plus counts of waiting cards, and it skips paused projects. The tiles, the list tool and announcements need more, so each backend must record and report, per chat: the outcome of its last turn (completed, failed, stopped by the user, stopped by the provider), when the running turn started, and a one-line description of what it is doing. Which kind of card is waiting is already on `/v1/chat/threads` and `/v1/chat/attention`. A paused project shows its last recorded state.

For plain status questions the voice front-man should be able to answer without starting an agent turn, from a compact status board of all projects passed in its context, the way it already receives a `progress` snapshot for one chat.

## Trust

Today, inside a chat, output from files, commands, tools and the web is wrapped as data (`agentd/subagents/framing.py`, `agentd/trust/tool_output.py`), and a turn that has read such output is marked (`agentd/trust/turn_taint.py`), which blocks memory writes claiming the user asked and makes auto-approval ask before sending anything out. The mark stops at the chat's edge. God mode adds one hop, so the mark has to travel.

Rules:

1. **Everything the driver reads from a chat is data.** Chat tool results are wrapped the same way as other tool output and mark the driver's turn.
2. **Only the user's own words carry the user's authority.** When the driver sends to a chat, the stored user message is the user's utterance word for word, routing words included ("tell the payments one to fix that failing test"). The driver's reading of it ("fix the failing test in checkout_test.py") travels with it as advisory text, which the receiving agent may act on as the interpretation of the user's words, with the user's words taking precedence. This follows what voice does today (`voice_commit` and `voice_request_block` in `chat/controller.py`). A new chat's title comes from the reading, not from the routing sentence. When one utterance instructs two chats, each gets the whole utterance and its own reading.
3. **The driver sends only inside a turn the user started by speaking or typing.** An announcement never causes a send.
4. **The reading is marked as untrusted whenever the driver read chat content before sending** (Pradeep's decision). If the driver only routed the user's words using titles and status, the reading goes through as plain advisory text, like voice today. If it read any chat's content first, the reading is wrapped as data and marks the receiving turn, so Auto's judge knows which part is the user's words and which is not. This fits the judge's existing rule (`agentd/approvals/judge_policy.py`): only the user's own messages count as permission; agent words and reports are untrusted evidence. Today's voice reading never marks the turn, so this is new behaviour.
5. **God mode never drives a project in Full access** (Pradeep's decision). Work god mode starts or sends runs under Auto, the mode whose judge checks each risky action against what the user actually asked and treats everything else as untrusted. My reading of the details, to confirm: a project set to Full access is driven under Auto instead, and its saved preference is not overwritten; a project set to a stricter mode (Ask for approval, Accept edits) keeps it, since god mode never loosens a mode. The approval mode is process-wide per backend today, so how "this driven work runs under Auto" is applied is for the builder.
6. **Projects this desktop does not control are read-only for god mode**: a project whose backend is owned by VS Code, an untrusted project, or one still waiting on Setup. It says so when asked to drive one. (My call.)
7. **The driver has no tools that act on the machine**, so injected text that reaches it can at worst misdirect or misword a message. Rules 2, 4 and 5 contain that: the user's words stay separate, the reading is marked, and the receiving chat is never in Full access.

The injection eval harness gains cross-chat cases: text planted in project A's chat (through a fetched page or a file) that tries to make the driver instruct project B.

## Announcements

- Made only while god mode is on.
- Cover every chat in the loaded projects, except the chat currently open on screen in the bar state, where the user can already see what happened.
- Triggered by a turn ending (completed, failed, stopped by the provider) or a card starting to wait. A turn the user stopped themselves is not announced.
- "Stop" or "be quiet" silences announcements until god mode is next turned on; tiles keep updating.

These are my calls.

## Starting from nothing

A fresh install has several kinds of "empty". These are my calls.

| Situation | What god mode does |
|---|---|
| Runtime not installed, or the driver has no provider yet | The God mode control is disabled with the reason beside it; clicking it opens Setup or the God mode settings section. With no project to copy a provider from, the user picks one there. |
| No projects open | The stage opens with no tiles and one line, "Open a project to get started", with an Open project button. Asked by voice to open a project, it shows the normal folder picker and the user chooses. It never picks a folder itself. |
| Projects open, no chats | Each tile shows "No chats yet". A status question gets one plain sentence naming the open projects and saying nothing is running. Starting a chat by voice works normally. |
| Voice models not installed | The existing voice install prompt; the "type instead" field works meanwhile. |

It never invents activity: an empty state is said plainly, in one sentence. A search over nothing is a normal answer, not an error, as in the built chat tools ("No other chats in this project.").

## The driver's own conversation

- The stage has a small "type instead" field for a noisy room or no microphone. Typing counts as the user's words, like speech.
- Scrolling up on the stage shows the earlier exchange with the driver. The driver's thread is not listed in the sidebar.

These are my calls.

## The screen

Mockup: `.superpowers/brainstorm/48767-1794583404/content/god-mode-directions.html` in the main checkout at `/Users/pradeepkumar/projects/AI editor` (option A, with option B as the shrunk state). The folder is git-ignored, so it is not in other worktrees. It is animated; open it in a browser.

**Stage.** The main area becomes the stage; the sidebar dims but stays usable.

- A wide wave in the centre. Tall and lively while the user talks, smoother while Crucible talks, a quiet line while it thinks. Its colour blends the app's three accents (blue, violet, ember) with a soft glow behind it.
- Beneath it, the words as they are spoken, large, with the previous line small and faded above. A small label says who is speaking.
- A pill at the top: "God mode", the current state (Listening, Thinking, Speaking), and "Esc to leave".
- Along the bottom, one tile per loaded project: name, state (done, working with elapsed time, needs you), and one line on what it is doing. The tile for the project being talked about lifts and lights up.

**Bar.** Clicking a tile opens that project's chat. The stage shrinks to a small floating bar above the composer: a mini wave, one line of transcript, and a dot per project. It is still listening. Clicking the bar brings the stage back.

Both follow the shared UI guidelines for tokens, components, Dark/Light, wide/narrow, focus and reduced motion, with the gradient exception noted above. With reduced motion the wave is still and words appear without animation.

## Constraints

- Each backend serves one workspace, fixed at startup (`CRUCIBLE_WORKSPACE_PATH`). This design does not change that.
- The desktop pool holds at most eight loaded projects and pauses a background project's backend after five minutes idle.
- Only the selected project publishes to the view today. God mode needs status from all of them; the pool's polling gives part of it (see "New backend data").
- A voice session is tied to the chat open in the view: `VoiceHost` holds one session, `main.ts` ends it on any chat or project change, and `host.voiceThread` requires the chat to be the open one. God mode's session belongs to the driver thread and must survive switching projects and chats, so those guards change. This is real work, not only UI.
- The backend listens on loopback only, with a per-backend token. No new network exposure.
- Follow the shared React UI guidelines and validate Dark/Light and wide/narrow in the built app.
- Voice latency matters: the front-man's decision already has a tight time limit, so status answers should not wait on a multi-step agent turn when the status board is enough.

## Left to the builder

- How the driver backend's tool calls reach the host and come back (the existing gate and `/live` plumbing is one model to follow).
- How chat search is implemented in the backend.
- Exactly how a chat summary is composed and clipped.
- How the stage and bar are built from existing voice components (`VoiceControl`, `VoiceLiveLines`) and the existing speech-to-text and text-to-speech pipeline.
- How announcements are detected (the pool already polls activity) and batched.
- Phasing. A likely order: within-project read tools; driver backend, host bridge and cross-project tools; stage and bar; announcements; injection evals. Each phase should run on its own.

## Success

- With three projects loaded, the conversation in the mockup works end to end by voice: ask what is going on, hear one or two sentences per project, send an instruction to one, hear when it is done.
- Clicking a tile opens the chat and leaves the bar listening; clicking the bar returns to the stage.
- A paused project is woken and driven without the user doing anything.
- A status round over eight projects stays within a few thousand tokens.
- The new cross-chat injection cases pass at the same bar as the existing ones.
- Attached voice mode behaves exactly as before, apart from being able to read other chats in its project.
