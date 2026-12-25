import { useState } from "react";

const INITIAL_VISIBLE = 5;

function badgeInfo(ball) {
  if (ball.is_wicket) return { label: "W", cls: "bg-rose-500 text-white" };
  if (ball.runs_batter === 6) return { label: "6", cls: "bg-emerald-500 text-slate-950" };
  if (ball.runs_batter === 4) return { label: "4", cls: "bg-sky-500 text-slate-950" };
  if (ball.extra_type === "wide") return { label: "WD", cls: "bg-amber-500/20 text-amber-300" };
  if (ball.extra_type === "noball") return { label: "NB", cls: "bg-amber-500/20 text-amber-300" };
  return { label: String(ball.total_runs), cls: "bg-slate-800 text-slate-200" };
}

export default function BallFeed({ balls, loading }) {
  const [expanded, setExpanded] = useState(false);

  if (loading && balls.length === 0) {
    return (
      <div className="space-y-2.5">
        {[1, 2, 3, 4].map((n) => (
          <div key={n} className="h-20 animate-pulse rounded-2xl border border-slate-800 bg-slate-900/70" />
        ))}
      </div>
    );
  }

  if (balls.length === 0) {
    return (
      <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/50 p-8 text-center">
        <p className="text-sm font-medium text-slate-300">Waiting for the next delivery...</p>
        <p className="mt-1 text-xs text-slate-500">
          Balls stream in live every ~3 seconds with AI commentary right after.
        </p>
      </div>
    );
  }

  const reversed = [...balls].reverse();
  const hasMore = reversed.length > INITIAL_VISIBLE;
  const visibleBalls = expanded ? reversed : reversed.slice(0, INITIAL_VISIBLE);
  const hiddenCount = reversed.length - INITIAL_VISIBLE;

  return (
    <div className="space-y-2.5" aria-label="Ball by ball feed">
      {visibleBalls.map((ball) => {
        const badge = badgeInfo(ball);
        return (
          <article
            key={ball.seq}
            className="flex items-start gap-3 rounded-2xl border border-slate-800/90 bg-slate-900/70 p-3.5 transition hover:border-slate-700"
          >
            <div className="flex flex-col items-center gap-1 pt-0.5">
              <span
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-sm font-bold tabular-nums ${badge.cls}`}
              >
                {badge.label}
              </span>
              <span className="text-[11px] font-medium text-slate-500 tabular-nums">
                {ball.over - 1}.{ball.ball_in_over}
              </span>
            </div>

            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center justify-between gap-1 text-xs">
                <p className="font-medium text-slate-200">
                  {ball.bowler} <span className="text-slate-500">to</span> {ball.batter}
                </p>
                <span className="text-[11px] text-slate-500 tabular-nums">
                  Inn {ball.innings} · #{ball.seq}
                </span>
              </div>

              <p className="mt-1 text-sm leading-relaxed text-slate-300">
                {ball.commentary ? (
                  ball.commentary
                ) : (
                  <span className="italic text-slate-500">
                    Generating AI commentary...
                  </span>
                )}
              </p>
            </div>
          </article>
        );
      })}

      {hasMore && (
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          aria-expanded={expanded}
          className="w-full rounded-xl border border-slate-800 bg-slate-900/80 py-2.5 text-xs font-semibold text-emerald-400 transition hover:border-emerald-500/40 hover:bg-slate-900 focus:outline-none focus:ring-2 focus:ring-emerald-400"
        >
          {expanded
            ? "Show fewer balls ▲"
            : `Show all ${reversed.length} balls (${hiddenCount} more) ▼`}
        </button>
      )}
    </div>
  );
}