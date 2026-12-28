import { Icon } from "./Icon";
import { CrucibleLogo } from "./shared/CrucibleLogo";
import type { IconName } from "./Icon";

interface Props {
  /** Called with the chip text when a chip is clicked. Pre-fills the input; does NOT send. */
  onPick: (text: string) => void;
}

interface Chip {
  icon: IconName;
  text: string;
}

const CHIPS: Chip[] = [
  { icon: "bolt", text: "Add error handling to the API routes" },
  { icon: "search", text: "Where is the planning loop defined?" },
  { icon: "bug", text: "Fix the TypeScript errors in editor-client" },
];

/**
 * EmptyState — shown in the thread view before any messages exist.
 *
 * Centered column with an animated spark tile, headline, sub-text, and three
 * prompt chips. Clicking a chip pre-fills the input (does NOT send).
 */
export function EmptyState({ onPick }: Props) {
  return (
    <div className="flex flex-col items-center justify-center gap-3.5 px-6 text-center flex-1">
      <span style={{ animation: "breathe 3.2s ease-in-out infinite" }}>
        <CrucibleLogo size={44} />
      </span>

      {/* Headline */}
      <h2
        className="font-semibold text-text m-0"
        style={{ fontSize: "14.5px" }}
      >
        What are we building?
      </h2>

      {/* Sub-text */}
      <p className="text-text-3 text-xs m-0">
        Describe a change, ask a question, or explore the codebase.
      </p>

      {/* Prompt chips */}
      <div className="flex flex-col gap-2 w-full max-w-xs">
        {CHIPS.map((chip) => (
          <button
            key={chip.text}
            type="button"
            onClick={() => onPick(chip.text)}
            className="menu-item flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs text-text-2"
            style={{ background: "var(--color-surface)" }}
          >
            <span style={{ color: "var(--color-accent)", flexShrink: 0 }}>
              <Icon name={chip.icon} size={12} />
            </span>
            <span className="flex-1 text-left">{chip.text}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
