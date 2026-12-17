// Local stand-in for everything behind the browser: Session Manager (REST),
// the WebSocket API, the interviewer agent and the code runner. It speaks the
// messages in contracts/api.md. Data is in memory and lost on restart.
//
// Code is NOT executed. Test results are simulated: all tests pass when the
// code contains the word "print", "System.out" or "cout"; otherwise some fail.
import http from "node:http";
import { randomUUID } from "node:crypto";
import { WebSocketServer } from "ws";

const PORT = 8787;
// Optional: the real interviewer from agent/local_server.py, for example http://localhost:8788.
const AGENT_URL = process.env.AGENT_URL;
const sessions = new Map();

const QUESTION = {
  questionId: "two-sum-stdin",
  title: "Pair with target sum",
  statement:
    "Given a list of integers and a target, find two different positions whose values add up to the target. Print the two zero-based positions in increasing order, separated by a space.\n\n- Each position is used **once**.\n- Exactly one answer exists.\n\n### Input\nThe first line has `n` and `target`. The second line has `n` integers.\n\n### Output\nThe two positions on one line.",
  constraints: ["2 ≤ n ≤ 100,000", "Values fit in a 32-bit signed integer"],
  examples: [{ input: "4 9\n2 7 11 15", output: "0 1", explanation: "2 + 7 = 9" }],
};
const HINTS = [
  ["nudge", "What do you already know about the values you have passed by the time you reach position i?"],
  ["concept", "Think about which data structure lets you ask “have I seen this value?” in constant time."],
  ["approach", "For each value, work out the partner it needs, check whether you have seen that partner, then record the value."],
];

const send = (session, message) =>
  session.sockets.forEach((ws) => ws.readyState === 1 && ws.send(JSON.stringify(message)));

function say(session, text, final) {
  const message = { messageId: randomUUID(), role: "interviewer", text, createdAt: Date.now(), ...(final && { final }) };
  session.chat.push(message);
  send(session, { type: "agent_message", ...message });
}

function start(session) {
  if (session.status !== "GENERATING") return;
  session.status = "ACTIVE";
  session.question = { ...QUESTION, topic: session.topic, difficulty: session.difficulty };
  session.endsAt = Date.now() + session.durationMinutes * 60_000;
  send(session, { type: "question_ready", question: session.question, endsAt: session.endsAt });
  if (AGENT_URL) return void askAgent(session); // with no chat yet, it greets
  setTimeout(() => say(session, "Hi, I'm your interviewer today. Take a minute to read the problem, then tell me how you would approach it."), 800);
}

function end(session, reason) {
  if (session.status === "ENDED") return;
  session.status = "ENDED";
  session.endedAt = Date.now();
  send(session, { type: "session_ended", reason });
}

async function askAgent(session) {
  try {
    const response = await fetch(AGENT_URL, {
      method: "POST",
      body: JSON.stringify({
        sessionId: session.id, language: session.language, question: session.question, chat: session.chat,
        code: session.snapshots.at(-1)?.code ?? "", endsAt: session.endsAt, hintsUsed: session.hintsUsed,
        hintLimit: HINTS.length, lastRun: session.lastRun && { ...session.lastRun, code: session.lastRunCode },
      }),
    });
    if (!response.ok) throw new Error(`status ${response.status}`);
    const { text, hintLevel, final } = await response.json();
    if (session.status !== "ACTIVE") return;
    say(session, text, final);
    if (hintLevel) send(session, { type: "hint_used", used: ++session.hintsUsed, limit: HINTS.length, level: hintLevel });
  } catch (error) {
    console.error(`Agent at ${AGENT_URL} failed: ${error.message}`);
    say(session, "The local agent did not answer. Is agent/local_server.py running?");
  }
}

