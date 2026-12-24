import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { UserPresence } from "../src/screen/presence.js";

beforeEach(() => { vi.useFakeTimers({ now: 1_000 }); });
afterEach(() => { vi.useRealTimers(); });

it("counts down before a send while the user is there, and sends nothing while they are away", () => {
  const presence = new UserPresence(), { approvals } = presence.ports();
  expect(approvals()).toBe("countdown");
  presence.left("lock-screen"); expect(approvals()).toBe("away");
  presence.back("lock-screen"); expect(approvals()).toBe("countdown");
});

it.each([["lock-screen", "user-did-resign-active"], ["user-did-resign-active", "lock-screen"]] as const)("one of two ends doesn't clear the other: %s first", (first, second) => {
  const presence = new UserPresence(), { approvals, userBackSince } = presence.ports();
  presence.left(first); presence.left(second); presence.left(second); vi.advanceTimersByTime(500);
  presence.back(first); expect(approvals()).toBe("away"); expect(userBackSince()).toBe(0);
  vi.advanceTimersByTime(500); presence.back(second); expect(approvals()).toBe("countdown"); expect(userBackSince()).toBe(2_000);
});

it("an unlock nobody saw the lock of changes nothing", () => {
  const presence = new UserPresence(); presence.back("lock-screen"); expect(presence.ports().userBackSince()).toBe(0);
});
