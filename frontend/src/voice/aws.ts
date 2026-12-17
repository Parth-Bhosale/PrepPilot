import { PollyClient, SynthesizeSpeechCommand } from "@aws-sdk/client-polly";
import { StartStreamTranscriptionCommand, TranscribeStreamingClient } from "@aws-sdk/client-transcribe-streaming";
import { fromCognitoIdentityPool } from "@aws-sdk/credential-provider-cognito-identity";
import { getToken } from "../auth";
import { AudioQueue, PACE, speakPaced, Transcript, type VoiceEngine } from "./engine";
import workletUrl from "./pcm-worklet.js?url&no-inline";

const MAX_RATE = 48_000; // the most Transcribe takes
const LAST_WORDS_WITHIN = 5000;
const FLUSH_WITHIN = 500;

/** The browser calls Transcribe and Polly itself, with short-lived credentials for the signed-in user. */
export function awsVoice(userPoolId: string, identityPoolId: string): VoiceEngine {
  const region = userPoolId.split("_")[0];
  const credentials = fromCognitoIdentityPool({
    identityPoolId,
    clientConfig: { region },
    logins: { [`cognito-idp.${region}.amazonaws.com/${userPoolId}`]: getToken },
  });
  const transcribe = new TranscribeStreamingClient({ region, credentials });
  const polly = new PollyClient({ region, credentials });

  return {
    async listen(onText, onFail) {
      const microphone = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      const context = new AudioContext();
      const queue = new AudioQueue();
      const abort = new AbortController();
      const release = () => {
        queue.close();
        microphone.getTracks().forEach((track) => track.stop());
        if (context.state !== "closed") void context.close();
      };

      const step = Math.ceil(context.sampleRate / MAX_RATE);
      let recorder: AudioWorkletNode;
      let flushed = () => {};
      try {
        await context.audioWorklet.addModule(workletUrl);
        recorder = new AudioWorkletNode(context, "pcm", { processorOptions: { step } });
        recorder.port.onmessage = ({ data }: MessageEvent<Int16Array | null>) =>
          data ? queue.push(new Uint8Array(data.buffer)) : flushed();
        context.createMediaStreamSource(microphone).connect(recorder).connect(context.destination); // writes no sound
      } catch (error) {
        release();
        throw error;
      }

      const transcript = new Transcript();
      let finishing = false;
      let end = () => {};
      const over = new Promise<void>((resolve) => { end = resolve; });
      const heard = (async () => {
        const { TranscriptResultStream } = await transcribe.send(new StartStreamTranscriptionCommand({
          LanguageCode: "en-US",
          MediaEncoding: "pcm",
          MediaSampleRateHertz: Math.round(context.sampleRate / step),
          AudioStream: (async function* () {
            for await (const AudioChunk of queue) yield { AudioEvent: { AudioChunk } };
            // An empty chunk asks Transcribe for its last results. The SDK closes the connection as soon as this
            // generator returns, so it waits until they are in.
            yield { AudioEvent: { AudioChunk: new Uint8Array(0) } };
            await over;
          })(),
        }), { abortSignal: abort.signal });
        for await (const { TranscriptEvent } of TranscriptResultStream ?? []) {
          for (const result of TranscriptEvent?.Transcript?.Results ?? []) {
            transcript.add(result.Alternatives?.[0]?.Transcript ?? "", result.IsPartial ?? false);
          }
          onText(transcript.text);
        }
        if (!finishing) throw new Error("Transcribe ended the stream");
      })().catch((error: Error) => {
        if (abort.signal.aborted) return;
        release();
        if (!finishing) onFail(error); // what was heard so far is kept
      }).finally(() => end());

      return {
        async finish() {
          finishing = true;
          if (context.state === "running") {
            await within(FLUSH_WITHIN, new Promise<void>((resolve) => {
              flushed = resolve;
              recorder.port.postMessage("flush");
            }));
          }
          release();
          await within(LAST_WORDS_WITHIN, heard);
          abort.abort();
          end();
          return transcript.text;
        },
        cancel() {
          abort.abort();
          release();
          end();
        },
      };
    },

    speak(text, signal) {
      return speakPaced(text, signal, async (sentence) => {
        const { AudioStream } = await polly.send(new SynthesizeSpeechCommand({
          Engine: "generative", VoiceId: "Ruth", OutputFormat: "mp3", Text: sentence,
        }), { abortSignal: signal });
        const bytes = await AudioStream!.transformToByteArray();
        return () => play(new Blob([bytes as Uint8Array<ArrayBuffer>], { type: "audio/mpeg" }), signal);
      });
    },
  };
}

function within(ms: number, work: Promise<void>): Promise<void> {
  return Promise.race([work, new Promise<void>((resolve) => setTimeout(resolve, ms))]);
}

async function play(sound: Blob, signal: AbortSignal) {
  const url = URL.createObjectURL(sound);
  const audio = new Audio(url);
  audio.playbackRate = PACE; // the pitch stays the same
  try {
    await new Promise<void>((resolve, reject) => {
      signal.addEventListener("abort", () => { audio.pause(); resolve(); }, { once: true });
      audio.onended = () => resolve();
      audio.onerror = () => reject(new Error("The reply could not be played."));
      audio.play().catch(reject);
    });
  } finally {
    URL.revokeObjectURL(url);
  }
}
