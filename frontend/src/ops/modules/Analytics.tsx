import { useMemo, useState } from "react";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertTriangle, Download } from "lucide-react";
import { api, duration, inr, ms, num, pct, score, useLive } from "../../lib/api";
import { COLORS, Empty, Kpi, LEVEL_COLOR, Panel, SevBadge, axis, tip } from "../ui";

const PALETTE = [COLORS.cyan, COLORS.vio, COLORS.blue, COLORS.warn, COLORS.ok, COLORS.bad, COLORS.orange];
const EV = ["txn_update", "alert", "case", "reset"];

export default function Analytics() {
  const [tab, setTab] = useState<"transactions" | "fraud" | "models" | "operations">("transactions");
  const [f, setF] = useState({ date_from: "", date_to: "", account: "", scenario: "" });
  const qs = useMemo(() => new URLSearchParams(Object.entries(f).filter(([, v]) => v) as any).toString(), [f]);
  const accts = useLive(() => api("/api/ops/accounts"), [], []).data || [];
  const scn = useLive(() => api("/api/demo/scenarios"), [], []).data || [];
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  return (
    <div>
      <div className="toolbar">
        <label className="row" style={{ gap: 6 }}><span className="dim">From</span><input type="date" className="input" value={f.date_from} onChange={(e) => set("date_from", e.target.value)} /></label>
        <label className="row" style={{ gap: 6 }}><span className="dim">To</span><input type="date" className="input" value={f.date_to} onChange={(e) => set("date_to", e.target.value)} /></label>
        <select className="select" value={f.account} onChange={(e) => set("account", e.target.value)}><option value="">All accounts</option>{accts.filter((a: any) => a.kind === "customer").map((a: any) => <option key={a.account_id} value={a.account_id}>{a.name}</option>)}</select>
        <select className="select" value={f.scenario} onChange={(e) => set("scenario", e.target.value)}><option value="">All scenarios</option>{scn.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
        <div style={{ flex: 1 }} />
        <span className="dim">Export CSV</span>
        {["transactions", "alerts", "cases", "audit"].map((k) => <a key={k} className="btn ghost sm" href={`/api/ops/export/${k}.csv?${qs}`} download><Download size={12} />{k}</a>)}
      </div>
      <div className="tabs">{(["transactions", "fraud", "models", "operations"] as const).map((t) => <button key={t} className={"tab" + (tab === t ? " on" : "")} onClick={() => setTab(t)}>{{ transactions: "Transaction analytics", fraud: "Fraud analytics", models: "Model analytics", operations: "Operational analytics" }[t]}</button>)}</div>
      {tab === "transactions" && <TxnTab qs={qs} />}{tab === "fraud" && <FraudTab qs={qs} />}{tab === "models" && <ModelTab qs={qs} />}{tab === "operations" && <OpsTab qs={qs} />}
    </div>
  );
}

function TxnTab({ qs }: { qs: string }) {
  const { data: d } = useLive(() => api("/api/ops/analytics/transactions?" + qs), [qs], EV, 600);
  if (!d) return <Empty>Loading…</Empty>;
  return (<div className="grid" style={{ gap: 14 }}>
    <div className="grid g4"><Kpi label="TOTAL PAYMENT VOLUME" value={inr(d.total_volume)} sub={`${num(d.count)} payments`} /><Kpi label="AVERAGE TRANSACTION VALUE" value={inr(d.avg_value)} /><Kpi label="APPROVAL RATE" value={pct(d.approval_rate)} sub="of finished payments" glow="rgba(52,211,153,.2)" /><Kpi label="REJECTION RATE" value={pct(d.rejection_rate)} sub="declined (all reasons)" glow="rgba(248,113,113,.2)" /></div>
    <div className="grid g2">
      <Panel title="Volume trend" right={`per ${d.bucket_unit}`}><div style={{ height: 230 }}><ResponsiveContainer><AreaChart data={d.trend}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="bucket" {...axis} /><YAxis {...axis} allowDecimals={false} /><Tooltip {...tip} formatter={(v: any, n: any) => [n === "value" ? inr(v) : v, n]} /><Area dataKey="count" stroke={COLORS.cyan} fill={COLORS.cyan} fillOpacity={0.18} /></AreaChart></ResponsiveContainer></div></Panel>
      <Panel title="Hourly distribution"><div style={{ height: 230 }}><ResponsiveContainer><BarChart data={d.hourly}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="hour" {...axis} interval={2} /><YAxis {...axis} allowDecimals={false} /><Tooltip {...tip} /><Bar dataKey="count" fill={COLORS.blue} radius={[3, 3, 0, 0]} /></BarChart></ResponsiveContainer></div></Panel>
    </div>
    <div className="grid g3">
      <Panel title="Daily trend"><div style={{ height: 200 }}><ResponsiveContainer><BarChart data={d.daily}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="day" {...axis} /><YAxis {...axis} allowDecimals={false} /><Tooltip {...tip} /><Bar dataKey="count" fill={COLORS.vio} radius={[3, 3, 0, 0]} /></BarChart></ResponsiveContainer></div></Panel>
      <Panel title="Transaction type (PaySim mapping)"><Donut data={d.types.map((x: any) => ({ name: x.type, value: x.count }))} /></Panel>
      <Panel title="Outcomes"><Donut data={d.outcomes.map((x: any) => ({ name: x.outcome, value: x.count }))} /></Panel>
    </div>
    <Panel title="Decline & failure reasons">{d.decline_reasons.length ? d.decline_reasons.map((r: any) => <div key={r.reason} className="kv"><span>{r.reason.replace(/_/g, " ")}</span><span>{r.count}</span></div>) : <Empty>None</Empty>}</Panel>
  </div>);
}

const Donut = ({ data }: { data: any[] }) => !data.length ? <Empty>No data</Empty> : <div style={{ height: 200 }}><ResponsiveContainer><PieChart><Pie data={data} dataKey="value" nameKey="name" innerRadius={44} outerRadius={74} paddingAngle={2} stroke="none">{data.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} />)}</Pie><Tooltip {...tip} /><Legend wrapperStyle={{ fontSize: 11 }} /></PieChart></ResponsiveContainer></div>;

