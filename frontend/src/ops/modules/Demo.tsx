import { useState } from "react";
import { ExternalLink, Layers, Pause, Play, RotateCcw, Square, Trash2, Zap } from "lucide-react";
import { api, useLive } from "../../lib/api";
import { Empty, Meter, Modal, Panel, useOps } from "../ui";

const SCRIPT: [string, string, string][] = [
  ["1", "Open the customer app and pick a customer (PIN 1234).", "/pay"], ["2", "Make a normal ₹500 payment to a familiar contact.", "/pay"],
  ["3", "Switch to the Live Monitor and the AI Engine: watch the real pipeline stages run.", "/ops/engine"], ["4", "Back in the customer app: Simulate → ‘Suspicious combined activity’ (or a large payment to a new beneficiary).", "/pay"],
  ["5", "Watch the backend receive it, run all four models, fuse, and apply the policy.", "/ops/engine"], ["6", "See it placed on hold / flagged for review in the Live Monitor’s high-risk lane.", "/ops/monitor"],
  ["7", "Open the generated alert and inspect the transaction.", "/ops/cases"], ["8", "Inspect SHAP attribution for the XGBoost prediction in the transaction drawer.", "/ops/monitor"],
  ["9", "Open the account profile: history, beneficiaries, Account–Transaction graph.", "/ops/accounts"], ["10", "Resolve the case, then show the audit trail and updated analytics.", "/ops/audit"],
];
const SPEEDS = [0.5, 1, 2, 5, 10];

