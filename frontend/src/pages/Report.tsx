import { useEffect, useRef, useState } from "react";
import { getReport } from "../api";
import CodeEditor from "../CodeEditor";
import { formatTime, LANGUAGE_NAMES } from "../interview";
import type { Report } from "../types";
import { Icon, Rich } from "../ui";

type Ready = Extract<Report, { status: "READY" }>;
const LABELS: Record<keyof Ready["scores"], string> = {
  correctness: "Correctness", efficiency: "Efficiency", hintUsage: "Hint usage", codeQuality: "Code quality", communication: "Communication",
};

export default function ReportPage({ sessionId }: { sessionId: string }) {
  const [report, setReport] = useState<Ready | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;
    async function load() {
      try {
        const result = await getReport(sessionId);
        if (stopped) return;
        if (result.status === "READY") setReport(result);
        else timer = setTimeout(load, 2000);
      } catch (e) {
        if (!stopped) setError((e as Error).message);
      }
    }
    void load();
    return () => { stopped = true; clearTimeout(timer); };
  }, [sessionId]);

  if (error) return <main className="center"><p className="error" role="alert">{error}</p><a href="#/">Back to setup</a></main>;
  if (!report) return <main className="center"><span className="dots" aria-hidden="true"><i /><i /><i /></span><h1>Scoring your interview</h1><p className="muted">This usually takes less than a minute.</p></main>;

  return (
    <main className="report">
      <header>
        <Ring value={report.overall} />
        <div>
          <h1>{report.question.title}</h1>
          <p className="tags">
            {report.question.difficulty && <span className={report.question.difficulty}>{report.question.difficulty}</span>}
            {report.question.topic && <span>{report.question.topic}</span>}
            <span>{LANGUAGE_NAMES[report.language]}</span>
          </p>
          <p>{report.summary}</p>
        </div>
      </header>
      <div className="findings">
        <section>
          <h2>Scores</h2>
          <dl className="scores">
            {(Object.keys(LABELS) as (keyof Ready["scores"])[]).map((key) => (
              <div key={key}><dt>{LABELS[key]}</dt><dd><span className="track" aria-hidden="true"><i style={{ width: `${report.scores[key]}%` }} /></span>{report.scores[key]}</dd></div>
            ))}
          </dl>
        </section>
        <section><h2>What went well</h2><ul>{report.strengths.map((s) => <li key={s}>{s}</li>)}</ul></section>
        <section><h2>What to work on</h2><ul className="todo">{report.improvements.map((s) => <li key={s}>{s}</li>)}</ul></section>
      </div>
      <Replay report={report} />
      <p><a className="button primary" href="#/">Start another interview</a></p>
    </main>
  );
}

function Ring({ value }: { value: number }) {
  return (
    <div className="ring">
      <svg viewBox="0 0 100 100" aria-hidden="true">
        <circle cx="50" cy="50" r="44" />
        {value > 0 && <circle className="fill" cx="50" cy="50" r="44" pathLength="100" strokeDasharray={`${value} 100`} />}
      </svg>
      <p><strong>{value}</strong><span>out of 100</span></p>
    </div>
  );
}

function Replay({ report }: { report: Ready }) {
  const { snapshots, chat, startedAt } = report;
  const moments = [...new Set([...snapshots.map((s) => s.at), ...chat.map((m) => m.createdAt)])].sort((a, b) => a - b);
  const last = moments.length - 1;
  const [step, setStep] = useState(last);
  const [playing, setPlaying] = useState(false);
  const log = useRef<HTMLDivElement>(null);

  // Follows the real pace, sped up, without making anyone sit through pauses.
  const wait = playing && step < last ? Math.min(1500, Math.max(250, (moments[step + 1] - moments[step]) / 4)) : null;
  useEffect(() => {
    if (wait === null) return setPlaying(false);
    const timer = setTimeout(() => setStep(step + 1), wait);
    return () => clearTimeout(timer);
  }, [step, wait]);
  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [step]);

  if (!moments.length) return null;
  const now = moments[step];
  return (
    <section className="replay">
      <h2>Replay</h2>
      <div className="controls">
        <button className="square" aria-label={playing ? "Pause" : "Play"} onClick={() => {
          if (!playing && step === last) setStep(0);
          setPlaying(!playing);
        }}><Icon name={playing ? "pause" : "play"} /></button>
        <input type="range" aria-label="Position in the interview" aria-valuetext={formatTime(now - startedAt)} min={0} max={last} value={step}
          onChange={(e) => { setPlaying(false); setStep(Number(e.target.value)); }} />
        <span className="time">{formatTime(now - startedAt)}</span>
      </div>
      <div className="stage">
        <div className="editor"><CodeEditor language={report.language} value={snapshots.findLast((s) => s.at <= now)?.code ?? ""} /></div>
        <div className="log" ref={log}>
          {chat.filter((m) => m.createdAt <= now).map((m) => <p key={m.messageId} className={`message ${m.role}`}><Rich text={m.text} /></p>)}
        </div>
      </div>
    </section>
  );
}
