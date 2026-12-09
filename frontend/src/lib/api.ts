import { useCallback, useEffect, useRef, useState } from "react";

export async function api<T = any>(path: string, body?: any, method?: string): Promise<T> {
  const res = await fetch(path, {
    method: method || (body !== undefined ? "POST" : "GET"),
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let data: any = null;
  try { data = text ? JSON.parse(text) : null; } catch { /* non-json */ }
  if (!res.ok) {
    const d = data?.detail;
    throw new Error(typeof d === "string" ? d : d ? JSON.stringify(d) : `${res.status} ${res.statusText}`);
  }
  return data as T;
}

// ---------------------------------------------------------------- WebSocket (singleton, auto-reconnect)
export type LiveEvent = { type: string; seq: number; ts: string; data: any };
type Listener = (e: LiveEvent) => void;
const listeners = new Set<Listener>();
const stateListeners = new Set<(s: "connecting" | "open" | "closed") => void>();
let ws: WebSocket | null = null;
let wsState: "connecting" | "open" | "closed" = "closed";
let retry = 0;
let lastMsg = Date.now();
let watchdog: any = null;

function setState(s: typeof wsState) { wsState = s; stateListeners.forEach((l) => l(s)); }

function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  setState("connecting");
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/events`);
  ws.onopen = () => { retry = 0; lastMsg = Date.now(); setState("open"); listeners.forEach((l) => l({ type: "ws_open", seq: 0, ts: "", data: null })); };
  ws.onmessage = (m) => { lastMsg = Date.now(); try { const e = JSON.parse(m.data); listeners.forEach((l) => l(e)); } catch { /* ignore */ } };
  ws.onclose = () => { setState("closed"); setTimeout(connect, Math.min(5000, 400 * 2 ** retry++)); };
  ws.onerror = () => ws?.close();
  // the server sends a heartbeat every few seconds; silence means a dead socket -> reconnect and resync
  if (!watchdog) watchdog = setInterval(() => { if (ws && ws.readyState === WebSocket.OPEN && Date.now() - lastMsg > 25000) ws.close(); }, 5000);
}

export function useEvents(handler: Listener) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    const l: Listener = (e) => ref.current(e);
    listeners.add(l); connect();
    return () => { listeners.delete(l); };
  }, []);
}

export function useWsState() {
  const [s, setS] = useState(wsState);
  useEffect(() => { stateListeners.add(setS); connect(); setS(wsState); return () => { stateListeners.delete(setS); }; }, []);
  return s;
}

/** Fetch + auto-refetch (debounced) whenever one of `events` arrives over the WebSocket. */
export function useLive<T = any>(fetcher: () => Promise<T>, deps: any[], events: string[] = [], debounce = 350) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const fetchRef = useRef(fetcher);
  fetchRef.current = fetcher;
  const timer = useRef<any>(null);
  const load = useCallback(() => {
    fetchRef.current().then((d) => { setData(d); setError(null); }).catch((e) => setError(e.message)).finally(() => setLoading(false));
  }, []);
  useEffect(() => { setLoading(true); load(); /* eslint-disable-next-line */ }, deps);
  useEvents((e) => {
    if (events.includes(e.type) || e.type === "ws_open") {
      clearTimeout(timer.current);
      timer.current = setTimeout(load, debounce);
    }
  });
  return { data, error, loading, reload: load, setData };
}

// ---------------------------------------------------------------- formatting
export const inr = (n: number | null | undefined, d = 0) =>
  n == null ? "—" : "₹" + Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
export const num = (n: number | null | undefined) => (n == null ? "—" : Number(n).toLocaleString("en-IN"));
export const pct = (n: number | null | undefined, d = 1) => (n == null ? "—" : (n * 100).toFixed(d) + "%");
export const score = (n: number | null | undefined, d = 3) => (n == null ? "—" : Number(n).toFixed(d));
export const time = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—");
export const dateTime = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";
export const ms = (n: number | null | undefined) => (n == null ? "—" : n < 1000 ? `${n.toFixed(0)} ms` : `${(n / 1000).toFixed(2)} s`);
export const duration = (s: number | null | undefined) => (s == null ? "—" : s < 90 ? `${s.toFixed(0)} s` : s < 5400 ? `${(s / 60).toFixed(1)} min` : `${(s / 3600).toFixed(1)} h`);
export const short = (id: string, n = 10) => (id.length > n ? id.slice(0, n) + "…" : id);

export function useRoute() {
  const [hash, setHash] = useState(location.hash || "#/");
  useEffect(() => { const f = () => setHash(location.hash || "#/"); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return hash.replace(/^#/, "") || "/";
}
export const go = (path: string) => { location.hash = path; };
