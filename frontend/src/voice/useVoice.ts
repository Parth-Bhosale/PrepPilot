import { useCallback, useEffect, useRef, useState } from "react";
import { cognito, identityPoolId, mockAuth } from "../config";
import type { ChatMessage } from "../types";
import { nextToSpeak, type Listening, type VoiceEngine } from "./engine";

const ALOUD_KEY = "read-aloud";

/** False when the stack was deployed without voice: the page then shows no voice controls. */
export const voiceAvailable = mockAuth || identityPoolId !== null;

let engine: Promise<VoiceEngine> | null = null;
function loadEngine(): Promise<VoiceEngine> {
  // Loaded on first use, so the AWS clients do not slow down the page.
  engine ??= (import.meta.env.DEV && mockAuth
    ? import("./browser").then((m) => m.browserVoice)
    : import("./aws").then((m) => m.awsVoice(cognito!.userPoolId, identityPoolId!))
  ).catch((error) => {
    engine = null; // try again next time
    throw error;
  });
  return engine;
}

function explain(error: Error): string {
  if (error.name === "NotAllowedError") return "The microphone is blocked. Allow it in your browser's site settings, or type instead.";
  if (error.name === "NotFoundError") return "No microphone was found. You can type instead.";
  return "Voice input stopped working. Try again, or type instead.";
}

/** After a refresh, browsers refuse sound until the page is used. Never resolves if `signal` aborts first. */
function firstGesture(signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    for (const type of ["click", "keydown"]) addEventListener(type, () => resolve(), { once: true, capture: true, signal });
  });
}

export type Phase = "idle" | "starting" | "listening" | "finishing";

export function useVoice(messages: ChatMessage[]) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [heard, setHeard] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [speaking, setSpeaking] = useState(false);
  const [aloud, setAloudState] = useState(() => voiceAvailable && localStorage.getItem(ALOUD_KEY) !== "off");
  const listening = useRef<Listening | null>(null);
  const attempt = useRef(0); // so a microphone that opens after it was cancelled is closed again
  const speech = useRef<AbortController | null>(null);
  // After a refresh the old chat is not read out again, only a greeting nobody has answered yet.
  const handled = useRef(messages.length > 1 ? messages.at(-1)!.messageId : null);

  const hush = useCallback(() => speech.current?.abort(), []);

  const cancel = useCallback(() => {
    attempt.current++;
    listening.current?.cancel();
    listening.current = null;
    setPhase("idle");
  }, []);

  useEffect(() => {
    const before = handled.current;
    return () => {
      hush();
      cancel();
      handled.current = before; // StrictMode mounts twice in development, and the greeting should still be heard
    };
  }, [hush, cancel]);

  const start = useCallback(async () => {
    hush(); // the candidate may interrupt, and the microphone should not hear the reply
    const mine = ++attempt.current;
    setPhase("starting");
    setHeard("");
    setError(null);
    const fail = (e: Error) => {
      if (mine !== attempt.current) return;
      console.warn("voice input failed:", e.name);
      setError(explain(e)); // once listening, the chat panel reacts by finishing, which keeps the words so far
      if (!listening.current) cancel();
    };
    try {
      const opened = await (await loadEngine()).listen((text) => mine === attempt.current && setHeard(text), fail);
      if (mine !== attempt.current) return opened.cancel();
      listening.current = opened;
      setPhase("listening");
    } catch (e) {
      fail(e as Error);
    }
  }, [cancel, hush]);

  /** Returns what was said, or null if it was cancelled meanwhile. */
  const finish = useCallback(async (): Promise<string | null> => {
    const current = listening.current;
    if (!current) return null;
    const mine = attempt.current;
    listening.current = null;
    setPhase("finishing");
    const text = await current.finish();
    if (mine !== attempt.current) return null;
    setPhase("idle");
    return text;
  }, []);

  useEffect(() => {
    const message = nextToSpeak(messages, handled.current);
    if (!message) return;
    handled.current = message.messageId;
    if (!aloud || listening.current) return;
    hush();
    const abort = new AbortController();
    speech.current = abort;
    const speak = async () => {
      setSpeaking(true);
      try {
        const voice = await loadEngine();
        if (!abort.signal.aborted) await voice.speak(message.text, abort.signal);
      } catch (e) {
        if (abort.signal.aborted) return;
        if ((e as Error).name === "NotAllowedError") void firstGesture(abort.signal).then(speak);
        else console.warn("reply not spoken:", (e as Error).name); // it is on screen anyway
      } finally {
        if (speech.current === abort) setSpeaking(false);
      }
    };
    void speak();
  }, [messages, aloud, hush]);

  const setAloud = useCallback((on: boolean) => {
    localStorage.setItem(ALOUD_KEY, on ? "on" : "off");
    setAloudState(on);
    if (!on) hush();
  }, [hush]);

  return { phase, heard, error, speaking, aloud, setAloud, start, finish, cancel, hush };
}
