/** Whether the user is at their Mac. While its screen is locked or another user is in front, nobody
 *  could stop what is about to be sent, so nothing is. */
type Away = "lock-screen" | "user-did-resign-active";

export class UserPresence {
  /** Both can hold at once, and the end of one is not the end of the other. */
  private readonly away = new Set<Away>();

  left(why: Away): void { this.away.add(why); }
  back(why: Away): void { this.away.delete(why); }
  get isThere(): boolean { return this.away.size === 0; }
}
