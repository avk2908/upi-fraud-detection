import { useState } from "react";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertTriangle, Check, FileSearch, Flag, Pause, Play, ShieldAlert, X } from "lucide-react";
import { api, dateTime, inr, ms, score, time, useLive } from "../lib/api";
import { COLORS, DecisionBadge, LevelBadge, Meter, Panel, SevBadge, StatusBadge, axis, tip, useOps } from "./ui";

const NAMES: Record<string, string> = { xgboost: "XGBoost", isolation_forest: "Isolation Forest", lstm: "LSTM (FedAvg)", hgnn: "HGNN" };
const SYMB: Record<string, string> = { xgboost: "B", isolation_forest: "A", lstm: "S", hgnn: "G" };
const W: Record<string, number> = { xgboost: 0.4, isolation_forest: 0.15, lstm: 0.25, hgnn: 0.2 };
const SRC: Record<string, string> = { MODEL: "b-vio", RULE: "b-info", FALLBACK: "b-warn", LIMIT: "b-bad", VALIDATION: "b-mut", SHAP: "b-vio", CUSTOMER: "b-orange" };

export default function TxnDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const { analyst, openAccount } = useOps();
  const { data: d, reload } = useLive(() => api(`/api/ops/transactions/${id}`), [id], ["txn_update", "stage", "audit", "alert", "case"], 300);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showFeat, setShowFeat] = useState(false);

  if (!d) return <><div className="drawer-back" onClick={onClose} /><div className="drawer"><div className="empty">Loading…</div></div></>;
  const act = async (action: string) => {
    setBusy(true); setErr(null);
    try { await api(`/api/ops/transactions/${id}/action`, { action, analyst, reason }); setReason(""); reload(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const pending = d.status === "UNDER_REVIEW" || d.status === "ON_HOLD";
  const comps = d.components || {};
  const shap = (d.shap?.items || []).slice(0, 10).map((s: any) => ({ name: s.label, v: s.contribution, value: s.value }));
  const fus = d.fusion;

  return (
    <>
      <div className="drawer-back" onClick={onClose} />
      <div className="drawer">
        <div className="row" style={{ marginBottom: 14 }}>
          <div className="grow"><div className="dim" style={{ fontSize: 11, letterSpacing: ".1em" }}>TRANSACTION</div><div className="mono" style={{ fontSize: 18, fontWeight: 700 }}>{d.txn_id}</div>
            <div className="dim mono" style={{ fontSize: 11 }}>corr {d.correlation_id} · run {d.run_id}</div></div>
          <StatusBadge s={d.status} /><DecisionBadge d={d.decision} src={d.decision_source} />
          <button className="btn ghost sm" onClick={onClose}><X size={14} /></button>
        </div>

        <div className="grid g2" style={{ marginBottom: 14 }}>
          <Panel title="Payment">
            <div className="kv"><span>Sender</span><span><button className="lnk" onClick={() => openAccount(d.sender_id)}>{d.sender_name}</button> <span className="dim mono">{d.sender_id}</span></span></div>
            <div className="kv"><span>Recipient</span><span>{d.receiver && !d.external ? <button className="lnk" onClick={() => openAccount(d.receiver_id)}>{d.receiver_name}</button> : d.receiver_name}{d.external && <span className="badge b-warn" style={{ marginLeft: 6 }}>EXTERNAL</span>}</span></div>
            <div className="kv"><span>UPI ID</span><span className="mono">{d.receiver_vpa}</span></div>
            <div className="kv"><span>Amount</span><span style={{ fontWeight: 700 }}>{inr(d.amount, 2)}</span></div>
            <div className="kv"><span>Type / channel</span><span>{d.txn_type} · {d.channel}</span></div>
            <div className="kv"><span>Scenario</span><span>{d.scenario_id || "—"} <span className="dim">({d.source})</span></span></div>
            <div className="kv"><span>Idempotency key</span><span className="mono">{d.idempotency_key}</span></div>
            <div className="kv"><span>Created</span><span>{dateTime(d.created_at)}</span></div>
            <div className="kv"><span>Processing time</span><span>{ms(d.processing_ms)}</span></div>
          </Panel>
          <Panel title="Money state">
            <div className="kv"><span>Authorised</span><span>{d.authorised ? <span className="badge b-ok">YES</span> : <span className="badge b-mut">NO</span>}</span></div>
            <div className="kv"><span>Funds on hold</span><span>{d.hold_state === "HELD" ? <span className="badge b-orange">RESERVED</span> : <span className="badge b-mut">{d.hold_state}</span>}</span></div>
            <div className="kv"><span>Settlement</span><span>{d.settlement_status === "SETTLED" ? <span className="badge b-ok">SETTLED {time(d.settled_at)}</span> : <span className="badge b-mut">NOT SETTLED</span>}</span></div>
            <div className="kv"><span>Reason category</span><span>{d.reason_category || "—"}</span></div>
            <div className="kv"><span>Customer saw</span><span style={{ textAlign: "left", maxWidth: 260 }}>{d.customer_message || "—"}</span></div>
            {d.ledger?.length > 0 && <div style={{ marginTop: 10 }}><div className="dim" style={{ fontSize: 10.5, letterSpacing: ".1em", marginBottom: 4 }}>LEDGER ENTRIES</div>{d.ledger.map((l: any) => <div key={l.entry_id} className="kv"><span>{l.kind} · {l.account_id}</span><span className="mono">{inr(l.amount, 2)} → bal {inr(l.balance_after)} / held {inr(l.held_after)}</span></div>)}</div>}
          </Panel>
        </div>

        {pending && (
          <Panel title="Analyst decision" className="" style={{ marginBottom: 14, borderColor: "rgba(251,191,36,.4)" }}>
            <div className="note" style={{ marginBottom: 10 }}><ShieldAlert size={16} style={{ flexShrink: 0 }} /><div>This payment is <b>{d.status.replace("_", " ")}</b>. Funds are reserved, not settled. A model score is decision support, not proof of fraud. Acting as <b>{analyst}</b>. Every action needs a reason and is audited.</div></div>
            <textarea className="input" style={{ width: "100%", minHeight: 52 }} placeholder="Reason / investigation note (required for approve, release, reject)" value={reason} onChange={(e) => setReason(e.target.value)} />
            <div className="row" style={{ marginTop: 10, flexWrap: "wrap" }}>
              {d.status === "UNDER_REVIEW" && <button className="btn ok" disabled={busy || reason.length < 3} onClick={() => act("approve")}><Check size={14} />Approve</button>}
              {d.status === "ON_HOLD" && <button className="btn ok" disabled={busy || reason.length < 3} onClick={() => act("release")}><Play size={14} />Release from hold</button>}
              <button className="btn danger" disabled={busy || reason.length < 3} onClick={() => act("reject")}><X size={14} />Reject</button>
              <button className="btn ghost" disabled={busy} onClick={() => act("review")}><FileSearch size={14} />Start review</button>
              <button className="btn warn" disabled={busy} onClick={() => act("escalate")}><Flag size={14} />Escalate</button>
            </div>
            {err && <div className="note bad" style={{ marginTop: 10 }}>{err}</div>}
          </Panel>
        )}

        <Panel title="AI risk assessment" right={<span className="mono">{fus?.formula || "R = 0.40·B + 0.15·A + 0.25·S + 0.20·G"}</span>} style={{ marginBottom: 14 }}>
          {!d.components ? <div className="empty">No model assessment: this payment was stopped before risk analysis{d.reason_category ? ` (${d.reason_category.replace(/_/g, " ").toLowerCase()})` : ""}.</div> : <>
            <div className="grid g4">
              {Object.keys(NAMES).map((k) => { const c = comps[k] || {}; const ok = c.state === "complete";
                return (<div key={k} className={"mcard" + (ok ? "" : " na")}>
                  <div className="row"><b style={{ fontSize: 12 }}>{NAMES[k]}</b><span className="badge b-mut" style={{ marginLeft: "auto" }}>{SYMB[k]} · w {W[k]}</span></div>
                  {ok ? <><div className="big-score" style={{ color: c.score >= 0.65 ? COLORS.crit : c.score >= 0.35 ? COLORS.warn : COLORS.cyan }}>{score(c.score)}</div><Meter v={c.score} color={c.score >= 0.65 ? COLORS.crit : c.score >= 0.35 ? COLORS.warn : COLORS.cyan} />
                    <div className="dim" style={{ marginTop: 6, fontSize: 11 }}>contributes {W[k]} × {score(c.score)} = <b style={{ color: "#e7eefb" }}>{score(W[k] * c.score, 4)}</b></div><div className="dim" style={{ fontSize: 10.5, marginTop: 4 }}>{c.note}</div><div className="dim" style={{ fontSize: 10.5 }}>{ms(c.latency_ms)}</div></>
                    : <><div className="badge b-warn" style={{ marginTop: 8 }}>UNAVAILABLE</div><div style={{ fontSize: 11.5, marginTop: 8, color: "#fcd34d", lineHeight: 1.4 }}>{c.reason}</div></>}
                </div>); })}
            </div>
            <div className="row" style={{ marginTop: 14, padding: 14, border: "1px solid var(--line2)", borderRadius: 12, background: "#0a1226" }}>
              <div><div className="dim" style={{ fontSize: 10.5, letterSpacing: ".1em" }}>FUSED RISK SCORE</div>
                {fus?.state === "complete" ? <div className="big-score">{score(fus.score, 4)} <LevelBadge l={fus.level} /></div> : <div className="big-score" style={{ color: COLORS.warn }}>UNAVAILABLE</div>}</div>
              <div className="grow mono dim" style={{ fontSize: 11.5, paddingLeft: 14, lineHeight: 1.7 }}>
                {fus?.state === "complete" ? <>R = {Object.keys(NAMES).map((k) => `${W[k]}×${score(comps[k].score)}`).join(" + ")} = <b style={{ color: "#e7eefb" }}>{score(fus.score, 4)}</b></> : <span style={{ color: "#fcd34d" }}>{fus?.reason}<br />Fusion is not renormalised over missing components; payment routed by the configured fallback policy.</span>}</div>
            </div>
            <div className="note info" style={{ marginTop: 10 }}><AlertTriangle size={15} style={{ flexShrink: 0 }} /><div>{fus?.calibration_note}</div></div></>}
        </Panel>

        <div className="grid g2" style={{ marginBottom: 14 }}>
          <Panel title="Payment policy decision" right={<span className="dim">separate from AI risk</span>}>
            {d.policy ? <>
              <div className="row" style={{ marginBottom: 8 }}><DecisionBadge d={d.policy.decision} src={d.policy.decision_source} />{d.policy.severity && <SevBadge s={d.policy.severity} />}</div>
              {(d.reasons || []).length === 0 ? <div className="dim">No rule or threshold triggered.</div> : d.reasons.map((r: any, i: number) => <div key={i} className="row" style={{ alignItems: "flex-start", padding: "5px 0" }}><span className={"badge " + (SRC[r.source] || "b-mut")}>{r.source}</span><span style={{ lineHeight: 1.45 }}>{r.text}</span></div>)}
              <div className="dim" style={{ marginTop: 8, fontSize: 11 }}>Thresholds: review ≥ {d.policy.thresholds?.review} · hold ≥ {d.policy.thresholds?.hold} · decline ≥ {d.policy.thresholds?.decline} · fallback {d.policy.fallback}</div></>
              : <div className="dim">{(d.reasons || [])[0]?.text || "No policy evaluation (stopped earlier in the lifecycle)."}</div>}
            {d.decisions?.length > 0 && <div style={{ marginTop: 12 }}><div className="dim" style={{ fontSize: 10.5, letterSpacing: ".1em" }}>ANALYST DECISIONS</div>{d.decisions.map((x: any) => <div key={x.id} className="kv"><span>{x.actor} · {x.action}</span><span style={{ textAlign: "left", maxWidth: 240 }}>{x.reason}</span></div>)}</div>}
          </Panel>
          <Panel title="SHAP · XGBoost explanation" right={d.shap?.state === "complete" ? <span className="dim">{d.shap.space}</span> : null}>
            {d.shap?.state === "complete" ? <>
              <div style={{ height: 250 }}><ResponsiveContainer><BarChart data={shap} layout="vertical" margin={{ left: 20, right: 12 }}><XAxis type="number" {...axis} /><YAxis type="category" dataKey="name" width={150} {...axis} /><Tooltip {...tip} formatter={(v: any, _n: any, p: any) => [`${Number(v).toFixed(3)} (value ${Number(p.payload.value).toLocaleString("en-IN", { maximumFractionDigits: 2 })})`, "SHAP"]} />
                <Bar dataKey="v" radius={3}>{shap.map((s: any, i: number) => <Cell key={i} fill={s.v >= 0 ? COLORS.bad : COLORS.cyan} />)}</Bar></BarChart></ResponsiveContainer></div>
              <div className="dim" style={{ fontSize: 11 }}>Red raises XGBoost risk, cyan lowers it. SHAP explains the XGBoost component only (not the fused score) and is decision support, not proof.</div></>
              : <div className="note"><AlertTriangle size={15} />SHAP unavailable: {d.shap?.reason || "no assessment"}</div>}
          </Panel>
        </div>

        {(d.alerts?.length > 0 || d.cases?.length > 0) && <Panel title="Alerts & cases" style={{ marginBottom: 14 }}>
          {d.alerts.map((a: any) => <div key={a.alert_id} className="row" style={{ padding: "5px 0" }}><SevBadge s={a.severity} /><span className="mono">{a.alert_id}</span><span className="badge b-mut">{a.status}</span><span className="dim grow" style={{ textAlign: "right" }}>{a.indicators.map((i: any) => i.text).slice(0, 2).join(" · ")}</span></div>)}
          {d.cases.map((c: any) => <div key={c.case_id} className="row" style={{ padding: "5px 0" }}><span className="badge b-vio">CASE</span><span className="mono">{c.case_id}</span><span className="badge b-mut">{c.status}</span><span>{c.priority}</span><span className="dim">{c.assignee || "unassigned"}</span></div>)}
        </Panel>}

        <div className="grid g2" style={{ marginBottom: 14 }}>
          <Panel title="Audit timeline (this correlation ID)"><div className="tl">{d.audit.map((a: any) => <div key={a.id}><b style={{ fontSize: 12 }}>{a.action}</b> <span className={"badge " + (a.status === "OK" ? "b-ok" : "b-warn")}>{a.status}</span><small>{time(a.ts)} · {a.actor}</small></div>)}</div></Panel>
          <Panel title="Connector calls (SIMULATED)">{d.connector_calls.map((c: any, i: number) => <div key={i} className="kv"><span>{c.adapter} · {c.op}</span><span><span className={"badge " + (c.status === "OK" ? "b-ok" : "b-warn")}>{c.status}</span> <span className="mono">{ms(c.latency_ms)}</span></span></div>)}</Panel>
        </div>

        {d.features && <Panel title="Engineered model input (18 features)" right={<button className="lnk" onClick={() => setShowFeat(!showFeat)}>{showFeat ? "hide" : "show"}</button>}>
          {showFeat && <div className="grid g2">{Object.entries(d.features).map(([k, v]: any) => <div key={k} className="kv"><span className="mono">{k}</span><span className="mono">{Number(v).toLocaleString("en-IN", { maximumFractionDigits: 3 })}</span></div>)}</div>}
          {d.signals && <div className="dim" style={{ marginTop: 8, fontSize: 11.5 }}>Signals: new beneficiary {String(d.signals.new_beneficiary)} · prior txns {d.signals.prior_transactions} · velocity ({d.signals.velocity_window_min} min window) {d.signals.velocity} · amount ratio {d.signals.amount_ratio ? d.signals.amount_ratio.toFixed(1) + "×" : "n/a"}</div>}
        </Panel>}
      </div>
    </>
  );
}
