import * as React from "react";
import { CornerDownLeft, ArrowUpRight, GraduationCap, Laptop, Map, ListChecks, Scale, Columns2 } from "lucide-react";

// A page reload powers up the CRT again. Switching routes does not.
let started = false;

const examples = [
  { icon: Laptop, label: "Choose a laptop", text: "Help me choose a laptop for college. I care about price, battery life and weight." },
  { icon: GraduationCap, label: "Compare colleges", text: "Help me compare colleges by tuition, travel time and courses offered." },
  { icon: Map, label: "Plan a weekend trip", text: "Help me choose a weekend destination based on travel time, cost and things to do." },
];

const modelPrompts = [
  { icon: ListChecks, label: "Find missing values", text: "Which values are missing from my decision model?" },
  { icon: Scale, label: "Review my weights", text: "Explain how much influence each criterion has with my current weights." },
  { icon: Columns2, label: "Compare trade-offs", text: "What trade-offs should I consider between my alternatives?" },
];

export interface RetroAiChatInfo {
  model: string;
}

export interface RetroAiChatProps {
  context: string;
  placeholder: string;
  suggestions: string[];
  models: string[];
  busy: boolean;
  onSubmit: (message: string, info: RetroAiChatInfo) => void | Promise<void>;
  children?: React.ReactNode;
}

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));

