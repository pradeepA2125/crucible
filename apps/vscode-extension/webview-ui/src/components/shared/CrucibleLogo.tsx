import iconUrl from "../../assets/crucible-icon.svg";

/** Crucible's icon. Drawn by scripts/brand/build-icons.py, like every other copy of it. */
export function CrucibleLogo({ size }: { size: number }) {
  return <img src={iconUrl} width={size} height={size} alt="" draggable={false} style={{ flex: "none", display: "block" }} />;
}
