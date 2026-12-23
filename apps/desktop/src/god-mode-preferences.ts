import type { GodModeChoices } from "./god-mode-protocol.js";
import type { JsonState } from "./store.js";

const KEYS = { voiceApproval: "godMode.voiceApproval", microphone: "godMode.microphone" } as const;

/** What the user chose under Settings › God mode. Anything unreadable is the safer choice. */
export class GodModePreferences {
  private choices: GodModeChoices;
  constructor(private readonly state: JsonState) {
    this.choices = { voiceApproval: state.get<unknown>(KEYS.voiceApproval) === true,
      microphone: state.get<unknown>(KEYS.microphone) === "hold" ? "hold" : "open" };
  }

  read(): GodModeChoices { return { ...this.choices }; }

  async change({ voiceApproval, microphone }: { [K in keyof GodModeChoices]?: GodModeChoices[K] | undefined }): Promise<void> {
    if (voiceApproval !== undefined) {
      // Off counts even when the file can't be written; on has to be saved first.
      if (!voiceApproval) this.choices.voiceApproval = false;
      await this.state.update(KEYS.voiceApproval, voiceApproval);
      this.choices.voiceApproval = voiceApproval;
    }
    if (microphone !== undefined) {
      await this.state.update(KEYS.microphone, microphone);
      this.choices.microphone = microphone;
    }
  }
}
