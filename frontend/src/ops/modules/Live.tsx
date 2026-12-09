import { useEffect, useRef, useState } from "react";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertTriangle, ArrowRight, BadgeCheck, Cpu, Network, Radar, Scale, Send, ShieldCheck, Sigma, TreePine, Workflow } from "lucide-react";
import { api, inr, ms, score, time, useEvents, useLive } from "../../lib/api";
import { COLORS, DecisionBadge, Empty, LevelBadge, Meter, StatusBadge, axis, tip, useOps } from "../ui";

const STAGES = [
  ["initiated", "Initiated", Send], ["validation", "Validation", BadgeCheck], ["features", "Features", Cpu], ["xgboost", "XGBoost", TreePine], ["isolation_forest", "Isolation Forest", Radar],
  ["lstm", "LSTM", Workflow], ["hgnn", "HGNN", Network], ["fusion", "Fusion", Sigma], ["policy", "Policy", Scale], ["execution", "Execution", ShieldCheck],
] as const;
const MODELS: [string, string, number][] = [["xgboost", "XGBoost", 0.4], ["isolation_forest", "Isolation Forest", 0.15], ["lstm", "LSTM (FedAvg)", 0.25], ["hgnn", "HGNN", 0.2]];
const SRC: Record<string, string> = { MODEL: "b-vio", RULE: "b-info", FALLBACK: "b-warn", LIMIT: "b-bad", VALIDATION: "b-mut" };
const col = (v: number) => (v >= 0.65 ? COLORS.crit : v >= 0.35 ? COLORS.warn : COLORS.cyan);

