import type { Approvals } from "../god-mode-protocol.js";

/** Whether the user is at their Mac. While its screen is locked or another user is in front, nobody
 *  could stop what is about to be sent, so nothing is. */
type Away = "lock-screen" | "user-did-resign-active";

export class UserPresence {
  /** Both can hold at once, and the end of one is not the end of the other. */
  private readonly away = new Set<Away>();
  private backSince = 0;

  left(why: Away): void { this.away.add(why); }

  back(why: Away): void {
    if (this.away.delete(why) && this.away.size === 0) this.backSince = Date.now();
  }

  ports(): { approvals(): Approvals; userBackSince(): number } {
    return { approvals: () => this.away.size === 0 ? "countdown" : "away", userBackSince: () => this.backSince };
  }
}
