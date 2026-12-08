import { useState } from "react";
import { ArrowRight, BrainCircuit, Layers, ShieldCheck, Smartphone, FlaskConical } from "lucide-react";
import { api, go, useEvents, useLive } from "./lib/api";
import "./launcher.css";

export function Launcher() {
  const { data: h } = useLive(() => api("/api/health"), [], ["reset", "adapter"], 1000);
  const sur = h?.model_provenance === "surrogate";
  return (
    <div className="lp">
      <div className="lp-glow" />
      <div className="lp-wrap">
        <div className="lp-brand"><div className="lp-mark"><ShieldCheck size={26} /></div><div><b>PAYGUARD</b><span>Intelligent Payment Security &amp; Fraud Operations Platform</span></div></div>
        <h1>One payment ecosystem.<br /><em>Two connected worlds.</em></h1>
        <p className="lp-sub">A UPI-style customer app and an enterprise fraud operations centre, sharing one backend, one ledger and one live event stream. Every score you will see is real model inference, every decision is policy-driven and audited.</p>
        <div className="lp-cards">
          <button className="lp-card light" onClick={() => go("/pay")}><div className="lp-ic" style={{ background: "linear-gradient(135deg,#4f46e5,#7c3aed)" }}><Smartphone size={26} /></div><h3>PAYGUARD Pay</h3><p>Customer payment app. Send money, scan &amp; pay, enter your PIN, and experience approvals, reviews, holds and declines.</p><span>Open customer app <ArrowRight size={15} /></span></button>
          <button className="lp-card dark" onClick={() => go("/ops")}><div className="lp-ic" style={{ background: "linear-gradient(135deg,#0ea5e9,#6366f1)" }}><BrainCircuit size={26} /></div><h3>Fraud Operations Centre</h3><p>Live monitor, AI engine pipeline, decision engine, cases, account graph, analytics, federated lab, integrations, audit.</p><span>Open operations centre <ArrowRight size={15} /></span></button>
          <button className="lp-card dark alt" onClick={() => go("/expo")}><div className="lp-ic" style={{ background: "linear-gradient(135deg,#f59e0b,#ef4444)" }}><Layers size={26} /></div><h3>Expo split view</h3><p>Phone on the left, live backend on the right. Make a payment and watch it travel through the pipeline in real time.</p><span>Start presenting <ArrowRight size={15} /></span></button>
        </div>
        <div className="lp-foot">
          <span className={"lp-chip " + (h ? "ok" : "")}>{h ? "Backend online" : "Connecting…"}</span>
          {h && <span className={"lp-chip " + (sur ? "warn" : "ok")}>Models: {h.model_provenance}{sur ? " (PaySim-schema surrogate)" : ""}</span>}
          {h && <span className="lp-chip">{Object.values(h.models).filter((m: any) => m.state === "ready").length}/{Object.keys(h.models).length} model components ready</span>}
          <button className="lp-chip btn" onClick={() => go("/ops/demo")}><FlaskConical size={12} /> Demo control</button>
          <span className="lp-chip">SIMULATED · not connected to UPI, NPCI or any bank</span>
        </div>
      </div>
    </div>
  );
}

const STEPS = ["Pay: choose a customer, make a normal ₹500 payment", "Ops: watch it in the Live Monitor + pipeline", "Pay: Simulate → Suspicious combined activity", "Ops: models → fusion → policy decision", "Ops: held / under review → open the alert", "Ops: SHAP, account profile & graph, resolve case"];

export function Expo() {
  const [view, setView] = useState<"engine" | "monitor" | "cases" | "accounts">("engine");
  const [beam, setBeam] = useState(0);
  const [guide, setGuide] = useState(true);
  useEvents((e) => { if (e.type === "txn_created") setBeam((b) => b + 1); });
  const base = location.pathname + "#";
  return (
    <div className="ex">
      <div className="ex-top">
        <button className="ex-back" onClick={() => go("/")}>← PAYGUARD</button><b>Expo live view</b><span className="ex-sub">customer app ⇄ fraud operations · same backend, same ledger</span>
        <div style={{ flex: 1 }} />
        {(["engine", "monitor", "cases", "accounts"] as const).map((v) => <button key={v} className={"ex-tab" + (view === v ? " on" : "")} onClick={() => setView(v)}>{{ engine: "AI engine", monitor: "Live monitor", cases: "Alerts & cases", accounts: "Accounts & graph" }[v]}</button>)}
        <button className="ex-tab" onClick={() => go("/ops/demo")}>Demo control ↗</button>
        <button className="ex-tab" onClick={() => setGuide(!guide)}>{guide ? "Hide" : "Show"} guide</button>
      </div>
      {guide && <div className="ex-guide">{STEPS.map((s, i) => <span key={i}><b>{i + 1}</b>{s}</span>)}</div>}
      <div className="ex-body">
        <div className="ex-phone"><div className="ex-frame"><iframe title="PAYGUARD Pay" src={base + "/pay?embed=1"} /></div><div className="ex-cap">PAYGUARD Pay · customer</div></div>
        <div className="ex-beam"><svg viewBox="0 0 80 400" preserveAspectRatio="none"><line x1="0" y1="200" x2="80" y2="200" className="ex-line" /></svg>{beam > 0 && <i key={beam} className="ex-dot" />}<span>live<br />events</span></div>
        <div className="ex-ops"><iframe title="Fraud Operations" key={view} src={base + `/ops/${view === "engine" ? "engine" : view}?embed=1`} /><div className="ex-cap">Fraud Operations Centre · analyst</div></div>
      </div>
    </div>
  );
}
