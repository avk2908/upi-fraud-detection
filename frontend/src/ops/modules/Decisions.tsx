import { useEffect, useState } from "react";
import { ArrowRight, Lock, Save } from "lucide-react";
import { api, inr, score, time, useLive } from "../../lib/api";
import { DecisionBadge, Empty, LevelBadge, Panel, StatusBadge, Switch, useOps } from "../ui";

const RULE_META: Record<string, { label: string; desc: string; params: [string, string][] }> = {
  high_value_vs_history: { label: "High value vs. history", desc: "Amount ≥ N× the sender's typical amount", params: [["multiple", "× typical"], ["min_amount", "min ₹"], ["min_history", "min history"]] },
  new_beneficiary_high_value: { label: "New beneficiary, high value", desc: "First payment to a beneficiary above an amount", params: [["min_amount", "min ₹"]] },
  velocity: { label: "Velocity", desc: "N payments by the same sender in a window", params: [["max_payments", "payments"], ["window_minutes", "minutes"]] },
  kyc_not_verified: { label: "KYC not verified", desc: "Sender KYC status is not VERIFIED (or unavailable)", params: [] },
  balance_drain: { label: "Balance drain", desc: "Payment uses ≥ ratio of the available balance", params: [["ratio", "ratio"], ["min_amount", "min ₹"]] },
};

