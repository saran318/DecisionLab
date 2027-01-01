import { useEffect, useMemo, useRef, useState } from "react";
import {
  getNextThinkingIndex,
  getThinkingWords,
  type ThinkingCategory,
  type ThinkingContextInput,
} from "../utils/adaptiveThinking";

const TYPE_CHAR_MS = 45;
const ERASE_CHAR_MS = 28;
const HOLD_WORD_MS = 1800;
const BETWEEN_WORDS_MS = 120;

export type AdaptiveThinkingIndicatorProps = {
  active: boolean;
  context: ThinkingContextInput;
  className?: string;
};

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function AdaptiveThinkingIndicator({
  active,
  context,
  className = "",
}: AdaptiveThinkingIndicatorProps) {
  const { category, words } = useMemo(
    () => getThinkingWords(context),
    [
      context.prompt,
      context.title,
      context.description,
      context.options?.join("|"),
      context.criteria?.join("|"),
    ],
  );

  const [reducedMotion, setReducedMotion] = useState<boolean>(prefersReducedMotion);
  const [wordIndex, setWordIndex] = useState(0);
  const [visibleText, setVisibleText] = useState<string>(() => (words[0] ?? "Thinking...").toUpperCase());
  const runIdRef = useRef(0);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = () => setReducedMotion(mq.matches);
    onChange();
    mq.addEventListener?.("change", onChange);
    return () => {
      mq.removeEventListener?.("change", onChange);
    };
  }, []);

  useEffect(() => {
    runIdRef.current += 1;
    const runId = runIdRef.current;

    if (!active || words.length === 0) {
      return;
    }

    const firstWord = words[0].toUpperCase();
    if (reducedMotion) {
      setWordIndex(0);
      setVisibleText(firstWord);
      return;
    }

    let timer: ReturnType<typeof setTimeout> | null = null;
    let idx = 0;
    let charCount = 0;
    let phase: "typing" | "holding" | "erasing" = "typing";

    setWordIndex(0);
    setVisibleText("");

    const schedule = (fn: () => void, ms: number) => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        if (runIdRef.current !== runId) return;
        fn();
      }, ms);
    };

    const step = () => {
      const target = words[idx].toUpperCase();
      if (phase === "typing") {
        charCount = Math.min(target.length, charCount + 1);
        setVisibleText(target.slice(0, charCount));
        if (charCount >= target.length) {
          phase = "holding";
          schedule(step, HOLD_WORD_MS);
        } else {
          schedule(step, TYPE_CHAR_MS);
        }
      } else if (phase === "holding") {
        phase = "erasing";
        schedule(step, ERASE_CHAR_MS);
      } else {
        charCount = Math.max(0, charCount - 1);
        setVisibleText(target.slice(0, charCount));
        if (charCount === 0) {
          idx = getNextThinkingIndex(idx, words);
          setWordIndex(idx);
          phase = "typing";
          schedule(step, BETWEEN_WORDS_MS);
        } else {
          schedule(step, ERASE_CHAR_MS);
        }
      }
    };

    schedule(step, 20);

    return () => {
      runIdRef.current += 1;
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
    };
  }, [active, reducedMotion, words]);

  if (!active) return null;

  return (
    <div
      className={`adaptive-thinking ${className}`.trim()}
      role="status"
      aria-live="polite"
      aria-label="Assistant is thinking"
      data-thinking-category={category as ThinkingCategory}
      data-word-index={wordIndex}
      data-testid="adaptive-thinking-indicator"
    >
      <span className="adaptive-thinking-prefix" aria-hidden="true">
        &gt;
      </span>
      <span className="adaptive-thinking-text" aria-hidden="true">
        {visibleText}
      </span>
      <span
        className={`adaptive-thinking-cursor${reducedMotion ? " is-static" : ""}`}
        aria-hidden="true"
      >
        &#9608;
      </span>
    </div>
  );
}

export default AdaptiveThinkingIndicator;
