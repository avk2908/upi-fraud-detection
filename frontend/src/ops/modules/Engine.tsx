import { useEffect, useRef, useState } from "react";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertTriangle, ArrowRightLeft, BadgeCheck, BrainCircuit, CheckCircle2, Cpu, Network, Radar, Scale, Send, ShieldCheck, Sigma, Sparkles, Split, TreePine, Workflow } from "lucide-react";
import { api, ms, score, time, useEvents, useLive } from "../../lib/api";
import { COLORS, DecisionBadge, Empty, LevelBadge, Meter, Panel, StatusBadge, axis, tip, useOps } from "../ui";

const STAGES = [
  ["initiated", "Payment initiated", Send], ["validation", "Transaction validation", BadgeCheck], ["features", "Feature engineering", Cpu],
  ["xgboost", "XGBoost analysis", TreePine], ["isolation_forest", "Isolation Forest analysis", Radar], ["lstm", "LSTM sequence analysis", Workflow],
  ["hgnn", "HGNN relational analysis", Network], ["fusion", "Risk fusion", Sigma], ["policy", "Policy decision", Scale], ["execution", "Payment execution / hold", ShieldCheck],
] as const;
const MODELS = ["xgboost", "isolation_forest", "lstm", "hgnn"];
const NAME: Record<string, string> = { xgboost: "XGBoost", isolation_forest: "Isolation Forest", lstm: "LSTM (FedAvg)", hgnn: "HGNN" };

