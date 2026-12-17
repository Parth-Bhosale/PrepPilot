export type OrbState = "speaking" | "listening" | "thinking" | "stopped";

const LABELS: Record<OrbState, string> = { speaking: "Speaking", listening: "Listening", thinking: "Thinking", stopped: "Stopped" };

interface OrbProps {
  state: OrbState;
  /** Replaces the state's name, for example while the microphone starts. */
  label?: string;
  /** What a click does now. Without it the circle cannot be pressed. */
  action?: { name: string; run: () => void };
}

/** The interviewer as a circle that moves with what it is doing. */
export function Orb({ state, label, action }: OrbProps) {
  return (
    <div className={`orb ${state}`}>
      <button type="button" onClick={action?.run} disabled={!action} aria-label={action?.name ?? LABELS[state]} title={action?.name}>
        <i /><i /><i /><b />
      </button>
      <p role="status">{label ?? LABELS[state]}</p>
      <small>{action?.name ?? "\u00a0"}</small>
    </div>
  );
}
