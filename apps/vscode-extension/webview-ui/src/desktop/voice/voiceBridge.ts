export type VoiceRecognizer = "whisper-base" | "whisper-small";
/** "none": a text-only session (replies shown, not spoken). */
export type VoiceSynthesizer = "system" | "pocket" | "none";
export type VoiceIntent = "auto" | "question" | "steer";
export type VoiceModelAsset = VoiceRecognizer | "pocket";

export interface VoiceStatus {
  available: boolean;
  reason?: string;
  installed: VoiceRecognizer[];
  tts: Exclude<VoiceSynthesizer, "none">[];
  pocketAvailable: boolean;
  /** Bytes the Pocket download takes on this computer (0 without Pocket). */
  pocketDownloadBytes: number;
  /** Pocket's engine here: CoreML on Apple Silicon, sherpa-onnx on Windows and Linux. */
  pocketEngine: "coreml" | "onnx" | null;
}

export interface VoiceReceipt {
  message_id: string;
  turn_id: string;
  kind: "reply" | "steer" | "clarify";
  text: string;
  status: "answered" | "queued" | "incorporated" | "expired";
}

type SessionCommand = { sessionId: string };
type UtteranceCommand = SessionCommand & { utteranceId: string };
export type VoiceCommand =
  | { type: "status" | "cancelInstall" }
  | { type: "install" | "remove"; model: VoiceModelAsset }
  | { type: "start"; threadId: string; stt: VoiceRecognizer; tts: VoiceSynthesizer; voiceModel?: string | null }
  | ({ type: "stop" | "interrupt" } & SessionCommand)
  /** The microphone is on and what is said is heard, so a card may offer to be approved by voice. */
  | ({ type: "listening" } & SessionCommand)
  /** The microphone was turned off: a countdown by voice ends, as "stop" would not be heard. */
  | ({ type: "muted" } & SessionCommand)
  /** Push to talk began: a countdown by voice ends before anything is said. */
  | ({ type: "holding" } & SessionCommand)
  | ({ type: "voiceModel"; model: string | null } & SessionCommand)
  /** `overPlayback`: the words began while a reply was being played, so they may be its own. */
  | ({ type: "snapshot"; overPlayback: boolean } & UtteranceCommand)
  | ({ type: "decode"; pcm: ArrayBuffer; final: boolean } & UtteranceCommand)
  | ({ type: "submit"; text: string; intent: VoiceIntent } & UtteranceCommand)
  | ({ type: "decide"; text: string; silenceMs: number; finalCall: boolean } & UtteranceCommand)
  | ({ type: "commit"; decisionId: string } & UtteranceCommand)
  | ({ type: "trace"; event: string; data: Record<string, string | number | boolean | null> } & SessionCommand)
  | ({ type: "vad"; pcm: ArrayBuffer } & SessionCommand);

export type VoiceAction = "listen" | "reply" | "clarify" | "start_task" | "steer";
export interface VoiceDecision {
  decisionId: string;
  turn: "complete" | "cut_off" | "thinking";
  action: VoiceAction;
  say: string;
  request: string;
}
/** A refusal the host reports as data: nothing happened, so the session may act again. */
export type VoiceRefusal = "turn_active" | "turn_not_active" | "voice_agent_unavailable";

const ACTIONS: readonly VoiceAction[] = ["listen", "reply", "clarify", "start_task", "steer"];
const TURNS: readonly VoiceDecision["turn"][] = ["complete", "cut_off", "thinking"];

export function refusalOf(result: Record<string, unknown>): VoiceRefusal | undefined {
  const refused = result.refused;
  return refused === "turn_active" || refused === "turn_not_active" || refused === "voice_agent_unavailable"
    ? refused : undefined;
}

/** The backend's reason for a refusal (a provider sign-in or usage message), if it sent one. */
export function refusalMessageOf(result: Record<string, unknown>): string | undefined {
  const message = result.message;
  return typeof message === "string" && message.trim() ? message.trim() : undefined;
}

export function decisionOf(result: Record<string, unknown>): VoiceDecision | undefined {
  const { decisionId, turn, action, say, request } = result;
  if (typeof decisionId !== "string" || !decisionId || typeof say !== "string" || typeof request !== "string"
    || !TURNS.includes(turn as VoiceDecision["turn"]) || !ACTIONS.includes(action as VoiceAction)) return undefined;
  return { decisionId, turn: turn as VoiceDecision["turn"], action: action as VoiceAction, say, request };
}

export type VoiceEvent =
  | ({ type: "audio"; replyId: string; pcm: ArrayBuffer; sampleRate: number } & UtteranceCommand)
  | ({ type: "reply"; messageId: string; text: string; final: boolean } & UtteranceCommand)
  | ({ type: "receipt"; receipt: VoiceReceipt } & SessionCommand)
  | ({ type: "narrating" } & UtteranceCommand)
  | ({ type: "speaking"; text: string } & UtteranceCommand)
  | ({ type: "ended"; reason?: string } & SessionCommand)
  | { type: "error"; sessionId?: string; message: string };

export interface VoiceBridge {
  request(command: VoiceCommand): Promise<unknown>;
  subscribe(listener: (event: VoiceEvent) => void): () => void;
}

declare global {
  interface Window {
    crucibleVoice?: VoiceBridge;
  }
}

function object(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null ? value as Record<string, unknown> : {};
}

export async function voiceRequest(bridge: VoiceBridge, command: VoiceCommand): Promise<Record<string, unknown>> {
  const result = object(await bridge.request(command));
  if (typeof result.error === "string") throw new Error(result.error);
  return result;
}

export async function readVoiceStatus(bridge: VoiceBridge): Promise<VoiceStatus> {
  const status = await voiceRequest(bridge, { type: "status" });
  const installed = Array.isArray(status.installed) ? status.installed : [];
  const tts = Array.isArray(status.tts) ? status.tts : [];
  return {
    available: status.available === true,
    pocketAvailable: status.pocketAvailable === true,
    reason: typeof status.reason === "string" ? status.reason : undefined,
    installed: installed.filter((value): value is VoiceRecognizer => value === "whisper-base" || value === "whisper-small"),
    tts: tts.filter((value): value is Exclude<VoiceSynthesizer, "none"> => value === "system" || value === "pocket"),
    pocketDownloadBytes: typeof status.pocketDownloadBytes === "number" && status.pocketDownloadBytes > 0 ? status.pocketDownloadBytes : 0,
    pocketEngine: status.pocketEngine === "coreml" || status.pocketEngine === "onnx" ? status.pocketEngine : null,
  };
}
