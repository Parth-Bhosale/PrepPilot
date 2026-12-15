import type { Report } from "./types";

type Ready = Extract<Report, { status: "READY" }>;

const POLL_EVERY = 3000; // contracts/api.md
const NOT_FOUND_TRIES = 5;

/**
 * Wait until scoring has finished. The session can be marked as ended a moment
 * before its report exists, so the first few 404s mean "not yet", not "never".
 */
export async function waitForReport(get: () => Promise<Report>, signal: AbortSignal): Promise<Ready | null> {
  let notFound = 0;
  while (!signal.aborted) {
    try {
      const report = await get();
      if (report.status === "READY") return report;
    } catch (error) {
      if ((error as { status?: number }).status !== 404 || ++notFound >= NOT_FOUND_TRIES) throw error;
    }
    await new Promise((resolve) => setTimeout(resolve, POLL_EVERY));
  }
  return null;
}
