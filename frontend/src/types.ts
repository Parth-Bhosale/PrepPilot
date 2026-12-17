// TypeScript copy of contracts/api.md. Change both together.
export type Language = "python" | "java" | "cpp";
export type Difficulty = "easy" | "medium" | "hard";
export type SessionStatus = "GENERATING" | "ACTIVE" | "ENDED";

export interface SessionSetup { topic: string; difficulty: Difficulty; language: Language; durationMinutes: number }

export interface Question {
  questionId: string; title: string; statement: string; topic?: string; difficulty?: Difficulty;
  constraints?: string[];
  examples?: { input: string; output: string; explanation?: string }[];
  starterCode?: Partial<Record<Language, string>>;
}
export interface ChatMessage {
  messageId: string; role: "candidate" | "interviewer"; text: string; createdAt: number;
  final?: boolean; // the goodbye: the page ends the interview after it
}
export interface TestResult {
  id: string; hidden: boolean; status: "PASS" | "FAIL" | "TIMEOUT" | "ERROR";
  category?: string; runtimeMs?: number; memoryKb?: number;
  input?: string; expected?: string; actual?: string; stderr?: string;
}
export interface RunResult {
  runId: string; status: "COMPLETE" | "FAILED"; source: "candidate" | "agent" | "final"; tests: TestResult[]; compileError?: string;
}

type Code = { language: Language; code: string; clientTime: number };
export type ClientMessage =
  | ({ action: "chat"; text: string } & Code)
  | ({ action: "code_snapshot" } & Code)
  | ({ action: "run"; testSet: "visible" | "all" } & Code)
  | { action: "sync" }
  | { action: "ping" };

export type ServerMessage =
  | { type: "question_ready"; question: Question; endsAt: number }
  | ({ type: "agent_message" } & ChatMessage)
  | { type: "run_queued"; runId: string }
  | ({ type: "run_result" } & RunResult)
  | { type: "hint_used"; used: number; limit: number; level: string }
  | { type: "session_ended"; reason: string }
  | {
      type: "session_state"; serverTime: number; status: SessionStatus; language: Language; endsAt: number | null;
      question: Question | null; chat: ChatMessage[]; code: string | null; hints: { used: number; limit: number };
      pendingRunId: string | null; lastRun: RunResult | null;
    }
  | { type: "error"; action: string | null; code: string; message: string }
  | { type: "pong" };

export type Report =
  | { status: "SCORING" }
  | {
      status: "READY"; language: Language; question: Question; overall: number; summary: string;
      scores: { correctness: number; efficiency: number; hintUsage: number; codeQuality: number; communication: number };
      strengths: string[]; improvements: string[]; startedAt: number;
      snapshots: { at: number; code: string }[]; chat: ChatMessage[];
    };
