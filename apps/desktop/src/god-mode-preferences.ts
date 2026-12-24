import type { GodModeChoices } from "./god-mode-protocol.js";
import type { JsonState } from "./store.js";

const MICROPHONE = "godMode.microphone";
const UNTIL_RESTART = "Counts until Crucible restarts.";
const NOT_SAVED = "The change could not be saved.";

/** What the user chose under Settings › God mode. Anything unreadable is the default. */
export class GodModePreferences {
  private readonly choices: GodModeChoices;
  constructor(private readonly state: JsonState) {
    this.choices = { microphone: this.saved(), microphoneError: "" };
  }

  read(): GodModeChoices { return { ...this.choices }; }

  /** Throws when it could not be saved; the error then says what that means. "hold" gives god mode
   *  less, so it counts at once, saved or not; "open" has to be saved first. */
  async change({ microphone }: { microphone?: GodModeChoices["microphone"] | undefined }): Promise<void> {
    if (microphone === undefined) return;
    if (microphone === "hold") this.choices.microphone = microphone;
    try {
      await this.state.update(MICROPHONE, microphone);
      this.choices.microphone = microphone;
      this.choices.microphoneError = "";
    } catch (error) {
      this.choices.microphoneError = this.choices.microphone !== this.saved() ? `${UNTIL_RESTART} ${NOT_SAVED}` : NOT_SAVED;
      throw error;
    }
  }

  private saved(): GodModeChoices["microphone"] { return this.state.get<unknown>(MICROPHONE) === "hold" ? "hold" : "open"; }
}
