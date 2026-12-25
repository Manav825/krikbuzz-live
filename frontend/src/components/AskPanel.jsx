import { useRef, useState } from "react";
import { apiFetch } from "../api";

const SAMPLE_QUESTIONS = [
  "Who is the top scorer?",
  "Who is the best bowler so far?",
  "What is the current run rate?",
  "What is the weather at the stadium?",
];

export default function AskPanel({ matchId }) {
  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState([]); // [{ q, a }]
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [listening, setListening] = useState(false);
  const [speakAnswers, setSpeakAnswers] = useState(false);
  const recognitionRef = useRef(null);

  const SpeechRecognition =
    typeof window !== "undefined"
      ? window.SpeechRecognition || window.webkitSpeechRecognition
      : null;

  async function askQuestion(rawQ) {
    const q = rawQ.trim();
    if (!q) return;

    setLoading(true);
    setError("");
    try {
      const data = await apiFetch(`/api/matches/${matchId}/ask`, {
        method: "POST",
        body: { question: q },
      });
      const answer = data.answer || "No answer returned.";
      setHistory((prev) => [{ q, a: answer }, ...prev].slice(0, 12));
      setQuestion("");

      if (speakAnswers && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(new SpeechSynthesisUtterance(answer));
      }
    } catch (err) {
      setError(err.message || "Failed to query match data");
    } finally {
      setLoading(false);
    }
  }

  function handleSubmit(e) {
    e.preventDefault();
    askQuestion(question);
  }

  function toggleVoice() {
    if (!SpeechRecognition) {
      setError("Voice input is supported in Chrome / Edge browsers.");
      return;
    }

    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }

    setError("");
    const rec = new SpeechRecognition();
    rec.lang = "en-IN";
    rec.interimResults = false;
    rec.maxAlternatives = 1;

    rec.onstart = () => setListening(true);
    rec.onend = () => setListening(false);
    rec.onerror = (ev) => {
      setListening(false);
      setError(`Voice capture error: ${ev.error}`);
    };
    rec.onresult = (ev) => {
      const transcript = ev.results?.[0]?.[0]?.transcript || "";
      if (transcript) {
        setQuestion(transcript);
        askQuestion(transcript);
      }
    };

    recognitionRef.current = rec;
    rec.start();
  }

  return (
    <section
      aria-label="Ask the match AI assistant"
      className="rounded-2xl border border-slate-800 bg-slate-900/80 p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-white">Ask the Match</h2>
          <p className="text-[11px] text-slate-400">
            Strictly grounded in recorded ball data — never invents stats
          </p>
        </div>
        <label className="flex cursor-pointer items-center gap-1.5 text-xs text-slate-300">
          <input
            type="checkbox"
            checked={speakAnswers}
            onChange={(e) => setSpeakAnswers(e.target.checked)}
            className="accent-emerald-500"
          />
          Read aloud
        </label>
      </div>

      {/* Quick sample chips */}
      <div className="mt-3 flex flex-wrap gap-1.5">
        {SAMPLE_QUESTIONS.map((q) => (
          <button
            key={q}
            type="button"
            disabled={loading}
            onClick={() => askQuestion(q)}
            className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-300 transition hover:border-emerald-400 hover:text-white disabled:opacity-50"
          >
            {q}
          </button>
        ))}
      </div>

      {/* Input + Voice Mic Button */}
      <form onSubmit={handleSubmit} className="mt-3 flex gap-2">
        <input
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about top scorer, run rate, overs..."
          aria-label="Ask a question about the match"
          className="min-w-0 flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-emerald-400 focus:outline-none"
        />
        <button
          type="button"
          onClick={toggleVoice}
          aria-label={listening ? "Stop voice input" : "Ask by voice"}
          title="Voice Ask the Match"
          className={`shrink-0 rounded-xl border px-3 py-2 text-sm font-medium transition ${
            listening
              ? "animate-pulse border-rose-400 bg-rose-500 text-white"
              : "border-slate-700 bg-slate-950 text-slate-200 hover:border-emerald-400"
          }`}
        >
          {listening ? "● Listening" : "🎤 Voice"}
        </button>
        <button
          type="submit"
          disabled={loading}
          className="shrink-0 rounded-xl bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
        >
          {loading ? "..." : "Ask"}
        </button>
      </form>

      {error && (
        <p role="alert" className="mt-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
          {error}
        </p>
      )}

      {/* Q&A History */}
      <div className="mt-4 space-y-2.5">
        {history.length === 0 ? (
          <p className="rounded-xl border border-dashed border-slate-800 p-5 text-center text-xs text-slate-500">
            Try typing, tapping a chip, or clicking 🎤 Voice to query live match stats.
          </p>
        ) : (
          history.map((item, idx) => (
            <div
              key={idx}
              className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-sm"
            >
              <p className="text-xs font-medium text-emerald-400">Q: {item.q}</p>
              <p className="mt-1 text-slate-200">{item.a}</p>
            </div>
          ))
        )}
      </div>
    </section>
  );
}