function reply(session, text) {
  if (AGENT_URL) return askAgent(session);
  if (/hint|stuck|help/i.test(text)) {
    if (session.hintsUsed >= HINTS.length) return say(session, "You have used all your hints. Talk me through what you have so far.");
    const [level, hint] = HINTS[session.hintsUsed++];
    send(session, { type: "hint_used", used: session.hintsUsed, limit: HINTS.length, level });
    return say(session, hint);
  }
  if (/o\(|complexity/i.test(text)) return say(session, "Good. Is that worst case or average case, and what about memory?");
  say(session, "Okay. What is the time complexity of that, and which edge cases would you test?");
}

function run(session, code) {
  const ok = /print|System\.out|cout/.test(code);
  const runId = randomUUID();
  session.pendingRunId = runId;
  setTimeout(() => {
    session.pendingRunId = null;
    session.lastRunCode = code;
    session.lastRun = {
      type: "run_result", runId, status: "COMPLETE", source: "candidate",
      tests: [
        { id: "v1", hidden: false, status: ok ? "PASS" : "FAIL", runtimeMs: 21, memoryKb: 9100, input: "4 9\n2 7 11 15", expected: "0 1", actual: ok ? "0 1" : "" },
        { id: "v2", hidden: false, status: ok ? "PASS" : "FAIL", runtimeMs: 20, memoryKb: 9080, input: "3 6\n3 2 4", expected: "1 2", actual: ok ? "1 2" : "" },
        { id: "h1", hidden: true, status: ok ? "PASS" : "FAIL", category: "negative numbers" },
        { id: "h2", hidden: true, status: ok ? "PASS" : "TIMEOUT", category: "large input" },
      ],
    };
    send(session, session.lastRun);
  }, 1500);
  return { type: "run_queued", runId };
}

const state = (s) => ({
  type: "session_state", serverTime: Date.now(), status: s.status, language: s.language, endsAt: s.endsAt ?? null,
  question: s.question ?? null, chat: s.chat, code: s.snapshots.at(-1)?.code ?? null,
  hints: { used: s.hintsUsed, limit: HINTS.length }, pendingRunId: s.pendingRunId, lastRun: s.lastRun,
});

function saveCode(session, { code, clientTime }) {
  if (code !== session.snapshots.at(-1)?.code) session.snapshots.push({ at: clientTime, code });
}

function report(s) {
  if (Date.now() - s.endedAt < 2500) return { status: "SCORING" };
  const tests = s.lastRun?.tests ?? [];
  const correctness = tests.length ? Math.round((100 * tests.filter((t) => t.status === "PASS").length) / tests.length) : 0;
  const scores = { correctness, efficiency: correctness ? 85 : 0, hintUsage: 100 - 25 * s.hintsUsed, codeQuality: 78, communication: Math.min(90, 40 + 10 * s.chat.length) };
  return {
    status: "READY", sessionId: s.id, language: s.language, question: s.question, scores,
    overall: Math.round(Object.values(scores).reduce((a, b) => a + b, 0) / 5),
    summary: "Sample report from the mock server. The real one is graded by the Scoring Lambda.",
    strengths: ["Explained the approach before coding"], improvements: ["State edge cases earlier"],
    startedAt: s.endsAt ? s.endsAt - s.durationMinutes * 60_000 : s.endedAt, snapshots: s.snapshots, chat: s.chat,
  };
}

const server = http.createServer(async (req, res) => {
  res.setHeader("Access-Control-Allow-Origin", "http://localhost:5173");
  res.setHeader("Access-Control-Allow-Headers", "authorization,content-type");
  res.setHeader("Access-Control-Allow-Methods", "GET,POST");
  const json = (code, body) => res.writeHead(code, { "content-type": "application/json" }).end(JSON.stringify(body));
  if (req.method === "OPTIONS") return res.writeHead(204).end();

  const [, root, id, action] = new URL(req.url, "http://x").pathname.split("/");
  if (req.method === "POST" && root === "dev" && id === "drop") {
    // Testing aid: cut every socket, as API Gateway does after two hours.
    sessions.forEach((s) => s.sockets.forEach((ws) => ws.terminate()));
    return json(200, {});
  }
  if (root !== "sessions") return json(404, { message: "Not found" });
  if (!req.headers.authorization) return json(401, { message: "Unauthorized" });

  if (req.method === "POST" && !id) {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const { topic, difficulty, language, durationMinutes } = JSON.parse(raw);
    const session = { id: randomUUID(), topic, difficulty, language, durationMinutes, status: "GENERATING", sockets: new Set(), chat: [], snapshots: [], hintsUsed: 0, pendingRunId: null, lastRun: null };
    sessions.set(session.id, session);
    // "Hard" plays the empty-bank fallback so the generating state can be seen.
    if (difficulty === "hard") setTimeout(() => start(session), 5000);
    else start(session);
    return json(201, { sessionId: session.id, status: session.status });
  }
  const session = sessions.get(id);
  if (!session) return json(404, { message: "Session not found" });
  if (req.method === "POST" && action === "end") {
    end(session, "candidate");
    return json(200, { status: "ENDED" });
  }
  if (req.method === "GET" && action === "report") {
    if (session.status !== "ENDED") return json(409, { message: "Interview still running" });
    // The real API can answer 404 for a moment before the report exists.
    if (Date.now() - session.endedAt < 1000) return json(404, { message: "No report yet" });
    return json(200, report(session));
  }
  json(404, { message: "Not found" });
});

const wss = new WebSocketServer({ noServer: true, handleProtocols: () => "interview.v1" });
server.on("upgrade", (req, socket, head) => {
  const session = sessions.get(new URL(req.url, "http://x").searchParams.get("sessionId"));
  const token = (req.headers["sec-websocket-protocol"] ?? "").split(",")[1]?.trim();
  if (!session || !token) return socket.end("HTTP/1.1 403 Forbidden\r\n\r\n");
  wss.handleUpgrade(req, socket, head, (ws) => {
    session.sockets.add(ws);
    ws.on("close", () => session.sockets.delete(ws));
    ws.on("message", (data) => {
      const body = JSON.parse(data);
      const answer = (m) => ws.send(JSON.stringify(m));
      if (body.action === "ping") return answer({ type: "pong" });
      if (body.action === "sync") return answer(state(session));
      if (session.status !== "ACTIVE") return answer({ type: "error", action: body.action, code: "SESSION_NOT_ACTIVE", message: "This interview is not running." });
      if ("code" in body) saveCode(session, body);
      if (body.action === "chat") {
        session.chat.push({ messageId: randomUUID(), role: "candidate", text: body.text, createdAt: Date.now() });
        setTimeout(() => reply(session, body.text), 900);
      }
      if (body.action === "run") answer(run(session, body.code));
    });
  });
});

server.listen(PORT, "127.0.0.1", () => console.log(`Mock backend on http://localhost:${PORT}, ${AGENT_URL ? `interviewer at ${AGENT_URL}` : "scripted interviewer"}`));
