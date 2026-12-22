/** What the app tells the strip's and the card's document. The webview imports this, so nothing
 *  but types comes in here. */
import type { CardView, StripView } from "./views.js";

export interface Size { width: number; height: number }
/** Clicks on a card or on Continue count only after this long, so one meant for what was there
 *  before doesn't. Stop never waits. */
export const CLICK_GUARD_MS = 600;

/** App to document. `max` is the room there is, in the document's own pixels. */
export interface StripMessage { type: "screen/strip"; revision: number; strip: StripView; max: Size }
export interface CardMessage { type: "screen/card"; revision: number; card: CardView | null; max: Size }
/** The content is on the screen, or has just moved: from now on its buttons wait. */
export interface VisibleMessage { type: "screen/visible"; revision: number }
export type ScreenMessage = StripMessage | CardMessage | VisibleMessage;
