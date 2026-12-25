import { useState } from "react";

function pillLabel(ball) {
  if (ball.is_wicket) return "W";
  if (ball.extra_type === "wide") return `${ball.total_runs}Wd`;
  if (ball.extra_type === "noball") return `${ball.total_runs}Nb`;
  return String(ball.total_runs);
}

function pillStyle(ball) {
  if (ball.is_wicket) return "bg-rose-500 text-white border-rose-400";
  if (ball.runs_batter === 6) return "bg-emerald-500 text-slate-950 border-emerald-300";
  if (ball.runs_batter === 4) return "bg-sky-500 text-slate-950 border-sky-300";
  if (!ball.is_legal) return "bg-amber-500/20 text-amber-300 border-amber-500/40";
  return "bg-slate-800 text-slate-200 border-slate-700";
}

export default function Scoreboard({ match, balls, summaries }) {
  const [showCards, setShowCards] = useState(false);

  if (!match) {
    return (
      <div className="animate-pulse rounded-2xl border border-slate-800 bg-slate-900/80 p-5">
        <div className="h-4 w-32 rounded bg-slate-800" />
        <div className="mt-3 h-10 w-44 rounded bg-slate-800" />
        <div className="mt-4 flex gap-2">
          {[1, 2, 3, 4, 5, 6].map((n) => (
            <div key={n} className="h-7 w-7 rounded-full bg-slate-800" />
          ))}
        </div>
      </div>
    );
  }

  const active = match.current_innings === 1 ? match.innings_1 : match.innings_2;
  const other = match.current_innings === 1 ? match.innings_2 : match.innings_1;

  // Last 8 balls of the active innings for quick visual momentum
  const recentBalls = balls
    .filter((b) => b.innings === match.current_innings)
    .slice(-8);

  const runsNeeded =
    match.target !== null ? Math.max(match.target - match.innings_2.runs, 0) : null;
  const ballsLeft =
    match.target !== null
      ? Math.max(match.overs_per_innings * 6 - match.innings_2.legal_balls, 0)
      : null;

  return (
    <section
      aria-label="Live scoreboard"
      className="rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900 via-slate-900 to-slate-950 p-4 shadow-xl sm:p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
        <span className="font-medium uppercase tracking-wider text-emerald-400">
          {match.team_a} vs {match.team_b} · {match.overs_per_innings} Overs · Cycle #{match.cycle}
        </span>
        <span className="rounded-full bg-slate-800 px-2.5 py-0.5 font-medium text-slate-300">
          Innings {match.current_innings}
        </span>
      </div>

      {/* Main live score announced politely to screen readers */}
      <div className="mt-3 flex flex-wrap items-end justify-between gap-4" aria-live="polite">
        <div>
          <p className="text-sm font-medium text-slate-300">{active.batting_team}</p>
          <div className="mt-0.5 flex items-baseline gap-2.5 tabular-nums">
            <span className="text-4xl font-bold tracking-tight text-white sm:text-5xl">
              {active.runs}/{active.wickets}
            </span>
            <span className="text-lg font-medium text-slate-400">
              ({active.overs} / {match.overs_per_innings} ov)
            </span>
          </div>
        </div>

        <div className="flex gap-4 text-right tabular-nums">
          <div>
            <p className="text-[11px] uppercase tracking-wider text-slate-500">CRR</p>
            <p className="text-lg font-semibold text-emerald-400">
              {Number(active.run_rate).toFixed(2)}
            </p>
          </div>
          {match.target !== null && (
            <div>
              <p className="text-[11px] uppercase tracking-wider text-slate-500">Target</p>
              <p className="text-lg font-semibold text-amber-300">{match.target}</p>
            </div>
          )}
        </div>
      </div>

      {/* Chase equation or 1st innings summary strip */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-3 text-xs">
        {match.result ? (
          <p className="font-semibold text-emerald-400">{match.result}</p>
        ) : match.current_innings === 2 && match.target !== null ? (
          <p className="text-slate-300">
            <span className="font-semibold text-white">{active.batting_team}</span> need{" "}
            <span className="font-semibold text-amber-300">{runsNeeded}</span> off{" "}
            <span className="font-semibold text-white">{ballsLeft}</span> balls ·{" "}
            {other.batting_team}: {other.runs}/{other.wickets} ({other.overs})
          </p>
        ) : (
          <p className="text-slate-400">
            Top scorer:{" "}
            <span className="font-medium text-slate-200">
              {active.top_scorer
                ? `${active.top_scorer.name} (${active.top_scorer.runs} off ${active.top_scorer.balls})`
                : "—"}
            </span>
          </p>
        )}

        <button
          type="button"
          onClick={() => setShowCards((v) => !v)}
          className="text-xs font-medium text-emerald-400 hover:text-emerald-300 focus:outline-none focus:underline"
        >
          {showCards ? "Hide scorecard ▲" : "Full scorecard ▼"}
        </button>
      </div>

      {/* Recent deliveries strip */}
      <div className="mt-3 flex items-center gap-1.5 overflow-x-auto pb-0.5">
        <span className="mr-1 shrink-0 text-[11px] uppercase tracking-wider text-slate-500">
          Recent:
        </span>
        {recentBalls.length === 0 ? (
          <span className="text-xs text-slate-500">Waiting for first delivery...</span>
        ) : (
          recentBalls.map((b) => (
            <span
              key={b.seq}
              title={`Over ${b.over}.${b.ball_in_over} — ${b.batter} vs ${b.bowler}`}
              className={`inline-flex h-7 min-w-7 shrink-0 items-center justify-center rounded-full border px-1.5 text-xs font-bold tabular-nums ${pillStyle(
                b
              )}`}
            >
              {pillLabel(b)}
            </span>
          ))
        )}
      </div>

      {/* G2: AI Innings Summary Highlights */}
      {summaries.length > 0 && (
        <div className="mt-3 rounded-xl border border-emerald-500/25 bg-emerald-500/5 p-3">
          {summaries.map((s) => (
            <div key={`${s.cycle}-${s.innings}`} className="not-first:mt-2">
              <p className="text-xs font-semibold text-emerald-300">
                AI Innings {s.innings} Summary · {s.batting_team} {s.score}
              </p>
              <ul className="mt-1 space-y-1 text-xs text-slate-300">
                {s.highlights.map((h, i) => (
                  <li key={i} className="flex gap-1.5">
                    <span className="text-emerald-400">•</span>
                    <span>{h}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}

      {/* Expandable Batting & Bowling Cards */}
      {showCards && (
        <div className="mt-4 grid gap-4 border-t border-slate-800 pt-4 sm:grid-cols-2">
          <div>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              {active.batting_team} Batting
            </h3>
            {active.batting_card.length === 0 ? (
              <p className="text-xs text-slate-500">No batting data yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs tabular-nums">
                  <thead className="border-b border-slate-800 text-slate-500">
                    <tr>
                      <th className="py-1 pr-2 font-medium">Batter</th>
                      <th className="py-1 px-1.5 text-right font-medium">R</th>
                      <th className="py-1 px-1.5 text-right font-medium">B</th>
                      <th className="py-1 px-1.5 text-right font-medium">4s</th>
                      <th className="py-1 px-1.5 text-right font-medium">6s</th>
                      <th className="py-1 pl-1.5 text-right font-medium">SR</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {active.batting_card.map((b) => (
                      <tr key={b.name}>
                        <td className="py-1.5 pr-2 font-medium text-slate-200">
                          {b.name}
                          {!b.out && <span className="text-emerald-400">*</span>}
                          {b.out && (
                            <span className="ml-1 text-[10px] text-rose-400">
                              ({b.wicket_type})
                            </span>
                          )}
                        </td>
                        <td className="py-1.5 px-1.5 text-right font-semibold text-white">
                          {b.runs}
                        </td>
                        <td className="py-1.5 px-1.5 text-right text-slate-400">{b.balls}</td>
                        <td className="py-1.5 px-1.5 text-right text-slate-400">{b.fours}</td>
                        <td className="py-1.5 px-1.5 text-right text-slate-400">{b.sixes}</td>
                        <td className="py-1.5 pl-1.5 text-right text-slate-400">
                          {b.strike_rate}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              {active.bowling_team} Bowling
            </h3>
            {active.bowling_card.length === 0 ? (
              <p className="text-xs text-slate-500">No bowling data yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs tabular-nums">
                  <thead className="border-b border-slate-800 text-slate-500">
                    <tr>
                      <th className="py-1 pr-2 font-medium">Bowler</th>
                      <th className="py-1 px-1.5 text-right font-medium">O</th>
                      <th className="py-1 px-1.5 text-right font-medium">R</th>
                      <th className="py-1 px-1.5 text-right font-medium">W</th>
                      <th className="py-1 pl-1.5 text-right font-medium">Econ</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {active.bowling_card.map((bw) => (
                      <tr key={bw.name}>
                        <td className="py-1.5 pr-2 font-medium text-slate-200">{bw.name}</td>
                        <td className="py-1.5 px-1.5 text-right text-slate-400">{bw.overs}</td>
                        <td className="py-1.5 px-1.5 text-right text-slate-300">
                          {bw.runs_conceded}
                        </td>
                        <td className="py-1.5 px-1.5 text-right font-semibold text-emerald-400">
                          {bw.wickets}
                        </td>
                        <td className="py-1.5 pl-1.5 text-right text-slate-400">
                          {bw.economy}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}