export default function Decisions() {
  const { openTxn, analyst } = useOps();
  const pol = useLive(() => api("/api/ops/policy"), [], ["reset"]).data;
  const [draft, setDraft] = useState<any>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const queue = useLive(() => api("/api/ops/transactions?limit=100&sort=time"), [], ["txn_update", "txn_created", "reset"]).data;
  const log = useLive(() => api("/api/ops/audit?action=ANALYST_ACTION&limit=30"), [], ["audit"]).data;
  useEffect(() => { if (pol && !draft) setDraft(JSON.parse(JSON.stringify(pol.policy))); }, [pol]);
  const pending = (queue || []).filter((t: any) => t.status === "UNDER_REVIEW" || t.status === "ON_HOLD");
  const save = async () => { await api("/api/ops/policy", { ...draft, analyst }, "PUT").then((p) => { setDraft(JSON.parse(JSON.stringify(p))); setSaved("Policy saved & audited. Applies to the next payment."); setTimeout(() => setSaved(null), 3500); }).catch((e) => setSaved("Error: " + e.message)); };
  const setTh = (k: string, v: string) => setDraft({ ...draft, thresholds: { ...draft.thresholds, [k]: parseFloat(v) } });
  const setRule = (r: string, patch: any) => setDraft({ ...draft, rules: { ...draft.rules, [r]: { ...draft.rules[r], ...patch } } });

  return (
    <div className="grid" style={{ gap: 16 }}>
      <Panel title="Separation of concerns: AI risk assessment ≠ payment decision">
        <div className="row" style={{ alignItems: "stretch", flexWrap: "wrap", gap: 14 }}>
          <div className="mcard grow"><b style={{ color: "#67e8f9" }}>RISK ENGINE</b><div className="dim" style={{ marginTop: 6, lineHeight: 1.6 }}>XGBoost · Isolation Forest · LSTM · HGNN → fused score R.<br />Output: a <b>risk assessment</b> (scores, level, SHAP). It never moves money and is not proof of fraud.</div></div>
          <ArrowRight style={{ alignSelf: "center" }} color="#5b6e92" />
          <div className="mcard grow"><b style={{ color: "#fcd34d" }}>PAYMENT POLICY ENGINE</b><div className="dim" style={{ marginTop: 6, lineHeight: 1.6 }}>Considers: risk assessment · account validation · per-payment & daily limits · available balance · configured rules.<br />Output: APPROVE · REQUIRE REVIEW · HOLD · DECLINE · FAILED.</div></div>
          <ArrowRight style={{ alignSelf: "center" }} color="#5b6e92" />
          <div className="mcard grow"><b style={{ color: "#6ee7b7" }}>EXECUTION</b><div className="dim" style={{ marginTop: 6, lineHeight: 1.6 }}>Authorise → hold (funds reserved, not settled) → settle atomically. Declined/failed payments never change balances. Insufficient funds and technical failures are distinct from fraud decisions.</div></div>
        </div>
      </Panel>

      <div className="grid g2">
        <Panel title="Policy configuration" right={<span className="chip"><Lock size={11} />fusion weights locked</span>}>
          {!draft ? <Empty>Loading…</Empty> : <>
            <div className="dim" style={{ marginBottom: 6 }}>Model-risk thresholds (fused score R)</div>
            <div className="grid g3" style={{ marginBottom: 12 }}>{(["review", "hold", "decline"] as const).map((k) => <label key={k} className="mcard"><div className="dim" style={{ fontSize: 10.5, letterSpacing: ".1em" }}>{k.toUpperCase()} ≥</div><input className="input" style={{ width: "100%", marginTop: 6 }} type="number" step="0.01" min="0" max="1" value={draft.thresholds[k]} onChange={(e) => setTh(k, e.target.value)} /></label>)}</div>
            <div className="row" style={{ marginBottom: 14 }}><span className="muted">If fusion is unavailable →</span><select className="select" value={draft.fallback_when_fusion_unavailable} onChange={(e) => setDraft({ ...draft, fallback_when_fusion_unavailable: e.target.value })}><option value="REQUIRE_REVIEW">REQUIRE REVIEW</option><option value="HOLD">HOLD</option><option value="DECLINE">DECLINE</option></select><span className="dim">(explicit fallback; never silent)</span></div>
            <div className="dim" style={{ marginBottom: 6 }}>Business rules (independent of the model)</div>
            {Object.entries(RULE_META).map(([k, m]) => { const r = draft.rules[k]; return (
              <div key={k} className="row" style={{ padding: "8px 0", borderBottom: "1px dashed #1b2a47", alignItems: "flex-start" }}>
                <Switch on={r.enabled} onChange={(v) => setRule(k, { enabled: v })} />
                <div className="grow"><b>{m.label}</b><div className="dim" style={{ fontSize: 11.5 }}>{m.desc}</div>
                  <div className="row" style={{ marginTop: 6, flexWrap: "wrap" }}>{m.params.map(([p, l]) => <label key={p} className="row" style={{ gap: 5 }}><input className="input" style={{ width: 84 }} type="number" step="any" value={r[p]} onChange={(e) => setRule(k, { [p]: parseFloat(e.target.value) })} /><span className="dim">{l}</span></label>)}
                    <select className="select" value={r.action} onChange={(e) => setRule(k, { action: e.target.value })}><option value="REQUIRE_REVIEW">→ REVIEW</option><option value="HOLD">→ HOLD</option></select></div></div></div>); })}
            <div className="row" style={{ marginTop: 14 }}><button className="btn" onClick={save}><Save size={14} />Save policy</button><button className="btn ghost" onClick={() => setDraft(JSON.parse(JSON.stringify(pol.default)))}>Load defaults</button>{saved && <span className="muted">{saved}</span>}</div></>}
        </Panel>

        <Panel title={`Awaiting analyst decision (${pending.length})`}>
          {pending.length === 0 ? <Empty>No held or in-review payments. They’ll appear here the moment the policy engine routes one.</Empty> :
            <div className="tbl-wrap" style={{ border: 0, maxHeight: 440 }}><table className="t"><thead><tr><th>Txn</th><th>Sender → Recipient</th><th>Amount</th><th>Risk</th><th>Source</th><th>Status</th></tr></thead><tbody>{pending.map((t: any) => (
              <tr key={t.txn_id} className="click warm" onClick={() => openTxn(t.txn_id)}><td className="mono">{t.txn_id.slice(4)}</td><td>{t.sender_name} → {t.receiver_name}</td><td>{inr(t.amount)}</td><td>{t.risk_score != null ? <span className="mono">{score(t.risk_score)} <LevelBadge l={t.risk_level} /></span> : <span className="na">n/a</span>}</td><td><DecisionBadge d={t.decision} src={t.decision_source} /></td><td><StatusBadge s={t.status} /></td></tr>))}</tbody></table></div>}
          <div className="dim" style={{ marginTop: 8, fontSize: 11.5 }}>Open a payment to approve, release, reject, escalate or start review. Each action requires a reason and is audited.</div>
        </Panel>
      </div>

      <Panel title="Analyst decision log">
        {!log?.events?.length ? <Empty>No analyst decisions yet.</Empty> : <div className="tbl-wrap" style={{ border: 0 }}><table className="t"><thead><tr><th>Time</th><th>Analyst</th><th>Transaction</th><th>Action</th><th>Transition</th><th>Reason</th></tr></thead><tbody>{log.events.map((e: any) => { const d = JSON.parse(e.detail_json || "{}"); return (
          <tr key={e.id} className="click" onClick={() => openTxn(e.entity_id)}><td className="mono">{time(e.ts)}</td><td>{e.actor}</td><td className="mono">{e.entity_id}</td><td><span className="badge b-vio">{String(d.action).toUpperCase()}</span></td><td>{d.from} → {d.to}</td><td style={{ whiteSpace: "normal", maxWidth: 360 }}>{d.reason}</td></tr>); })}</tbody></table></div>}
      </Panel>
    </div>
  );
}
