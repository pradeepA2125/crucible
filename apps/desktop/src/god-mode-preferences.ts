import type { GodModeChoices } from "./god-mode-protocol.js";
import type { JsonState } from "./store.js";

const KEYS = { voiceApproval: "godMode.voiceApproval", microphone: "godMode.microphone" } as const;
type Choice = keyof typeof KEYS;
type Change = { [K in Choice]?: GodModeChoices[K] | undefined };
/** The choice that gives god mode less: it counts at once, saved or not. */
const SAFER = { voiceApproval: false, microphone: "hold" } as const;
const ERRORS = { voiceApproval: "voiceApprovalError", microphone: "microphoneError" } as const;
const UNTIL_RESTART = { voiceApproval: "Off until Crucible restarts.", microphone: "Counts until Crucible restarts." } as const;
const NOT_SAVED = "The change could not be saved.";

/** What the user chose under Settings › God mode. Anything unreadable is the default. */
export class GodModePreferences {
  private readonly choices: GodModeChoices;
  constructor(private readonly state: JsonState) {
    this.choices = { ...this.saved(), voiceApprovalError: "", microphoneError: "" };
  }

  read(): GodModeChoices { return { ...this.choices }; }

  /** Throws when something could not be saved; its error then says what that means. */
  async change({ voiceApproval, microphone }: Change): Promise<void> {
    const failures: unknown[] = [];
    for (const attempt of [() => this.save("voiceApproval", voiceApproval), () => this.save("microphone", microphone)])
      try { await attempt(); } catch (error) { failures.push(error); }
    if (failures.length) throw failures[0];
    this.choices.voiceApprovalError = this.choices.microphoneError = "";
  }

  /** The safer choice counts at once and is tried again with every later change; the other has to be
   *  saved first. */
  private async save<K extends Choice>(name: K, wanted: GodModeChoices[K] | undefined): Promise<void> {
    const value = wanted ?? (this.isUnsaved(name) ? this.choices[name] : undefined);
    if (value === undefined) return;
    if (value === SAFER[name]) this.choices[name] = value;
    try {
      await this.state.update(KEYS[name], value);
      this.choices[name] = value;
      this.choices[ERRORS[name]] = "";
    } catch (error) {
      this.choices[ERRORS[name]] = this.isUnsaved(name) ? `${UNTIL_RESTART[name]} ${NOT_SAVED}` : NOT_SAVED;
      throw error;
    }
  }

  private isUnsaved(name: Choice): boolean { return this.choices[name] !== this.saved()[name]; }
  private saved(): Pick<GodModeChoices, Choice> {
    return { voiceApproval: this.state.get<unknown>(KEYS.voiceApproval) === true,
      microphone: this.state.get<unknown>(KEYS.microphone) === "hold" ? "hold" : "open" };
  }
}
