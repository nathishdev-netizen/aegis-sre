import { useCallback, useEffect, useRef, useState } from "react";

// The Web Speech API is not in TypeScript's DOM library. Chrome and Safari expose
// it with a webkit prefix; Firefox does not support recognition at all.
type RecognitionResult = { isFinal: boolean; 0: { transcript: string } };
type RecognitionEvent = { resultIndex: number; results: ArrayLike<RecognitionResult> };
type Recognition = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: RecognitionEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};
type RecognitionConstructor = new () => Recognition;

const Recognizer = (window as unknown as { SpeechRecognition?: RecognitionConstructor; webkitSpeechRecognition?: RecognitionConstructor })
  .SpeechRecognition ?? (window as unknown as { webkitSpeechRecognition?: RecognitionConstructor }).webkitSpeechRecognition;

const recognitionErrors: Record<string, string> = {
  "not-allowed": "Microphone access is blocked. Allow it in the browser to talk to Aegis.",
  "service-not-allowed": "Voice input is not available in this browser.",
  "audio-capture": "No microphone was found.",
  network: "Voice input needs a network connection in this browser.",
};

/** Dictation into the composer. `onFinish` receives the final transcript when the speaker stops. */
export function useDictation({ onInterim, onFinish }: { onInterim: (text: string) => void; onFinish: (text: string) => void }) {
  const [listening, setListening] = useState(false);
  const [error, setError] = useState("");
  const recognition = useRef<Recognition | null>(null);
  const handlers = useRef({ onInterim, onFinish });
  handlers.current = { onInterim, onFinish };

  useEffect(() => () => recognition.current?.abort(), []);

  const start = useCallback(() => {
    if (!Recognizer || recognition.current) return;
    const session = new Recognizer();
    let transcript = "";
    session.lang = navigator.language || "en-US";
    session.interimResults = true;
    session.continuous = false;
    session.onresult = (event) => {
      let interim = "";
      transcript = "";
      for (let index = 0; index < event.results.length; index++) {
        const result = event.results[index];
        if (result.isFinal) transcript += result[0].transcript;
        else interim += result[0].transcript;
      }
      handlers.current.onInterim((transcript + interim).trimStart());
    };
    session.onerror = (event) => {
      if (event.error !== "aborted" && event.error !== "no-speech") {
        setError(recognitionErrors[event.error] || "Voice input stopped unexpectedly.");
      }
    };
    session.onend = () => {
      recognition.current = null;
      setListening(false);
      if (transcript.trim()) handlers.current.onFinish(transcript.trim());
    };
    setError("");
    recognition.current = session;
    try {
      session.start();
      setListening(true);
    } catch {
      recognition.current = null;
      setError("Voice input could not start.");
    }
  }, []);

  const stop = useCallback(() => recognition.current?.stop(), []);

  return { supported: Boolean(Recognizer), listening, error, start, stop, toggle: listening ? stop : start };
}

/** Reads replies aloud with the browser's speech synthesis. */
export function useSpeaker() {
  const supported = "speechSynthesis" in window;
  const [speaking, setSpeaking] = useState<string | null>(null);

  useEffect(() => () => { if (supported) window.speechSynthesis.cancel(); }, [supported]);

  const stop = useCallback(() => {
    if (supported) window.speechSynthesis.cancel();
    setSpeaking(null);
  }, [supported]);

  const speak = useCallback((id: string, text: string) => {
    if (!supported || !text.trim()) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = navigator.language || "en-US";
    utterance.onend = utterance.onerror = () => setSpeaking((current) => current === id ? null : current);
    setSpeaking(id);
    window.speechSynthesis.speak(utterance);
  }, [supported]);

  return { supported, speaking, speak, stop };
}
