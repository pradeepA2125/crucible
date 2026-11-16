/** Which document owns the app's one voice session. A conversation's session belongs to the
 *  view and ends when the view changes; god mode's belongs to its overlay and does not. */
export type VoiceScope = "view" | "godMode";
export interface VoiceOwner { scope: VoiceScope; contentsId: number }

export class VoiceOwnership {
  private current: VoiceOwner | undefined;
  private waiting: Array<() => void> = [];
  owner(): VoiceOwner | undefined { return this.current ? { ...this.current } : undefined; }
  /** Called before a session starts. Throws the sentence the asking document shows. */
  claim(scope: VoiceScope, contentsId: number): void {
    if (this.current) {
      throw new Error(this.current.scope === "godMode" && scope === "view"
        ? "God mode is listening. Leave God mode to use voice here." : "A voice session is already open.");
    }
    this.current = { scope, contentsId };
  }
  /** The view changed (another chat, another project, a reload): only a view session ends. */
  endView(reason: string, end: (reason: string) => void): void {
    if (this.current?.scope !== "godMode") end(reason);
  }
  release(): void {
    this.current = undefined;
    for (const done of this.waiting.splice(0)) done();
  }
  /** Resolves when no session is owned, or after `ms`; the caller then claims as usual. God mode
   *  waits here for a conversation's session that was told to end but is still starting. */
  whenFree(ms: number): Promise<void> {
    if (!this.current) return Promise.resolve();
    return new Promise(resolve => {
      const done = () => { clearTimeout(timer); this.waiting = this.waiting.filter(entry => entry !== done); resolve(); };
      const timer = setTimeout(done, ms);
      this.waiting.push(done);
    });
  }
  /** What a document that does not own the session is told. */
  refusal(): string {
    return this.current ? "This voice session belongs to another view." : "This voice session has ended.";
  }
}
