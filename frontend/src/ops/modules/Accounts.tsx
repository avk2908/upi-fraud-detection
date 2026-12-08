import { useEffect, useState } from "react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertTriangle, ShieldAlert } from "lucide-react";
import { api, dateTime, inr, score, time, useLive } from "../../lib/api";
import { COLORS, Empty, LevelBadge, Panel, SevBadge, StatusBadge, axis, tip, useOps } from "../ui";
import Graph from "../Graph";

export default function Accounts({ focus }: { focus: string | null }) {
  const { openTxn } = useOps();
  const list = useLive(() => api("/api/ops/accounts"), [], ["txn_update", "reset", "alert"], 600);
  const [sel, setSel] = useState<string | null>(focus);
  const [view, setView] = useState<"profile" | "network">("profile");
  useEffect(() => { if (focus) setSel(focus); }, [focus]);
  useEffect(() => { if (!sel && list.data?.length) setSel(list.data.find((a: any) => a.kind === "customer")?.account_id); }, [list.data]);
  const accts = list.data || [];

  return (
    <div className="grid g12" style={{ alignItems: "start", gridTemplateColumns: "300px 1fr" }}>
      <Panel title="Accounts" style={{ position: "sticky", top: 80 }}>
        <div style={{ maxHeight: "calc(100vh - 210px)", overflowY: "auto" }}>
          <button className={"scn"} style={{ width: "100%", marginBottom: 8, borderColor: view === "network" ? "var(--cyan)" : undefined }} onClick={() => setView("network")}><b>Whole network graph</b><span>Account–Transaction graph of all live payments</span></button>
          {accts.map((a: any) => <button key={a.account_id} className="scn" style={{ width: "100%", marginBottom: 6, borderColor: sel === a.account_id && view === "profile" ? "var(--cyan)" : undefined }} onClick={() => { setSel(a.account_id); setView("profile"); }}>
            <div className="row"><b>{a.name}</b>{a.active_alerts > 0 && <span className="badge b-crit" style={{ marginLeft: "auto" }}>{a.active_alerts} alert{a.active_alerts > 1 ? "s" : ""}</span>}</div>
            <span className="mono">{a.upi_id}</span><span>{a.kind === "merchant" ? "Merchant" : `Bal ${inr(a.balance)}${a.held ? ` · held ${inr(a.held)}` : ""}`}{a.avg_risk != null ? ` · avg risk ${score(a.avg_risk, 2)}` : ""}</span></button>)}
        </div>
      </Panel>
      {view === "network" ? <Network /> : sel ? <Profile id={sel} /> : <Panel><Empty>Select an account</Empty></Panel>}
    </div>
  );
}

function Network() {
  const [limit, setLimit] = useState(120);
  const [seed, setSeed] = useState(false);
  const { data } = useLive(() => api(`/api/ops/graph?limit=${limit}&include_seed=${seed}`), [limit, seed], ["txn_update", "reset"], 800);
  const [selNode, setSelNode] = useState<any>(null);
  return (
    <div className="grid" style={{ gap: 14 }}>
      <div className="toolbar" style={{ marginBottom: 0 }}><span className="muted">Last</span><select className="select" value={limit} onChange={(e) => setLimit(+e.target.value)}>{[40, 80, 120, 250].map((n) => <option key={n}>{n}</option>)}</select><span className="muted">transactions</span>
        <label className="row" style={{ gap: 6 }}><input type="checkbox" checked={seed} onChange={(e) => setSeed(e.target.checked)} />include seeded history</label></div>
      {data ? <GraphBlock data={data} sel={selNode} setSel={setSelNode} /> : <Empty>Loading…</Empty>}
    </div>
  );
}

