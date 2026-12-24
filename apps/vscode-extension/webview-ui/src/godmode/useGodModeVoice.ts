import { useEffect, useMemo, useRef, useState } from "react";
import type { GodModeState, GodModeTalk } from "../../../../desktop/src/god-mode-protocol";
import type { ChatMsg } from "../types";
import type { VoiceComposerModel } from "../components/voice/VoiceContext";
import { useVoiceSession } from "../desktop/voice/useVoiceSession";
import type { VoiceBridge } from "../desktop/voice/voiceBridge";
import { readSynthesizer, resolveSynthesizer } from "../desktop/voice/voicePreferences";
import type { Said } from "./stageText";

const NO_MESSAGES: ChatMsg[] = [];
const KEPT = 50;
/** Nobody talks this long in one go: the release was lost, and the microphone must not stay open. */
const HOLD_LIMIT_MS = 60_000;
export type GodModeVoice = VoiceComposerModel & {
  /** The sentence Crucible is saying now. */
  spoken: { id: string; text: string } | null;
  /** What was heard and said this session, oldest first. */
  said: Said[];
  /** The last hold ran into the limit and was dropped. */
  isHoldTooLong: boolean;
};

/** The voice session for god mode's own conversation. It belongs to no project view: it
 *  starts by itself, and nothing the main window shows ends it. `microphone`: always open, or
 *  only while the talk key or the button is held. */
export function useGodModeVoice({ bridge, threadId, microphone }: {
  bridge: VoiceBridge | undefined; threadId: string | null; microphone: GodModeState["microphone"];
}): GodModeVoice | undefined {
  const [spoken, setSpoken] = useState<{ id: string; text: string } | null>(null);
  const [said, setSaid] = useState<Said[]>([]);
  // A text-only session never speaks, so its finished reply is the line.
  const textOnly = useRef(false);
  const observe = useMemo(() => {
    const add = (entry: Said) => setSaid(previous => [...previous, entry].slice(-KEPT));
    return {
      utterance: (_id: string, text: string, isRequest: boolean) => add({ speaker: "you", text, isRequest }),
      spoken: (id: string, text: string) => { setSpoken({ id, text }); add({ speaker: "crucible", text }); },
      reply: (_id: string, text: string, final: boolean) => { if (final && textOnly.current && text.trim()) add({ speaker: "crucible", text: text.trim() }); },
    };
  }, []);
  const voice = useVoiceSession({ bridge, threadId: threadId ?? "", identity: "god-mode", ready: !!threadId, messages: NO_MESSAGES,
    microphoneMode: microphone === "hold" ? "push-to-talk" : "hands-free", catalog: false, observe });

  // One start per conversation. A session that ends (the driver restarted, the Mac slept)
  // is not restarted behind the user's back: the Stage says why and typing still works.
  const started = useRef<string>();
  const available = voice?.status?.available === true;
  useEffect(() => {
    if (!voice || !threadId || !available || voice.active || voice.starting || started.current === threadId) return;
    started.current = threadId;
    textOnly.current = resolveSynthesizer(readSynthesizer(), voice.status!) === "none";
    voice.start();
  }, [voice, threadId, available]);

  const latest = useRef(voice);
  latest.current = voice;
  const holdLimit = useRef<ReturnType<typeof setTimeout>>();
  const [isHoldTooLong, setHoldTooLong] = useState(false);
  // Key and button may be down together. Only the one that began the hold ends it, or letting go
  // of the other would send half a sentence.
  const holder = useRef<"key" | "button" | null>(null);
  const { hold, key } = useMemo(() => {
    const finish = (how: "sendNow" | "cancelHold") => {
      clearTimeout(holdLimit.current);
      holder.current = null;
      latest.current?.[how]();
    };
    const heldBy = (who: "key" | "button") => ({
      beginHold: () => {
        if (!latest.current?.beginHold()) return false;
        holder.current = who;
        setHoldTooLong(false);
        clearTimeout(holdLimit.current);
        holdLimit.current = setTimeout(() => {
          // Muted or switched to always listening meanwhile: it wasn't the limit that ended it.
          if (latest.current?.state.holding) setHoldTooLong(true);
          finish("cancelHold");
        }, HOLD_LIMIT_MS);
        return true;
      },
      sendNow: () => { if (holder.current === who) finish("sendNow"); },
      cancelHold: () => { if (holder.current === who) finish("cancelHold"); },
    });
    // The app's "cancelled" also means that the screen was locked, so it ends the button's hold too.
    return { hold: heldBy("button"), key: { ...heldBy("key"), cancelHold: () => finish("cancelHold") } };
  }, []);
  useEffect(() => () => clearTimeout(holdLimit.current), []);
  useEffect(() => {
    if (microphone !== "hold") return;
    const onMessage = (event: MessageEvent) => {
      if (event.data?.type !== "godMode/talk") return;
      const { phase } = event.data as GodModeTalk;
      if (phase === "down") key.beginHold();
      else if (phase === "up") key.sendNow();
      else key.cancelHold();
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [microphone, key]);

  return useMemo(() => (voice ? { ...voice, ...hold, spoken, said, isHoldTooLong } : undefined), [voice, hold, spoken, said, isHoldTooLong]);
}
