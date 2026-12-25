# crucible-screen

Native macOS helper (macOS 14+) that lets the desktop app read what is on screen through the
Accessibility API, highlight a spot on it, and press, type, scroll and send keys in the app it looked
at. It decides only whether an action is possible and safe right now; whether the user approved it is
the app's business. The app starts it and talks JSON lines (one object per line): stdin to stdout.
It needs the Accessibility permission and no other.

Build: `bash build.sh <output-dir>` (or `npm run build:screen` in `apps/desktop`). Test: `swift test`.

## Requests and answers

| Request | Answer |
|---|---|
| `{"type":"hello","ownPid":123}` | `{"type":"ready","version":1}` |
| `{"type":"permissions","id":"…"}` | `{"type":"permissions","id":"…","accessibility":true}` |
| `{"type":"apps","id":"…"}` | `{"type":"apps","id":"…","apps":[{"name","bundleId","pid","frontmost","refused"}]}` (regular apps only) |
| `{"type":"observe","id":"…","app":"Calendar","maxElements":800}` | `{"type":"observation","id":"…","app":{"name","bundleId","pid"},"window":{"title","frame"},"elements":[{"id","parent","group","role","label","value","enabled","frame","secure","clipped","selected","dialog"}],"groups":[{"id","parent","frame"}],"truncated":false,"focused":"e3","observation":1}` |
| `{"type":"point","id":"…","rect":{"x":0,"y":0,"w":120,"h":24},"note":"Here"}` | `{"type":"pointed","id":"…"}` |
| `{"type":"clear","id":"…"}` | `{"type":"cleared","id":"…"}` |
| `{"type":"drive","id":"…","state":"on"}` (or `resting`, `off`) | `{"type":"driving","id":"…"}` |
| `{"type":"act","id":"…","observation":1,"action":"press","element":"e3"}` | `{"type":"acted","id":"…","ok":true}` or `{"type":"acted","id":"…","ok":false,"reason":"window_changed","sentence":"…"}` |
| `{"type":"act","id":"…","observation":1,"action":"drag","x":10,"y":20,"toX":90,"toY":20}` | the same. It takes about 0.7 seconds; interrupted, it lets go where it began |
| `{"type":"resume","id":"…"}` | `{"type":"resumed","id":"…"}` |
| `{"type":"halt","id":"…"}` | `{"type":"halted","id":"…"}` |
| `{"type":"talk_key","id":"…","on":true}` (or `false`) | `{"type":"talk_key","id":"…","on":true}` |

`hello` comes first: `apps`, `observe` and `point` answer an error before it.
`apps` lists apps front to back by their windows, then the ones without a window; `frontmost` marks
the first with a window outside Crucible's process tree.
`app` is a name (case-insensitive) or a bundle id; without it the app owning the front-most ordinary
window outside Crucible's process tree is used. If that app is refused, so is the request: the next
app is never read instead.
`observation` rises with every look; `focused` is the id of the element with the keyboard, left out
when it isn't known or isn't listed. `selected` is read for rows, cells, outline rows and elements
holding static text. A search field's `role` is `AXSearchField`. A value is cut at 1,500 characters,
4,000 in a text field, text area, combo box or search field.
Element ids are `e1`, `e2`, … in depth-first order. `parent` is the id of the nearest listed element
that holds this one, left out for the first; everything a listed element holds follows it directly. An `AXGroup` without label, value or subrole is
left out of `elements` and counts for no cap (nesting has its own, 200).
`groups` tells which of these left-out groups hold two or more things, as `g1`, `g2`, … in reading
order; one around a single thing says nothing and isn't mentioned. A group's `parent` is the group or
listed element it is directly in, and an element's `group` is the nearest such group between it and
its `parent`, left out when there is none. Each group divides what it holds, so there are always fewer
groups than elements (at most 399) and the list needs no cut or mark of its own. `dialog` is true
for a sheet (`AXSheet`) or a dialog (by subrole) and left out otherwise. All ids are good for that
look only. Caps: 800 elements, depth 30, and
5 seconds, with 1 second for a single read. A read the app doesn't answer in time ends the walk. A
listing with more elements than that is read again without what is scrolled away, and with at most 200
elements for each list, so that what comes after a long list is there. A listing cut short by any of these says `truncated: true`; an app that doesn't even give its window
is reported as "Calendar isn't responding."
`point` draws a click-through highlight and the note above all apps. `rect` is in Accessibility
coordinates (top-left origin of the primary screen), the space `observe` frames are in, but its size
keys are `w`/`h` where a frame has `width`/`height`. One highlight exists at a time: it lasts until
`clear`, the next `point`, or 8 seconds; with `"hold":true` the 8 seconds don't apply. `point` needs no permission, but it needs an earlier
`observe`, and the first ordinary window at the rect's centre must belong to the app observed last
("Calendar is behind another window. Bring it to the front.").
Frame values an app reports as infinite or NaN are sent as 0.

