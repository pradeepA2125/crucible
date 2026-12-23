import { forwardRef, useEffect, useRef, type KeyboardEvent } from "react";
import { Icon } from "../components/Icon";

export interface Talk {
  /** The microphone can be opened: the session runs and isn't muted. */
  isReady: boolean;
  /** It is open now, whether for this button or for the talk key. */
  isHeld: boolean;
  /** Whether this began the hold: not when the talk key holds already. */
  begin(): boolean;
  send(): void; cancel(): void;
}

const isPressKey = (event: KeyboardEvent) => event.key === " " || event.key === "Enter";

/** Does by hand what the talk key does: pressed the microphone is open, let go it sends. Only the
 *  icon where there is no room for the words (`isCompact`). */
export const TalkButton = forwardRef<HTMLButtonElement, Talk & { isCompact: boolean }>(function TalkButton({ isReady, isHeld, isCompact, begin, send, cancel }, ref) {
  // Only a hold that began here ends here: the key may be held while this button goes away.
  const isPressed = useRef(false);
  const press = () => { if (begin()) isPressed.current = true; };
  const end = (how: () => void) => {
    if (!isPressed.current) return;
    isPressed.current = false;
    how();
  };
  const drop = useRef(cancel);
  drop.current = cancel;
  // The Stage became the Bar under the finger: no release will come.
  useEffect(() => () => { if (isPressed.current) drop.current(); }, []);
  // Muted, or held for too long: the hold is over before the release.
  useEffect(() => { if (!isHeld) isPressed.current = false; }, [isHeld]);
  return <button ref={ref} type="button" className={`G-round G-talk${isHeld ? " is-held" : ""}${isCompact ? "" : " has-label"}`} disabled={!isReady}
    aria-pressed={isHeld} aria-label="Hold to talk" title="Hold to talk, let go to send"
    onPointerDown={event => {
      if (event.button !== 0 || !event.isPrimary) return;
      event.currentTarget.setPointerCapture?.(event.pointerId);
      press();
    }}
    onPointerUp={() => end(send)} onPointerCancel={() => end(cancel)} onLostPointerCapture={() => end(cancel)} onBlur={() => end(cancel)}
    onKeyDown={event => {
      if (!isPressKey(event)) return;
      event.preventDefault();
      if (!event.repeat) press();
    }}
    onKeyUp={event => {
      if (!isPressKey(event)) return;
      event.preventDefault();
      end(send);
    }}
    onClick={event => {
      // VoiceOver and the like can't hold: they press by a click alone, which counts no clicks.
      if (event.detail !== 0) return;
      if (isPressed.current) end(send);
      else press();
    }}>
    <Icon name="waveform" size={16} />{!isCompact && <span aria-hidden="true">Hold to talk</span>}
  </button>;
});
