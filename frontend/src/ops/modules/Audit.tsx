import { useEffect, useState } from "react";
import { Database, Server, Wifi, BrainCircuit, PlugZap } from "lucide-react";
import { api, ms, time, useLive } from "../../lib/api";
import { Empty, Panel, useNewIds } from "../ui";

const tone = (s: string) => (s === "ok" || s === "ready" ? "b-ok" : s === "disabled" ? "b-mut" : "b-warn");

export default function Audit() {
  const [q, setQ] = useState("");
  const [action, setAction] = useState("");
  const [hide, setHide] = useState(true);
  const health = useLive(() => api("/api/health"), [], ["adapter", "reset", "demo"], 800);
  useEffect(() => { const t = setInterval(health.reload, 5000); return () => clearInterval(t); }, []);
  const qs = new URLSearchParams({ ...(q && { q }), ...(action && { action }), hide_connector: String(hide), limit: "400" }).toString();
  const { data } = useLive(() => api("/api/ops/audit?" + qs), [qs], ["audit"], 500);
  const fresh = useNewIds((data?.events || []).map((e: any) => String(e.id)));
  const h = health.data;
  return (
    <div className="grid" style={{ gap: 14 }}>
      {h && <div className="grid g5">
        <Panel title={<><Server size={13} />Backend API</>}><span className={"badge " + tone(h.backend.state)}>{h.backend.state.toUpperCase()}</span><div className="dim" style={{ marginTop: 6 }}>uptime {(h.backend.uptime_s / 60).toFixed(1)} min</div></Panel>
        <Panel title={<><Database size={13} />Database</>}><span className={"badge " + tone(h.database.state)}>{h.database.state.toUpperCase()}</span><div className="dim" style={{ marginTop: 6 }}>SQLite WAL · {ms(h.database.latency_ms)} · {h.database.transactions} txns</div></Panel>
        <Panel title={<><Wifi size={13} />WebSocket</>}><span className={"badge " + tone(h.websocket.state)}>{h.websocket.state.toUpperCase()}</span><div className="dim" style={{ marginTop: 6 }}>{h.websocket.clients} client(s) · {h.websocket.events_sent} events</div></Panel>
        <Panel title={<><BrainCircuit size={13} />ML models</>}>{Object.entries(h.models).map(([k, m]: any) => <div key={k} className="row" style={{ padding: "2px 0" }} title={m.reason || ""}><span className={"badge " + tone(m.state)}>{m.state === "ready" ? "READY" : "N/A"}</span><span>{k}</span></div>)}<div className="dim" style={{ fontSize: 10.5 }}>artifacts: {h.model_provenance}</div></Panel>
        <Panel title={<><PlugZap size={13} />Adapters (SIMULATED)</>}>{h.adapters.map((a: any) => <div key={a.name} className="row" style={{ padding: "2px 0" }}><span className={"badge " + tone(a.state)}>{a.state === "ok" ? "OK" : a.state.toUpperCase()}</span><span>{a.name}</span></div>)}</Panel>
      </div>}
      <div className="note info">{data?.integrity_note || "Append-only audit trail."}</div>
      <div className="toolbar" style={{ marginBottom: 0 }}>
        <input className="input" style={{ width: 300 }} placeholder="Search correlation ID, entity, actor, action…" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="select" value={action} onChange={(e) => setAction(e.target.value)}><option value="">All actions</option>{(data?.actions || []).map((a: string) => <option key={a}>{a}</option>)}</select>
        <label className="row" style={{ gap: 6 }}><input type="checkbox" checked={hide} onChange={(e) => setHide(e.target.checked)} />hide connector chatter</label>
        <div style={{ flex: 1 }} /><span className="chip live">{data?.events?.length ?? 0} events</span>
      </div>
      <div className="tbl-wrap" style={{ maxHeight: "calc(100vh - 380px)", minHeight: 300 }}>
        <table className="t"><thead><tr><th>#</th><th>Timestamp</th><th>Actor</th><th>Action</th><th>Entity</th><th>Status</th><th>Correlation ID</th></tr></thead><tbody>
          {(data?.events || []).map((e: any) => <tr key={e.id} className={fresh.has(String(e.id)) ? "flash" : ""} title={e.detail_json || ""}>
            <td className="mono dim">{e.id}</td><td className="mono">{time(e.ts)}</td><td>{e.actor}</td><td><b>{e.action.replace(/_/g, " ")}</b></td><td className="mono">{e.entity_type}:{e.entity_id?.slice(0, 18)}</td>
            <td><span className={"badge " + (e.status === "OK" ? "b-ok" : e.status === "DECLINED" || e.status === "BLOCKED" || e.status === "DENIED" ? "b-bad" : "b-warn")}>{e.status}</span></td>
            <td className="mono">{e.correlation_id ? <button className="lnk" onClick={() => setQ(e.correlation_id)}>{e.correlation_id}</button> : <span className="dim">—</span>}</td></tr>)}</tbody></table>
        {!data?.events?.length && <Empty>No events</Empty>}
      </div>
    </div>
  );
}
