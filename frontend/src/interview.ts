import type { ChatMessage, Language, Question, RunResult, ServerMessage, SessionStatus } from "./types";

/** Placeholder until the server tells us the run's id. */
export const REQUESTED = "requested";

export interface InterviewState {
  loaded: boolean;
  status: SessionStatus;
  language: Language;
  question: Question | null;
  endsAt: number | null;
  clockOffset: number; // server time minus this computer's time
  chat: ChatMessage[];
  waitingForReply: boolean;
  hints: { used: number; limit: number };
  pendingRunId: string | null;
  lastRun: RunResult | null;
  savedCode: string | null;
  error: string | null;
}

export const initialState: InterviewState = {
  loaded: false, status: "GENERATING", language: "python", question: null, endsAt: null, clockOffset: 0, chat: [],
  waitingForReply: false, hints: { used: 0, limit: 0 }, pendingRunId: null, lastRun: null, savedCode: null, error: null,
};

export type Action =
  | ServerMessage
  | { type: "chat_sent"; text: string }
  | { type: "run_requested" }
  | { type: "reply_timeout" }
  | { type: "show_error"; message: string | null };

export function reduce(state: InterviewState, action: Action): InterviewState {
  switch (action.type) {
    case "session_state":
      return {
        ...state, loaded: true, status: action.status, language: action.language, question: action.question,
        endsAt: action.endsAt, clockOffset: action.serverTime - Date.now(), chat: action.chat, hints: action.hints,
        pendingRunId: action.pendingRunId, lastRun: action.lastRun ?? state.lastRun, savedCode: action.code,
        waitingForReply: state.waitingForReply && action.chat.at(-1)?.role !== "interviewer",
      };
    case "question_ready":
      return { ...state, status: "ACTIVE", question: action.question, endsAt: action.endsAt };
    case "agent_message": {
      const { type: _, ...message } = action;
      if (state.chat.some((m) => m.messageId === message.messageId)) return state;
      return { ...state, chat: [...state.chat, message], waitingForReply: false };
    }
    case "run_queued":
      // A quick runner's result can beat this acknowledgement.
      return { ...state, pendingRunId: state.lastRun?.runId === action.runId ? null : action.runId };
    case "run_result": {
      const { type: _, ...run } = action;
      return { ...state, lastRun: run, pendingRunId: state.pendingRunId === run.runId ? null : state.pendingRunId };
    }
    case "hint_used":
      return { ...state, hints: { used: action.used, limit: action.limit } };
    case "session_ended":
      return { ...state, status: "ENDED" };
    case "chat_sent": {
      const message: ChatMessage = { messageId: crypto.randomUUID(), role: "candidate", text: action.text, createdAt: Date.now() };
      return { ...state, chat: [...state.chat, message], waitingForReply: true, error: null };
    }
    case "run_requested":
      return { ...state, pendingRunId: REQUESTED, error: null };
    case "reply_timeout":
      return { ...state, waitingForReply: false, error: "The interviewer is taking too long. Try sending your message again." };
    case "error":
      return {
        ...state, error: action.message,
        waitingForReply: action.action === "chat" ? false : state.waitingForReply,
        pendingRunId: action.action === "run" ? null : state.pendingRunId,
      };
    case "show_error":
      return { ...state, error: action.message };
    case "pong":
      return state;
  }
}

export const LANGUAGE_NAMES: Record<Language, string> = { python: "Python", java: "Java", cpp: "C++" };
export const FILE_NAMES: Record<Language, string> = { python: "main.py", java: "Main.java", cpp: "main.cpp" };

export const STARTER: Record<Language, string> = {
  python: "import sys\n\n\ndef main():\n    data = sys.stdin.read().split()\n    # Write your solution here\n\n\nmain()\n",
  java: "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner in = new Scanner(System.in);\n        // Write your solution here\n    }\n}\n",
  cpp: "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    // Write your solution here\n    return 0;\n}\n",
};

export function formatTime(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}
