import { useRef } from "react";
import { Icon } from "../../components/Icon";
import { BtnGhost, BtnPrimary } from "../../components/shared/buttons";
import { useModalFocus } from "../../components/shared/useModalFocus";

/** What the user accepts by turning on "Approve by voice". Shown each time. The focus starts on
 *  "Keep it off", so Return alone turns nothing on. */
export function VoiceApprovalDialog({ onAccept, onClose }: { onAccept(): void; onClose(): void }) {
  const root = useRef<HTMLDivElement>(null);
  useModalFocus(root, onClose);
  return (
    <div className="scrim fixed inset-0 z-[70] flex items-center justify-center p-4" onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
      <div ref={root} role="dialog" aria-modal="true" aria-labelledby="voice-approval-title" aria-describedby="voice-approval-body" tabIndex={-1}
        className="grid max-h-full w-full max-w-[430px] gap-3 overflow-y-auto rounded-card border border-border-strong bg-surface-3 p-4 text-body text-text">
        <h2 id="voice-approval-title" className="flex items-center gap-2 font-semibold">
          <span className="flex-none" style={{ color: "var(--warning)" }}><Icon name="warn" size={16} /></span>Approve by voice?
        </h2>
        <div id="voice-approval-body" className="grid gap-2">
          <p>Crucible can’t tell who is speaking. Anyone near your Mac, or a voice in a call or video, could say “go for it” while a card is showing. Messages would go out as you, and things could be deleted.</p>
          <p className="text-meta text-text-2">You get three seconds to cancel each time. Paying for something still needs a click.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <BtnGhost onClick={onClose}>Keep it off</BtnGhost>
          <BtnPrimary onClick={onAccept}>I understand, turn it on</BtnPrimary>
        </div>
      </div>
    </div>
  );
}
