import { useState, type KeyboardEvent } from "react";
import type { Approvals } from "../../../../../desktop/src/god-mode-protocol";
import { CardShell } from "../../components/shared/CardShell";
import { ApprovalWarningDialog } from "./ApprovalWarningDialog";

const QUESTION = "Before Crucible sends, deletes, replaces or shares something";
const ROWS: { value: Approvals; label: string; hint: string }[] = [
  { value: "click", label: "Ask me, I click", hint: "Nothing happens until you click the card." },
  { value: "voice", label: "Ask me, I click or say it", hint: "Any way of saying yes counts. You get three seconds to cancel." },
  { value: "never", label: "Don’t ask", hint: "It goes ahead with what you asked for, and asks when it isn’t sure." },
];

const STEPS: Record<string, number> = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };

/** An arrow key would choose at once, and open the warning of each row on the way. Space chooses. */
function moveFocusOnly(event: KeyboardEvent<HTMLFieldSetElement>): void {
  const step = STEPS[event.key];
  if (step === undefined) return;
  event.preventDefault();
  const rows = [...event.currentTarget.querySelectorAll<HTMLInputElement>('input[type="radio"]')];
  const at = rows.findIndex(row => row === document.activeElement);
  rows[(at + step + rows.length) % rows.length]?.focus();
}

/** Shows what the app says is stored, never what was just clicked. */
export function ApprovalChoice({ approvals, error, onChange }: { approvals: Approvals; error: string; onChange(next: Approvals): void }) {
  const [warning, setWarning] = useState<Exclude<Approvals, "click">>();
  return <>
    <CardShell icon="shield" title={QUESTION}>
      <div className="grid gap-3 px-3 pb-3 text-meta text-text-2">
        <fieldset className="grid gap-2" onKeyDown={moveFocusOnly}>
          <legend className="sr-only">{QUESTION}</legend>
          {ROWS.map(({ value, label, hint }) => (
            <label key={value} className="flex cursor-pointer items-start gap-2">
              <input type="radio" name="approvals" value={value} checked={approvals === value}
                onChange={() => { if (value === "click") onChange(value); else setWarning(value); }} />
              <span className="min-w-0">
                <span className="block text-text">{label}</span>
                <span className="block text-text-3">{hint}</span>
              </span>
            </label>
          ))}
          <p>Paying needs your click, but Crucible may not recognise every payment. While your Mac is locked, everything needs your click.</p>
        </fieldset>
        {error && <p role="alert" style={{ color: "var(--danger)" }}>{error}</p>}
      </div>
    </CardShell>
    {warning && <ApprovalWarningDialog choice={warning} onClose={() => setWarning(undefined)} onAccept={() => { setWarning(undefined); onChange(warning); }} />}
  </>;
}
