import type { GodModeChoices } from "./god-mode-protocol.js";
import type { JsonState } from "./store.js";

const KEYS = { voiceApproval: "godMode.voiceApproval", microphone: "godMode.microphone" } as const;
type Change = { [K in keyof typeof KEYS]?: GodModeChoices[K] | undefined };

/** What the user chose under Settings › God mode. Anything unreadable is the safer choice. */
export class GodModePreferences {
  private choices: GodModeChoices;
  constructor(private readonly state: JsonState) {
    this.choices = { voiceApproval: this.savedVoiceApproval,
      microphone: state.get<unknown>(KEYS.microphone) === "hold" ? "hold" : "open", voiceApprovalError: "" };
  }

  read(): GodModeChoices { return { ...this.choices }; }

  /** Throws when something could not be saved; `voiceApprovalError` then says what that means. */
  async change({ voiceApproval, microphone }: Change): Promise<void> {
    // Off counts at once, saved or not, and is tried again with every later change. On has to be saved first.
    const voice = voiceApproval ?? (this.isOffUnsaved ? false : undefined);
    if (voice === false) this.choices.voiceApproval = false;
    try {
      if (voice !== undefined) {
        await this.state.update(KEYS.voiceApproval, voice);
        this.choices.voiceApproval = voice;
      }
      if (microphone !== undefined) {
        await this.state.update(KEYS.microphone, microphone);
        this.choices.microphone = microphone;
      }
      this.choices.voiceApprovalError = "";
    } catch (error) {
      this.choices.voiceApprovalError = `${this.isOffUnsaved ? "Off until Crucible restarts. " : ""}The change could not be saved.`;
      throw error;
    }
  }

  private get savedVoiceApproval(): boolean { return this.state.get<unknown>(KEYS.voiceApproval) === true; }
  private get isOffUnsaved(): boolean { return this.savedVoiceApproval && !this.choices.voiceApproval; }
}
