# crucible-screen

Native macOS helper (macOS 14+) that lets the desktop app read what is on screen through the
Accessibility API. **Phase 1 is read-only**: there is no click, type, key, set-value or scroll
operation. The app starts it and talks JSON lines (one object per line): stdin to stdout.

Build: `bash build.sh <output-dir>` (or `npm run build:screen` in `apps/desktop`). Test: `swift test`.

## Requests and answers

| Request | Answer |
|---|---|
| `{"type":"hello","ownPid":123}` | `{"type":"ready","version":1}` |
| `{"type":"permissions","id":"…"}` | `{"type":"permissions","id":"…","accessibility":true}` |
| `{"type":"apps","id":"…"}` | `{"type":"apps","id":"…","apps":[{"name","bundleId","pid","frontmost","refused"}]}` (regular apps only) |
| `{"type":"observe","id":"…","app":"Calendar","maxElements":400}` | `{"type":"observation","id":"…","app":{"name","bundleId","pid"},"window":{"title","frame"},"elements":[{"id","role","label","value","enabled","frame","secure"}],"truncated":false}` |

`app` is a name (case-insensitive) or a bundle id; without it the frontmost app is used.
Element ids are `e1`, `e2`, … in depth-first order. Caps: 400 elements, depth 30.
Any failure answers `{"type":"error","id":"…","error":"<one sentence>"}`; `apps` and `observe`
answer with the Accessibility-permission error when the permission is missing.

## Refusals

The helper will not observe: Crucible (`io.crucible.desktop`, `io.crucible.desktop.preview`, their
`.helper*` ids, and every process in the desktop app's tree, whose pid is sent in `hello`),
Keychain Access, 1Password, Bitwarden, Passwords, SecurityAgent, coreautha, CoreServicesUIAgent
and UserNotificationCenter. `AXSecureTextField` elements report `secure: true` and never a value.
