import { PACE, speakPaced, Transcript, type VoiceEngine } from "./engine";

interface Recognition {
  continuous: boolean; interimResults: boolean; lang: string;
  onresult: (event: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void;
  onerror: (event: { error: string }) => void;
  onend: () => void;
  start(): void; stop(): void; abort(): void;
}

// Warmest first. The rest of the list on a Mac includes robots and joke voices.
const VOICES = ["Ava (Premium)", "Zoe (Premium)", "Ava (Enhanced)", "Samantha (Enhanced)", "Google US English", "Samantha"];

async function warmVoice(): Promise<SpeechSynthesisVoice | null> {
  if (!speechSynthesis.getVoices().length) { // Chrome loads them after the page
    await new Promise<void>((resolve) => {
      speechSynthesis.addEventListener("voiceschanged", () => resolve(), { once: true });
      setTimeout(resolve, 1000);
    });
  }
  const voices = speechSynthesis.getVoices();
  return VOICES.map((name) => voices.find((v) => v.name === name)).find(Boolean) ?? null;
}

/** For npm run dev only: the browser's own speech features, so voice can be tried without AWS. */
export const browserVoice: VoiceEngine = {
  listen(onText, onFail) {
    const { SpeechRecognition, webkitSpeechRecognition } = window as unknown as Record<string, (new () => Recognition) | undefined>;
    const Recognizer = SpeechRecognition ?? webkitSpeechRecognition;
    if (!Recognizer) return Promise.reject(new Error("This browser has no speech recognition. Try Chrome."));
    const recognizer = new Recognizer();
    Object.assign(recognizer, { continuous: true, interimResults: true, lang: "en-US" });
    const transcript = new Transcript();
    let stopped = false;
    let ended = () => {};
    recognizer.onresult = ({ resultIndex, results }) => {
      for (let i = resultIndex; i < results.length; i++) transcript.add(results[i][0].transcript, !results[i].isFinal);
      onText(transcript.text);
    };
    recognizer.onerror = ({ error }) => {
      if (stopped || error === "no-speech") return;
      stopped = true;
      onFail(Object.assign(new Error(error), { name: error === "not-allowed" ? "NotAllowedError" : "Error" }));
    };
    recognizer.onend = () => (stopped ? ended() : recognizer.start()); // Chrome stops by itself after a silence
    recognizer.start();
    return Promise.resolve({
      finish() {
        if (stopped) return Promise.resolve(transcript.text);
        stopped = true;
        return new Promise<string>((resolve) => {
          ended = () => resolve(transcript.text);
          recognizer.stop();
        });
      },
      cancel() {
        stopped = true;
        recognizer.abort();
      },
    });
  },

  async speak(text, signal) {
    const voice = await warmVoice();
    if (signal.aborted) return;
    await speakPaced(text, signal, async (sentence) => () => new Promise<void>((resolve, reject) => {
      const utterance = new SpeechSynthesisUtterance(sentence);
      Object.assign(utterance, { voice, lang: "en-US", rate: PACE });
      utterance.onend = () => resolve();
      utterance.onerror = ({ error }) =>
        error === "not-allowed" ? reject(new DOMException("Sound is blocked", "NotAllowedError")) : resolve();
      signal.addEventListener("abort", () => { speechSynthesis.cancel(); resolve(); }, { once: true });
      speechSynthesis.speak(utterance);
    }));
  },
};
