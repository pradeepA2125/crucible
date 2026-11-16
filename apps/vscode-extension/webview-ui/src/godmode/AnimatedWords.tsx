import { useRef } from "react";

const reducedMotion = (): boolean => !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
/** The mockup reveals a word every 150–260ms; words that arrive together use the middle. */
const WORD_MS = 205;

/** One span per word, as in the mockup. Words already on screen keep their element, so
 *  only new words animate; a different sentence starts a new set. */
export function AnimatedWords({ text }: { text: string }) {
  // What is already said when this appears (the Stage coming back from the Bar) is shown
  // at once; only words that arrive afterwards are revealed one after another.
  const first = useRef(true);
  const last = useRef({ text: "", generation: 0, delays: [] as number[] });
  if (!text.startsWith(last.current.text)) last.current = { text, generation: last.current.generation + 1, delays: [] };
  else last.current.text = text;
  if (reducedMotion()) return <>{text}</>;
  const words = text.split(/\s+/).filter(Boolean), delays = last.current.delays, shown = delays.length;
  for (let index = shown; index < words.length; index++) delays.push(first.current ? 0 : (index - shown) * WORD_MS);
  first.current = false;
  return <>
    <span className="sr-only">{text}</span>
    <span aria-hidden="true">
      {words.map((word, index) => <span key={`${last.current.generation}:${index}`} className="G-word"
        style={{ animationDelay: `${delays[index] ?? 0}ms` }}>{word}</span>)}
    </span>
  </>;
}
