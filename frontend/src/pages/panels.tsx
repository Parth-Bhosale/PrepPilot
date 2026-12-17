import { useEffect, useRef, useState, type FormEvent } from "react";
import { Markdown } from "../Markdown";
import type { ChatMessage, Question, RunResult } from "../types";
import { Icon, Rich } from "../ui";
import { Orb, type OrbState } from "../voice/Orb";
import { useVoice, voiceAvailable } from "../voice/useVoice";

const MAX_MESSAGE = 4000;
const GOODBYE_SPOKEN = 1500, GOODBYE_READ = 8000; // how long the last message stays before the report opens
const MAX_LISTENING = 120_000; // a forgotten microphone would keep billing Transcribe

export function QuestionPanel({ question }: { question: Question }) {
  return (
    <section className="question" aria-label="Problem">
      <h1>{question.title}</h1>
      <p className="tags">
        {question.difficulty && <span className={question.difficulty}>{question.difficulty}</span>}
        {question.topic && <span>{question.topic}</span>}
      </p>
      <Markdown text={question.statement} />
      {question.examples?.map((example, i) => (
        <div key={i}>
          <h2>Example {i + 1}</h2>
          <dl className="io"><dt>Input</dt><dd><pre>{example.input}</pre></dd><dt>Output</dt><dd><pre>{example.output}</pre></dd></dl>
          {example.explanation && <p className="muted"><Rich text={example.explanation} /></p>}
        </div>
      ))}
      {!!question.constraints?.length && <><h2>Constraints</h2><ul>{question.constraints.map((c) => <li key={c}><Rich text={c} /></li>)}</ul></>}
    </section>
  );
}

const STATUS_TEXT = { PASS: "Passed", FAIL: "Failed", TIMEOUT: "Timed out", ERROR: "Crashed" };

interface ResultsProps { run: RunResult | null; running: boolean; disabled: boolean; onRun: () => void }

