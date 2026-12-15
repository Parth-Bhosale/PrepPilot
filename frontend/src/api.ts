import { getToken } from "./auth";
import { restUrl } from "./config";
import type { Report, SessionSetup, SessionStatus } from "./types";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function call<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const response = await fetch(restUrl + path, {
    method,
    headers: { Authorization: await getToken(), "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, data.message ?? `Request failed (${response.status})`);
  return data as T;
}

export const createSession = (setup: SessionSetup) =>
  call<{ sessionId: string; status: SessionStatus }>("POST", "/sessions", setup);
export const endSession = (id: string) => call<unknown>("POST", `/sessions/${encodeURIComponent(id)}/end`);
export const getReport = (id: string) => call<Report>("GET", `/sessions/${encodeURIComponent(id)}/report`);
