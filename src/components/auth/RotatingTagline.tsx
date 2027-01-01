import React, { useEffect, useState } from "react";

export const AUTH_TAGLINES = [
  "Decide with clarity.",
  "Compare what matters.",
  "Choose with confidence.",
] as const;

const TYPE_MS = 65;
const HOLD_MS = 3000;
const ERASE_MS = 35;
const GAP_MS = 260;

function readReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function RotatingTagline() {
  const [reducedMotion, setReducedMotion] = useState<boolean>(readReducedMotion);
  const [index, setIndex] = useState<number>(0);
  const [paused, setPaused] = useState<boolean>(false);
  const [displayText, setDisplayText] = useState<string>(() => AUTH_TAGLINES[0]);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = () => setReducedMotion(mq.matches);
    onChange();
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);

  useEffect(() => {
    const target = AUTH_TAGLINES[index];
    if (reducedMotion || paused) {
      setDisplayText(target);
      return;
    }

    let timer: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;
    let charCount = 0;
    let phase: "typing" | "holding" | "erasing" = "typing";

    setDisplayText("");

    const schedule = (fn: () => void, ms: number) => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        if (!cancelled) fn();
      }, ms);
    };

    const tick = () => {
      if (phase === "typing") {
        charCount = Math.min(target.length, charCount + 1);
        setDisplayText(target.slice(0, charCount));
        if (charCount >= target.length) {
          phase = "holding";
          schedule(tick, HOLD_MS);
        } else {
          schedule(tick, TYPE_MS);
        }
      } else if (phase === "holding") {
        phase = "erasing";
        schedule(tick, ERASE_MS);
      } else {
        charCount = Math.max(0, charCount - 1);
        setDisplayText(target.slice(0, charCount));
        if (charCount === 0) {
          schedule(() => {
            setIndex((prev) => (prev + 1) % AUTH_TAGLINES.length);
          }, GAP_MS);
        } else {
          schedule(tick, ERASE_MS);
        }
      }
    };

    schedule(tick, 180);

    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [index, paused, reducedMotion]);

  const handleSelect = (nextIdx: number) => {
    setIndex(nextIdx);
    setDisplayText(AUTH_TAGLINES[nextIdx]);
  };

  return (
    <div className="dl1-tagline-wrap">
      <div
        className="dl1-tagline-line"
        aria-live="off"
        data-testid="dl1-rotating-tagline"
      >
        <span className="dl1-tagline-sr">{AUTH_TAGLINES[index]}</span>
        <span className="dl1-tagline-text" aria-hidden="true">
          {displayText}
        </span>
        <span
          className={`dl1-crt-cursor${reducedMotion || paused ? " is-static" : ""}`}
          aria-hidden="true"
        />
      </div>

      <div className="dl1-crt-indicators" role="group" aria-label="Select tagline">
        {AUTH_TAGLINES.map((line, i) => {
          const active = i === index;
          return (
            <button
              key={line}
              type="button"
              className={`dl1-crt-seg${active ? " is-active" : ""}`}
              aria-label={`Show tagline ${i + 1}: ${line}`}
              aria-pressed={active}
              onClick={() => handleSelect(i)}
            />
          );
        })}
        {!reducedMotion && (
          <button
            type="button"
            className="dl1-crt-pause"
            aria-label={paused ? "Resume tagline rotation" : "Pause tagline rotation"}
            aria-pressed={paused}
            onClick={() => setPaused((p) => !p)}
            title={paused ? "Resume" : "Pause"}
          >
            {paused ? "▸" : "❚❚"}
          </button>
        )}
      </div>
    </div>
  );
}