export function GraphBlock({ data, sel, setSel, height = 500 }: any) {
  const { openTxn, openAccount } = useOps();
  const edges = sel ? data.edges.filter((e: any) => e.source === sel.id || e.target === sel.id) : [];
  const byId = Object.fromEntries(data.nodes.map((n: any) => [n.id, n]));
  const neigh = edges.map((e: any) => byId[e.source === sel.id ? e.target : e.source]).filter(Boolean);
  return (
    <div className="grid g21" style={{ alignItems: "start" }}>
      <Graph data={data} selected={sel?.id || null} onSelect={setSel} height={height} />
      <Panel title="Node inspector">
        {!sel ? <div className="dim" style={{ lineHeight: 1.6 }}>Click an account or transaction node to inspect its connected transactions.<div className="note info" style={{ marginTop: 10 }}><div>{data.note}</div></div></div> : <>
          <div className="row"><span className={"badge " + (sel.type === "account" ? "b-info" : "b-vio")}>{sel.type.toUpperCase()}</span><b>{sel.type === "account" ? sel.label : sel.id}</b></div>
          {sel.type === "account" ? <>
            <div className="kv"><span>UPI ID</span><span className="mono">{sel.upi_id}</span></div><div className="kv"><span>Kind</span><span>{sel.kind}</span></div><div className="kv"><span>Connected transactions</span><span>{neigh.length}</span></div>
            {sel.kind !== "external" && <button className="btn sm ghost" style={{ marginTop: 8 }} onClick={() => openAccount(sel.id)}>Open account intelligence</button>}
            <div style={{ marginTop: 10, maxHeight: 260, overflowY: "auto" }}>{neigh.map((n: any) => <div key={n.id} className="row" style={{ padding: "4px 0", cursor: "pointer" }} onClick={() => setSel(n)}><span className="mono">{n.id.slice(4, 14)}</span><b>{n.label}</b><LevelBadge l={n.level} /><StatusBadge s={n.status} /></div>)}</div></> : <>
            <div className="kv"><span>Amount</span><span>{inr(sel.amount, 2)}</span></div><div className="kv"><span>Status</span><span><StatusBadge s={sel.status} /></span></div>
            <div className="kv"><span>Fused risk</span><span>{sel.risk != null ? <>{score(sel.risk)} <LevelBadge l={sel.level} /></> : <span className="na">not available</span>}</span></div>
            <div className="kv"><span>HGNN inference</span><span>{sel.hgnn_score != null ? <>real model output {score(sel.hgnn_score)}</> : <span className="na">{sel.hgnn_state}</span>}</span></div>
            <div className="kv"><span>Connected accounts</span><span>{neigh.map((n: any) => n.label.split(" ")[0]).join(" → ")}</span></div>
            {sel.source !== "seed" && <button className="btn sm" style={{ marginTop: 8 }} onClick={() => openTxn(sel.id)}>Open transaction</button>}</>}
          <div className="dim" style={{ fontSize: 11, marginTop: 10 }}>Edges show stored relationships. They are not HGNN predictions.</div></>}
      </Panel>
    </div>
  );
}

