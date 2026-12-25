import { useState } from "react";
import { apiFetch } from "./api";
import { useMatchSocket } from "./useMatchSocket";
import AuthModal from "./components/AuthModal";
import Scoreboard from "./components/Scoreboard";
import BallFeed from "./components/BallFeed";
import PredictionsPanel from "./components/PredictionsPanel";
import ChatPanel from "./components/ChatPanel";
import AskPanel from "./components/AskPanel";

const MATCH_ID = "demo";
const AUTH_KEY = "krikbuzz_auth_v1";

function loadAuth() {
  try {
    const raw = localStorage.getItem(AUTH_KEY);
    return raw ? JSON.parse(raw) : { token: null, user: null };
  } catch {
    return { token: null, user: null };
  }
}

const TABS = [
  { id: "feed", label: "Live Feed" },
  { id: "predict", label: "Predict" },
  { id: "chat", label: "Chat" },
  { id: "ask", label: "Ask AI" },
];

export default function App() {
  const [auth, setAuth] = useState(loadAuth);
  const [showAuthModal, setShowAuthModal] = useState(false);
  const [activeTab, setActiveTab] = useState("feed");
  const [wicketAlerts, setWicketAlerts] = useState(false);
  const [simBusy, setSimBusy] = useState(false);
  const [toast, setToast] = useState("");

  const {
    match,
    balls,
    chatMessages,
    leaderboard,
    myPredictions,
    summaries,
    loading,
    error,
    wsStatus,
    isOffline,
    cachedAt,
    refreshMyPredictions,
  } = useMatchSocket(MATCH_ID, auth.token, wicketAlerts);

  function handleAuthSuccess(token, user) {
    const next = { token, user };
    setAuth(next);
    localStorage.setItem(AUTH_KEY, JSON.stringify(next));
  }

  function handleLogout() {
    setAuth({ token: null, user: null });
    localStorage.removeItem(AUTH_KEY);
  }

  async function toggleWicketAlerts() {
    if (!("Notification" in window)) {
      setToast("Browser notifications are not supported here.");
      return;
    }
    if (!wicketAlerts) {
      const perm = await Notification.requestPermission();
      if (perm === "granted") {
        setWicketAlerts(true);
        setToast("Wicket alerts enabled!");
      } else {
        setToast("Notification permission denied.");
      }
    } else {
      setWicketAlerts(false);
      setToast("Wicket alerts turned off.");
    }
    setTimeout(() => setToast(""), 3000);
  }

  async function handleAdminSimulate() {
    if (!auth.token) return;
    setSimBusy(true);
    try {
      await apiFetch(`/api/matches/${MATCH_ID}/simulate`, {
        method: "POST",
        token: auth.token,
      });
    } catch (err) {
      setToast(err.message);
      setTimeout(() => setToast(""), 3000);
    } finally {
      setSimBusy(false);
    }
  }

  const statusPill = {
    live: { text: "LIVE", dot: "bg-emerald-400 animate-pulse", cls: "text-emerald-300 border-emerald-500/30 bg-emerald-500/10" },
    connecting: { text: "CONNECTING", dot: "bg-amber-400", cls: "text-amber-300 border-amber-500/30 bg-amber-500/10" },
    reconnecting: { text: "RECONNECTING", dot: "bg-amber-400 animate-pulse", cls: "text-amber-300 border-amber-500/30 bg-amber-500/10" },
    offline: { text: "OFFLINE", dot: "bg-rose-400", cls: "text-rose-300 border-rose-500/30 bg-rose-500/10" },
  }[wsStatus];

  return (
    <div className="min-h-screen bg-[#090d16] text-slate-100">
      {/* Top Bar */}
      <header className="sticky top-0 z-30 border-b border-slate-800/80 bg-[#090d16]/90 backdrop-blur-md">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-2 px-4 py-3">
          <div className="flex items-center gap-2.5">
            <img src="/icon.svg" alt="" className="h-7 w-7 rounded-lg" />
            <span className="text-base font-bold tracking-tight text-white">
              Krikbuzz <span className="text-emerald-400">Live</span>
            </span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-semibold tracking-wider ${statusPill.cls}`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${statusPill.dot}`} />
              {statusPill.text}
            </span>
          </div>

          <div className="flex items-center gap-2">
            {/* Bonus: Wicket Push Alerts Toggle */}
            <button
              type="button"
              onClick={toggleWicketAlerts}
              title="Toggle browser notifications for wickets"
              aria-pressed={wicketAlerts}
              className={`rounded-xl border px-2.5 py-1.5 text-xs font-medium transition ${
                wicketAlerts
                  ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                  : "border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-600"
              }`}
            >
              {wicketAlerts ? "🔔 Wickets ON" : "🔕 Alerts"}
            </button>

            {/* Admin-only manual bowl button */}
            {auth.user?.role === "admin" && (
              <button
                type="button"
                disabled={simBusy}
                onClick={handleAdminSimulate}
                className="rounded-xl border border-amber-500/40 bg-amber-500/15 px-2.5 py-1.5 text-xs font-semibold text-amber-300 hover:bg-amber-500/25 disabled:opacity-50"
              >
                {simBusy ? "..." : "+ Bowl"}
              </button>
            )}

            {auth.user ? (
              <div className="flex items-center gap-2">
                <span className="hidden text-xs text-slate-300 sm:inline">
                  {auth.user.name}{" "}
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase text-emerald-400">
                    {auth.user.role}
                  </span>
                </span>
                <button
                  type="button"
                  onClick={handleLogout}
                  className="rounded-xl border border-slate-700 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
                >
                  Log out
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => setShowAuthModal(true)}
                className="rounded-xl bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400"
              >
                Log in
              </button>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-4 px-4 py-4 pb-16">
        {/* Bonus: Offline PWA Cached Scorecard Banner */}
        {isOffline && (
          <div
            role="status"
            className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200"
          >
            You are offline — showing the cached scorecard
            {cachedAt ? ` (saved ${new Date(cachedAt).toLocaleTimeString()})` : ""}. Missed balls will auto-replay when you reconnect.
          </div>
        )}

        {error && !isOffline && (
          <div
            role="alert"
            className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-300"
          >
            {error}
          </div>
        )}

        {toast && (
          <div
            role="status"
            className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-200"
          >
            {toast}
          </div>
        )}

        {/* Always-visible Live Scoreboard */}
        <Scoreboard match={match} balls={balls} summaries={summaries} />

        {/* Mobile Tab Switcher */}
        <nav
          role="tablist"
          aria-label="Match centre sections"
          className="grid grid-cols-4 gap-1 rounded-2xl border border-slate-800 bg-slate-900 p-1 lg:hidden"
        >
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={activeTab === t.id}
              onClick={() => setActiveTab(t.id)}
              className={`rounded-xl py-2 text-xs font-semibold transition focus:outline-none focus:ring-2 focus:ring-emerald-400 ${
                activeTab === t.id
                  ? "bg-emerald-500 text-slate-950"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              {t.label}
            </button>
          ))}
        </nav>

        {/* Responsive Match Centre: 1 column (tabs) on mobile, 2 columns on desktop */}
        <div className="grid gap-4 lg:grid-cols-12">
          {/* Left column: Ball-by-Ball Feed + Ask AI */}
          <div className="space-y-4 lg:col-span-7">
            <div className={activeTab === "feed" ? "block" : "hidden lg:block"}>
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white">Ball-by-Ball Commentary</h2>
                <span className="text-[11px] text-slate-500 tabular-nums">
                  {balls.length} balls this cycle
                </span>
              </div>
              <BallFeed balls={balls} loading={loading} />
            </div>

            <div className={activeTab === "ask" ? "block" : "hidden lg:block"}>
              <AskPanel matchId={MATCH_ID} />
            </div>
          </div>

          {/* Right column: Predictions + Leaderboard + Fan Chat */}
          <div className="space-y-4 lg:col-span-5">
            <div className={activeTab === "predict" ? "block" : "hidden lg:block"}>
              <PredictionsPanel
                matchId={MATCH_ID}
                match={match}
                balls={balls}
                token={auth.token}
                user={auth.user}
                myPredictions={myPredictions}
                leaderboard={leaderboard}
                onOpenAuth={() => setShowAuthModal(true)}
                onPredictionSaved={refreshMyPredictions}
              />
            </div>

            <div className={activeTab === "chat" ? "block" : "hidden lg:block"}>
              <ChatPanel
                matchId={MATCH_ID}
                messages={chatMessages}
                token={auth.token}
                user={auth.user}
                onOpenAuth={() => setShowAuthModal(true)}
              />
            </div>
          </div>
        </div>
      </main>

      {showAuthModal && (
        <AuthModal
          onClose={() => setShowAuthModal(false)}
          onSuccess={handleAuthSuccess}
        />
      )}
    </div>
  );
}