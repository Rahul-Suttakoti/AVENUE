import { useCallback, useEffect, useRef, useState } from "react";

const API_BASE = import.meta.env.VITE_API_BASE ?? "";
const HIDDEN_GRACE_MS = 60_000;
const SILENCE_LIMIT_MS = 40_000; // the server sends something at least every 15 s

/** What changed on the server. The page then re-reads the normal endpoints. */
export type LiveMessage =
  | { type: "seats"; show_id: number }
  /** `city` is set when only that city's listings changed. */
  | { type: "shows"; city?: string }
  | { type: "resync" };

/** Keep one live connection open and report whether it is up. */
export function useLiveStream(onMessage: (message: LiveMessage) => void): boolean {
  const [connected, setConnected] = useState(false);
  const handler = useRef(onMessage);
  handler.current = onMessage;

  useEffect(() => {
    let source: EventSource | null = null;
    let retry: number | undefined;
    let hiddenTimer: number | undefined;
    let lastHeard = 0;

    const close = () => {
      window.clearTimeout(retry);
      source?.close();
      source = null;
      setConnected(false);
    };
    const open = () => {
      close();
      lastHeard = Date.now();
      const es = new EventSource(`${API_BASE}/api/stream`);
      source = es;
      es.onmessage = (event) => {
        lastHeard = Date.now();
        const message = JSON.parse(event.data) as { type: string };
        if (message.type === "ping") return;
        if (message.type === "hello") {
          // (Re)connected: anything may have changed while we were away.
          setConnected(true);
          handler.current({ type: "resync" });
          return;
        }
        handler.current(message as LiveMessage);
      };
      es.onerror = () => {
        if (source !== es) return;
        close();
        retry = window.setTimeout(open, 3000);
      };
    };

    // Browsers allow few connections per site, so a tab left in the background lets go of its own.
    const onVisibility = () => {
      window.clearTimeout(hiddenTimer);
      if (document.hidden) hiddenTimer = window.setTimeout(close, HIDDEN_GRACE_MS);
      else if (!source) open();
    };

    open();
    const watchdog = window.setInterval(() => {
      if (source && Date.now() - lastHeard > SILENCE_LIMIT_MS) open();
    }, 10_000);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.clearInterval(watchdog);
      window.clearTimeout(hiddenTimer);
      close();
    };
  }, []);

  return connected;
}

/** Run `fn` soon after a call, at most once per `gapMs`, and always after the last call. */
export function useThrottled(fn: () => void, gapMs: number): () => void {
  const latest = useRef(fn);
  latest.current = fn;
  const timer = useRef<number>();
  const lastRun = useRef(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return useCallback(() => {
    if (timer.current !== undefined) return;
    const wait = Math.max(150, lastRun.current + gapMs - Date.now());
    timer.current = window.setTimeout(() => {
      timer.current = undefined;
      lastRun.current = Date.now();
      latest.current();
    }, wait);
  }, [gapMs]);
}

function agoLabel(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000));
  if (seconds < 2) return "just now";
  return seconds < 60 ? `${seconds}s ago` : `${Math.floor(seconds / 60)}m ago`;
}

export function LiveBadge({ connected, updatedAt }: { connected: boolean; updatedAt: number }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => tick((n) => n + 1), 1000);
    return () => window.clearInterval(id);
  }, []);
  return (
    <span className={`live-badge ${connected ? "on" : ""}`}>
      <i aria-hidden="true" />
      {connected ? "Live" : "Reconnecting"}
      {updatedAt > 0 && <span> · updated {agoLabel(Date.now() - updatedAt)}</span>}
    </span>
  );
}