Any failure answers `{"type":"error","id":"…","error":"<one sentence>"}`; `apps` and `observe`
answer with the Accessibility-permission error when the permission is missing.

## Acting

| `action` | Also takes | What happens |
|---|---|---|
| `press` | `element` | The element's own press action; without one, a click in the middle of what shows of it |
| `type` | `element`, `text`, `replace` | Puts the cursor at the end of the field, or selects its text with `replace`, and types |
| `window` | `state`: `full_screen`, `normal`, `fill`, `left`, `right` | Full screen on or off, or the window as large as the display allows, or on one half of it. In full screen the last three only leave it |
| `type` | `text`, no `element` | Types where the app has its cursor, for a cell that is only drawn. No line breaks |
| `key` | `key`, e.g. `return`, `cmd+shift+d` | Sent to where the cursor is. The allowed ones are in `Actions.swift` |
| `scroll` | `element`, `direction` | Most of the element's visible height or width |
| `open` | `app`, a name or bundle id | Opens or brings up a running app or one in the Applications folders. Needs no look |

Everything but `open` names the `observation` it was chosen from. `reason` is one of:

| `reason` | Meaning |
|---|---|
| `paused` | Not driving, a card waits, the user took over, or the task was stopped |
| `window_changed` | A later look, another window in front (also one with the same title and place), the cursor moved, or the keyboard layout changed before a letter shortcut |
| `secure_input` | A password is being entered somewhere |
| `refused` | An app Crucible only reads (terminals, code editors, System Settings, …) or a password field |
| `gone` | The element is no longer there, or has another role or label |
| `not_possible` | Anything else: switched off, covered, out of view, no text field, the app doesn't respond |

- **`ok` means it was sent,** not that it had an effect: look again. A `press` the app doesn't answer
  within a second is `ok`, since a button that opens a dialog does that.
- **Text and keys go to the app's process** (`CGEvent.postToPid`), so if another app comes to the
  front in the last moment nothing reaches it. Clicks and wheel events sent that way are ignored by
  apps; they go through the system, right after a check that the app's window is what shows there and
  that no notification or other small window floats over it.
- **Every event is posted through `guardedPost`:** first the checks that ask the app, which can take a
  second each, then the window list, then secure input, and last whether the user took over.
- Text goes in parts of at most 20 UTF-16 units, 30 ms apart. Before each part it checks that nobody
  took over, no password is being entered, and the cursor is still in that field. A line break is ⇧Return.
  When the typing stops half-way, what was typed stays.
- A `key` is refused when the cursor isn't where the look saw it, and in a password field.
- If only Crucible is in front of the app, the app is brought forward first.

## Taking over

`drive` says what the user's input means. `on`: Crucible is acting. `resting`, which the app
doesn't use today: nothing is acted on, but Esc is watched, so it needs the permission as `on` does. `off`: the task is over and nothing is watched, except the keyboard while the talk key is on. A `drive` answered with an error stops acting until `off`. Send `off` at the end of every
task: it also clears a stop. Between `on` and `off` these lines can come at any time:

| Line | When |
|---|---|
| `{"type":"event","event":"user_input","input":"click"}` | While `on`, after its first second: a key, a click, a scroll, or, after its first 3 seconds, a mouse movement of 12 points within half a second (the hand leaves the mouse after a click on Continue). Acting is paused until `resume`. `input` is only the kind: `key`, `click`, `scroll` or `move` |
| `{"type":"event","event":"esc_twice"}` | Esc twice within a second, also while `resting`. Acting is stopped until `off` |
| `{"type":"event","event":"secure_input"}`, `…"secure_input_ended"` | macOS secure input went on or off (checked every half second). Nothing to resume: actions are refused only while it is on |