export function RetroAiChat({
  context, placeholder, suggestions, models: modelList, busy, onSubmit, children,
}: RetroAiChatProps) {
  const [booting, setBooting] = React.useState(() =>
    !started && !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
  );
  React.useEffect(() => { started = true; }, []);
  const [value, setValue] = React.useState("");
  const [modelIdx, setModelIdx] = React.useState(1);
  const [sending, setSending] = React.useState(false);
  const input = React.useRef<HTMLTextAreaElement>(null);
  const log = React.useRef<HTMLDivElement>(null);
  const pending = sending || busy;
  const hasHistory = Boolean(children);

  // Only move the log when a turn starts or finishes, never on input or draft autosave.
  React.useLayoutEffect(() => {
    const viewport = log.current;
    if (!viewport) return;
    if (!hasHistory) {
      viewport.scrollTop = 0;
      return;
    }
    const latest = viewport.querySelector<HTMLElement>(".chat-line:last-child");
    // Start at the beginning of long replies so proposals are read before their actions.
    viewport.scrollTop = latest && latest.offsetHeight > viewport.clientHeight
      ? latest.getBoundingClientRect().top - viewport.getBoundingClientRect().top + viewport.scrollTop
      : viewport.scrollHeight;
  }, [busy, hasHistory]);

  const fitMessage = React.useCallback(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(160, el.scrollHeight)}px`;
  }, []);

  React.useLayoutEffect(fitMessage, [fitMessage, value, placeholder, hasHistory]);
  React.useEffect(() => {
    window.addEventListener("resize", fitMessage);
    document.fonts?.addEventListener("loadingdone", fitMessage);
    return () => {
      window.removeEventListener("resize", fitMessage);
      document.fonts?.removeEventListener("loadingdone", fitMessage);
    };
  }, [fitMessage]);

  const fill = React.useCallback((text: string) => {
    if (pending) return;
    setValue(text);
    input.current?.focus();
  }, [pending]);

  React.useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && (e.key.toLowerCase() === "k" || e.code === "KeyK")) {
        e.preventDefault();
        input.current?.focus();
      } else if (!e.metaKey && !e.ctrlKey && !e.altKey && /^F[1-4]$/.test(e.key)) {
        const prompt = suggestions[Number(e.key.slice(1)) - 1];
        if (prompt && !pending) {
          e.preventDefault();
          fill(prompt);
        }
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [suggestions, pending, fill]);

  async function send() {
    const message = value.trim();
    if (!message || pending) return;
    setSending(true);
    setValue("");
    input.current?.focus();
    try {
      await onSubmit(message, { model: modelList[modelIdx] });
    } finally {
      setSending(false);
    }
  }

  function setModel(i: number) {
    setModelIdx((i + modelList.length) % modelList.length);
  }

  const drag = React.useRef<{ x: number; y: number; acc: number; moved: boolean } | null>(null);
  const onKnobDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
    drag.current = { x: e.clientX, y: e.clientY, acc: 0, moved: false };
  };
  const onKnobMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    const delta = e.clientX - d.x - (e.clientY - d.y);
    d.x = e.clientX;
    d.y = e.clientY;
    d.acc += delta;
    if (Math.abs(d.acc) > 4) d.moved = true;
    const steps = Math.trunc(d.acc / 28);
    if (steps !== 0) {
      d.acc -= steps * 28;
      setModelIdx((m) => clamp(m + steps, 0, modelList.length - 1));
    }
  };
  const onKnobUp = () => {
    const d = drag.current;
    drag.current = null;
    if (d && !d.moved) setModel(modelIdx + 1);
  };
  const onKnobKey = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const k = e.key;
    if (k === "ArrowRight" || k === "ArrowUp") setModel(Math.min(modelList.length - 1, modelIdx + 1));
    else if (k === "ArrowLeft" || k === "ArrowDown") setModel(Math.max(0, modelIdx - 1));
    else if (k === "Home") setModel(0);
    else if (k === "End") setModel(modelList.length - 1);
    else if (k === " " || k === "Enter") setModel(modelIdx + 1);
    else return;
    e.preventDefault();
  };

  const angle = -60 + (120 * modelIdx) / Math.max(1, modelList.length - 1);
  return (
    <>
      <div className="terminal" onFocusCapture={() => setBooting(false)} onPointerDownCapture={() => setBooting(false)}>
        <header className="terminal-strip">
          <h1>Decision terminal</h1>
          <span role="status">{pending ? "Working" : "Ready"}</span>
        </header>
        <div className="terminal-glass">
          {booting && (
            <div className="crt-boot" aria-hidden="true" onAnimationEnd={(event) => {
              if (event.target === event.currentTarget) setBooting(false);
            }}>
              <span>DL-1</span>
              <small>Initializing terminal</small>
            </div>
          )}
          <div className="terminal-log" role="log" aria-label="Conversation" tabIndex={0} ref={log}>
            {context && <p className="terminal-context">{context}</p>}
            {children || (
              <div className="terminal-welcome">
                <div className="transcript-line">
                  <span>DL-1</span><span aria-hidden="true">&gt;</span>
                  <div>{context ? "What would you like to check?" : "Welcome. What are you deciding?"}</div>
                </div>
                {!value && <div className="prompt-examples" role="group" aria-label={context ? "Workspace prompts" : "Example decisions"}>
                  {(context ? modelPrompts : examples).map(({ icon: Icon, label, text }) => (
                    <button type="button" key={label} onClick={() => fill(text)} title={text}>
                      <Icon aria-hidden="true" size={19} />{label}
                      <ArrowUpRight aria-hidden="true" size={16} />
                    </button>
                  ))}
                </div>}
              </div>
            )}
          </div>
          <div className="prompt-line">
            <span aria-hidden="true">&gt;</span>
            <textarea
              ref={input}
              aria-label="Message"
              aria-keyshortcuts="Control+k Meta+k"
              aria-describedby="message-help"
              placeholder={children ? "" : placeholder}
              rows={1}
              value={value}
              readOnly={pending}
              onChange={(event) => setValue(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  void send();
                }
              }}
            />
            {!value && !pending && <i aria-hidden="true" />}
            <span className="sr-only" id="message-help">Enter to send, Shift Enter for a new line, Ctrl or Command K to focus.</span>
          </div>
        </div>
      </div>
      <div className="control-strip">
        <div className="model-selector">
          <div
            className="dial" role="slider" tabIndex={0}
            aria-label="Model" aria-valuemin={0} aria-valuemax={modelList.length - 1}
            aria-valuenow={modelIdx} aria-valuetext={modelList[modelIdx]}
            onPointerDown={onKnobDown} onPointerMove={onKnobMove} onPointerUp={onKnobUp}
            onPointerCancel={() => (drag.current = null)} onKeyDown={onKnobKey}
          >
            <svg className="dial-scale" viewBox="0 0 120 120" aria-hidden="true">
              {Array.from({ length: 13 }, (_, i) => (
                <line key={i} x1="60" x2="60" y1={i % 6 === 0 ? 1 : 5} y2="9"
                  transform={`rotate(${i * 10 - 60} 60 60)`}
                  strokeWidth={i % 6 === 0 ? 3 : 1.4}
                  stroke={i === modelIdx * 6 ? "var(--accent)" : "currentColor"} />
              ))}
            </svg>
            <i style={{ transform: `rotate(${angle}deg)` }} />
          </div>
          <div className="mode-lamps">
            {modelList.map((mode, i) => (
              <button key={mode} type="button" aria-pressed={i === modelIdx} className="indicator"
                onClick={() => setModel(i)}>{mode}</button>
            ))}
          </div>
        </div>
        <div className="function-keys">
          {suggestions.map((label, i) => (
            <button type="button" key={i} disabled={pending} aria-keyshortcuts={`F${i + 1}`}
              onClick={() => fill(label)}><kbd>F{i + 1}</kbd>{label}</button>
          ))}
        </div>
        <button type="button" className="continue-control send-key" disabled={!value.trim() || pending}
          aria-label="Send message" onClick={() => void send()}>
          Send <CornerDownLeft size={19} aria-hidden="true" />
        </button>
      </div>
    </>
  );
}

export default RetroAiChat;
