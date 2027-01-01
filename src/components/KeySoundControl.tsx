import { useEffect, useRef, useState } from "react";
import { Volume2, VolumeX } from "lucide-react";

// A short plastic impact followed by the quieter return of the spring.
// Synthesize once per audio context, then reuse the sample for every key.
function createClick(context: AudioContext) {
  const buffer = context.createBuffer(1, Math.ceil(context.sampleRate * 0.064), context.sampleRate);
  const samples = buffer.getChannelData(0);
  let noise = 0;
  for (let i = 0; i < samples.length; i++) {
    const t = i / buffer.sampleRate;
    const release = t >= 0.029;
    const dt = release ? t - 0.029 : t;
    noise = noise * 0.6 + (Math.random() - 0.5) * 0.8;
    const impact = Math.sin(2 * Math.PI * (release ? 940 : 510) * dt);
    samples[i] = (noise + 0.45 * impact) * Math.exp(-dt * 215) * (release ? 0.075 : 0.19);
  }
  return buffer;
}

// Always start unmuted on load; users can still mute for the current session.
export function KeySoundControl() {
  const [enabled, setEnabled] = useState(true);
  const unavailable = typeof AudioContext === "undefined";
  const audio = useRef<{ context: AudioContext; click: AudioBuffer } | null>(null);

  function play() {
    if (unavailable) return;
    try {
      if (!audio.current) {
        const context = new AudioContext();
        audio.current = { context, click: createClick(context) };
      }
      const { context, click } = audio.current;
      if (context.state === "suspended") void context.resume().catch(() => {});
      const source = context.createBufferSource();
      source.buffer = click;
      source.connect(context.destination);
      source.start();
    } catch {
      // Ignore transient browser autoplay rejections without disabling the button.
    }
  }

  useEffect(() => {
    if (!enabled || unavailable) return;
    function onClick(event: MouseEvent) {
      if (!(event.target instanceof Element)) return;
      const control = event.target.closest("button:enabled, a, summary, .dial");
      if (control && !control.matches(".sound-key")) play();
    }
    function onKey(event: KeyboardEvent) {
      if (event.repeat || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      if (target.matches(".prompt-line textarea:not(:read-only)") &&
          (event.key.length === 1 || event.key === "Enter" || event.key === "Backspace")) play();
      else if (target.matches(".dial") && /^(Arrow|Home|End|Enter| )/.test(event.key)) play();
      else if (/^F[1-4]$/.test(event.key) && document.querySelector(".function-keys button:enabled")) play();
    }
    document.addEventListener("click", onClick, true);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("click", onClick, true);
      document.removeEventListener("keydown", onKey, true);
      if (audio.current) void audio.current.context.close().catch(() => {});
      audio.current = null;
    };
  }, [enabled, unavailable]);

  function toggle() {
    const next = !enabled;
    setEnabled(next);
    if (next) play();
  }

  const label = unavailable ? "Key sounds unavailable" : enabled ? "Mute key sounds" : "Enable key sounds";
  return (
    <button type="button" className="sound-key" aria-label="Key sounds" title={label}
      aria-pressed={enabled && !unavailable} disabled={unavailable} onClick={toggle}>
      {enabled && !unavailable ? <Volume2 size={18} /> : <VolumeX size={18} />}
    </button>
  );
}
