import { useEffect, useMemo, useRef, useState } from "react";
import { Pause, Play, Search, Zap } from "lucide-react";
import { api, inr, score, time, useEvents } from "../../lib/api";
import { DecisionBadge, Empty, LevelBadge, Panel, ScoreBar, StatusBadge, useNewIds, useOps } from "../ui";

export default function Monitor() {
  const { openTxn } = useOps();
  const [rows, setRows] = useState<any[]>([]);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [level, setLevel] = useState("");
  const [sort, setSort] = useState("time");
  const [frozen, setFrozen] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [lane, setLane] = useState<any[]>([]);
  const frozenRef = useRef(frozen); frozenRef.current = frozen;
  const qs = useMemo(() => new URLSearchParams({ ...(q && { q }), ...(status && { status }), ...(level && { level }), sort, limit: "250" }).toString(), [q, status, level, sort]);

  const load = () => api("/api/ops/transactions?" + qs).then((r) => { setRows(r); setLoaded(true); });
  useEffect(() => { const t = setTimeout(load, q ? 250 : 0); return () => clearTimeout(t); /* eslint-disable-next-line */ }, [qs]);
  const pending = useRef<any>(null);
  useEvents((e) => {
    if (["txn_created", "txn_update", "reset"].includes(e.type) && !frozenRef.current) { clearTimeout(pending.current); pending.current = setTimeout(load, 220); }
    if (e.type === "txn_update") {
      const d = e.data;
      if (d.risk_level === "HIGH" || d.risk_level === "CRITICAL" || d.status === "ON_HOLD" || d.status === "UNDER_REVIEW") setLane((l) => [d, ...l.filter((x) => x.txn_id !== d.txn_id)].slice(0, 5));
    }
    if (e.type === "reset") setLane([]);
  });
  const fresh = useNewIds(rows.map((r) => r.txn_id));
  const rate = rows.filter((r) => Date.now() - new Date(r.created_at).getTime() < 60000).length;

  return (
    <div className="grid" style={{ gap: 14 }}>
      <div className="lane">
        <div className="row" style={{ marginBottom: 8 }}><span className="badge b-crit">HIGH-RISK LANE</span><span className="dim">new suspicious, held or review-bound transactions drop in here</span></div>
        {lane.length === 0 ? <div className="dim" style={{ padding: "10px 4px" }}>Nothing flagged yet.</div> :
          <div className="row" style={{ overflowX: "auto", paddingBottom: 4, alignItems: "stretch" }}>{lane.map((t) => (
            <div key={t.txn_id + t.status} className={"hcard" + (t.status === "UNDER_REVIEW" ? " warn" : "")} onClick={() => openTxn(t.txn_id)}>
              <div className="row"><span className="mono" style={{ fontWeight: 700 }}>{t.txn_id.slice(4)}</span><StatusBadge s={t.status} /></div>
              <div style={{ marginTop: 5 }}>{t.sender_name} → {t.receiver_name}</div><div className="row" style={{ marginTop: 3 }}><b>{inr(t.amount)}</b><span className="dim mono">risk {score(t.risk_score)}</span><LevelBadge l={t.risk_level} /></div></div>))}</div>}
      </div>

      <div className="toolbar">
        <div className="row" style={{ position: "relative" }}><Search size={14} style={{ position: "absolute", left: 10, color: "#5b6e92" }} /><input className="input" style={{ paddingLeft: 30, width: 260 }} placeholder="Search ID, account, name, UPI, correlation…" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <select className="select" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All statuses</option>{["SETTLED", "UNDER_REVIEW", "ON_HOLD", "DECLINED", "FAILED", "SCORING"].map((s) => <option key={s}>{s}</option>)}</select>
        <select className="select" value={level} onChange={(e) => setLevel(e.target.value)}><option value="">All risk levels</option>{["LOW", "MEDIUM", "HIGH", "CRITICAL", "UNAVAILABLE"].map((s) => <option key={s}>{s}</option>)}</select>
        <select className="select" value={sort} onChange={(e) => setSort(e.target.value)}><option value="time">Sort: newest</option><option value="risk">Sort: highest risk</option><option value="amount">Sort: amount</option></select>
        <div style={{ flex: 1 }} />
        <span className="chip live">{rows.length} shown · {rate}/min</span>
        <button className="btn ghost sm" onClick={() => { setFrozen(!frozen); if (frozen) load(); }}>{frozen ? <><Play size={13} />Resume stream</> : <><Pause size={13} />Freeze</>}</button>
      </div>

      <div className="tbl-wrap" style={{ maxHeight: "calc(100vh - 330px)", minHeight: 300 }}>
        <table className="t">
          <thead><tr><th>Txn ID</th><th>Time</th><th>Sender</th><th>Recipient</th><th>Amount</th><th>Type</th><th>XGBoost</th><th>Iso. Forest</th><th>LSTM</th><th>HGNN</th><th>Final risk</th><th>Decision</th><th>Status</th></tr></thead>
          <tbody>
            {rows.map((t) => {
              const hot = t.risk_level === "HIGH" || t.risk_level === "CRITICAL" || t.status === "ON_HOLD"; const warm = !hot && (t.risk_level === "MEDIUM" || t.status === "UNDER_REVIEW");
              const sc = t.scores, st = t.component_states;
              return (<tr key={t.txn_id} className={"click" + (hot ? " hot" : warm ? " warm" : "") + (fresh.has(t.txn_id) ? " flash" : "")} onClick={() => openTxn(t.txn_id)}>
                <td className="mono">{t.txn_id}</td><td className="mono">{time(t.created_at)}</td><td>{t.sender_name}</td><td>{t.receiver_name}{t.external && <span className="badge b-warn" style={{ marginLeft: 5 }}>EXT</span>}</td>
                <td style={{ fontWeight: 600 }}>{inr(t.amount)}</td><td className="dim">{t.txn_type}</td>
                <td><ScoreBar v={sc.xgboost} state={st.xgboost} /></td><td><ScoreBar v={sc.isolation_forest} state={st.isolation_forest} /></td><td><ScoreBar v={sc.lstm} state={st.lstm} /></td><td><ScoreBar v={sc.hgnn} state={st.hgnn} /></td>
                <td>{t.risk_score != null ? <span className="row"><b className="mono">{score(t.risk_score)}</b><LevelBadge l={t.risk_level} /></span> : <span className="na">{t.fusion_state === "unavailable" ? "fusion unavailable" : "—"}</span>}</td>
                <td><DecisionBadge d={t.decision} src={t.decision_source} /></td><td><StatusBadge s={t.status} /></td></tr>);
            })}
          </tbody>
        </table>
        {loaded && rows.length === 0 && <Empty><Zap size={20} /><br />Waiting for payments. Make one in the customer app or trigger a scenario from Demo Control.</Empty>}
      </div>
      <div className="dim" style={{ fontSize: 11 }}>Model scores are not calibrated to a common scale (see AI Fraud Engine). “unavailable” means that component could not score the payment; no substitute value is shown. Rows are real stored transactions streamed over WebSocket.</div>
    </div>
  );
}
