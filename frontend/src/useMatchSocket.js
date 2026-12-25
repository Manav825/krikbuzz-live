import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, getWsUrl } from "./api";

const CACHE_KEY = "krikbuzz_offline_snapshot_v1";

function loadCache(matchId) {
  try {
    const raw = localStorage.getItem(`${CACHE_KEY}_${matchId}`);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function saveCache(matchId, snapshot) {
  try {
    localStorage.setItem(
      `${CACHE_KEY}_${matchId}`,
      JSON.stringify({ ...snapshot, cachedAt: new Date().toISOString() })
    );
  } catch {
    // Ignore storage quota errors
  }
}

export function useMatchSocket(matchId, token, wicketAlertsEnabled) {
  const cached = useRef(loadCache(matchId));

  const [match, setMatch] = useState(cached.current?.match || null);
  const [balls, setBalls] = useState(cached.current?.balls || []);
  const [chatMessages, setChatMessages] = useState([]);
  const [leaderboard, setLeaderboard] = useState(cached.current?.leaderboard || []);
  const [myPredictions, setMyPredictions] = useState([]);
  const [summaries, setSummaries] = useState(cached.current?.summaries || []);

  const [loading, setLoading] = useState(!cached.current?.match);
  const [error, setError] = useState(null);
  const [wsStatus, setWsStatus] = useState("connecting"); // live | connecting | reconnecting | offline
  const [isOffline, setIsOffline] = useState(!navigator.onLine);
  const [cachedAt, setCachedAt] = useState(cached.current?.cachedAt || null);

  const lastSeqRef = useRef(cached.current?.lastSeq || 0);
  const wicketAlertsRef = useRef(wicketAlertsEnabled);
  const tokenRef = useRef(token);

  useEffect(() => {
    wicketAlertsRef.current = wicketAlertsEnabled;
  }, [wicketAlertsEnabled]);

  useEffect(() => {
    tokenRef.current = token;
  }, [token]);

  const refreshMatchState = useCallback(async () => {
    try {
      const data = await apiFetch(`/api/matches/${matchId}`);
      setMatch(data.match);
      if (data.match?.last_seq > lastSeqRef.current) {
        lastSeqRef.current = data.match.last_seq;
      }
      setError(null);
      return data.match;
    } catch (err) {
      if (!navigator.onLine) {
        setIsOffline(true);
      } else {
        setError(err.message);
      }
      return null;
    }
  }, [matchId]);

  const refreshMyPredictions = useCallback(async () => {
    if (!tokenRef.current) {
      setMyPredictions([]);
      return;
    }
    try {
      const data = await apiFetch(`/api/matches/${matchId}/predictions/me`, {
        token: tokenRef.current,
      });
      setMyPredictions(data.predictions || []);
    } catch {
      // Non-fatal
    }
  }, [matchId]);

  // Refetch user's predictions whenever they log in or out
  useEffect(() => {
    refreshMyPredictions();
  }, [token, refreshMyPredictions]);

  // Persist offline scorecard snapshot whenever match/balls/leaderboard update
  useEffect(() => {
    if (!match) return;
    const now = new Date().toISOString();
    saveCache(matchId, {
      match,
      balls: balls.slice(-60),
      leaderboard,
      summaries,
      lastSeq: lastSeqRef.current,
    });
    setCachedAt(now);
  }, [matchId, match, balls, leaderboard, summaries]);

  // Track browser online/offline state
  useEffect(() => {
    const onOnline = () => setIsOffline(false);
    const onOffline = () => {
      setIsOffline(true);
      setWsStatus("offline");
    };
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, []);

  // Initial REST hydration + native WebSocket with gapless reconnect replay
  useEffect(() => {
    let cancelled = false;
    let socket = null;
    let reconnectTimer = null;
    let attempt = 0;
    let matchRefreshTimer = null;

    const scheduleMatchRefresh = () => {
      if (matchRefreshTimer) return;
      matchRefreshTimer = setTimeout(async () => {
        matchRefreshTimer = null;
        if (!cancelled) await refreshMatchState();
      }, 120);
    };

    const hydrateAndConnect = async () => {
      setLoading((prev) => prev && !match);
      try {
        const [matchRes, ballsRes, lbRes, chatRes, sumRes] = await Promise.all([
          apiFetch(`/api/matches/${matchId}`),
          apiFetch(`/api/matches/${matchId}/balls?since=0`),
          apiFetch(`/api/matches/${matchId}/leaderboard`),
          apiFetch(`/api/matches/${matchId}/chat?limit=50`),
          apiFetch(`/api/matches/${matchId}/summaries`),
        ]);
        if (cancelled) return;

        const loadedMatch = matchRes.match;
        const allBalls = ballsRes.balls || [];
        const maxSeq = allBalls.reduce((max, b) => Math.max(max, b.seq), 0);

        lastSeqRef.current = Math.max(maxSeq, loadedMatch.last_seq || 0);
        setMatch(loadedMatch);
        setBalls(allBalls.filter((b) => b.cycle === loadedMatch.cycle));
        setLeaderboard(lbRes.leaderboard || []);
        setChatMessages(chatRes.messages || []);
        setSummaries(sumRes.summaries || []);
        setError(null);
        setIsOffline(false);
      } catch (err) {
        if (!cancelled) {
          if (!navigator.onLine) {
            setIsOffline(true);
            setWsStatus("offline");
          } else {
            setError(err.message || "Failed to connect to match server");
          }
        }
      } finally {
        if (!cancelled) setLoading(false);
      }

      if (!cancelled) connectWs();
    };

    const connectWs = () => {
      if (cancelled) return;
      if (!navigator.onLine) {
        setWsStatus("offline");
        reconnectTimer = setTimeout(connectWs, 2000);
        return;
      }

      setWsStatus(attempt === 0 ? "connecting" : "reconnecting");
      const url = getWsUrl(matchId, lastSeqRef.current);
      socket = new WebSocket(url);

      socket.onopen = () => {
        if (cancelled) return;
        attempt = 0;
        setWsStatus("live");
        setIsOffline(false);
        setError(null);
      };

      socket.onmessage = (event) => {
        if (cancelled) return;
        let msg;
        try {
          msg = JSON.parse(event.data);
        } catch {
          return;
        }

        if (msg.type === "ball") {
          if (msg.seq > lastSeqRef.current) {
            lastSeqRef.current = msg.seq;
          }

          setBalls((prev) => {
            if (prev.some((b) => b.seq === msg.seq)) return prev;
            // If a new cycle started, keep only balls from the new cycle
            const sameCycle =
              prev.length > 0 && prev[prev.length - 1].cycle !== msg.cycle
                ? []
                : prev;
            return [...sameCycle, msg];
          });

          // Bonus: Wicket browser notification
          if (
            msg.is_wicket &&
            wicketAlertsRef.current &&
            "Notification" in window &&
            Notification.permission === "granted"
          ) {
            new Notification(`WICKET! ${msg.batter} out`, {
              body: `${msg.wicket_type || "Out"} off ${msg.bowler} (Over ${msg.over}.${msg.ball_in_over})`,
              icon: "/icon.svg",
            });
          }

          scheduleMatchRefresh();
        } else if (msg.type === "commentary") {
          setBalls((prev) =>
            prev.map((b) =>
              b.seq === msg.seq ? { ...b, commentary: msg.commentary } : b
            )
          );
        } else if (msg.type === "chat") {
          setChatMessages((prev) =>
            prev.some((m) => m.id === msg.id) ? prev : [...prev.slice(-79), msg]
          );
        } else if (msg.type === "leaderboard") {
          setLeaderboard(msg.leaderboard || []);
          refreshMyPredictions();
        } else if (msg.type === "innings_summary") {
          setSummaries((prev) => [
            ...prev.filter(
              (s) => !(s.cycle === msg.cycle && s.innings === msg.innings)
            ),
            msg,
          ]);
        } else if (msg.type === "cycle_reset") {
          setBalls([]);
          setSummaries([]);
          setMyPredictions([]);
          scheduleMatchRefresh();
        }
      };

      socket.onclose = () => {
        if (cancelled) return;
        attempt += 1;
        setWsStatus(navigator.onLine ? "reconnecting" : "offline");
        const delay = Math.min(1000 * attempt, 5000);
        reconnectTimer = setTimeout(connectWs, delay);
      };

      socket.onerror = () => {
        socket?.close();
      };
    };

    hydrateAndConnect();

    return () => {
      cancelled = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (matchRefreshTimer) clearTimeout(matchRefreshTimer);
      if (socket) socket.close();
    };
  }, [matchId, refreshMatchState, refreshMyPredictions]);

  return {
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
    refreshMatchState,
    refreshMyPredictions,
  };
}