export default function Live() {
  const { openTxn } = useOps();
  const [id, setId] = useState<string | null>(null);
  const [stages, setStages] = useState<Record<string, any>>({});
  const [d, setD] = useState<any>(null);
  const [follow, setFollow] = useState(true);
  const [queued, setQueued] = useState<string[]>([]);
  // refs are updated synchronously in handlers so stage events are never dropped between a switch and the next render
  const idRef = useRef<string | null>(null);
  const followRef = useRef(true); followRef.current = follow;
  const holdUntil = useRef(0);          // keep a finished result on screen briefly before moving to the next payment
  const waiting = useRef<string | null>(null);
  const recent = useLive(() => api("/api/ops/transactions?limit=6"), [], ["txn_update", "txn_created", "reset"], 400).data || [];

  const load = (t: string) => api(`/api/ops/transactions/${t}`).then((x) => {
    if (idRef.current !== t) return;
    setD(x);
    // persisted stages fill anything missed; live "running" stages stay as received
    setStages((s) => ({ ...(x.stages || {}), ...Object.fromEntries(Object.entries(s).filter(([k, v]: any) => v.status === "running" && x.stages?.[k]?.status !== "complete")) }));
  }).catch(() => {});
  const switchTo = (t: string) => { idRef.current = t; waiting.current = null; setId(t); setStages({}); setD(null); setQueued((q) => q.filter((x) => x !== t)); load(t); };

  useEffect(() => { if (!idRef.current && recent.length) switchTo(recent[0].txn_id); /* eslint-disable-next-line */ }, [recent.length]);
  useEvents((e) => {
    if (e.type === "ws_open") { if (idRef.current) load(idRef.current); return; }   // resync after a reconnect
    if (e.type === "reset") { idRef.current = null; waiting.current = null; holdUntil.current = 0; setId(null); setStages({}); setD(null); setQueued([]); return; }
    if (e.type === "txn_created") { if (!idRef.current) switchTo(e.data.txn_id); else setQueued((q) => (q.includes(e.data.txn_id) || e.data.txn_id === idRef.current ? q : [...q, e.data.txn_id])); return; }
    if (e.type === "stage") {
      const t: string = e.data.txn_id;
      if (t === idRef.current) {
        setStages((s) => ({ ...s, [e.data.stage.key]: e.data.stage }));
        if (e.data.stage.key === "policy" && e.data.stage.status === "complete") load(t);
        return;
      }
      // a different payment has started being processed: follow it (after letting the current result be read)
      if (!followRef.current) return;
      const wait = holdUntil.current - Date.now();
      if (wait <= 0) switchTo(t);
      else if (waiting.current !== t) { waiting.current = t; setTimeout(() => { if (waiting.current === t && followRef.current) switchTo(t); }, wait); }
      return;
    }
    if (e.type === "txn_update") {
      const t: string = e.data.txn_id;
      if (t === idRef.current) { load(t); if (e.data.outcome) holdUntil.current = Date.now() + 1200; }
    }
  });
  useEffect(() => { if (id && stages.policy?.status === "complete") load(id); /* eslint-disable-next-line */ }, [stages.policy?.status]);

  if (!id) return <Empty>Waiting for the first payment…<br />Make one in the customer app.</Empty>;
  const comps = d?.components || {};
  const fus = d?.fusion;
  const shap = (d?.shap?.items || []).slice(0, 7).map((s: any) => ({ name: s.label, v: s.contribution, value: s.value }));
  const flagged = d && d.decision && d.decision !== "APPROVE";
  const drivers = (d?.shap?.items || []).filter((s: any) => s.contribution > 0).slice(0, 3);
  const stageScore = (k: string) => stages[k]?.score;

  return (
    <div className="live">
      <div className="live-head">
        <div className="grow">
          <div className="dim" style={{ fontSize: 10.5, letterSpacing: ".12em" }}>LIVE PAYMENT {d && <span className="mono">· {d.txn_id}</span>}</div>
          {d ? <div style={{ fontSize: 17, fontWeight: 700, marginTop: 2 }}>{d.sender_name} <ArrowRight size={14} style={{ verticalAlign: -2 }} /> {d.receiver_name} <span style={{ color: COLORS.cyan }}>{inr(d.amount, 2)}</span></div> : <div className="dim">Receiving payment…</div>}
        </div>
        {queued.length > 0 && <span className="chip warn">{queued.length} queued</span>}
        <button className={"live-follow" + (follow ? " on" : "")} onClick={() => { const nf = !follow; setFollow(nf); if (nf && recent[0]) switchTo(recent[0].txn_id); }} title="Follow the payment currently being processed">{follow ? "● Live" : "❚❚ Paused · resume"}</button>
        {d && <><StatusBadge s={d.status} /><DecisionBadge d={d.decision} src={d.decision_source} /></>}
        {fus?.state === "complete" && <div style={{ textAlign: "right" }}><div className="dim" style={{ fontSize: 10 }}>FUSED RISK</div><div style={{ fontSize: 22, fontWeight: 800, color: col(fus.score) }}>{score(fus.score, 3)} <LevelBadge l={fus.level} /></div></div>}
      </div>

      <div className="pipe live-pipe">{STAGES.map(([k, label, I]) => { const s = stages[k]; const st = s?.status || "pending";
        return (<div key={k} className={"pnode " + st}><div className="ic"><I size={14} /></div><b>{label}</b>
          <small>{st === "pending" ? "·" : st === "running" ? "running" : st === "complete" ? (s.score != null ? score(s.score, 2) : "done") : st}{s?.ms != null && st === "complete" && k !== "initiated" ? ` · ${ms(s.ms)}` : ""}</small></div>); })}</div>

      <div className="live-grid">
        <div className="panel">
          <h3>Model scores <span className="r mono">0.40B + 0.15A + 0.25S + 0.20G</span></h3>
          {MODELS.map(([k, name, w]) => { const c = comps[k]; const st = stages[k]; const ok = c?.state === "complete"; const v = ok ? c.score : stageScore(k);
            const running = st?.status === "running"; const na = c?.state === "unavailable" || st?.status === "unavailable";
            return (<div key={k} className="live-model">
              <div className="row"><b style={{ fontSize: 12.5 }}>{name}</b><span className="dim" style={{ fontSize: 10.5 }}>w {w}</span>
                <span style={{ marginLeft: "auto" }} className="mono">{na ? <span className="badge b-warn">UNAVAILABLE</span> : running ? <span className="badge b-info">RUNNING…</span> : v != null ? <b style={{ color: col(v), fontSize: 15 }}>{score(v, 3)}</b> : <span className="dim">—</span>}</span></div>
              {v != null && !na ? <><Meter v={v} color={col(v)} /><div className="dim mono" style={{ fontSize: 10.5, marginTop: 3 }}>contributes {w} × {score(v, 3)} = {score(w * v, 4)}</div></> : na ? <div style={{ color: "#fcd34d", fontSize: 11 }}>{c?.reason || st?.detail}</div> : <div className="meter" />}
            </div>); })}
          <div className="live-fuse mono">{fus?.state === "complete" ? <>R = {MODELS.map(([k, , w]) => `${w}×${score(comps[k]?.score, 2)}`).join(" + ")} = <b style={{ color: "#fff" }}>{score(fus.score, 4)}</b></> : fus?.state === "unavailable" ? <span style={{ color: "#fcd34d" }}>Fusion unavailable (not renormalised) → fallback policy</span> : <span className="dim">fusion pending…</span>}</div>
        </div>

        <div className="panel">
          <h3>Policy decision <span className="r">separate from AI risk</span></h3>
          {!d?.policy ? <div className="dim" style={{ padding: "10px 0" }}>{d?.reasons?.[0]?.text || "Waiting for the policy engine…"}</div> : <>
            <div className="row" style={{ marginBottom: 8 }}><DecisionBadge d={d.policy.decision} src={d.policy.decision_source} />
              {d.hold_state === "HELD" && <span className="badge b-orange">FUNDS RESERVED</span>}{d.settlement_status === "SETTLED" && <span className="badge b-ok">SETTLED</span>}</div>
            {d.reasons.length === 0 ? <div className="dim">No threshold or rule triggered — approved through the normal workflow.</div> :
              d.reasons.map((r: any, i: number) => <div key={i} className="row" style={{ alignItems: "flex-start", padding: "3px 0" }}><span className={"badge " + (SRC[r.source] || "b-mut")}>{r.source}</span><span style={{ lineHeight: 1.4, fontSize: 12 }}>{r.text}</span></div>)}
            <div className="dim" style={{ fontSize: 10.5, marginTop: 8 }}>review ≥ {d.policy.thresholds?.review} · hold ≥ {d.policy.thresholds?.hold} · decline ≥ {d.policy.thresholds?.decline}</div></>}
          {d && !d.components && <div className="note bad" style={{ marginTop: 8 }}><AlertTriangle size={14} style={{ flexShrink: 0 }} />Stopped before risk analysis: {d.reasons?.[0]?.text}</div>}
        </div>

        <div className="panel live-shap">
          <h3>SHAP explanation <span className="r">{flagged ? "why this payment was flagged" : "XGBoost feature attribution"}</span></h3>
          {d?.shap?.state === "complete" ? <div className="live-shap-body">
            <div style={{ height: 210, flex: "1 1 55%" }}><ResponsiveContainer><BarChart data={shap} layout="vertical" margin={{ left: 8, right: 10 }}><XAxis type="number" {...axis} /><YAxis type="category" dataKey="name" width={150} {...axis} />
              <Tooltip {...tip} formatter={(v: any, _n: any, p: any) => [`${Number(v).toFixed(3)} (value ${Number(p.payload.value).toLocaleString("en-IN", { maximumFractionDigits: 2 })})`, "SHAP"]} />
              <Bar dataKey="v" radius={3}>{shap.map((s: any, i: number) => <Cell key={i} fill={s.v >= 0 ? COLORS.bad : COLORS.cyan} />)}</Bar></BarChart></ResponsiveContainer></div>
            <div style={{ flex: "1 1 40%", fontSize: 12, lineHeight: 1.55 }}>
              <b>{drivers.length ? "Top risk-raising features" : "No feature pushed XGBoost towards fraud"}</b>
              {drivers.map((s: any) => <div key={s.feature} className="row" style={{ padding: "2px 0" }}><span className="badge b-bad">{s.contribution > 0 ? "+" : ""}{s.contribution.toFixed(2)}</span><span>{s.label} <span className="dim">= {Number(s.value).toLocaleString("en-IN", { maximumFractionDigits: 2 })}</span></span></div>)}
              <div className="dim" style={{ fontSize: 10.5, marginTop: 6 }}>Red raises, cyan lowers the XGBoost log-odds. Explains XGBoost only — decision support, not proof of fraud.</div>
            </div></div>
            : <div className="dim" style={{ padding: "8px 0" }}>{d ? `SHAP unavailable${d.shap?.reason ? ": " + d.shap.reason : " (payment stopped before analysis)"}` : "Computed after the XGBoost stage…"}</div>}
        </div>
      </div>

      <div className="live-recent">{recent.map((t: any) => <button key={t.txn_id} className={"live-chip" + (t.txn_id === id ? " on" : "")} onClick={() => { setFollow(false); switchTo(t.txn_id); }} onDoubleClick={() => openTxn(t.txn_id)}>
        <span className="mono">{t.txn_id.slice(4, 12)}</span> {inr(t.amount)} <span className={"badge " + (t.status === "SETTLED" ? "b-ok" : t.status === "DECLINED" || t.status === "FAILED" ? "b-bad" : "b-warn")}>{t.status.replace("_", " ")}</span></button>)}
        <span className="dim" style={{ fontSize: 10.5, marginLeft: "auto" }}>{d && time(d.created_at)} · click to inspect, double-click for full detail</span></div>
    </div>
  );
}
