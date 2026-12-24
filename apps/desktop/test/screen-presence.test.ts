import { expect, it } from "vitest";
import { UserPresence } from "../src/screen/presence.js";

it.each([["lock-screen", "user-did-resign-active"], ["user-did-resign-active", "lock-screen"]] as const)(
  "the user is back only once both have ended: %s first", (first, second) => {
    const presence = new UserPresence(); expect(presence.isThere).toBe(true);
    presence.left(first); presence.left(second); expect(presence.isThere).toBe(false);
    presence.back(first); expect(presence.isThere).toBe(false);
    presence.back(second); expect(presence.isThere).toBe(true);
  });

it("an unlock nobody saw the lock of changes nothing", () => {
  const presence = new UserPresence(); presence.back("lock-screen"); expect(presence.isThere).toBe(true);
});
