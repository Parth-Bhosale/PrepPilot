import { useEffect, useRef, useState, type FormEvent } from "react";
import type { ChatMessage, Question, RunResult } from "../types";
import { Icon, Rich } from "../ui";

export function QuestionPanel({ question }: { question: Question }) {
  return (
    <section className="question" aria-label="Problem">
      <h1>{question.title}</h1>
      <p className="tags">
        {question.difficulty && <span className={question.difficulty}>{question.difficulty}</span>}
        {question.topic && <span>{question.topic}</span>}
      </p>
      {question.statement.split(/\n{2,}/).map((p, i) => <p key={i} className="prose"><Rich text={p} /></p>)}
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
  hints: { used: number; limit: number }; onSend: (text: string) => boolean;
}

export function Chat({ messages, waiting, hints, disabled, onSend }: ChatProps) {
  const [text, setText] = useState("");
  const log = useRef<HTMLDivElement>(null);
  const left = Math.max(0, hints.limit - hints.used);
  const blocked = disabled || waiting;

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [messages, waiting]);

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (text.trim() && !blocked && onSend(text.trim())) setText("");
  }

  return (
    <section className="chat" aria-label="Interviewer">
      <div className="toolbar">
        <h2>Interviewer</h2>
        <span className="hints">
          {left} {left === 1 ? "hint" : "hints"} left
          <span aria-hidden="true">{Array.from({ length: hints.limit }, (_, i) => <i key={i} className={i < left ? "on" : ""} />)}</span>
        </span>
      </div>
      <div className="log" ref={log} role="log">
        {messages.map((m) => <p key={m.messageId} className={`message ${m.role}`}><Rich text={m.text} /></p>)}
        {waiting && <p className="message interviewer"><span className="dots" aria-hidden="true"><i /><i /><i /></span><span className="sr">Interviewer is typing</span></p>}
      </div>
      <form onSubmit={submit}>
        <div className="prompts">
          <button type="button" disabled={blocked || left === 0} onClick={() => onSend("Can I get a hint?")}>Ask for a hint</button>
          <button type="button" disabled={blocked} onClick={() => onSend("Can you clarify the input format?")}>Clarify the input</button>
        </div>
        <div className="compose">
          <textarea aria-label="Message" rows={2} maxLength={4000} value={text} placeholder="Explain your thinking"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }} />
          <button className="primary square" disabled={blocked || !text.trim()} aria-label="Send" title="Send"><Icon name="send" /></button>
        </div>
      </form>
    </section>
  );
}
