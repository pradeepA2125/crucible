import { forwardRef } from "react";
import { Icon } from "../components/Icon";

export interface Mute { muted: boolean; toggle(): void }

/** Closes or opens the microphone on the Stage and the Bar. Crucible still speaks and typing
 *  still works while muted. */
export const MuteButton = forwardRef<HTMLButtonElement, Mute>(function MuteButton({ muted, toggle }, ref) {
  const label = muted ? "Turn microphone on" : "Mute microphone";
  return <button ref={ref} type="button" className={`G-round${muted ? " is-muted" : ""}`} aria-label={label} title={label} onClick={toggle}>
    <Icon name={muted ? "mic-off" : "mic"} size={16} />
  </button>;
});
