"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { api, type Meta, type Stats, type User } from "@/lib/api";
import type { Tone } from "@/lib/format";

interface Toast {
  id: number;
  message: string;
  tone: Tone;
}

interface DashboardValue {
  user: User | null;
  meta: Meta | null;
  stats: Stats | null;
  /** Bumped after every action and every live update; data hooks refetch when it changes. */
  version: number;
  /** Connected to the backend's live updates (otherwise the dashboard falls back to polling). */
  live: boolean;
  refresh: () => void;
  notify: (message: string, tone?: Tone) => void;
}

const DashboardContext = createContext<DashboardValue | null>(null);

export function useDashboard(): DashboardValue {
  const value = useContext(DashboardContext);
  if (!value) throw new Error("useDashboard must be used inside <DashboardProvider>");
  return value;
}

/** Fetch `path` and refetch whenever it or the dashboard version changes. `null` skips the fetch. */
export function useApiData<T>(path: string | null) {
  const { version } = useDashboard();
  const [state, setState] = useState<{
    key?: string;
    data?: T;
    error?: string;
  }>({});
  const key = path === null ? null : `${path}#${version}`;

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    api<T>(path).then(
      (data) => !cancelled && setState({ key: `${path}#${version}`, data }),
      (err: Error) =>
        !cancelled &&
        setState((s) => ({
          ...s,
          key: `${path}#${version}`,
          error: err.message,
        })),
    );
    return () => {
      cancelled = true;
    };
  }, [path, version]);

  return {
    data: state.data,
    error: state.error,
    loading: key !== null && state.key !== key,
  };
}

/** Only while the live socket is down. */
const FALLBACK_POLL_MS = 30_000;
/** Several commits often land together (stored, classified, routed): refetch once for the burst. */
const DEBOUNCE_MS = 300;

type LiveMessage =
  | { type: "hello" | "ping" | "resync" }
  | {
      type: "changed";
      inquiries: number[];
      created: number[];
      failures: boolean;
    };

/**
 * Keeps a WebSocket to the backend open and calls `onChange` when inquiries, drafts or failures
 * change. The socket goes straight to the backend (the Next.js proxy can't carry one), opened with
 * a one-time ticket fetched through the proxy. Reconnects with backoff; returns whether it is live.
 */
function useLiveUpdates(onChange: () => void, onCreated: (count: number) => void): boolean {
  const [live, setLive] = useState(false);
  const handlers = useRef({ onChange, onCreated });
  useEffect(() => {
    handlers.current = { onChange, onCreated };
  });

  useEffect(() => {
    let socket: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let debounce: ReturnType<typeof setTimeout> | undefined;
    let attempts = 0;
    let stopped = false;
    let everConnected = false;

    const changed = () => {
      clearTimeout(debounce);
      debounce = setTimeout(() => handlers.current.onChange(), DEBOUNCE_MS);
    };

    async function connect() {
      try {
        const { ticket, url } = await api<{ ticket: string; url: string }>("/live/ticket", { method: "POST" });
        if (stopped) return;
        socket = new WebSocket(`${url}?ticket=${encodeURIComponent(ticket)}`);
      } catch {
        scheduleRetry();
        return;
      }
      socket.onmessage = (event) => {
        const msg = JSON.parse(event.data) as LiveMessage;
        if (msg.type === "hello") {
          attempts = 0;
          setLive(true);
          if (everConnected) changed(); // catch up on whatever happened while disconnected
          everConnected = true;
        } else if (msg.type === "resync") {
          changed();
        } else if (msg.type === "changed") {
          changed();
          if (msg.created.length) handlers.current.onCreated(msg.created.length);
        }
      };
      socket.onclose = () => {
        setLive(false);
        socket = null;
        scheduleRetry();
      };
    }

    function scheduleRetry() {
      if (stopped) return;
      const delay = Math.min(30_000, 1_000 * 2 ** attempts++);
      retry = setTimeout(connect, delay);
    }

    connect();
    return () => {
      stopped = true;
      clearTimeout(retry);
      clearTimeout(debounce);
      if (socket) {
        socket.onclose = null;
        socket.close();
      }
    };
  }, []);

  return live;
}

export function DashboardProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [stats, setStats] = useState<Stats | null>(null);
  const [version, setVersion] = useState(0);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const refresh = useCallback(() => setVersion((v) => v + 1), []);
  const notify = useCallback((message: string, tone: Tone = "success") => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, message, tone }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 5000);
  }, []);

  useEffect(() => {
    api<User>("/auth/me").then(setUser, () => router.replace("/login"));
    api<Meta>("/meta").then(setMeta, () => undefined);
  }, [router]);

  useEffect(() => {
    api<Stats>("/stats").then(setStats, () => undefined);
  }, [version]);

  const onCreated = useCallback(
    (count: number) => notify(count === 1 ? "New inquiry received" : `${count} new inquiries received`),
    [notify],
  );
  const live = useLiveUpdates(refresh, onCreated);

  // Fallback while the live socket is down: refresh periodically while the tab is visible.
  useEffect(() => {
    if (live) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") refresh();
    }, FALLBACK_POLL_MS);
    return () => clearInterval(timer);
  }, [live, refresh]);

  const value = useMemo(
    () => ({ user, meta, stats, version, live, refresh, notify }),
    [user, meta, stats, version, live, refresh, notify],
  );

  return (
    <DashboardContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-80 flex-col gap-2" aria-live="polite">
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`pointer-events-auto rounded-lg px-4 py-3 text-sm shadow-lg ring-1 ${
              t.tone === "danger" ? "bg-red-600 text-white ring-red-700" : "bg-zinc-900 text-white ring-zinc-800"
            }`}
          >
            {t.message}
          </div>
        ))}
      </div>
    </DashboardContext.Provider>
  );
}
