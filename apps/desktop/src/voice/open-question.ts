import { setTimeout as delay } from "node:timers/promises";

/** The scripts' own question marks; the full-width one becomes "?" when normalised, and the Greek
 *  one a semicolon, which asks only after Greek words or at the very end. */
const QUESTION = /[?؟⸮፧]|\p{Script=Greek}[^\p{L}\p{N}\s]*;|;[^\p{L}\p{N}]*$/u;
export const isQuestion = (text: string): boolean => QUESTION.test(text.normalize("NFKC"));

/** What a sentence about the open card does to a question asked before it: nothing, or close it
 *  once the user has heard the whole sentence, or as soon as they hear it begin. */
export type Closes = "never" | "at_end" | "at_start";

/** Whether Crucible asked something that isn't the card's: a yes is then for that, and the card only
 *  asks about it. Only the card closes it, or an answer to the card. An ordinary sentence, news of
 *  another chat say, answers nothing. */
export class OpenQuestion {
  private isAsked = false;

  get isOpen(): boolean { return this.isAsked; }

  /** Crucible said or wrote something that isn't about the card. A question may stand anywhere in
   *  it: "Shall I fix them? The details are on screen." `asks`: known to be one without a mark. */
  said(text: string, asks = false): void {
    if (asks || isQuestion(text)) this.isAsked = true;
  }

  close(): void { this.isAsked = false; }

  /** A sentence about the card that is going to be spoken. Stopped before its end it closes nothing:
   *  the user may not have heard what a yes would now mean. */
  spokenBy(closes: Closes, stopped: AbortSignal): CardSentence { return new CardSentence(this, closes, stopped); }
}

export class CardSentence {
  /** When what was made of it so far has been played. */
  private playedAt = 0;

  constructor(private readonly question: OpenQuestion, private readonly closes: Closes, private readonly stopped: AbortSignal) {}

  /** A piece of it goes to the speaker: 16-bit samples, played one after another. */
  audio(bytes: number, sampleRate: number): void {
    this.playedAt = Math.max(this.playedAt, Date.now()) + bytes / 2 / sampleRate * 1000;
    if (this.closes === "at_start") this.close();
  }

  /** All of it is made, which is well before the user has heard it. */
  async made(): Promise<void> {
    const left = this.playedAt - Date.now();
    if (left > 0) await delay(left, undefined, { signal: this.stopped }).catch(() => {});
    this.close();
  }

  /** The voice failed, so it can only be read: waiting for its end would ask again forever. */
  failed(): void { this.close(); }

  private close(): void {
    if (this.closes !== "never" && !this.stopped.aborted) this.question.close();
  }
}
