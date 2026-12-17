import { useRef, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";
import { toggleTheme, useTheme } from "./theme";

const ICONS = {
  play: "M7 4.5v15l12-7.5z",
  pause: "M7 5h3.5v14H7zM13.5 5H17v14h-3.5z",
  send: "M4 12 20 4l-5 16-3.5-6.5z",
  mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3M5 11.5a7 7 0 0 0 14 0M12 18.5V22",
  sound: "M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM15.5 9a4 4 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11",
  muted: "M4 9.5v5h3.5L12 18.5v-13L7.5 9.5zM16 9.5l5 5M21 9.5l-5 5",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2",
  moon: "M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z",
};

export function Icon({ name }: { name: keyof typeof ICONS }) {
  const outline = !["play", "pause", "send"].includes(name);
  return (
    <svg className="icon" viewBox="0 0 24 24" aria-hidden="true" fill={outline ? "none" : "currentColor"}
      stroke={outline ? "currentColor" : "none"} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d={ICONS[name]} />
    </svg>
  );
}

/** `link={false}` during an interview, so a stray click cannot leave it. */
export function Brand({ link = true }: { link?: boolean }) {
  const Tag = link ? "a" : "span";
  return (
    <Tag href={link ? "#/" : undefined} className="brand">
      <svg viewBox="0 0 28 24" aria-hidden="true">
        <path className="bubble" d="M4 1h20a3 3 0 0 1 3 3v12a3 3 0 0 1-3 3H12l-6 4.5V19H4a3 3 0 0 1-3-3V4a3 3 0 0 1 3-3z" />
        <path className="caret" d="m8 6 4 4-4 4M15 14h5" />
      </svg>
      PrepPilot
    </Tag>
  );
}

export function ThemeButton() {
  const next = useTheme() === "dark" ? "light" : "dark";
  return (
    <button className="quiet square" onClick={toggleTheme} aria-label={`Switch to ${next} theme`} title={`Switch to ${next} theme`}>
      <Icon name={next === "light" ? "sun" : "moon"} />
    </button>
  );
}

/** Text with `inline code` support. Everything stays plain text, never HTML. */
export function Rich({ text }: { text: string }) {
  return <>{text.split(/`([^`\n]+)`/).map((part, i) => (i % 2 ? <code key={i}>{part}</code> : part))}</>;
}

interface ResizerProps {
  label: string; axis: "x" | "y"; value: number; min: number; max: number;
  /** 1 when dragging right or down grows the panel, -1 when it shrinks it. */
  direction: 1 | -1;
  onChange: (value: number) => void; style?: CSSProperties;
}

/** Drag handle between two panels. `value` is a percentage of the parent. */
export function Resizer({ label, axis, value, min, max, direction, onChange, style }: ResizerProps) {
  const start = useRef<{ at: number; value: number; size: number } | null>(null);
  const set = (next: number) => onChange(Math.min(max, Math.max(min, next)));
  const at = (e: PointerEvent) => (axis === "x" ? e.clientX : e.clientY);

  return (
    <div className={`resizer ${axis}`} style={style} role="separator" tabIndex={0} aria-label={label}
      aria-orientation={axis === "x" ? "vertical" : "horizontal"}
      aria-valuenow={Math.round(value)} aria-valuemin={min} aria-valuemax={max}
      onPointerDown={(e) => {
        const parent = e.currentTarget.parentElement!;
        e.currentTarget.setPointerCapture(e.pointerId);
        start.current = { at: at(e), value, size: axis === "x" ? parent.clientWidth : parent.clientHeight };
      }}
      onPointerMove={(e) => {
        const s = start.current;
        if (s) set(s.value + (direction * (at(e) - s.at) * 100) / s.size);
      }}
      onLostPointerCapture={() => { start.current = null; }}
      onKeyDown={(e: KeyboardEvent) => {
        const step = { ArrowRight: 2, ArrowDown: 2, ArrowLeft: -2, ArrowUp: -2 }[e.key];
        if (!step) return;
        e.preventDefault();
        set(value + direction * step);
      }} />
  );
}