function FraudTab({ qs }: { qs: string }) {
  const { data: d } = useLive(() => api("/api/ops/analytics/fraud?" + qs), [qs], EV, 600);
  if (!d) return <Empty>Loading…</Empty>;
  const lines = Array.from(new Set(d.account_risk_trend.flatMap((r: any) => Object.keys(r).filter((k) => k !== "bucket"))));
  const co = d.case_outcomes.map((c: any) => ({ name: (c.outcome || c.status).replace(/_/g, " "), value: c.n }));
  return (<div className="grid" style={{ gap: 14 }}>
    <div className="grid g4"><Kpi label="FRAUD ALERTS" value={num(d.alerts_total)} glow="rgba(239,68,68,.22)" />{["CRITICAL", "HIGH", "MEDIUM"].map((s) => <Kpi key={s} label={s + " ALERTS"} value={d.severity[s] || 0} />)}</div>
    <div className="grid g3">
      <Panel title="Fraud alerts over time"><div style={{ height: 210 }}><ResponsiveContainer><BarChart data={d.alert_trend}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="bucket" {...axis} /><YAxis {...axis} allowDecimals={false} /><Tooltip {...tip} /><Bar dataKey="alerts" fill={COLORS.crit} radius={[3, 3, 0, 0]} /></BarChart></ResponsiveContainer></div></Panel>
      <Panel title="Risk distribution"><div style={{ height: 210 }}><ResponsiveContainer><BarChart data={Object.entries(d.risk_levels).map(([k, v]) => ({ k, v }))}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="k" {...axis} /><YAxis {...axis} allowDecimals={false} /><Tooltip {...tip} /><Bar dataKey="v" radius={[3, 3, 0, 0]}>{Object.keys(d.risk_levels).map((k) => <Cell key={k} fill={LEVEL_COLOR[k]} />)}</Bar></BarChart></ResponsiveContainer></div></Panel>
      <Panel title="Investigation outcomes (false-positive tracking)">{co.length ? <Donut data={co} /> : <Empty>No cases closed yet. Resolve a case to populate outcomes.</Empty>}</Panel>
    </div>
    <div className="grid g2">
      <Panel title="High-risk accounts"><table className="t"><thead><tr><th>Account</th><th>Alerts</th><th>Avg risk</th><th>Max risk</th><th>Scored</th></tr></thead><tbody>{d.high_risk_accounts.map((a: any) => <tr key={a.account_id}><td>{a.name}</td><td>{a.alerts}</td><td className="mono">{score(a.avg_risk)}</td><td className="mono">{score(a.max_risk)}</td><td>{a.scored}</td></tr>)}</tbody></table>{!d.high_risk_accounts.length && <Empty>No scored payments</Empty>}</Panel>
      <Panel title="Suspicious beneficiary activity"><table className="t"><thead><tr><th>Beneficiary</th><th>Flagged payments</th><th>Value</th></tr></thead><tbody>{d.suspicious_beneficiaries.map((b: any) => <tr key={b.vpa}><td>{b.receiver}{b.external && <span className="badge b-warn" style={{ marginLeft: 6 }}>EXT</span>}<div className="dim mono" style={{ fontSize: 10.5 }}>{b.vpa}</div></td><td>{b.flagged}</td><td>{inr(b.value)}</td></tr>)}</tbody></table>{!d.suspicious_beneficiaries.length && <Empty>None flagged</Empty>}</Panel>
    </div>
    <div className="grid g2">
      <Panel title="Account-level risk trend (avg fused score per bucket)"><div style={{ height: 230 }}>{lines.length ? <ResponsiveContainer><LineChart data={d.account_risk_trend}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="bucket" {...axis} /><YAxis domain={[0, 1]} {...axis} /><Tooltip {...tip} formatter={(v: any) => Number(v).toFixed(3)} /><Legend wrapperStyle={{ fontSize: 11 }} />{lines.map((l: any, i) => <Line key={l} dataKey={l} stroke={PALETTE[i % PALETTE.length]} connectNulls strokeWidth={1.8} dot={{ r: 2 }} />)}</LineChart></ResponsiveContainer> : <Empty>No data</Empty>}</div></Panel>
      <Panel title="Triggered indicators (policy)">{Object.keys(d.indicator_counts).length ? Object.entries(d.indicator_counts).sort((a: any, b: any) => b[1] - a[1]).map(([k, v]: any) => <div key={k} className="kv"><span>{k.replace(/_/g, " ")}</span><span>{v}</span></div>) : <Empty>None</Empty>}</Panel>
    </div>
  </div>);
}