- Acting has already stopped when such a line is written. `halt` stops like Esc twice. It and `resume`
  and `drive` are answered at once, also while a look or a text is under way.
- An action asked for before a pause never runs after it. `resume` after a stop answers an error.
- `resume` also turns `resting` into `on`, which is what a Continue means.
- Clicks on Crucible's own windows don't count, nor do held keys, a list still coasting, and the
  helper's own events, which carry a tag.
- While secure input is on macOS shows the helper no keys, so Esc isn't seen; nothing is acted on then.

## The talk key

With `talk_key` on, holding right ⌥ by itself means talking. It is off when the helper starts, needs the
Accessibility permission, and is apart from driving: a task neither starts nor ends it. While it is on
and no task drives, only the keyboard is watched, not the mouse.

| Line | When |
|---|---|
| `{"type":"event","event":"talk_down"}` | Right ⌥ alone has been down for 0.2 seconds |
| `{"type":"event","event":"talk_up"}` | It was let go after that |
| `{"type":"event","event":"talk_cancelled"}` | After `talk_down`, instead of `talk_up`: another key or modifier was pressed, a password is being entered, `talk_key` was turned off, or the key turned out to be up without its key-up having come (noticed within a second) |

- These three lines are all that is ever said about the keyboard besides taking over: never which other
  key it was.
- While `talk_key` is on, right ⌥ alone is no take-over; a letter or another modifier with it still is.
  With it off nothing changes.
- The keys that go to Crucible's own windows are seen here too. The app also reads them itself, with the
  same rules (`src/screen/talk-key.ts`), and counts a press both have seen once.

## Electron and Chromium apps

These build their Accessibility tree only when asked. `observe` tells the family from the app's
bundle, after the refusal checks:

| Family | In `Contents/Frameworks` | Switch on the application element |
|---|---|---|
| Electron | `Electron Framework.framework` | `AXManualAccessibility` |
| Chromium browser | another framework with `Helpers/… Helper (Renderer).app` inside it | `AXEnhancedUserInterface` |

Looking sets nothing but those two attributes, in one function (`setAccessibilitySwitch`). It leaves the
switch alone when the app says it is on, or, for Electron, when web content can already be read
(Electron answers false for a mode a screen reader turned on). Apps that embed Chromium another way
(CEF) are read like any other app.

Both families act on the switch two seconds after it is set, and then build the tree. While no web
area has content, `observe` looks again every 200 ms, for at most 3.5 seconds from setting the switch
(from the first look when it was already on) and within its 5. It doesn't when the listing is already
at its element cap. If there is still no content, the listing says `truncated: true`; a later
`observe` can find it.

When stdin closes, or on SIGTERM, SIGINT or SIGHUP, the helper sets the switches it turned on back to
false, all at once within 0.6 seconds, and only in the same process it turned them on in. That also
works when Crucible crashed and nobody reads the answers. Killed by SIGKILL or a crash of its own, it can't.

## Refusals

The helper will not observe or act in: Crucible (`io.crucible.desktop`, `io.crucible.desktop.preview`, their
`.helper*` ids, and every process in the desktop app's tree, whose pid is sent in `hello`),
Keychain Access, Passwords, SecurityAgent, coreautha, CoreServicesUIAgent, UserNotificationCenter and
these password managers: 1Password, Bitwarden, Dashlane, LastPass, NordPass, Keeper, Proton Pass,
Enpass, RoboForm, KeePassXC, KeePassium, Strongbox, MacPass, KeeWeb, Buttercup, Padloc, AuthPass,
Secrets and Elpass (by bundle id, in any capitals; the list is in `Refusals.swift`). The system prompts among them are also recognised by their window's owner
name, for when the system gives no bundle id. It will not point at them either: `point` looks at the
windows under the rect's centre, front to back, down to the first ordinary app window, and is refused
if any belongs to one of these. Crucible over the spot counts as any other covering window. The windows
come from `CGWindowListCopyWindowInfo`; owner names need no Screen Recording permission (checked on
macOS 26). When that list can't be read, `apps`, `point` and `observe` without an app are refused.
`AXSecureTextField` elements report `secure: true`, never a value, and nothing inside them.
