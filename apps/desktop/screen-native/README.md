# crucible-screen

Native macOS helper (macOS 14+) that lets the desktop app read what is on screen through the
Accessibility API and highlight a spot on it. **Phase 1 is read-only**: there is no click, type,
key, set-value or scroll operation. The one thing it ever sets in another app is the switch that
makes Electron and Chromium apps describe their content (see below). The app starts it and talks
JSON lines (one object per line): stdin to stdout.

Build: `bash build.sh <output-dir>` (or `npm run build:screen` in `apps/desktop`). Test: `swift test`.

## Requests and answers

| Request | Answer |
|---|---|
| `{"type":"hello","ownPid":123}` | `{"type":"ready","version":1}` |
| `{"type":"permissions","id":"…"}` | `{"type":"permissions","id":"…","accessibility":true}` |
| `{"type":"apps","id":"…"}` | `{"type":"apps","id":"…","apps":[{"name","bundleId","pid","frontmost","refused"}]}` (regular apps only) |
| `{"type":"observe","id":"…","app":"Calendar","maxElements":400}` | `{"type":"observation","id":"…","app":{"name","bundleId","pid"},"window":{"title","frame"},"elements":[{"id","role","label","value","enabled","frame","secure","clipped","selected"}],"truncated":false,"focused":"e3","observation":1}` |
| `{"type":"point","id":"…","rect":{"x":0,"y":0,"w":120,"h":24},"note":"Here"}` | `{"type":"pointed","id":"…"}` |
| `{"type":"clear","id":"…"}` | `{"type":"cleared","id":"…"}` |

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
The `act`, `drive`, `resume` and `halt` requests are recognised but answer "Not available yet.".
Element ids are `e1`, `e2`, … in depth-first order. An `AXGroup` without label, value or subrole is
left out and counts for no cap (nesting has its own, 200). Caps: 400 elements, depth 30, and
5 seconds, with 1 second for a single read. A read the app doesn't answer in time ends the walk. A
listing cut short by any of these says `truncated: true`; an app that doesn't even give its window
is reported as "Calendar isn't responding."
`point` draws a click-through highlight and the note above all apps. `rect` is in Accessibility
coordinates (top-left origin of the primary screen), the space `observe` frames are in, but its size
keys are `w`/`h` where a frame has `width`/`height`. One highlight exists at a time: it lasts until
`clear`, the next `point`, or 8 seconds. `point` needs no permission, but it needs an earlier
`observe`, and the first ordinary window at the rect's centre must belong to the app observed last
("Calendar is behind another window. Bring it to the front.").
Frame values an app reports as infinite or NaN are sent as 0.

Any failure answers `{"type":"error","id":"…","error":"<one sentence>"}`; `apps` and `observe`
answer with the Accessibility-permission error when the permission is missing.

## Electron and Chromium apps

These build their Accessibility tree only when asked. `observe` tells the family from the app's
bundle, after the refusal checks:

| Family | In `Contents/Frameworks` | Switch on the application element |
|---|---|---|
| Electron | `Electron Framework.framework` | `AXManualAccessibility` |
| Chromium browser | another framework with `Helpers/… Helper (Renderer).app` inside it | `AXEnhancedUserInterface` |

Those two attributes are all it can set, in one function (`setAccessibilitySwitch`). It leaves the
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

The helper will not observe: Crucible (`io.crucible.desktop`, `io.crucible.desktop.preview`, their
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
