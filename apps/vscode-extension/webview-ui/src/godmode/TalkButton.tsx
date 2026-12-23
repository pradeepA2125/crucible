import { forwardRef, useEffect, useRef, type KeyboardEvent } from "react";
import { Icon } from "../components/Icon";

export interface Talk {
  /** The microphone can be opened: the session runs and isn't muted. */
  isReady: boolean;
  /** It is open now, whether for this button or for the talk key. */
  isHeld: boolean;
  begin(): void; send(): void; cancel(): void;
}

const isPressKey = (event: KeyboardEvent) => event.key === " " || event.key === "Enter";

/** Does by hand what the talk key does: pressed the microphone is open, let go it sends. Only the
 *  icon where there is no room for the words (`isCompact`). */
export const TalkButton = forwardRef<HTMLButtonElement, Talk & { isCompact: boolean }>(function TalkButton({ isReady, isHeld, isCompact, begin, send, cancel }, ref) {
  // Only a hold that began here ends here: the key may be held while this button goes away.
  const isPressed = useRef(false);
  const press = () => { isPressed.current = true; begin(); };
  const end = (how: () => void) => {
    if (!isPressed.current) return;
    isPressed.current = false;
    how();
  };
  const drop = useRef(cancel);
  drop.current = cancel;
  // The Stage became the Bar under the finger, or the microphone was muted: no release will come.
  useEffect(() => () => { if (isPressed.current) drop.current(); }, []);
  useEffect(() => { if (!isReady) isPressed.current = false; }, [isReady]);
  return <button ref={ref} type="button" className={`G-round G-talk${isHeld ? " is-held" : ""}${isCompact ? "" : " has-label"}`} disabled={!isReady}
    aria-label="Hold to talk" title="Hold to talk, let go to send"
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
    }}>
    <Icon name="waveform" size={16} />{!isCompact && <span aria-hidden="true">Hold to talk</span>}
  </button>;
});
