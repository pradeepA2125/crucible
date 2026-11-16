import { useEffect, useMemo, useRef, useState } from "react";
import type { ChatMsg } from "../types";
import type { VoiceComposerModel } from "../components/voice/VoiceContext";
import { useVoiceSession } from "../desktop/voice/useVoiceSession";
import type { VoiceBridge } from "../desktop/voice/voiceBridge";
import { readSynthesizer, resolveSynthesizer } from "../desktop/voice/voicePreferences";
import type { Said } from "./stageText";

const NO_MESSAGES: ChatMsg[] = [];
const KEPT = 50;
export type GodModeVoice = VoiceComposerModel & {
  /** The sentence Crucible is saying now. */
  spoken: { id: string; text: string } | null;
  /** What was heard and said this session, oldest first. */
  said: Said[];
};

/** The voice session for god mode's own conversation. It belongs to no project view: it
 *  starts by itself, hands-free, and nothing the main window shows ends it. */
export function useGodModeVoice({ bridge, threadId }: { bridge: VoiceBridge | undefined; threadId: string | null }): GodModeVoice | undefined {
  const [spoken, setSpoken] = useState<{ id: string; text: string } | null>(null);
  const [said, setSaid] = useState<Said[]>([]);
  // A text-only session never speaks, so its finished reply is the line.
  const textOnly = useRef(false);
  const observe = useMemo(() => {
    const add = (entry: Said) => setSaid(previous => [...previous, entry].slice(-KEPT));
    return {
      utterance: (_id: string, text: string) => add({ speaker: "you", text }),
      spoken: (id: string, text: string) => { setSpoken({ id, text }); add({ speaker: "crucible", text }); },
      reply: (_id: string, text: string, final: boolean) => { if (final && textOnly.current && text.trim()) add({ speaker: "crucible", text: text.trim() }); },
    };
  }, []);
  const voice = useVoiceSession({ bridge, threadId: threadId ?? "", identity: "god-mode", ready: !!threadId, messages: NO_MESSAGES,
    handsFree: true, catalog: false, observe });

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

  return useMemo(() => (voice ? { ...voice, spoken, said } : undefined), [voice, spoken, said]);
}