export default function Engine() {
  const { openTxn } = useOps();
  const eng = useLive(() => api("/api/ops/engine"), [], ["reset", "txn_update"], 800).data;
  const [follow, setFollow] = useState(true);
  const [id, setId] = useState<string | null>(null);
  const [stages, setStages] = useState<Record<string, any>>({});
  const [detail, setDetail] = useState<any>(null);
  const idRef = useRef<string | null>(null); idRef.current = id;
  const followRef = useRef(follow); followRef.current = follow;

  const load = (t: string) => api(`/api/ops/transactions/${t}`).then((d) => { if (idRef.current === t) { setDetail(d); setStages(d.stages || {}); } }).catch(() => {});
  useEffect(() => { if (!id && eng?.recent?.length) setId(eng.recent[0].txn_id); }, [eng?.recent?.length]);
  useEffect(() => { if (id) { setDetail(null); load(id); } /* eslint-disable-next-line */ }, [id]);
  useEvents((e) => {
    if (e.type === "ws_open" && idRef.current) load(idRef.current);
    if (e.type === "txn_created" && followRef.current && !idRef.current) { idRef.current = e.data.txn_id; setId(e.data.txn_id); setStages({}); setDetail(null); }
    // follow the payment that is actually being processed (payments from one customer are processed one at a time)
    if (e.type === "stage" && e.data.txn_id !== idRef.current && followRef.current) { idRef.current = e.data.txn_id; setId(e.data.txn_id); setStages({ [e.data.stage.key]: e.data.stage }); setDetail(null); load(e.data.txn_id); return; }
    if (e.type === "stage" && e.data.txn_id === idRef.current) setStages((s) => ({ ...s, [e.data.stage.key]: e.data.stage }));
    if ((e.type === "txn_update" && e.data.txn_id === idRef.current)) load(e.data.txn_id);
    if (e.type === "reset") { setId(null); setStages({}); setDetail(null); }
  });
  // models-produced results appear in the detail once persisted; refresh after policy stage
  useEffect(() => { if (id && stages.policy?.status === "complete") load(id); /* eslint-disable-next-line */ }, [stages.policy?.status]);

  const w = eng?.models?.weights || {};
  const comps = detail?.components || {};
  const fus = detail?.fusion;
  const shap = (detail?.shap?.items || []).slice(0, 8).map((s: any) => ({ name: s.label, v: s.contribution }));

  return (
    <div className="grid" style={{ gap: 16 }}>
      <div className="toolbar" style={{ marginBottom: 0 }}>
        <button className={"btn sm " + (follow ? "" : "ghost")} onClick={() => setFollow(!follow)}><Sparkles size={13} />{follow ? "Following newest payment" : "Follow disabled"}</button>
        <select className="select" style={{ minWidth: 320 }} value={id || ""} onChange={(e) => { setFollow(false); setId(e.target.value); setStages({}); }}>
          {(eng?.recent || []).map((r: any) => <option key={r.txn_id} value={r.txn_id}>{r.txn_id} · {time(r.created_at)} · ₹{r.amount.toLocaleString("en-IN")} · {r.status}</option>)}
          {!eng?.recent?.length && <option value="">No transactions yet</option>}
        </select>
        {detail && <><StatusBadge s={detail.status} /><DecisionBadge d={detail.decision} src={detail.decision_source} /><button className="btn ghost sm" onClick={() => openTxn(detail.txn_id)}>Open full detail</button></>}
        <div style={{ flex: 1 }} />
        <span className="chip warn" title="Only the pause between stages is a presentation setting. Model latencies shown are measured.">Pipeline pacing {eng?.stage_dwell_ms ?? "—"} ms (display only)</span>
        <span className={"chip " + (eng?.models?.provenance === "research" ? "live" : "warn")}>Models: {eng?.models?.provenance}</span>
      </div>

      <Panel title="Analysis pipeline" right={<span className="dim">statuses come from real backend stage events</span>}>
        {!id ? <Empty>Waiting for the first payment…</Empty> :
          <div className="pipe">{STAGES.map(([k, label, I]) => { const s = stages[k]; const st = s?.status || "pending";
            return (<div key={k} className={"pnode " + st}><div className="ic"><I size={17} /></div><b>{label}</b>
              <small>{st === "pending" ? "waiting" : st === "running" ? "running…" : st === "complete" ? (s.score != null ? `score ${score(s.score)}` : s.decision || "done") : st}{s?.ms != null && st !== "running" ? ` · ${ms(s.ms)}` : ""}</small></div>); })}</div>}
        {stages.validation?.status === "failed" && <div className="note bad" style={{ marginTop: 12 }}><AlertTriangle size={15} />{stages.validation.detail}</div>}
        {Object.entries(stages).filter(([, s]: any) => s.status === "unavailable").map(([k, s]: any) => <div key={k} className="note" style={{ marginTop: 8 }}><AlertTriangle size={15} style={{ flexShrink: 0 }} /><div><b>{NAME[k] || k}</b> unavailable for this transaction: {s.detail}</div></div>)}
      </Panel>

      <div className="grid g4">
        {MODELS.map((k) => { const c = comps[k]; const arch = eng?.architecture?.find((a: any) => a.id === k); const st = stages[k]; const ok = c?.state === "complete" || (st?.status === "complete" && st.score != null);
          const val = c?.score ?? st?.score;
          return (<div key={k} className={"mcard" + (!ok && (c || st?.status === "unavailable") ? " na" : "")}>
            <div className="row"><b>{arch?.name || NAME[k]}</b><span className="badge b-mut" style={{ marginLeft: "auto" }}>{arch?.symbol} · {w[k]}</span></div>
            <div className="dim" style={{ fontSize: 11, margin: "4px 0 10px", minHeight: 30 }}>{arch?.role}</div>
            {ok ? <><div className="big-score" style={{ color: val >= 0.65 ? COLORS.crit : val >= 0.35 ? COLORS.warn : COLORS.cyan }}>{score(val)}</div><Meter v={val} color={val >= 0.65 ? COLORS.crit : val >= 0.35 ? COLORS.warn : COLORS.cyan} />
              <div className="dim mono" style={{ marginTop: 6, fontSize: 11 }}>{w[k]} × {score(val)} = {score(w[k] * val, 4)}</div></>
              : st?.status === "running" ? <div className="badge b-info">RUNNING…</div> : c || st?.status === "unavailable" ? <><span className="badge b-warn">UNAVAILABLE</span><div style={{ color: "#fcd34d", fontSize: 11.5, marginTop: 6 }}>{c?.reason || st?.detail}</div></> : <span className="dim">waiting</span>}
            <div className="dim" style={{ fontSize: 10.5, marginTop: 8 }}>Status: {eng?.models?.models?.[k]?.state} · artifacts: {eng?.models?.models?.[k]?.provenance}</div>
          </div>); })}
      </div>

      <div className="grid g2">
        <Panel title="Risk fusion">
          <div className="mono" style={{ fontSize: 15, marginBottom: 10 }}>R = 0.40·B + 0.15·A + 0.25·S + 0.20·G</div>
          {fus ? <>{fus.state === "complete" ? <div className="row"><div className="big-score">{score(fus.score, 4)}</div><LevelBadge l={fus.level} /><span className="dim mono">= {MODELS.map((k) => score(fus.contributions[k], 3)).join(" + ")}</span></div>
            : <div className="note"><AlertTriangle size={15} style={{ flexShrink: 0 }} /><div><b>Fusion unavailable.</b> {fus.reason}<br />The weights are not renormalised; the payment follows the configured fallback policy ({detail?.policy?.fallback}).</div></div>}
            {fus.state === "complete" && <div style={{ marginTop: 12 }}>{MODELS.map((k) => <div key={k} className="row" style={{ margin: "5px 0" }}><span style={{ width: 110 }}>{NAME[k]}</span><div className="grow"><Meter v={fus.contributions[k] / Math.max(0.0001, w[k])} color={COLORS.blue} /></div><span className="mono dim" style={{ width: 120, textAlign: "right" }}>contributes {score(fus.contributions[k], 4)}</span></div>)}</div>}
            <div className="note info" style={{ marginTop: 12 }}><AlertTriangle size={15} style={{ flexShrink: 0 }} /><div>{eng?.models?.calibration_note}</div></div></> : <Empty>Select a transaction</Empty>}
        </Panel>
        <Panel title="SHAP feature attribution (XGBoost only)">
          {detail?.shap?.state === "complete" ? <div style={{ height: 240 }}><ResponsiveContainer><BarChart data={shap} layout="vertical" margin={{ left: 16 }}><XAxis type="number" {...axis} /><YAxis type="category" dataKey="name" width={150} {...axis} /><Tooltip {...tip} formatter={(v: any) => Number(v).toFixed(3)} /><Bar dataKey="v" radius={3}>{shap.map((s: any, i: number) => <Cell key={i} fill={s.v >= 0 ? COLORS.bad : COLORS.cyan} />)}</Bar></BarChart></ResponsiveContainer></div>
            : <Empty>{detail ? `SHAP unavailable${detail.shap?.reason ? ": " + detail.shap.reason : ""}` : "Select a transaction"}</Empty>}
        </Panel>
      </div>

      <div className="grid g2">
        <Panel title="Architecture (as implemented in the research code)">
          {eng?.architecture?.map((a: any) => <div key={a.id} className="row" style={{ padding: "7px 0", borderBottom: "1px dashed #1b2a47" }}><span className="badge b-info">{a.symbol}</span><b style={{ width: 130 }}>{a.name}</b><span className="muted grow">{a.role}</span><span className="mono">w={a.weight}</span></div>)}
          {eng?.non_scoring?.map((a: any) => <div key={a.name} className="row" style={{ padding: "7px 0", borderBottom: "1px dashed #1b2a47" }}><span className="badge b-mut">no score</span><b style={{ width: 130 }}>{a.name}</b><span className="muted grow">{a.role}</span></div>)}
          <div className="dim" style={{ marginTop: 10, fontSize: 11.5 }}>Artifacts: <span className="mono">{eng?.models?.artifact_dir}</span> ({eng?.models?.provenance}). {eng?.models?.provenance === "surrogate" && <b style={{ color: "#fcd34d" }}>Surrogate models were trained on synthetic UPI-like data (PaySim schema) because the PaySim CSV and trained artifacts are not in this repository. Run python train_pipeline.py on the real CSV to use research artifacts.</b>}</div>
        </Panel>
        <Panel title="Known limitations of live inference">
          {(eng?.models?.limitations || []).map((l: string, i: number) => <div key={i} className="row" style={{ alignItems: "flex-start", padding: "5px 0" }}><AlertTriangle size={14} color="#fbbf24" style={{ flexShrink: 0, marginTop: 2 }} /><span style={{ lineHeight: 1.5 }}>{l}</span></div>)}
        </Panel>
      </div>
    </div>
  );
}
