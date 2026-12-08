import { createContext, useContext, useEffect, useRef, useState } from "react";
import { score } from "../lib/api";

export const Ctx = createContext<{ analyst: string; setAnalyst: (a: string) => void; openTxn: (id: string) => void; openAccount: (id: string) => void; analysts: any[] }>(null as any);
export const useOps = () => useContext(Ctx);

export const COLORS = { cyan: "#22d3ee", blue: "#3b82f6", vio: "#8b5cf6", ok: "#34d399", warn: "#fbbf24", bad: "#f87171", crit: "#ef4444", orange: "#fb923c", mut: "#8396b8" };
export const LEVEL_COLOR: Record<string, string> = { LOW: COLORS.ok, MEDIUM: COLORS.warn, HIGH: COLORS.orange, CRITICAL: COLORS.crit, UNAVAILABLE: "#64748b" };
export const tip = { contentStyle: { background: "#0b1327", border: "1px solid #243659", borderRadius: 10, fontSize: 12 }, labelStyle: { color: "#e7eefb" }, itemStyle: { color: "#cbd5e1" } };
export const axis = { stroke: "#5b6e92", fontSize: 11, tickLine: false, axisLine: { stroke: "#1b2a47" } } as any;

export function Panel({ title, right, children, className = "", style }: { title?: any; right?: any; children: any; className?: string; style?: any }) {
  return <div className={"panel " + className} style={style}>{title && <h3>{title}{right && <span className="r">{right}</span>}</h3>}{children}</div>;
}

export function Kpi({ label, value, sub, glow }: { label: string; value: any; sub?: any; glow?: string }) {
  return <div className="kpi" style={glow ? ({ "--glow": glow } as any) : undefined}><div className="l">{label}</div><div className="v">{value}</div>{sub && <div className="s">{sub}</div>}</div>;
}

const STATUS_CLS: Record<string, string> = { SETTLED: "b-ok", UNDER_REVIEW: "b-warn", ON_HOLD: "b-orange", DECLINED: "b-bad", FAILED: "b-mut", INITIATED: "b-info", SCORING: "b-info", VALIDATING: "b-info" };
const STATUS_TXT: Record<string, string> = { SETTLED: "APPROVED · SETTLED", UNDER_REVIEW: "UNDER REVIEW", ON_HOLD: "ON HOLD", DECLINED: "DECLINED", FAILED: "FAILED", INITIATED: "INITIATED", SCORING: "SCORING", VALIDATING: "VALIDATING" };
export const StatusBadge = ({ s }: { s: string }) => <span className={"badge " + (STATUS_CLS[s] || "b-mut")}>{STATUS_TXT[s] || s}</span>;
const DEC_CLS: Record<string, string> = { APPROVE: "b-ok", REQUIRE_REVIEW: "b-warn", HOLD: "b-orange", DECLINE: "b-bad", FAILED: "b-mut", HISTORICAL: "b-mut" };
export const DecisionBadge = ({ d, src }: { d?: string | null; src?: string | null }) => !d ? <span className="na">pending</span> :
  <span className={"badge " + (DEC_CLS[d] || "b-mut")} title={src ? `decision source: ${src}` : ""}>{d.replace("_", " ")}{src && src !== "POLICY" ? <span style={{ opacity: .7, fontWeight: 600 }}>·{src}</span> : null}</span>;
export const LevelBadge = ({ l }: { l?: string | null }) => !l ? <span className="na">n/a</span> : <span className={"badge " + ({ LOW: "b-ok", MEDIUM: "b-warn", HIGH: "b-orange", CRITICAL: "b-crit" } as any)[l]}>{l}</span>;
export const SevBadge = ({ s }: { s: string }) => <span className={"badge " + ({ LOW: "b-info", MEDIUM: "b-warn", HIGH: "b-orange", CRITICAL: "b-crit" } as any)[s]}>{s}</span>;
export const Sim = () => <span className="chip sim">SIMULATED</span>;

export function ScoreBar({ v, state, reason }: { v: number | null | undefined; state?: string; reason?: string }) {
  if (v == null) return <span className="na" title={reason || ""}>{state === "unavailable" ? "unavailable" : "—"}</span>;
  const c = v >= 0.65 ? COLORS.crit : v >= 0.35 ? COLORS.warn : COLORS.cyan;
  return <span className="sbar"><span className="mono" style={{ width: 40 }}>{score(v)}</span><i><b style={{ width: `${Math.min(100, v * 100)}%`, background: c }} /></i></span>;
}

export function Meter({ v, color = COLORS.cyan }: { v: number; color?: string }) {
  return <div className="meter"><b style={{ width: `${Math.min(100, Math.max(0, v * 100))}%`, background: color }} /></div>;
}

export function Modal({ children, onClose }: { children: any; onClose: () => void }) {
  return <div className="modal" onMouseDown={(e) => e.target === e.currentTarget && onClose()}><div>{children}</div></div>;
}

export function Switch({ on, onChange, disabled }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return <button className={"switch" + (on ? " on" : "")} disabled={disabled} onClick={() => onChange(!on)} aria-pressed={on} />;
}

export function Empty({ children }: { children: any }) { return <div className="empty">{children}</div>; }

/** Highlights rows that arrive after first render. */
export function useNewIds(ids: string[]) {
  const seen = useRef<Set<string> | null>(null);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (seen.current === null) { seen.current = new Set(ids); return; }
    const add = ids.filter((i) => !seen.current!.has(i));
    if (add.length) { add.forEach((i) => seen.current!.add(i)); setFresh(new Set(add)); const t = setTimeout(() => setFresh(new Set()), 1800); return () => clearTimeout(t); }
  }, [ids.join("|")]);
  return fresh;
}