export default function Demo() {
  const { analyst } = useOps();
  const { data: s, reload } = useLive(() => api("/api/demo/status"), [], ["demo", "reset"], 100);
  const scn = useLive(() => api("/api/demo/scenarios"), [], []).data || [];
  const accts = useLive(() => api("/api/ops/accounts"), [], ["reset"]).data || [];
  const [seed, setSeed] = useState(42);
  const [warm, setWarm] = useState(20);
  const [account, setAccount] = useState("");
  const [amount, setAmount] = useState("500");
  const [n, setN] = useState(20);
  const [bseed, setBseed] = useState(7);
  const [err, setErr] = useState<string | null>(null);
  const [clear, setClear] = useState(false);
  const [confirm, setConfirm] = useState("");
  const customers = accts.filter((a: any) => a.kind === "customer");
  const acc = account || customers[0]?.account_id || "";
  const call = async (path: string, body: any = {}) => { setErr(null); try { await api(path, body); reload(); } catch (e: any) { setErr(e.message); } };
  if (!s) return <Empty>Loading…</Empty>;
  const pct = s.total ? s.done / s.total : 0;

  return (
    <div className="grid" style={{ gap: 14 }}>
      {err && <div className="note bad">{err}</div>}
      <Panel title="Current run" right={<span className="mono dim">{s.run_id}</span>}>
        <div className="grid g4">
          <div><div className="dim" style={{ fontSize: 10.5 }}>RUN ID</div><b className="mono">{s.run_id || "— no run —"}</b></div>
          <div><div className="dim" style={{ fontSize: 10.5 }}>ENVIRONMENT SEED</div><b>{s.env_seed ?? "—"}</b></div>
          <div><div className="dim" style={{ fontSize: 10.5 }}>MODE</div><b>{s.paused ? "PAUSED" : s.mode.toUpperCase()}</b></div>
          <div><div className="dim" style={{ fontSize: 10.5 }}>CURRENT SCENARIO</div><b>{s.current ? `${s.current.scenario} · ${s.current.account}` : "—"}</b></div>
        </div>
        {s.total > 0 && <div style={{ marginTop: 12 }}><div className="row dim" style={{ fontSize: 11 }}><span>{s.done} / {s.total} complete</span><span style={{ marginLeft: "auto" }}>batch {s.batch_id}</span></div><Meter v={pct} /></div>}
        <div className="row" style={{ marginTop: 14, flexWrap: "wrap" }}>
          <button className={"btn " + (s.paused ? "ok" : "warn")} onClick={() => call("/api/demo/runtime", { paused: !s.paused })}>{s.paused ? <><Play size={14} />Resume simulation</> : <><Pause size={14} />Pause simulation</>}</button>
          <button className="btn ghost" onClick={() => call("/api/demo/stop")} disabled={s.mode === "idle"}><Square size={14} />Stop batch</button>
          <div style={{ flex: 1 }} /><a className="btn ghost" href="#/pay" target="_blank"><ExternalLink size={13} />Customer app</a><a className="btn ghost" href="#/expo"><Layers size={13} />Expo split view</a>
        </div>
      </Panel>

      <div className="grid g2">
        <Panel title="Environment">
          <div className="row" style={{ marginBottom: 10 }}><label className="row" style={{ gap: 6 }}><span className="dim">Seed</span><input className="input" style={{ width: 90 }} type="number" value={seed} onChange={(e) => setSeed(+e.target.value)} /></label>
            <label className="row" style={{ gap: 6 }}><span className="dim">Warm-up payments</span><input className="input" style={{ width: 70 }} type="number" min={0} max={200} value={warm} onChange={(e) => setWarm(+e.target.value)} /></label></div>
          <div className="row" style={{ flexWrap: "wrap" }}>
            <button className="btn" onClick={() => call("/api/demo/reset", { seed, warmup: warm })}><RotateCcw size={14} />Reset &amp; load sample accounts</button>
            <button className="btn ghost" onClick={() => call("/api/demo/load-accounts", { seed })}>Load accounts (if empty)</button>
            <button className="btn danger" onClick={() => { setClear(true); setConfirm(""); }}><Trash2 size={14} />Clear demo data…</button></div>
          <div className="dim" style={{ marginTop: 10, lineHeight: 1.6 }}>Reset keeps the audit history (tagged by run ID), recreates 8 synthetic customers + 6 merchants with 26 days of behavioural history each, and optionally scores a seeded warm-up batch through the real models. The same seed reproduces the same accounts, contacts and scenario parameters.</div>
        </Panel>
        <Panel title="Replay speed & pacing">
          <div className="dim" style={{ marginBottom: 6 }}>Replay speed (batch cadence + connector latency)</div>
          <div className="row" style={{ marginBottom: 12, flexWrap: "wrap" }}>{SPEEDS.map((v) => <button key={v} className={"btn sm " + (s.speed === v ? "" : "ghost")} onClick={() => call("/api/demo/runtime", { speed: v })}>{v}×</button>)}</div>
          <div className="dim" style={{ marginBottom: 6 }}>Pipeline stage dwell: {s.stage_dwell_ms} ms <span className="dim">(display pacing only; model latencies are measured separately)</span></div>
          <input type="range" min={0} max={1500} step={50} value={s.stage_dwell_ms} style={{ width: "100%" }} onChange={(e) => call("/api/demo/runtime", { stage_dwell_ms: +e.target.value })} />
          <div className="dim" style={{ marginTop: 8, lineHeight: 1.5 }}>Use ~350–700 ms for presenting. Set 0 for fastest processing. The pause only inserts delay between real stages, it does not simulate results.</div>
        </Panel>
      </div>

      <Panel title="Trigger a scenario">
        <div className="row" style={{ marginBottom: 12, flexWrap: "wrap" }}><span className="dim">Customer</span>
          <select className="select" value={acc} onChange={(e) => setAccount(e.target.value)}>{customers.map((a: any) => <option key={a.account_id} value={a.account_id}>{a.name} · {a.upi_id}</option>)}</select>
          <span className="dim">Normal-payment amount ₹</span><input className="input" style={{ width: 90 }} value={amount} onChange={(e) => setAmount(e.target.value)} /></div>
        <div className="grid g4">{scn.map((x: any) => <button key={x.id} className="scn" disabled={s.mode !== "idle"} onClick={() => call("/api/demo/scenario", { account_id: acc, scenario_id: x.id, amount: x.id === "normal" ? parseFloat(amount) : null })}><b><Zap size={12} style={{ verticalAlign: -1 }} /> {x.name}</b><span>{x.expectation}</span><span className="dim" style={{ marginTop: 4 }}>tests: {x.tests}</span></button>)}</div>
        <div className="dim" style={{ marginTop: 10 }}>Scenarios are test conditions, not fraud labels: the actual model output and policy decide the outcome. Triggered as {analyst} via a scripted demo session (audited).</div>
      </Panel>

      <div className="grid g2">
        <Panel title="Generate a batch of simulated payments">
          <div className="row" style={{ flexWrap: "wrap", marginBottom: 10 }}><label className="row" style={{ gap: 6 }}><span className="dim">Payments</span><input className="input" style={{ width: 80 }} type="number" min={1} max={500} value={n} onChange={(e) => setN(+e.target.value)} /></label>
            <label className="row" style={{ gap: 6 }}><span className="dim">Seed</span><input className="input" style={{ width: 80 }} type="number" value={bseed} onChange={(e) => setBseed(+e.target.value)} /></label>
            <button className="btn" disabled={s.mode !== "idle"} onClick={() => call("/api/demo/batch", { n, seed: bseed })}><Zap size={14} />Generate batch</button></div>
          <div className="dim" style={{ lineHeight: 1.6 }}>Default mix: {Object.entries(s.mix).map(([k, v]) => `${k} ${v}%`).join(" · ")}. The seed fixes which accounts and scenarios are drawn.</div>
          {s.log?.length > 0 && <div style={{ marginTop: 10, maxHeight: 160, overflowY: "auto" }}>{[...s.log].reverse().map((l: any, i: number) => <div key={i} className="kv"><span>{l.scenario}</span><span className="mono dim">{l.account}{l.error ? " · " + l.error : ""}</span></div>)}</div>}
        </Panel>
        <Panel title="Expo demonstration script">
          {SCRIPT.map(([n2, t, link]) => <div key={n2} className="row" style={{ padding: "5px 0", alignItems: "flex-start" }}><span className="badge b-info">{n2}</span><span className="grow" style={{ lineHeight: 1.45 }}>{t}</span><a className="lnk" href={"#" + link}>open</a></div>)}
        </Panel>
      </div>

      {clear && <Modal onClose={() => setClear(false)}>
        <h3 style={{ marginTop: 0 }}>Clear all demo data?</h3>
        <p className="muted" style={{ lineHeight: 1.5 }}>This deletes every account, transaction, alert, case, notification <b>and the audit trail</b> (the only operation allowed to purge it). Type <b className="mono">CLEAR DEMO DATA</b> to confirm.</p>
        <input className="input" style={{ width: "100%" }} value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder="CLEAR DEMO DATA" />
        <div className="row" style={{ marginTop: 14, justifyContent: "flex-end" }}><button className="btn ghost" onClick={() => setClear(false)}>Cancel</button><button className="btn danger" disabled={confirm !== "CLEAR DEMO DATA"} onClick={async () => { await call("/api/demo/clear", { confirm }); setClear(false); }}>Delete everything</button></div></Modal>}
    </div>
  );
}
