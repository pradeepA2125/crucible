/** What the app tells the strip's document. The webview imports this, so nothing but types and
 *  plain constants comes in here. */
import type { StripView } from "./views.js";

export interface Size { width: number; height: number }
/** Clicks on Continue count only after this long, so one meant for what was there before doesn't.
 *  Stop never waits. */
export const CLICK_GUARD_MS = 600;

/** App to document. `max` is the room there is, in the document's own pixels. */
export interface StripMessage { type: "screen/strip"; revision: number; strip: StripView; max: Size }
/** The content is on the screen, or has just moved: from now on its buttons wait. */
export interface VisibleMessage { type: "screen/visible"; revision: number }
export type ScreenMessage = StripMessage | VisibleMessage;