function Profile({ id }: { id: string }) {
  const { openTxn } = useOps();
  const { data: d } = useLive(() => api(`/api/ops/accounts/${id}`), [id], ["txn_update", "alert", "reset", "case"], 400);
  const g = useLive(() => api(`/api/ops/graph?account=${id}&limit=60`), [id], ["txn_update", "reset"], 800).data;
  const [selNode, setSelNode] = useState<any>(null);
  useEffect(() => setSelNode(null), [id]);
  if (!d) return <Panel><Empty>Loading…</Empty></Panel>;
  const a = d.account;
  const rh = d.risk_history.filter((r: any) => r.risk != null).map((r: any, i: number) => ({ i: i + 1, risk: r.risk, ts: time(r.ts), txn: r.txn_id }));
  return (
    <div className="grid" style={{ gap: 14 }}>
      <div className="grid g4">
        <Panel title="Customer"><b style={{ fontSize: 16 }}>{a.name}</b><div className="mono dim">{a.account_id}</div><div className="kv"><span>UPI ID</span><span className="mono">{a.upi_id}</span></div><div className="kv"><span>City</span><span>{a.city}</span></div><div className="kv"><span>KYC</span><span><span className={"badge " + (a.kyc_status === "VERIFIED" ? "b-ok" : "b-warn")}>{a.kyc_status}</span></span></div></Panel>
        <Panel title="Balance"><div className="big-score">{inr(a.balance)}</div><div className="kv"><span>Reserved (held)</span><span>{inr(a.held)}</span></div><div className="kv"><span>Available</span><span>{inr(d.available)}</span></div><div className="kv"><span>Limits</span><span>{inr(a.per_txn_limit)} / {inr(a.daily_limit)}</span></div></Panel>
        <Panel title="Behaviour"><div className="kv"><span>Avg transaction</span><span>{inr(d.avg_amount, 0)}</span></div><div className="kv"><span>Frequency</span><span>{d.freq_per_day.toFixed(1)} / day</span></div><div className="kv"><span>Sent / received</span><span>{d.sent_count} / {d.received_count}</span></div><div className="kv"><span>Beneficiaries</span><span>{d.beneficiaries.length}</span></div></Panel>
        <Panel title="Risk"><div className="kv"><span>Active alerts</span><span>{d.alerts.filter((x: any) => !["RESOLVED", "FALSE_POSITIVE"].includes(x.status)).length}</span></div><div className="kv"><span>Scored payments</span><span>{rh.length}</span></div><div className="kv"><span>Max fused risk</span><span>{rh.length ? score(Math.max(...rh.map((r: any) => r.risk))) : "—"}</span></div><div className="kv"><span>Payments paused</span><span>{a.payments_paused ? "yes" : "no"}</span></div></Panel>
      </div>

      <Panel title="Account–Transaction graph (1-hop)" right={<span className="dim">visual relationships from stored data</span>}>
        {g ? <GraphBlock data={g} sel={selNode} setSel={setSelNode} height={420} /> : <Empty>Loading…</Empty>}
      </Panel>

      <div className="grid g2">
        <Panel title="Historical risk assessments">
          {rh.length < 1 ? <Empty>No scored payments yet.</Empty> : <div style={{ height: 220 }}><ResponsiveContainer><LineChart data={rh}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="i" {...axis} /><YAxis domain={[0, 1]} {...axis} /><Tooltip {...tip} formatter={(v: any) => Number(v).toFixed(3)} labelFormatter={(i) => `payment #${i}`} /><ReferenceLine y={0.35} stroke={COLORS.warn} strokeDasharray="3 3" /><ReferenceLine y={0.65} stroke={COLORS.crit} strokeDasharray="3 3" /><Line dataKey="risk" stroke={COLORS.cyan} strokeWidth={2} dot={{ r: 3 }} /></LineChart></ResponsiveContainer></div>}
          <div className="dim" style={{ fontSize: 11 }}>Fused score per scored payment; dashed lines = default review (0.35) and hold (0.65) thresholds.</div>
        </Panel>
        <Panel title="Unusual activity indicators">
          {d.indicators.length === 0 ? <Empty>No unusual indicators from stored signals.</Empty> : d.indicators.map((i: any, k: number) => <div key={k} className="row" style={{ padding: "6px 0", cursor: "pointer" }} onClick={() => openTxn(i.txn_id)}><ShieldAlert size={15} color="#fbbf24" /><b>{i.type}</b><span className="muted grow">{i.detail}</span><span className="dim mono">{time(i.ts)}</span></div>)}
          {d.alerts.length > 0 && <div style={{ marginTop: 10 }}><div className="dim" style={{ fontSize: 10.5, letterSpacing: ".1em" }}>ALERTS</div>{d.alerts.map((x: any) => <div key={x.alert_id} className="row" style={{ padding: "4px 0" }}><SevBadge s={x.severity} /><span className="mono">{x.alert_id}</span><span className="badge b-mut">{x.status}</span></div>)}</div>}
        </Panel>
      </div>

      <div className="grid g2">
        <Panel title="Beneficiary history"><div className="tbl-wrap" style={{ border: 0, maxHeight: 280 }}><table className="t"><thead><tr><th>Beneficiary</th><th>Payments</th><th>Settled</th><th>Total</th><th>Last</th></tr></thead><tbody>{d.beneficiaries.map((b: any) => <tr key={b.receiver_id}><td>{b.name}{b.external && <span className="badge b-warn" style={{ marginLeft: 6 }}>EXT</span>}<div className="dim mono" style={{ fontSize: 10.5 }}>{b.vpa}</div></td><td>{b.payments}</td><td>{b.settled}</td><td>{inr(b.total)}</td><td>{dateTime(b.last)}</td></tr>)}</tbody></table></div></Panel>
        <Panel title="Transaction history"><div className="tbl-wrap" style={{ border: 0, maxHeight: 280 }}><table className="t"><thead><tr><th>Time</th><th>To</th><th>Amount</th><th>Risk</th><th>Status</th></tr></thead><tbody>{d.transactions.map((t: any) => <tr key={t.txn_id} className={t.source === "seed" ? "" : "click"} onClick={() => t.source !== "seed" && openTxn(t.txn_id)}><td className="mono">{dateTime(t.created_at)}</td><td>{t.receiver_name}</td><td>{inr(t.amount)}</td><td>{t.risk_score != null ? <span className="mono">{score(t.risk_score, 2)}</span> : <span className="na">{t.source === "seed" ? "seed" : "n/a"}</span>}</td><td>{t.source === "seed" ? <span className="badge b-mut">HISTORY</span> : <StatusBadge s={t.status} />}</td></tr>)}</tbody></table></div></Panel>
      </div>
    </div>
  );
}
