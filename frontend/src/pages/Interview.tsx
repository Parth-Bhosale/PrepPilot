import { useCallback, useEffect, useReducer, useRef, useState, type CSSProperties } from "react";
import { endSession } from "../api";
import { getToken } from "../auth";
import CodeEditor from "../CodeEditor";
import { wsUrl } from "../config";
import { FILE_NAMES, formatTime, initialState, reduce, STARTER } from "../interview";
import { InterviewSocket } from "../socket";
import type { ClientMessage } from "../types";
import { Brand, Resizer, ThemeButton } from "../ui";
import { Chat, QuestionPanel, Results } from "./panels";

const SNAPSHOT_IDLE = 1500; // save after a pause in typing
const SNAPSHOT_MAX = 10_000; // and at least this often while typing
const REPLY_TIMEOUT = 60_000;

type Tab = "question" | "work" | "chat";
const TABS: [Tab, string][] = [["question", "Problem"], ["work", "Code"], ["chat", "Interviewer"]];

export default function Interview({ sessionId }: { sessionId: string }) {
  const [state, dispatch] = useReducer(reduce, initialState);
  const [online, setOnline] = useState(false);
  const [code, setCode] = useState<string | null>(null);
  const [ending, setEnding] = useState(false);
  const [saved, setSaved] = useState(true);
  const [tab, setTab] = useState<Tab>("question"); // narrow screens show one panel at a time
  const [sizes, setSizes] = useState({ question: 27, chat: 26, results: 40 });
  const [seenChat, setSeenChat] = useState(0);
  const socket = useRef<InterviewSocket | null>(null);
  const latest = useRef<string | null>(null);
  const unsavedSince = useRef<number | null>(null);
  const { language, status } = state;
  const hasQuestion = state.question !== null;

  const send = useCallback((message: ClientMessage): boolean => {
    try {
      const sent = socket.current?.send(message) ?? false;
      if (sent && "code" in message) {
        unsavedSince.current = null;
        setSaved(true);
      }
      return sent;
    } catch (e) {
      dispatch({ type: "show_error", message: (e as Error).message });
      return false;
    }
  }, []);

  const currentCode = useCallback(() => ({ language, code: latest.current ?? "", clientTime: Date.now() }), [language]);

  useEffect(() => {
    const s = new InterviewSocket({ url: wsUrl, sessionId, getToken, onMessage: dispatch, onOnline: setOnline });
    socket.current = s;
    return () => s.close();
  }, [sessionId]);

  // Fill the editor once. After a reconnect, what is on screen wins.
  useEffect(() => {
    if (!state.loaded || !state.question || latest.current !== null) return;
    latest.current = state.savedCode ?? state.question.starterCode?.[language] ?? STARTER[language];
    setCode(latest.current);
  }, [state.loaded, state.question, state.savedCode, language]);

  // Save edits after a pause, and catch up after being offline.
  useEffect(() => {
    if (unsavedSince.current === null || !online || status !== "ACTIVE") return;
    const overdue = unsavedSince.current + SNAPSHOT_MAX - Date.now();
    const delay = Math.max(0, Math.min(SNAPSHOT_IDLE, overdue));
    const timer = setTimeout(() => {
      if (unsavedSince.current !== null) send({ action: "code_snapshot", ...currentCode() });
    }, delay);
    return () => clearTimeout(timer);
  }, [code, online, status, currentCode, send]);

  // Server pushes can be lost, so check while we are waiting for one.
  const waiting = state.pendingRunId !== null || status === "GENERATING";
  useEffect(() => {
    if (!waiting || !online) return;
    const timer = setInterval(() => send({ action: "sync" }), 10_000);
    return () => clearInterval(timer);
  }, [waiting, online, send]);

  useEffect(() => {
    if (!state.waitingForReply) return;
    const timer = setTimeout(() => dispatch({ type: "reply_timeout" }), REPLY_TIMEOUT);
    return () => clearTimeout(timer);
  }, [state.waitingForReply]);

  useEffect(() => {
    if (status === "ENDED" && hasQuestion) location.hash = `#/report/${sessionId}`;
  }, [status, hasQuestion, sessionId]);

  const finish = useCallback(async () => {
    setEnding(true);
    if (unsavedSince.current !== null) send({ action: "code_snapshot", ...currentCode() });
    try {
      await endSession(sessionId);
      location.hash = `#/report/${sessionId}`;
    } catch (e) {
      dispatch({ type: "show_error", message: (e as Error).message });
      setEnding(false);
    }
  }, [sessionId, send, currentCode]);

  const active = status === "ACTIVE" && online && !ending;
  const canRun = active && state.question !== null && code !== null && state.pendingRunId === null;
  const run = useCallback(() => {
    if (canRun && send({ action: "run", testSet: "all", ...currentCode() })) dispatch({ type: "run_requested" });
  }, [canRun, send, currentCode]);

  // Captured before Monaco, which uses Ctrl+Enter to insert a line.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const inEditor = e.target instanceof Element && e.target.closest(".monaco-editor");
      if (e.key !== "Enter" || !(e.ctrlKey || e.metaKey) || !inEditor) return;
      e.preventDefault();
      e.stopPropagation();
      run();
    };
    addEventListener("keydown", onKey, true);
    return () => removeEventListener("keydown", onKey, true);
  }, [run]);

  const messageCount = state.chat.length;
  useEffect(() => {
    if (tab === "chat") setSeenChat(messageCount);
  }, [tab, messageCount]);

  if (status === "ENDED" && !hasQuestion) {
    return (
      <main className="center">
        <h1>We could not write a question</h1>
        <p className="muted">Nothing was scored and no time was used. Try again, or pick another topic or difficulty.</p>
        <p><a className="button primary" href="#/">Back to setup</a></p>
      </main>
    );
  }
  if (!state.question || code === null) {
    return (
      <main className="center">
        <span className="dots" aria-hidden="true"><i /><i /><i /></span>
        <h1>{state.loaded ? "Writing your question" : "Connecting…"}</h1>
        {state.loaded && <p className="muted">We are writing and testing a new problem for you. The clock has not started.</p>}
        <p><a href="#/">Back to setup</a></p>
      </main>
    );
  }

  return (
    <div className="room" data-tab={tab}>
      <header className="bar">
        <Brand link={false} />
        <span className={online ? "link" : "link offline"} role="status">{online ? "Connected" : "Reconnecting…"}</span>
        {state.endsAt && <Timer endsAt={state.endsAt - state.clockOffset} onExpire={finish} />}
        <ThemeButton />
        <EndButton onEnd={finish} disabled={ending} />
      </header>
      {state.error && (
        <p className="error banner" role="alert">{state.error}
          <button className="quiet" onClick={() => dispatch({ type: "show_error", message: null })}>Dismiss</button>
        </p>
      )}
      <nav className="tabs" aria-label="Panels">
        {TABS.map(([name, label]) => (
          <button key={name} aria-current={tab === name} onClick={() => setTab(name)}>
            {label}
            {name === "chat" && messageCount > seenChat && <span className="count">{messageCount - seenChat}<span className="sr"> new</span></span>}
          </button>
        ))}
      </nav>
      <div className="panels" style={{ "--q": `${sizes.question}%`, "--c": `${sizes.chat}%` } as CSSProperties}>
        <QuestionPanel question={state.question} />
        <Resizer label="Resize problem panel" axis="x" direction={1} min={15} max={40} value={sizes.question}
          onChange={(question) => setSizes((s) => ({ ...s, question }))} />
        <section className="work" aria-label="Code" style={{ "--r": `${sizes.results}%` } as CSSProperties}>
          <div className="toolbar">
            <span className="file">{FILE_NAMES[language]}</span>
            <span className="muted">{saved ? "Saved" : online ? "Saving…" : "Not saved while offline"}</span>
          </div>
          <div className="editor">
            <CodeEditor language={language} value={code} onChange={(next) => {
              if (next === latest.current) return;
              latest.current = next;
              unsavedSince.current ??= Date.now();
              setSaved(false);
              setCode(next);
            }} />
          </div>
          <Resizer label="Resize results panel" axis="y" direction={-1} min={15} max={70} value={sizes.results}
            onChange={(results) => setSizes((s) => ({ ...s, results }))} />
          <Results run={state.lastRun} running={state.pendingRunId !== null} disabled={!canRun} onRun={run} />
        </section>
        <Resizer label="Resize interviewer panel" axis="x" direction={-1} min={18} max={40} value={sizes.chat}
          onChange={(chat) => setSizes((s) => ({ ...s, chat }))} />
        <Chat messages={state.chat} waiting={state.waitingForReply} hints={state.hints} disabled={!active} onGoodbye={finish}
          onSend={(text) => {
            const sent = send({ action: "chat", text, ...currentCode() });
            if (sent) dispatch({ type: "chat_sent", text });
            return sent;
          }} />
      </div>
    </div>
  );
}

function Timer({ endsAt, onExpire }: { endsAt: number; onExpire: () => void }) {
  const [left, setLeft] = useState(() => endsAt - Date.now());
  const fired = useRef(false);
  useEffect(() => {
    const tick = () => {
      const remaining = endsAt - Date.now();
      setLeft(remaining);
      if (remaining <= 0 && !fired.current) {
        fired.current = true;
        onExpire();
      }
    };
    tick();
    const timer = setInterval(tick, 500);
    return () => clearInterval(timer);
  }, [endsAt, onExpire]);
  return <span className={left < 5 * 60_000 ? "timer low" : "timer"} role="timer" aria-label="Time left">{formatTime(left)}</span>;
}

function EndButton({ onEnd, disabled }: { onEnd: () => void; disabled: boolean }) {
  const [asking, setAsking] = useState(false);
  if (disabled) return <button disabled>Ending…</button>;
  if (!asking) return <button onClick={() => setAsking(true)}>End interview</button>;
  return (
    <span className="confirm">End now?
      <button className="danger" onClick={onEnd} autoFocus>End interview</button>
      <button className="quiet" onClick={() => setAsking(false)}>Keep going</button>
    </span>
  );
}
