import type { Tile, TileState } from "./tiles";

const DOT: Partial<Record<TileState, string>> = { done: "done", working: "working", needs: "needs", failed: "failed" };
export const dotState = (state: TileState): string => DOT[state] ?? "quiet";

export function GodModeTile({ tile, discussed, onOpen }: { tile: Tile; discussed: boolean; onOpen(id: string): void }) {
  return <button type="button" data-testid="stage-tile" className={`G-tile${discussed ? " is-discussed" : ""}`}
    aria-label={tile.label ? `${tile.name}, ${tile.label}` : tile.name} onClick={() => onOpen(tile.id)}>
    <span className="G-tile-head">
      <span className="G-dot" data-state={dotState(tile.state)} />
      <span className="G-tile-name">{tile.name}</span>
      {tile.label && <small>{tile.label}</small>}
    </span>
    <span className="G-tile-line">{tile.line}</span>
  </button>;
}
