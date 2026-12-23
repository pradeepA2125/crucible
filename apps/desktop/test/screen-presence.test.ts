import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { UserPresence } from "../src/screen/presence.js";

beforeEach(() => { vi.useFakeTimers({ now: 1_000 }); });
afterEach(() => { vi.useRealTimers(); });

it.each(["voice", "never"] as const)("on a locked Mac \"%s\" counts as \"click\"", chosen => {
  let choice: "click" | "voice" | "never" = chosen;
  const presence = new UserPresence(), { approvals } = presence.ports(() => choice);
  expect(approvals()).toBe(chosen);
  presence.left("lock-screen"); expect(approvals()).toBe("click");
  presence.back("lock-screen"); expect(approvals()).toBe(chosen);
  choice = "click"; expect(approvals()).toBe("click");
});

it.each([["lock-screen", "user-did-resign-active"], ["user-did-resign-active", "lock-screen"]] as const)("one of two ends doesn't clear the other: %s first", (first, second) => {
  const presence = new UserPresence(), { approvals, userBackSince } = presence.ports(() => "never");
  presence.left(first); presence.left(second); presence.left(second); vi.advanceTimersByTime(500);
  presence.back(first); expect(approvals()).toBe("click"); expect(userBackSince()).toBe(0);
  vi.advanceTimersByTime(500); presence.back(second); expect(approvals()).toBe("never"); expect(userBackSince()).toBe(2_000);
});

it("an unlock nobody saw the lock of changes nothing", () => {
  const presence = new UserPresence(); presence.back("lock-screen"); expect(presence.ports(() => "voice").userBackSince()).toBe(0);
});
