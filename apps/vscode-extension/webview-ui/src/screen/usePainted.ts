import { useEffect, type RefObject } from "react";

/** Reports an element's size once the browser has painted it, and again when `content` changes.
 *  The second frame starts only after the first one was drawn. */
export function usePainted(element: RefObject<HTMLElement | null>, painted: (width: number, height: number) => void, content: unknown): void {
  useEffect(() => {
    let frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() => {
        const { width = 0, height = 0 } = element.current?.getBoundingClientRect() ?? {};
        painted(Math.max(1, Math.ceil(width)), Math.max(1, Math.ceil(height)));
      });
    });
    return () => cancelAnimationFrame(frame);
  }, [element, painted, content]);
}
