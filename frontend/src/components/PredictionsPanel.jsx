import { useMemo, useState } from "react";
import { apiFetch } from "../api";

const BUCKETS = [
  { id: "0-5", label: "0–5 runs", hint: "Tight over" },
  { id: "6-10", label: "6–10 runs", hint: "Steady" },
  { id: "11+", label: "11+ runs", hint: "Big over" },
];

export default function PredictionsPanel({
  matchId,
  match,
  balls,
  token,
  user,
  myPredictions,
  leaderboard,
  onOpenAuth,
  onPredictionSaved,
}) {
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState(null); // { type: 'ok' | 'err', text }

  // Find the next unlocked over (locks the instant its 1st ball is bowled)
  const targetOver = useMemo(() => {
    if (!match || match.status === "completed") return null;

    const candidates = [];
    for (let inn = match.current_innings; inn <= 2; inn++) {
      for (let ov = 1; ov <= match.overs_per_innings; ov++) {
        const started = balls.some((b) => b.innings === inn && b.over >= ov);
        if (!started) {
          candidates.push({ innings: inn, over: ov });
        }
      }
    }
    return candidates[0] || null;
  }, [match, balls]);

  const existingPick = useMemo(() => {
    if (!targetOver) return null;
    return (
      myPredictions.find(
        (p) => p.innings === targetOver.innings && p.over === targetOver.over
      ) || null
    );
  }, [myPredictions, targetOver]);

  async function submitBucket(bucket) {
    if (!token) {
      onOpenAuth();
      return;
    }
    if (!targetOver) return;

    setSubmitting(true);
    setFeedback(null);
    try {
      await apiFetch(`/api/matches/${matchId}/predictions`, {
        method: "POST",
        token,
        body: {
          innings: targetOver.innings,
          over: targetOver.over,
          bucket,
        },
      });
      setFeedback({
        type: "ok",
        text: `Locked in ${bucket} runs for Innings ${targetOver.innings}, Over ${targetOver.over}!`,
      });
      await onPredictionSaved();
    } catch (err) {
      setFeedback({ type: "err", text: err.message });
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="space-y-4">
      {/* Prediction Card */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-white">Predict the Next Over</h2>
          <span className="text-[11px] text-slate-400">10 pts exact · 3 pts adjacent</span>
        </div>

        {!targetOver ? (
          <p className="mt-3 rounded-xl bg-slate-950/70 p-3 text-xs text-slate-400">
            All overs in this cycle are underway or finished. The next cycle opens automatically in a few seconds.
          </p>
        ) : (
          <>
            <p className="mt-2 text-xs text-slate-300">
              How many runs in{" "}
              <span className="font-semibold text-emerald-400">
                Innings {targetOver.innings}, Over {targetOver.over}
              </span>
              ? Locks as soon as the first ball is bowled.
            </p>

            {existingPick ? (
              <div className="mt-3 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-200">
                Your pick for Inn {targetOver.innings}, Over {targetOver.over}:{" "}
                <span className="font-bold text-white">{existingPick.bucket} runs</span>
                {existingPick.points !== null
                  ? ` — Scored ${existingPick.points} pts`
                  : " — Waiting for over to finish"}
              </div>
            ) : (
              <div className="mt-3 grid grid-cols-3 gap-2">
                {BUCKETS.map((b) => (
                  <button
                    key={b.id}
                    type="button"
                    disabled={submitting}
                    onClick={() => submitBucket(b.id)}
                    className="rounded-xl border border-slate-700 bg-slate-950 px-2 py-3 text-center transition hover:border-emerald-400 hover:bg-emerald-500/10 focus:outline-none focus:ring-2 focus:ring-emerald-400 disabled:opacity-50"
                  >
                    <p className="text-sm font-bold text-white">{b.label}</p>
                    <p className="mt-0.5 text-[11px] text-slate-400">{b.hint}</p>
                  </button>
                ))}
              </div>
            )}

            {!user && (
              <p className="mt-2.5 text-xs text-slate-400">
                <button
                  type="button"
                  onClick={onOpenAuth}
                  className="font-medium text-emerald-400 underline"
                >
                  Log in or sign up
                </button>{" "}
                to lock in your over prediction.
              </p>
            )}
          </>
        )}

        {feedback && (
          <p
            role="status"
            className={`mt-3 rounded-xl px-3 py-2 text-xs ${
              feedback.type === "ok"
                ? "border border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                : "border border-rose-500/30 bg-rose-500/10 text-rose-300"
            }`}
          >
            {feedback.text}
          </p>
        )}

        {/* User's cycle picks */}
        {myPredictions.length > 0 && (
          <div className="mt-4 border-t border-slate-800 pt-3">
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              Your Picks This Cycle
            </h3>
            <div className="flex flex-wrap gap-2">
              {myPredictions.map((p) => (
                <span
                  key={p.id}
                  className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 tabular-nums"
                >
                  Inn {p.innings} Ov {p.over}: <strong>{p.bucket}</strong>{" "}
                  {p.points === null ? (
                    <span className="text-amber-300">(pending)</span>
                  ) : (
                    <span className="text-emerald-400">(+{p.points} pts)</span>
                  )}
                </span>
              ))}
            </div>
          </div>
        )}
      </section>

      {/* Live Leaderboard */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-white">Live Leaderboard</h2>
          <span className="text-[11px] text-slate-400">Updates after every over</span>
        </div>

        {leaderboard.length === 0 ? (
          <p className="rounded-xl border border-dashed border-slate-800 p-5 text-center text-xs text-slate-500">
            No scored predictions yet. Be the first fan on the board!
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs tabular-nums">
              <thead className="border-b border-slate-800 text-slate-500">
                <tr>
                  <th className="py-1.5 pr-2 font-medium">#</th>
                  <th className="py-1.5 pr-2 font-medium">Fan</th>
                  <th className="py-1.5 px-2 text-right font-medium">Exact</th>
                  <th className="py-1.5 pl-2 text-right font-medium">Pts</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {leaderboard.map((row) => {
                  const isMe = user && row.user_id === user.id;
                  return (
                    <tr
                      key={row.user_id}
                      className={isMe ? "bg-emerald-500/10 text-emerald-200" : ""}
                    >
                      <td className="py-2 pr-2 font-semibold text-slate-400">
                        {row.rank}
                      </td>
                      <td className="py-2 pr-2 font-medium text-white">
                        {row.name} {isMe && <span className="text-emerald-400">(you)</span>}
                      </td>
                      <td className="py-2 px-2 text-right text-slate-400">
                        {row.exact_hits}/{row.predictions}
                      </td>
                      <td className="py-2 pl-2 text-right font-bold text-emerald-400">
                        {row.points}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}