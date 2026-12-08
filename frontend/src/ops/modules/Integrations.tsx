import { useState } from "react";
import { Bolt, PlugZap, RefreshCw } from "lucide-react";
import { api, dateTime, ms, num, time, useLive } from "../../lib/api";
import { Empty, Panel, Sim, Switch, useOps } from "../ui";

const DESC: Record<string, string> = {
  upi_gateway: "Validates VPA format, amount and self-payment; issues a simulated gateway authorisation. Not NPCI / UPI.",
  core_banking: "Account lookup, beneficiary resolution, authorisation holds and atomic settlement against the demo ledger.",
  fraud_detection: "Wraps the in-process PAYGUARD risk models (XGBoost, Isolation Forest, LSTM, HGNN, SHAP) behind the connector contract. Inference is real; the connector layer is simulated.",
  kyc: "Returns the KYC status stored on the synthetic account. Not a real KYC provider.",
  notification: "Writes simulated push/SMS notifications to the customer app.",
  case_management: "Opens investigation cases for HIGH/CRITICAL alerts or on analyst request.",
};

export default function Integrations() {
  const { analyst } = useOps();
  const { data, reload } = useLive(() => api("/api/ops/adapters"), [], ["adapter", "reset"], 400);
  if (!data) return <Empty>Loading…</Empty>;
  return (
    <div className="grid" style={{ gap: 14 }}>
      <div className="note info"><PlugZap size={16} style={{ flexShrink: 0 }} /><div><b>All connectors are SIMULATED.</b> This demo is not connected to UPI, NPCI, any bank or any KYC infrastructure. Each integration is an abstract <i>port</i> with a simulated implementation, so an authorised real integration can later replace it without changing the orchestrator.</div></div>
      <div className="grid g2">{data.map((a: any) => <Card key={a.name} a={a} analyst={analyst} reload={reload} />)}</div>
    </div>
  );
}

function Card({ a, analyst, reload }: any) {
  const [cfg, setCfg] = useState({ timeout_ms: a.timeout_ms, retries: a.retries, base_latency_ms: a.base_latency_ms, failure_rate: a.failure_rate });
  const [test, setTest] = useState<any>(null);
  const [logs, setLogs] = useState(false);
  const [busy, setBusy] = useState(false);
  const put = (body: any) => api(`/api/ops/adapters/${a.name}`, { ...body, analyst }, "PUT").then(reload).catch((e) => alert(e.message));
  const status = !a.enabled ? "DISABLED" : a.status;
  return (
    <Panel title={<><span>{a.label}</span><Sim /></>} right={<Switch on={!!a.enabled} onChange={(v) => put({ enabled: v ? 1 : 0 })} />}>
      <div className="dim" style={{ marginBottom: 10, lineHeight: 1.5 }}>{DESC[a.name]}</div>
      <div className="row" style={{ marginBottom: 10, flexWrap: "wrap" }}>
        <span className={"badge " + (status === "CONNECTED" ? "b-ok" : status === "DISABLED" ? "b-mut" : "b-warn")}>{status}</span>
        <span className="badge b-mut">{a.enabled ? "ENABLED" : "DISABLED"}</span><span className="badge b-vio mono">{a.port}</span><span className="badge b-mut mono">{a.implementation}</span></div>
      <div className="grid g3" style={{ gap: 8, marginBottom: 10 }}>
        <div className="mcard"><div className="dim" style={{ fontSize: 10.5 }}>REQUESTS</div><b style={{ fontSize: 18 }}>{num(a.req_count)}</b></div>
        <div className="mcard"><div className="dim" style={{ fontSize: 10.5 }}>SUCCESS / FAILURE</div><b style={{ fontSize: 18 }}><span style={{ color: "#6ee7b7" }}>{num(a.ok_count)}</span> / <span style={{ color: a.fail_count ? "#fca5a5" : undefined }}>{num(a.fail_count)}</span></b></div>
        <div className="mcard"><div className="dim" style={{ fontSize: 10.5 }}>LATENCY (last / avg)</div><b style={{ fontSize: 18 }}>{ms(a.last_latency_ms)} <span className="dim" style={{ fontSize: 12 }}>/ {ms(a.avg_latency_ms)}</span></b></div>
      </div>
      <div className="kv"><span>Last successful interaction</span><span>{a.last_success ? dateTime(a.last_success) + " " + time(a.last_success) : "—"}</span></div>
      {a.last_error && <div className="kv"><span>Last error</span><span style={{ color: "#fca5a5" }}>{a.last_error}</span></div>}
      <div className="grid g4" style={{ gap: 8, margin: "12px 0" }}>
        {([["timeout_ms", "Timeout ms"], ["retries", "Retries"], ["base_latency_ms", "Base latency ms"], ["failure_rate", "Injected fail rate"]] as const).map(([k, l]) => <label key={k}><div className="dim" style={{ fontSize: 10.5 }}>{l}</div><input className="input" style={{ width: "100%" }} type="number" step={k === "failure_rate" ? 0.05 : 1} value={(cfg as any)[k]} onChange={(e) => setCfg({ ...cfg, [k]: e.target.value })} onBlur={() => put({ [k]: Number((cfg as any)[k]) })} /></label>)}
      </div>
      <div className="row" style={{ flexWrap: "wrap" }}>
        <button className="btn sm" disabled={busy} onClick={async () => { setBusy(true); setTest(await api(`/api/ops/adapters/${a.name}/test`, {})); setBusy(false); reload(); }}><RefreshCw size={12} />Test connection</button>
        <button className="btn sm warn" onClick={() => put({ fail_next: (a.fail_next || 0) + 1 })} title="The next call to this connector fails (to demonstrate a technical failure)"><Bolt size={12} />Fail next call{a.fail_next ? ` (${a.fail_next} queued)` : ""}</button>
        <button className="btn ghost sm" onClick={() => setLogs(!logs)}>{logs ? "Hide" : "Show"} request logs</button>
        {test && <span className={"badge " + (test.ok ? "b-ok" : "b-bad")}>{test.ok ? `OK · ${ms(test.latency_ms)}` : test.error}</span>}
      </div>
      {logs && <div className="tbl-wrap" style={{ marginTop: 10, maxHeight: 220 }}><table className="t"><thead><tr><th>Time</th><th>Op</th><th>Status</th><th>ms</th><th>Request → response</th></tr></thead><tbody>{a.logs.map((l: any) => <tr key={l.id}><td className="mono">{time(l.ts)}</td><td>{l.op}</td><td><span className={"badge " + (l.status === "OK" ? "b-ok" : "b-warn")}>{l.status}{l.attempt > 1 ? ` #${l.attempt}` : ""}</span></td><td className="mono">{l.latency_ms?.toFixed(0)}</td><td className="mono dim" style={{ whiteSpace: "normal", maxWidth: 360, fontSize: 10.5 }}>{l.request} → {l.response}</td></tr>)}</tbody></table>{!a.logs.length && <Empty>No interactions yet</Empty>}</div>}
    </Panel>
  );
}
