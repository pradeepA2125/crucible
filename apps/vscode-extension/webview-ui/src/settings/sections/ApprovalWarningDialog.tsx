import { useRef } from "react";
import type { Approvals } from "../../../../../desktop/src/god-mode-protocol";
import { Icon } from "../../components/Icon";
import { BtnGhost, BtnPrimary } from "../../components/shared/buttons";
import { useModalFocus } from "../../components/shared/useModalFocus";

/** What can go wrong with each choice, and what still protects the user. */
const WARNINGS: Record<Exclude<Approvals, "click">, { title: string; risk: string; protection: string; accept: string }> = {
  voice: {
    title: "Approve by voice?",
    risk: "Crucible can’t tell who is speaking, and it can mishear. Any way of saying yes counts, so anyone near your Mac, or a voice in a call or video, could approve a card that is showing. Messages would go out as you, and things could be deleted.",
    protection: "You get three seconds to cancel each time. Paying needs a click, but Crucible may not recognise every payment.",
    accept: "I understand, turn it on",
  },
  never: {
    title: "Stop asking before it acts?",
    risk: "Crucible sends, deletes, replaces and shares without asking when you told it to. It can get this wrong, and you can’t undo it.",
    protection: "It still asks before paying, though it may not recognise every payment. It also asks when it isn’t sure that you asked for the step. To find out, it sends your name and the step to your AI provider. Except for paying, a spoken yes counts on those cards too, and Crucible can’t tell who is speaking.",
    accept: "I understand, don’t ask",
  },
};

/** Shown each time one of the two is chosen. The focus starts on the way out, so Return alone
 *  turns nothing on. */
export function ApprovalWarningDialog({ choice, onAccept, onClose }: { choice: Exclude<Approvals, "click">; onAccept(): void; onClose(): void }) {
  const root = useRef<HTMLDivElement>(null);
  useModalFocus(root, onClose);
  const { title, risk, protection, accept } = WARNINGS[choice];
  return (
    <div className="scrim fixed inset-0 z-[70] flex items-center justify-center p-4" onClick={event => { if (event.target === event.currentTarget) onClose(); }}>
      <div ref={root} role="dialog" aria-modal="true" aria-labelledby="approval-warning-title" aria-describedby="approval-warning-body" tabIndex={-1}
        className="grid max-h-full w-full max-w-[430px] gap-3 overflow-y-auto rounded-card border border-border-strong bg-surface-3 p-4 text-body text-text">
        <h2 id="approval-warning-title" className="flex items-center gap-2 font-semibold">
          <span className="flex-none" style={{ color: "var(--warning)" }}><Icon name="warn" size={16} /></span>{title}
        </h2>
        <div id="approval-warning-body" className="grid gap-2">
          <p>{risk}</p>
          <p className="text-meta text-text-2">{protection}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <BtnGhost onClick={onClose}>Leave it as it is</BtnGhost>
          <BtnPrimary onClick={onAccept}>{accept}</BtnPrimary>
        </div>
      </div>
    </div>
  );
}