function Matrix({ row }: { row: any }) {
  const cells = [["TN", row.TN, "b-ok"], ["FP", row.FP, "b-warn"], ["FN", row.FN, "b-bad"], ["TP", row.TP, "b-ok"]];
  return (<div className="mcard"><b style={{ fontSize: 12 }}>{row.Model}</b>
    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4, marginTop: 8 }}>{cells.map(([k, v, c]: any) => <div key={k} className={"badge " + c} style={{ display: "block", textAlign: "center", padding: "7px 2px" }}><div style={{ fontSize: 15 }}>{num(v)}</div><div style={{ fontSize: 9.5, opacity: .8 }}>{k}</div></div>)}</div>
    <div className="dim" style={{ fontSize: 10.5, marginTop: 6 }}>thr {score(row.Threshold, 3)}</div></div>);
}

function ModelTab({ qs }: { qs: string }) {
  const { data: d } = useLive(() => api("/api/ops/analytics/models?" + qs), [qs], EV, 800);
  if (!d) return <Empty>Loading…</Empty>;
  const r = d.research || {};
  const base: any[] = r.strong_baselines || [];
  const abl: any[] = r.ablations || [];
  const cmp = base.map((b) => ({ name: b.Model.replace("Full fused model", "Full fusion").replace(" (FedAvg)", ""), F1: b.F1, "PR-AUC": b["PR-AUC"], "ROC-AUC": b["ROC-AUC"], Recall: b.Recall }));
  const ablc = abl.map((b) => ({ name: b.Model.replace("Ablation: - ", "− ").replace("Full: XGB + IF + LSTM(FedAvg) + HGNN", "Full"), F1: b.F1, Recall: b.Recall, "PR-AUC": b["PR-AUC"] }));
  const sur = d.surrogate;
  return (<div className="grid" style={{ gap: 14 }}>
    <div className="note"><AlertTriangle size={16} style={{ flexShrink: 0 }} /><div><b>Historical PaySim evaluation (below) ≠ live application metrics.</b> {d.notes.join(" ")}</div></div>
    {!r.full_model ? <Empty>results/final_summary.json not found</Empty> : <>
      <Panel title="A · Historical research results — PaySim held-out test split" right={<span className="dim">{r.rows?.toLocaleString()} rows · seed 42 · test {r.split?.test} · threshold {score(r.threshold, 3)} chosen on validation</span>}>
        <div className="tbl-wrap" style={{ border: 0 }}><table className="t"><thead><tr><th>Model</th><th>Precision</th><th>Recall</th><th>F1</th><th>ROC-AUC</th><th>PR-AUC</th><th>TN</th><th>FP</th><th>FN</th><th>TP</th></tr></thead><tbody>
          {base.map((b) => <tr key={b.Model} style={b.Model === "Full fused model" ? { background: "rgba(34,211,238,.06)" } : undefined}><td><b>{b.Model}</b></td>{["Precision", "Recall", "F1", "ROC-AUC", "PR-AUC"].map((k) => <td key={k} className="mono">{score(b[k])}</td>)}{["TN", "FP", "FN", "TP"].map((k) => <td key={k} className="mono">{b[k]}</td>)}</tr>)}</tbody></table></div>
        <div className="dim" style={{ marginTop: 8, fontSize: 11.5 }}>The test split contains only {r.class_distribution?.find((c: any) => c.split === "test")?.fraud ?? 12} fraud cases, so every rate has very wide uncertainty. XGBoost alone is a strong baseline on this proxy data; the full fusion's recall (0.33) is lower — shown unaltered.</div>
      </Panel>
      <div className="grid g2">
        <Panel title="Model comparison"><div style={{ height: 280 }}><ResponsiveContainer><BarChart data={cmp}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="name" {...axis} interval={0} angle={-18} textAnchor="end" height={60} /><YAxis domain={[0, 1]} {...axis} /><Tooltip {...tip} formatter={(v: any) => Number(v).toFixed(3)} /><Legend wrapperStyle={{ fontSize: 11 }} /><Bar dataKey="F1" fill={COLORS.cyan} /><Bar dataKey="PR-AUC" fill={COLORS.vio} /><Bar dataKey="ROC-AUC" fill={COLORS.blue} /></BarChart></ResponsiveContainer></div></Panel>
        <Panel title="Ablation analysis (fusion with a component zeroed)"><div style={{ height: 280 }}><ResponsiveContainer><BarChart data={ablc}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="name" {...axis} interval={0} angle={-12} textAnchor="end" height={60} /><YAxis domain={[0, 1]} {...axis} /><Tooltip {...tip} formatter={(v: any) => Number(v).toFixed(3)} /><Legend wrapperStyle={{ fontSize: 11 }} /><Bar dataKey="F1" fill={COLORS.cyan} /><Bar dataKey="Recall" fill={COLORS.ok} /><Bar dataKey="PR-AUC" fill={COLORS.vio} /></BarChart></ResponsiveContainer></div>
          <div className="dim" style={{ fontSize: 11.5 }}>Removing the HGNN term raised F1 on this split (0.50 → 0.96). This is a genuine research finding that is not hidden; with 12 positives it is not statistically conclusive.</div></Panel>
      </div>
      <Panel title="Confusion matrices (test split, validation-selected thresholds)"><div className="grid g5" style={{ gridTemplateColumns: "repeat(auto-fill,minmax(150px,1fr))" }}>{base.map((b) => <Matrix key={b.Model} row={b} />)}</div></Panel>
      <Panel title="Ablation table"><div className="tbl-wrap" style={{ border: 0 }}><table className="t"><thead><tr><th>Variant</th><th>Precision</th><th>Recall</th><th>F1</th><th>ROC-AUC</th><th>PR-AUC</th><th>FN</th><th>TP</th></tr></thead><tbody>{abl.map((b) => <tr key={b.Model}><td>{b.Model}</td>{["Precision", "Recall", "F1", "ROC-AUC", "PR-AUC"].map((k) => <td key={k} className="mono">{score(b[k])}</td>)}<td>{b.FN}</td><td>{b.TP}</td></tr>)}</tbody></table></div></Panel>
    </>}
    {sur && <Panel title="B · Bootstrap surrogate models (what is currently serving live inference)" right={<span className="chip warn">SURROGATE DATA</span>}>
      <div className="note" style={{ marginBottom: 10 }}>{sur.warning} {sur.fraud_rows} labelled fraud rows of {sur.rows}; {sur.test_positive} in test.</div>
      <table className="t"><thead><tr><th>Model</th><th>Precision</th><th>Recall</th><th>F1</th><th>ROC-AUC</th><th>PR-AUC</th></tr></thead><tbody>{Object.values(sur.models).map((m: any) => <tr key={m.Model}><td>{m.Model}</td>{["Precision", "Recall", "F1", "ROC-AUC", "PR-AUC"].map((k) => <td key={k} className="mono">{score(m[k])}</td>)}</tr>)}</tbody></table></Panel>}
    <Panel title={`C · Live application model behaviour (${d.live_transactions} scored payments, NO ground truth)`}>
      <div className="grid g5">{["xgboost", "isolation_forest", "lstm", "hgnn", "fusion"].map((k) => { const l = d.live[k]; const h = l.hist.map((v: number, i: number) => ({ bin: (i / 10).toFixed(1), v })); return (
        <div key={k} className="mcard"><b style={{ fontSize: 12 }}>{{ xgboost: "XGBoost", isolation_forest: "Isolation Forest", lstm: "LSTM", hgnn: "HGNN", fusion: "Fusion" }[k]}</b>
          <div className="dim" style={{ fontSize: 11, margin: "4px 0" }}>scored {l.scored} · unavailable {l.unavailable} · mean {score(l.mean)}</div>
          <div style={{ height: 90 }}><ResponsiveContainer><BarChart data={h}><XAxis dataKey="bin" {...axis} fontSize={9} /><Tooltip {...tip} /><Bar dataKey="v" fill={k === "fusion" ? COLORS.cyan : COLORS.blue} radius={[2, 2, 0, 0]} /></BarChart></ResponsiveContainer></div>
          {l.reasons && Object.entries(l.reasons).map(([rs, n]: any) => <div key={rs} style={{ color: "#fcd34d", fontSize: 10.5 }}>{n}× {rs}</div>)}</div>); })}</div>
      <div className="dim" style={{ marginTop: 8, fontSize: 11.5 }}>Score histograms (0–1). Live payments have no fraud label, so precision/recall/ROC cannot be computed here. Analyst case outcomes (Fraud analytics → investigation outcomes) are the only feedback signal.</div>
    </Panel>
  </div>);
}