export function Results({ run, running, disabled, onRun }: ResultsProps) {
  const [picked, setPicked] = useState<string | null>(null);
  const tests = run?.tests ?? [];
  const passed = tests.filter((t) => t.status === "PASS").length;
  // Open the first failure, unless the candidate chose a test.
  const shown = tests.find((t) => t.id === picked) ?? tests.find((t) => t.status !== "PASS") ?? tests[0];

  useEffect(() => setPicked(null), [run?.runId]);

  return (
    <section className="results" aria-label="Test results">
      <div className="row">
        <button className="primary" onClick={onRun} disabled={disabled} title="Ctrl + Enter in the editor">
          <Icon name="play" />{running ? "Running…" : "Run tests"}
        </button>
        <span role="status">
          {running ? "Your code is in the queue."
            : !run ? <span className="muted">Press <kbd>Ctrl</kbd> <kbd>Enter</kbd> in the editor to run.</span>
            : run.status === "FAILED" ? <strong className="fail">Your code could not be run</strong>
            : <><strong className={passed === tests.length ? "pass" : "fail"}>{passed} of {tests.length} passed</strong>{run.source === "agent" && " (run by the interviewer)"}</>}
        </span>
      </div>
      {run?.compileError && <pre className="error">{run.compileError}</pre>}
      {shown && (
        <div className={running ? "cases stale" : "cases"}>
          <ul>
            {tests.map((test, i) => (
              <li key={test.id}>
                <button aria-pressed={test.id === shown.id} onClick={() => setPicked(test.id)}>
                  <span className={test.status === "PASS" ? "pass" : "fail"}>{STATUS_TEXT[test.status]}</span>
                  {test.hidden ? `Hidden: ${test.category ?? "other"}` : `Test ${i + 1}`}
                </button>
              </li>
            ))}
          </ul>
          <div className="case">
            {shown.hidden ? (
              <p>This hidden test covers <strong>{shown.category ?? "another case"}</strong>. <span className="muted">Its input and output are not shown.</span></p>
            ) : (
              <dl className="io">
                <dt>Input</dt><dd><pre>{shown.input}</pre></dd>
                <dt>Expected</dt><dd><pre>{shown.expected}</pre></dd>
                <dt>Your output</dt><dd><pre className={shown.status === "PASS" ? "" : "differs"}>{shown.actual || "(nothing)"}</pre></dd>
                {shown.stderr && <><dt>Errors</dt><dd><pre className="differs">{shown.stderr}</pre></dd></>}
                {shown.runtimeMs !== undefined && <><dt>Time</dt><dd>{shown.runtimeMs} ms{shown.memoryKb !== undefined && `, ${(shown.memoryKb / 1024).toFixed(1)} MB`}</dd></>}
              </dl>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

interface ChatProps {
  messages: ChatMessage[]; waiting: boolean; disabled: boolean;
  hints: { used: number; limit: number }; onSend: (text: string) => boolean; onGoodbye: () => void;
}

export function Chat({ messages, waiting, hints, disabled: offline, onSend, onGoodbye }: ChatProps) {
  const [text, setText] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const left = Math.max(0, hints.limit - hints.used);
  const over = messages.at(-1)?.final === true;
  const disabled = offline || over;
  const blocked = disabled || waiting;
  const voice = useVoice(messages);
  const { phase, cancel } = voice;
  const recording = phase !== "idle";
  const spoken = [text.trim(), voice.heard].filter(Boolean).join(" ").slice(0, MAX_MESSAGE);

  async function stopTalking(send: boolean) {
    const typed = text.trim();
    const heard = await voice.finish();
    if (heard === null) return;
    const full = [typed, heard].filter(Boolean).join(" ").slice(0, MAX_MESSAGE);
    setText(send && full && onSend(full) ? "" : full);
  }
  const stop = useRef(stopTalking);
  stop.current = stopTalking;

  useEffect(() => {
    if (phase !== "listening") return;
    const timer = setTimeout(() => void stop.current(false), MAX_LISTENING);
    return () => clearTimeout(timer);
  }, [phase]);

  // Offline, ending or a broken microphone: keep what was said, so it can be sent later.
  useEffect(() => {
    if (phase === "starting" && disabled) cancel();
    if (phase === "listening" && (disabled || voice.error)) void stop.current(false);
  }, [disabled, phase, voice.error, cancel]);

  // Let the goodbye be heard, or read when it is not spoken, then end the interview.
  const { speaking } = voice;
  const goodbyeHeard = useRef(false);
  useEffect(() => {
    if (!over) return;
    if (speaking) {
      goodbyeHeard.current = true;
      return;
    }
    const timer = setTimeout(onGoodbye, goodbyeHeard.current ? GOODBYE_SPOKEN : GOODBYE_READ);
    return () => clearTimeout(timer);
  }, [over, speaking, onGoodbye]);

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [messages, waiting]);

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (text.trim() && !blocked && !recording && onSend(text.trim())) setText("");
  }

  const orb: OrbState = recording ? "listening" : waiting ? "thinking" : voice.speaking ? "speaking" : "stopped";
  const orbLabel = over && orb === "stopped" ? "Interview finished" : { idle: undefined, starting: "Starting the microphone", listening: undefined, finishing: "Getting your last words" }[phase];
  const orbAction = phase === "listening" ? { name: "Click to send", run: () => void stopTalking(true) }
    : orb === "speaking" ? { name: "Click to stop", run: voice.hush }
    : orb === "stopped" && !disabled ? { name: "Click to talk", run: () => void voice.start() }
    : undefined;

  return (
    <section className="chat" aria-label="Interviewer">
      <div className="toolbar">
        <h2>Interviewer</h2>
        {voiceAvailable && (
          <button type="button" className="quiet square" aria-pressed={voice.aloud}
            onClick={() => voice.setAloud(!voice.aloud)} aria-label="Read replies aloud"
            title={voice.aloud ? "Replies are read aloud. Click to mute" : "Replies are muted. Click to read them aloud"}>
            <Icon name={voice.aloud ? "sound" : "muted"} />
          </button>
        )}
        <span className="hints">
          {left} {left === 1 ? "hint" : "hints"} left
          <span aria-hidden="true">{Array.from({ length: hints.limit }, (_, i) => <i key={i} className={i < left ? "on" : ""} />)}</span>
        </span>
      </div>
      {voiceAvailable && <Orb state={orb} label={orbLabel} action={orbAction} />}
      <div className="log" ref={log} role="log">
        {messages.map((m) => <p key={m.messageId} className={`message ${m.role}`}><Rich text={m.text} /></p>)}
        {waiting && <p className="message interviewer"><span className="dots" aria-hidden="true"><i /><i /><i /></span><span className="sr">Interviewer is typing</span></p>}
      </div>
      {over && <p className="closing" role="status">That's the end of the interview. Opening your report…</p>}
      <form onSubmit={submit}>
        <div className="prompts">
          <button type="button" disabled={blocked || recording || left === 0} onClick={() => onSend("Can I get a hint?")}>Ask for a hint</button>
          <button type="button" disabled={blocked || recording} onClick={() => onSend("Can you clarify the input format?")}>Clarify the input</button>
        </div>
        {voice.error && <p className="error" role="alert">{voice.error}</p>}
        <div className="compose">
          <textarea aria-label="Message" rows={2} maxLength={MAX_MESSAGE} value={recording ? spoken : text} readOnly={recording}
            placeholder={phase === "listening" ? "Say what you are thinking" : "Explain your thinking"}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }} />
          {voiceAvailable && !recording && (
            <button type="button" className="square" disabled={blocked} onClick={() => void voice.start()} aria-label="Answer by voice" title="Answer by voice">
              <Icon name="mic" />
            </button>
          )}
          {phase === "listening" && (
            <button type="button" className="square" onClick={() => void stopTalking(false)} aria-label="Stop and edit" title="Stop and edit">
              <Icon name="pause" />
            </button>
          )}
          {recording ? (
            <button type="button" className="primary square" disabled={phase !== "listening"} onClick={() => void stopTalking(true)}
              aria-label="Stop and send" title="Stop and send"><Icon name="send" /></button>
          ) : (
            <button className="primary square" disabled={blocked || !text.trim()} aria-label="Send" title="Send"><Icon name="send" /></button>
          )}
        </div>
      </form>
    </section>
  );
}
