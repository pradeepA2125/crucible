import { createContext } from "react";

/** God mode as the main window sees it. Provided by the desktop shell only, and only once
 *  the app says god mode exists: without it no God mode control renders (VS Code, or the
 *  desktop app started without god mode). */
export interface GodModeModel {
  mode: "off" | "stage" | "bar";
  /** God mode can be entered now; otherwise `reason` says what is missing. */
  available: boolean;
  reason: string;
  /** The project god mode is talking about, lit up in Projects while the bar shows. */
  discussed: string | null;
  enter(): void;
}
export const GodModeContext = createContext<GodModeModel | undefined>(undefined);
