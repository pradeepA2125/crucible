import { useRef } from "react";
import { dotState } from "./GodModeTile";
import { speakerName } from "./GodModeStage";
import type { Tile } from "./tiles";
import { useWave } from "./useWave";
import type { WaveMode } from "./wave";

export interface BarProps {
  speaker: "you" | "crucible" | null; line: string; tiles: Tile[]; discussed: string | null; waveMode: WaveMode; onExpand(): void;
}

export function GodModeBar({ speaker, line, tiles, discussed, waveMode, onExpand }: BarProps) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useWave(canvas, 3, waveMode);
  return <div className="G-bar-root">
    <button type="button" className="G-bar" aria-label="Show God mode" onClick={onExpand}>
      <canvas ref={canvas} className="G-bar-wave" aria-hidden="true" />
      <span className="G-bar-text">
        <span className={`G-who${speaker === "crucible" ? " is-crucible" : ""}`} data-testid="bar-who">{speakerName(speaker)}</span>
        <span className="G-bar-line" data-testid="bar-line"><bdi>{line}</bdi></span>
      </span>
      <span className="G-bar-dots" data-testid="bar-dots" aria-hidden="true">
        {tiles.map(tile => <span key={tile.id} className={`G-dot${tile.id === discussed ? " is-on" : ""}`} data-state={dotState(tile.state)} />)}
      </span>
    </button>
    <ul className="sr-only">
      {tiles.map(tile => <li key={tile.id}>{tile.name}: {tile.label || tile.line}</li>)}
    </ul>
  </div>;
}
