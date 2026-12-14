import type { ClientMessage, ServerMessage } from "./types";

const PING_EVERY = 4 * 60_000; // API Gateway drops idle sockets after 10 minutes
const PONG_WITHIN = 10_000;
const MAX_BACKOFF = 20_000;
const MAX_BYTES = 31_000; // API Gateway's frame limit is 32 KB

interface Options {
  url: string;
  sessionId: string;
  getToken: () => Promise<string>;
  onMessage: (message: ServerMessage) => void;
  onOnline: (online: boolean) => void;
}

/**
 * One interview's WebSocket. Reconnects by itself (including after API
 * Gateway's 2 hour limit) with a fresh token, then sends "sync" so nothing
 * pushed while it was away is lost.
 */
export class InterviewSocket {
  private ws: WebSocket | null = null;
  private closed = false;
  private attempts = 0;
  private timers: Partial<Record<"retry" | "ping" | "pong", ReturnType<typeof setTimeout>>> = {};
  private options: Options;

  constructor(options: Options) {
    this.options = options;
    void this.open();
  }

  private async open() {
    const { url, sessionId, getToken } = this.options;
    let token: string;
    try {
      token = await getToken();
    } catch {
      return this.retry();
    }
    if (this.closed) return;
    const ws = new WebSocket(`${url}?sessionId=${encodeURIComponent(sessionId)}`, ["interview.v1", token]);
    this.ws = ws;
    ws.onopen = () => {
      if (this.closed) return ws.close();
      this.attempts = 0;
      this.options.onOnline(true);
      this.send({ action: "sync" });
      this.timers.ping = setInterval(() => this.ping(), PING_EVERY);
    };
    ws.onmessage = (event) => {
      if (this.closed) return;
      const message = JSON.parse(event.data) as ServerMessage;
      clearTimeout(this.timers.pong); // any message proves the socket is alive
      if (message.type !== "pong") this.options.onMessage(message);
    };
    ws.onclose = () => this.lost(ws);
  }

  private ping() {
    this.send({ action: "ping" });
    clearTimeout(this.timers.pong);
    const ws = this.ws;
    this.timers.pong = setTimeout(() => {
      ws?.close();
      if (ws) this.lost(ws); // a dead network can delay onclose for minutes
    }, PONG_WITHIN);
  }

  private lost(ws: WebSocket) {
    if (this.ws !== ws) return;
    this.ws = null;
    this.stopTimers();
    if (this.closed) return;
    this.options.onOnline(false);
    this.retry();
  }

  private retry() {
    if (this.closed) return;
    const delay = Math.min(MAX_BACKOFF, 500 * 2 ** this.attempts++);
    this.timers.retry = setTimeout(() => void this.open(), delay * (0.5 + Math.random() / 2));
  }

  private stopTimers() {
    clearTimeout(this.timers.retry);
    clearInterval(this.timers.ping);
    clearTimeout(this.timers.pong);
  }

  /** Returns false when offline. Throws if the message is too big to send. */
  send(message: ClientMessage): boolean {
    const data = JSON.stringify(message);
    if (new TextEncoder().encode(data).length > MAX_BYTES) throw new Error("Your code is too long to send.");
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(data);
    return true;
  }

  close() {
    this.closed = true;
    this.stopTimers();
    this.ws?.close();
  }
}
