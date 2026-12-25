import { useEffect, useRef, useState } from "react";
import { apiFetch } from "../api";

export default function ChatPanel({ matchId, messages, token, user, onOpenAuth }) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const bottomRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length]);

  async function handleSend(e) {
    e.preventDefault();
    const trimmed = text.trim();
    if (!trimmed) return;

    if (!token) {
      onOpenAuth();
      return;
    }

    setSending(true);
    setError("");
    try {
      await apiFetch(`/api/matches/${matchId}/chat`, {
        method: "POST",
        token,
        body: { text: trimmed },
      });
      setText("");
    } catch (err) {
      if (err.status === 422) {
        setError(`Blocked by AI moderation: ${err.message}`);
      } else if (err.status === 429) {
        setError("Slow down — max 5 messages per 10 seconds.");
      } else {
        setError(err.message || "Could not send message");
      }
    } finally {
      setSending(false);
    }
  }

  return (
    <section
      aria-label="Live fan chat"
      className="flex h-[460px] flex-col rounded-2xl border border-slate-800 bg-slate-900/80"
    >
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <h2 className="text-sm font-semibold text-white">Fan Chat</h2>
        <span className="text-[11px] text-slate-400">AI-moderated · 5 msgs / 10s</span>
      </div>

      <div className="flex-1 space-y-2.5 overflow-y-auto p-4">
        {messages.length === 0 ? (
          <p className="py-10 text-center text-xs text-slate-500">
            No messages yet. Start the stadium buzz!
          </p>
        ) : (
          messages.map((m) => {
            const isMine = user && m.user_id === user.id;
            return (
              <div
                key={m.id}
                className={`flex flex-col ${isMine ? "items-end" : "items-start"}`}
              >
                <span className="mb-0.5 text-[11px] text-slate-400">
                  {m.user_name}
                </span>
                <div
                  className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm ${
                    isMine
                      ? "bg-emerald-500 text-slate-950 font-medium"
                      : "bg-slate-800 text-slate-100"
                  }`}
                >
                  {m.text}
                </div>
              </div>
            );
          })
        )}
        <div ref={bottomRef} />
      </div>

      {error && (
        <p
          role="alert"
          className="mx-3 mb-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300"
        >
          {error}
        </p>
      )}

      <form onSubmit={handleSend} className="flex gap-2 border-t border-slate-800 p-3">
        <input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={500}
          placeholder={user ? "Say something about the match..." : "Log in to join chat..."}
          aria-label="Chat message"
          className="min-w-0 flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-emerald-400 focus:outline-none"
        />
        <button
          type="submit"
          disabled={sending}
          className="shrink-0 rounded-xl bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50"
        >
          {sending ? "..." : "Send"}
        </button>
      </form>
    </section>
  );
}