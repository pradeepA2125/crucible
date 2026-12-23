/** What the app tells the strip's and the card's document. The webview imports this, so nothing
 *  but types and plain constants comes in here. */
import type { CardView, Countdown, StripView } from "./views.js";

export interface Size { width: number; height: number }
/** Clicks on a card or on Continue count only after this long, so one meant for what was there
 *  before doesn't. Stop never waits. */
export const CLICK_GUARD_MS = 600;
/** The longest text for "Change…". The backend's limit (gate.py) is the same. */
export const MAX_CHANGE_CHARS = 2_000;
/** What is about to happen while a spoken approval counts down, which it never does for buying. */
export const COUNTING: Record<CardView["kind"], string> = { send: "Sending", delete: "Deleting", share: "Sharing", other: "Going on", buy: "" };

/** App to document. `max` is the room there is, in the document's own pixels. */
export interface StripMessage { type: "screen/strip"; revision: number; strip: StripView; max: Size; countdown: Countdown | null }
/** `voice`: this card can be approved by voice, so its hint may say so. */
export interface CardMessage { type: "screen/card"; revision: number; card: CardView | null; max: Size; countdown: Countdown | null; voice: boolean }
/** One second less, on both windows. The revision stays, or the buttons would start their wait again
 *  and Cancel could never be clicked; so nothing may move or change its size for it either. */
export interface CountdownMessage { type: "screen/countdown"; revision: number; left: Countdown["left"] }
/** The content is on the screen, or has just moved: from now on its buttons wait. */
export interface VisibleMessage { type: "screen/visible"; revision: number }
export type ScreenMessage = StripMessage | CardMessage | CountdownMessage | VisibleMessage;