function OpsTab({ qs }: { qs: string }) {
  const { data: d } = useLive(() => api("/api/ops/analytics/operations?" + qs), [qs], [...EV, "adapter"], 600);
  if (!d) return <Empty>Loading…</Empty>;
  return (<div className="grid" style={{ gap: 14 }}>
    <div className="grid g4"><Kpi label="AVG PAYMENT PROCESSING" value={ms(d.avg_processing_ms)} sub={`p95 ${ms(d.p95_processing_ms)} (includes display pacing)`} /><Kpi label="ALERT RESOLUTION TIME" value={duration(d.avg_alert_resolution_s)} sub={`${d.resolved_cases} resolved cases`} /><Kpi label="AWAITING REVIEW" value={d.awaiting_review} glow="rgba(251,191,36,.2)" /><Kpi label="MODEL AVAILABILITY" value={`${Object.values(d.model_availability).filter((m: any) => m.state === "ready").length}/${Object.keys(d.model_availability).length}`} /></div>
    <div className="grid g2">
      <Panel title="Processing time per payment"><div style={{ height: 220 }}>{d.processing_series.length ? <ResponsiveContainer><LineChart data={d.processing_series}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="i" {...axis} /><YAxis {...axis} /><Tooltip {...tip} formatter={(v: any) => ms(v)} /><Line dataKey="ms" stroke={COLORS.cyan} strokeWidth={2} dot={false} /></LineChart></ResponsiveContainer> : <Empty>No data</Empty>}</div></Panel>
      <Panel title="Policy decision distribution"><Donut data={Object.entries(d.decision_distribution).map(([k, v]) => ({ name: k.replace("_", " "), value: v }))} /></Panel>
    </div>
    <div className="grid g2">
      <Panel title="Model availability">{Object.entries(d.model_availability).map(([k, m]: any) => <div key={k} className="kv"><span>{k}</span><span><span className={"badge " + (m.state === "ready" ? "b-ok" : "b-warn")}>{m.state.toUpperCase()}</span>{m.reason && <div className="dim" style={{ fontSize: 10.5, maxWidth: 360 }}>{m.reason}</div>}</span></div>)}</Panel>
      <Panel title="Connector health (SIMULATED)"><table className="t"><thead><tr><th>Connector</th><th>Status</th><th>Requests</th><th>Failures</th><th>Avg latency</th></tr></thead><tbody>{d.connectors.map((c: any) => <tr key={c.name}><td>{c.label}</td><td><span className={"badge " + (c.status === "CONNECTED" ? "b-ok" : c.status === "DISABLED" ? "b-mut" : "b-warn")}>{c.status}</span></td><td>{c.requests}</td><td>{c.failures}</td><td className="mono">{ms(c.avg_latency_ms)}</td></tr>)}</tbody></table></Panel>
    </div>
  </div>);
}
