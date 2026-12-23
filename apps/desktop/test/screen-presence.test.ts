import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { UserPresence } from "../src/screen/presence.js";

beforeEach(() => { vi.useFakeTimers({ now: 1_000 }); });
afterEach(() => { vi.useRealTimers(); });

it("a locked Mac reads as approving by voice switched off, whatever the setting", () => {
  let isOn = true;
  const presence = new UserPresence(), { voiceApproval } = presence.ports(() => isOn);
  expect(voiceApproval()).toBe(true);
  presence.left("lock-screen"); expect(voiceApproval()).toBe(false);
  presence.back("lock-screen"); expect(voiceApproval()).toBe(true);
  isOn = false; expect(voiceApproval()).toBe(false);
});

it.each([["lock-screen", "user-did-resign-active"], ["user-did-resign-active", "lock-screen"]] as const)("one of two ends doesn't clear the other: %s first", (first, second) => {
  const presence = new UserPresence(), { voiceApproval, userBackSince } = presence.ports(() => true);
  presence.left(first); presence.left(second); presence.left(second); vi.advanceTimersByTime(500);
  presence.back(first); expect(voiceApproval()).toBe(false); expect(userBackSince()).toBe(0);
  vi.advanceTimersByTime(500); presence.back(second); expect(voiceApproval()).toBe(true); expect(userBackSince()).toBe(2_000);
});

it("an unlock nobody saw the lock of changes nothing", () => {
  const presence = new UserPresence(); presence.back("lock-screen"); expect(presence.ports(() => true).userBackSince()).toBe(0);
});
