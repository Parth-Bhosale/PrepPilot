import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { initialState, reduce, REQUESTED } from "./interview";
import { waitForReport } from "./report";
import { InterviewSocket } from "./socket";
import type { Report, RunResult } from "./types";

class FakeSocket {
  static OPEN = 1;
  static all: FakeSocket[] = [];
  readyState = 0;
  sent: { action: string }[] = [];
  onopen?: () => void;
  onclose?: () => void;
  onmessage?: (e: { data: string }) => void;
  constructor(public url: string, public protocols: string[]) { FakeSocket.all.push(this); }
  send(data: string) { this.sent.push(JSON.parse(data)); }
  open() { this.readyState = 1; this.onopen?.(); }
  close() { this.readyState = 3; this.onclose?.(); }
}

const onMessage = vi.fn(), onOnline = vi.fn();
let tokens = 0;
async function connect() {
  const socket = new InterviewSocket({ url: "ws://x", sessionId: "s 1", getToken: async () => `t${++tokens}`, onMessage, onOnline });
  await vi.advanceTimersByTimeAsync(0);
  return { socket, ws: FakeSocket.all[0] };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeSocket);
  FakeSocket.all = [];
  tokens = 0;
  vi.clearAllMocks();
});
afterEach(() => void vi.useRealTimers());

test("sends the token as a subprotocol, not in the URL, then syncs", async () => {
  const { ws } = await connect();
  expect(ws.url).toBe("ws://x?sessionId=s%201");
  expect(ws.protocols).toEqual(["interview.v1", "t1"]);
  ws.open();
  expect(ws.sent).toEqual([{ action: "sync" }]);
});

test("reconnects with a fresh token", async () => {
  const { ws } = await connect();
  ws.open();
  ws.close();
  expect(onOnline).toHaveBeenLastCalledWith(false);
  await vi.advanceTimersByTimeAsync(1000);
  expect(FakeSocket.all).toHaveLength(2);
  expect(FakeSocket.all[1].protocols[1]).toBe("t2");
});

test("reconnects when a ping gets no answer, but not when it does", async () => {
  const { ws } = await connect();
  ws.open();
  await vi.advanceTimersByTimeAsync(4 * 60_000);
  expect(ws.sent.at(-1)).toEqual({ action: "ping" });
  ws.onmessage?.({ data: '{"type":"pong"}' });
  await vi.advanceTimersByTimeAsync(11_000);
  expect(FakeSocket.all).toHaveLength(1);
  await vi.advanceTimersByTimeAsync(4 * 60_000 + 1000);
  expect(FakeSocket.all).toHaveLength(2);
});

test("close stops reconnecting", async () => {
  const { socket, ws } = await connect();
  ws.open();
  socket.close();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(FakeSocket.all).toHaveLength(1);
});

test("refuses messages over the frame limit", async () => {
  const { socket, ws } = await connect();
  ws.open();
  expect(() => socket.send({ action: "code_snapshot", language: "python", code: "x".repeat(32_000), clientTime: 1 })).toThrow("too long");
});

const run = (runId: string): RunResult => ({ runId, status: "COMPLETE", source: "candidate", tests: [] });

test("a result that beats its acknowledgement does not leave the button stuck", () => {
  let state = reduce(initialState, { type: "run_requested" });
  expect(state.pendingRunId).toBe(REQUESTED);
  state = reduce(state, { type: "run_result", ...run("r1") });
  state = reduce(state, { type: "run_queued", runId: "r1" });
  expect(state.pendingRunId).toBeNull();
});

test("the agent's run does not clear the candidate's pending run", () => {
  let state = reduce(initialState, { type: "run_queued", runId: "mine" });
  state = reduce(state, { type: "run_result", ...run("agents"), source: "agent" });
  expect(state.pendingRunId).toBe("mine");
});

test("a message received twice is shown once", () => {
  const message = { type: "agent_message", messageId: "m", role: "interviewer", text: "Hi", createdAt: 1 } as const;
  expect(reduce(reduce(initialState, message), message).chat).toHaveLength(1);
});

const failure = (status: number) => Object.assign(new Error(`status ${status}`), { status });
const ready = { status: "READY", overall: 80 } as Report;

test("the report survives a 404 right after the session ends", async () => {
  const get = vi.fn<() => Promise<Report>>()
    .mockRejectedValueOnce(failure(404)).mockResolvedValueOnce({ status: "SCORING" }).mockResolvedValue(ready);
  const result = waitForReport(get, new AbortController().signal);
  await vi.advanceTimersByTimeAsync(6000);
  expect(await result).toBe(ready);
  expect(get).toHaveBeenCalledTimes(3);
});

test.each([[404, 5], [500, 1]])("a lasting %i is reported after %i tries", async (status, tries) => {
  const get = vi.fn<() => Promise<Report>>().mockRejectedValue(failure(status));
  const result = expect(waitForReport(get, new AbortController().signal)).rejects.toThrow(`status ${status}`);
  await vi.advanceTimersByTimeAsync(60_000);
  await result;
  expect(get).toHaveBeenCalledTimes(tries);
});

test("leaving the report page stops the polling", async () => {
  const get = vi.fn<() => Promise<Report>>().mockResolvedValue({ status: "SCORING" });
  const page = new AbortController();
  const result = waitForReport(get, page.signal);
  await vi.advanceTimersByTimeAsync(0);
  page.abort();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(await result).toBeNull();
  expect(get).toHaveBeenCalledTimes(1);
});
