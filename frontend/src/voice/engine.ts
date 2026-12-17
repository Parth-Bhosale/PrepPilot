import type { ChatMessage } from "../types";

/** Speech in and out. aws.ts is the deployed one, browser.ts is for the mock server. */
export interface VoiceEngine {
  /** Starts the microphone. `onText` gets everything heard so far; `onFail` is called if listening breaks off. */
  listen(onText: (text: string) => void, onFail: (error: Error) => void): Promise<Listening>;
  /** Resolves when the text has been spoken, or right after `signal` aborts. */
  speak(text: string, signal: AbortSignal): Promise<void>;
}

export interface Listening {
  /** Stops the microphone and waits for the last words. */
  finish(): Promise<string>;
  cancel(): void;
}

const MAX_SPOKEN = 2900; // Polly takes 3000 characters a request

/** Chat text as it should sound: no code marks, and O(n^2) as "O of n squared". */
export function speakable(text: string): string {
  return text
    .replace(/`/g, "")
    .replace(/\bO\(([^()]*(?:\([^()]*\)[^()]*)*)\)/g, "O of $1")
    .replace(/\s*(?:\^2\b|²)/g, " squared")
    .replace(/\s*(?:\^3\b|³)/g, " cubed")
    .replace(/\s*[—–]\s*/g, ", ") // a short breath
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, MAX_SPOKEN);
}

/** A little slower than the voices' default, which sounds like reading. */
export const PACE = 0.92;

/** Sentences with the silence a person leaves after each: longest after a question, so it can sink in. */
export function phrases(text: string): { text: string; pause: number }[] {
  return speakable(text).split(/(?<=[.!?]["”')]?)\s+(?=["“'(]?[A-Z])/).filter(Boolean).map((sentence) => ({
    text: sentence,
    pause: /\?\W*$/.test(sentence) ? 650 : /!\W*$/.test(sentence) ? 350 : 500,
  }));
}

/** Speaks sentence by sentence. `prepare` runs one sentence ahead and returns what plays it. */
export async function speakPaced(text: string, signal: AbortSignal, prepare: (sentence: string) => Promise<() => Promise<void>>) {
  const queue = phrases(text);
  const ready = (i: number) => {
    const sound = i < queue.length ? prepare(queue[i].text) : null;
    sound?.catch(() => {}); // reported when its turn comes
    return sound;
  };
  let upcoming = ready(0);
  for (let i = 0; upcoming && !signal.aborted; i++) {
    const play = await upcoming;
    if (signal.aborted) return;
    upcoming = ready(i + 1);
    await play();
    if (upcoming && !signal.aborted) await new Promise((resolve) => setTimeout(resolve, queue[i].pause));
  }
}

/** The reply to read out, if the newest message is one that has not been handled yet. */
export function nextToSpeak(messages: ChatMessage[], handled: string | null): ChatMessage | null {
  const last = messages.at(-1);
  return last?.role === "interviewer" && last.messageId !== handled ? last : null;
}

/** Puts streamed results together. A partial result is replaced by later ones until it is final. */
export class Transcript {
  private final: string[] = [];
  private partial = "";

  add(text: string, isPartial: boolean) {
    if (isPartial) this.partial = text;
    else {
      this.final.push(text);
      this.partial = "";
    }
  }

  get text(): string {
    return [...this.final, this.partial].map((part) => part.trim()).filter(Boolean).join(" ");
  }
}

/** Audio recorded before the connection is ready waits here, so the first words are not lost. */
export class AudioQueue implements AsyncIterable<Uint8Array> {
  private chunks: Uint8Array[] = [];
  private closed = false;
  private wake = () => {};

  push(chunk: Uint8Array) {
    if (!this.closed) this.chunks.push(chunk);
    this.wake();
  }

  close() {
    this.closed = true;
    this.wake();
  }

  async *[Symbol.asyncIterator]() {
    while (true) {
      const chunk = this.chunks.shift();
      if (chunk) yield chunk;
      else if (this.closed) return;
      else await new Promise<void>((resolve) => { this.wake = resolve; });
    }
  }
}
