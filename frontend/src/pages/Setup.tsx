import { useState, type FormEvent } from "react";
import { createSession } from "../api";
import { LANGUAGE_NAMES } from "../interview";
import type { Difficulty, Language, SessionSetup } from "../types";

// Placeholder list until the team settles the first question bank topics.
const TOPICS = ["Arrays and hashing", "Strings", "Two pointers", "Trees", "Graphs", "Dynamic programming"];
const DIFFICULTIES: [Difficulty, string, string][] = [
  ["easy", "Easy", "One idea, applied directly"],
  ["medium", "Medium", "Pick the right data structure"],
  ["hard", "Hard", "Combine several techniques"],
];
const LENGTHS = [20, 30, 45, 60];

interface ChoiceProps<T> {
  legend: string; name: string; value: T; options: readonly (readonly [T, string, string?])[]; onPick: (value: T) => void;
}

function Choice<T extends string | number>({ legend, name, value, options, onPick }: ChoiceProps<T>) {
  return (
    <fieldset>
      <legend>{legend}</legend>
      <div className={`choices ${name}`}>
        {options.map(([option, title, detail]) => (
          <label key={option}>
            <input type="radio" name={name} checked={value === option} onChange={() => onPick(option)} />
            <span><strong>{title}</strong>{detail && <small>{detail}</small>}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export default function Setup() {
  const [setup, setSetup] = useState<SessionSetup>({ topic: TOPICS[0], difficulty: "medium", language: "python", durationMinutes: 45 });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const change = (part: Partial<SessionSetup>) => setSetup({ ...setup, ...part });

  async function start(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      location.hash = `#/session/${(await createSession(setup)).sessionId}`;
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <main className="setup">
      <h1>Set up your interview</h1>
      <form onSubmit={start}>
        <div className="fields">
          <Choice legend="Topic" name="topic" value={setup.topic} options={TOPICS.map((t) => [t, t] as const)} onPick={(topic) => change({ topic })} />
          <Choice legend="Difficulty" name="difficulty" value={setup.difficulty} options={DIFFICULTIES} onPick={(difficulty) => change({ difficulty })} />
          <Choice legend="Language" name="language" value={setup.language} options={Object.entries(LANGUAGE_NAMES) as [Language, string][]} onPick={(language) => change({ language })} />
          <Choice legend="Length" name="length" value={setup.durationMinutes} options={LENGTHS.map((n) => [n, `${n} min`] as const)} onPick={(durationMinutes) => change({ durationMinutes })} />
        </div>
        <aside>
          <p className="minutes"><strong>{setup.durationMinutes}</strong> minutes</p>
          <dl>
            <dt>Topic</dt><dd>{setup.topic}</dd>
            <dt>Difficulty</dt><dd>{DIFFICULTIES.find(([d]) => d === setup.difficulty)![1]}</dd>
            <dt>Language</dt><dd>{LANGUAGE_NAMES[setup.language]}</dd>
          </dl>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary" disabled={busy}>{busy ? "Starting…" : "Start interview"}</button>
          <p className="muted">The clock starts when your question appears. Hints are limited and count towards your score.</p>
        </aside>
      </form>
    </main>
  );
}
