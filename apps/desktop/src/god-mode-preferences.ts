import type { GodModeChoices } from "./god-mode-protocol.js";
import type { JsonState } from "./store.js";

const KEYS = { approvals: "godMode.approvals", microphone: "godMode.microphone", pictures: "godMode.pictures" } as const;
type Choice = keyof typeof KEYS;
type Change = { [K in Choice]?: GodModeChoices[K] | undefined };
/** From what gives god mode least to what gives it most. The first is the default for approvals. */
const LEAST_FIRST: { [K in Choice]: readonly GodModeChoices[K][] } = { approvals: ["click", "voice", "never"], microphone: ["hold", "open"], pictures: ["off", "on"] };
const ERRORS = { approvals: "approvalsError", microphone: "microphoneError", pictures: "picturesError" } as const;
const UNTIL_RESTART = "Counts until Crucible restarts.";
const NOT_SAVED = "The change could not be saved.";

/** What the user chose under Settings › God mode. Anything unreadable is the default. */
export class GodModePreferences {
  private readonly choices: GodModeChoices;
  constructor(private readonly state: JsonState) {
    this.choices = { ...this.saved(), approvalsError: "", microphoneError: "", picturesError: "" };
  }

  read(): GodModeChoices { return { ...this.choices }; }

  /** Throws when something could not be saved; its error then says what that means. */
  async change({ approvals, microphone, pictures }: Change): Promise<void> {
    const failures: unknown[] = [];
    for (const attempt of [() => this.save("approvals", approvals), () => this.save("microphone", microphone), () => this.save("pictures", pictures)])
      try { await attempt(); } catch (error) { failures.push(error); }
    if (failures.length) throw failures[0];
    this.choices.approvalsError = this.choices.microphoneError = this.choices.picturesError = "";
  }

  /** A choice that gives god mode less counts at once, saved or not, and is tried again with every
   *  later change; one that gives it more has to be saved first. */
  private async save<K extends Choice>(name: K, wanted: GodModeChoices[K] | undefined): Promise<void> {
    const value = wanted ?? (this.isUnsaved(name) ? this.choices[name] : undefined);
    if (value === undefined) return;
    if (LEAST_FIRST[name].indexOf(value) < LEAST_FIRST[name].indexOf(this.choices[name])) this.choices[name] = value;
    try {
      await this.state.update(KEYS[name], value);
      this.choices[name] = value;
      this.choices[ERRORS[name]] = "";
    } catch (error) {
      this.choices[ERRORS[name]] = this.isUnsaved(name) ? `${UNTIL_RESTART} ${NOT_SAVED}` : NOT_SAVED;
      throw error;
    }
  }

  private isUnsaved(name: Choice): boolean { return this.choices[name] !== this.saved()[name]; }
  private saved(): Pick<GodModeChoices, Choice> {
    const approvals = this.state.get<unknown>(KEYS.approvals);
    return { approvals: LEAST_FIRST.approvals.find(choice => choice === approvals) ?? "click",
      microphone: this.state.get<unknown>(KEYS.microphone) === "hold" ? "hold" : "open",
      pictures: this.state.get<unknown>(KEYS.pictures) === "on" ? "on" : "off" };
  }
}
