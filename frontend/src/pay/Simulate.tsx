import { useEffect, useRef, useState } from "react";
import { Activity, Check, Clock, Copy, Delete, FlaskConical, Play, RotateCcw, Shuffle, ShieldAlert, TrendingUp, UserPlus, Wallet, X, Zap, CopyCheck, AlertTriangle, Lock } from "lucide-react";
import { api, inr, time, useLive } from "../lib/api";

const SIM_ICON: Record<string, any> = { check: Check, trend: TrendingUp, user: UserPlus, zap: Zap, shuffle: Shuffle, alert: ShieldAlert, wallet: Wallet, copy: CopyCheck };
const OUT_LABEL: Record<string, string> = { SUCCESSFUL: "Successful", UNDER_REVIEW: "Under review", ON_HOLD: "On hold", DECLINED: "Declined", FAILED: "Failed" };
const STEPS: [string, string][] = [["verify", "Verify"], ["security", "Security checks"], ["policy", "Policy"], ["complete", "Complete"]];
const Pill = ({ o }: { o?: string | null }) => <span className={"pill " + (o || "PROCESSING")}>{o ? OUT_LABEL[o] : "Processing"}</span>;
const newNonce = () => Math.random().toString(36).slice(2, 8);

const CLOSING: Record<string, string> = {
  normal: "A familiar beneficiary and a typical amount went through the normal security workflow.",
  high_value: "The amount is far above this account's usual payments, so the payment policy routed it to a security review. Funds stay reserved until it is reviewed.",
  new_beneficiary: "A first payment to a new person was assessed. Beneficiary novelty alone is a signal, not a verdict.",
  rapid: "Several payments in seconds raise the velocity signal. Later payments were routed for review while earlier ones completed.",
  unusual: "A bank-transfer-sized payment that differs sharply from this account's habits was routed for review.",
  combined: "Several signals together (new external beneficiary, a very large amount, a near-full-balance transfer and rapid activity) were assessed jointly by the models and the policy engine.",
  insufficient: "Declined by the account-validation layer because the balance is too low. This is not a fraud decision, and no security analysis was needed.",
  duplicate: "The retry carried the same idempotency key, so the original payment was returned and nothing was processed twice.",
};

export default function Simulate({ account, onOpen }: { account: string; home?: any; onOpen: (id: string) => void }) {
  const [nonce, setNonce] = useState(newNonce);
  const [normalAmt, setNormalAmt] = useState("500");
  const amt = parseFloat(normalAmt) > 0 ? parseFloat(normalAmt) : undefined;
  const { data, reload } = useLive(() => api(`/api/pay/scenarios?account_id=${account}&nonce=${nonce}${amt ? `&normal_amount=${amt}` : ""}`), [account, nonce, normalAmt], ["reset"]);
  const [pinFor, setPinFor] = useState<string | null>(null);
  const [pinErr, setPinErr] = useState<string | null>(null);
  const [run, setRun] = useState<{ id: string; scenario: string; planned: any[] } | null>(null);
  const auth = useRef<{ id: string; exp: number } | null>(null);

  const start = async (scenarioId: string, authId: string) => {
    try {
      const r = await api(`/api/pay/simulate?nonce=${nonce}`, { account_id: account, auth_id: authId, scenario_id: scenarioId, amount: scenarioId === "normal" || scenarioId === "duplicate" ? amt ?? null : null });
      setRun({ id: r.run_id, scenario: scenarioId, planned: r.planned }); setPinFor(null); setPinErr(null);
    } catch (e: any) { setPinErr(e.message); if (/Authentication/.test(e.message)) auth.current = null; }
  };
  const request = (scenarioId: string) => { if (auth.current && auth.current.exp > Date.now()) start(scenarioId, auth.current.id); else { setPinErr(null); setPinFor(scenarioId); } };
  const onPin = async (code: string) => {
    try { const a = await api("/api/pay/auth", { account_id: account, pin: code }); auth.current = { id: a.auth_id, exp: Date.now() + 9 * 60_000 }; await start(pinFor!, a.auth_id); } catch (e: any) { setPinErr(e.message); }
  };
  const close = () => { setRun(null); setNonce(newNonce()); };

  if (!data) return <div className="empty">Loading…</div>;
  const ctx = data.context;
  return (
    <div className="fade-up">
      <div className="header" style={{ padding: "18px 0 4px" }}><h2>Simulation lab</h2></div>
      <div className="notice info" style={{ margin: "6px 0 12px" }}><FlaskConical size={18} style={{ flexShrink: 0 }} /><div>Pick a situation and run it. Real payments flow through the live models and policy engine: you see the actual outcome, not a scripted one.</div></div>
      <div className="row" style={{ gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
        <span className="chip on">Available {inr(ctx.available)}</span>{ctx.held > 0 && <span className="chip"><Lock size={11} style={{ verticalAlign: -1 }} /> {inr(ctx.held)} reserved</span>}<span className="chip">Typical payment {inr(ctx.typical)}</span>
      </div>
      {ctx.low_balance && <div className="notice warn" style={{ marginBottom: 10 }}><Wallet size={16} style={{ flexShrink: 0 }} />Available balance is low (funds are reserved by payments under review). Amounts are scaled to fit; an analyst can release them from the operations centre.</div>}

      {data.scenarios.map((s: any) => { const I = SIM_ICON[s.icon] || Activity; return (
        <div key={s.id} className="sim-card">
          <div className="row" style={{ alignItems: "flex-start", gap: 12 }}>
            <div className="si"><I size={19} /></div>
            <div className="grow"><b>{s.name}</b><span className="sim-desc">{s.expectation}</span></div>
          </div>
          <div className="sim-plan">{s.preview.map((p: any, i: number) => <div key={i} className="row" style={{ justifyContent: "space-between", gap: 8 }}><span>{s.preview.length > 1 ? `${i + 1}. ` : ""}{p.to}{p.label === "retry" ? " (same request again)" : ""}</span><b>{inr(p.amount)}</b></div>)}</div>
          <div className="row" style={{ gap: 8 }}>
            {s.id === "normal" && <div className="field sm"><span className="mut">₹</span><input inputMode="decimal" value={normalAmt} onChange={(e) => setNormalAmt(e.target.value.replace(/[^\d.]/g, ""))} placeholder="500" /></div>}
            <div className="grow" />
            <button className="btn sm" onClick={() => request(s.id)}><Play size={13} style={{ verticalAlign: -2, marginRight: 4 }} />Run</button>
          </div>
        </div>); })}
      <p className="synth">Scenarios are test conditions, not fraud labels.</p>

      {pinFor && <PinSheet onCancel={() => setPinFor(null)} onPin={onPin} err={pinErr} title="Confirm scenario with UPI PIN" />}
      {run && <LiveRun run={run} name={data.scenarios.find((s: any) => s.id === run.scenario)?.name} onClose={close} onOpen={(id) => { close(); onOpen(id); }} onAgain={() => { const sc = run.scenario; setRun(null); setNonce(newNonce()); setTimeout(() => request(sc), 150); }} />}
    </div>
  );
}

export function PinSheet({ onCancel, onPin, err, title }: { onCancel: () => void; onPin: (p: string) => void; err: string | null; title: string }) {
  const [pin, setPin] = useState("");
  const press = (k: string) => { if (k === "del") return setPin((p) => p.slice(0, -1)); const n = (pin + k).slice(0, 4); setPin(n); if (n.length === 4) setTimeout(() => { onPin(n); setPin(""); }, 150); };
  return (<><div className="sheet-back" onClick={onCancel} /><div className="sheet"><div className="pin-wrap" style={{ padding: 4 }}><b>{title}</b>
    <div className={"dots" + (err ? " shake" : "")} key={err}>{[0, 1, 2, 3].map((i) => <i key={i} className={i < pin.length ? "on" : ""} />)}</div><div style={{ minHeight: 22, fontSize: 13, color: "#dc2626" }}>{err || <span className="mut">Demo PIN 1234</span>}</div>
    <div className="keypad" style={{ marginTop: 6 }}>{["1", "2", "3", "4", "5", "6", "7", "8", "9", "", "0", "del"].map((k, i) => <button key={i} className={"key" + (k === "" ? " blank" : "")} style={{ height: 54 }} onClick={() => k && press(k)}>{k === "del" ? <Delete size={20} /> : k}</button>)}</div></div></div></>);
}

function LiveRun({ run, name, onClose, onOpen, onAgain }: { run: { id: string; scenario: string; planned: any[] }; name: string; onClose: () => void; onOpen: (id: string) => void; onAgain: () => void }) {
  const [st, setSt] = useState<any>(null);
  useEffect(() => {
    let stop = false;
    const tick = () => api(`/api/pay/simulate/${run.id}`).then((d) => { if (!stop) setSt(d); }).catch(() => {});
    tick(); const t = setInterval(() => { if (!st?.finished) tick(); }, 450);
    return () => { stop = true; clearInterval(t); };
    // eslint-disable-next-line
  }, [run.id, st?.finished]);
  const pays = st?.payments || [];
  const finished = !!st?.finished;
  const counts: Record<string, number> = {};
  pays.forEach((p: any) => { const o = p.payment?.outcome; if (o) counts[o] = (counts[o] || 0) + 1; });
  const dups = pays.filter((p: any) => p.duplicate).length;
  return (
    <><div className="sheet-back" onClick={finished ? onClose : undefined} />
      <div className="sheet tall">
        <div className="row" style={{ marginBottom: 6 }}>
          <div className="grow"><div className="mut" style={{ letterSpacing: ".08em", fontWeight: 700 }}>LIVE SCENARIO</div><h3 style={{ margin: "2px 0 0", fontSize: 17 }}>{name}</h3></div>
          <span className={"pill " + (finished ? "SUCCESSFUL" : "PROCESSING")}>{finished ? "Completed" : "Running live…"}</span>
          {finished && <button className="icon-btn" onClick={onClose}><X size={18} /></button>}
        </div>
        {st?.error && <div className="notice bad" style={{ margin: "8px 0" }}><AlertTriangle size={16} style={{ flexShrink: 0 }} />{st.error}</div>}
        {run.planned.map((pl, i) => { const p = pays[i]; const pay = p?.payment; return (
          <div key={i} className={"live-pay" + (pay?.outcome ? " " + pay.outcome : "")}>
            <div className="row" style={{ gap: 10 }}>
              <div className="grow"><b style={{ fontSize: 14 }}>{pl.to}</b>{pl.label === "retry" && <span className="tag dup" style={{ marginLeft: 6 }}>SAME REQUEST AGAIN</span>}<div className="mut">{i + 1} of {run.planned.length} · {p ? time(pay?.created_at) : "queued"}</div></div>
              <div style={{ textAlign: "right" }}><b>{inr(pl.amount, 2)}</b><div><Pill o={pay && !pay.in_progress ? pay.outcome : null} /></div></div>
            </div>
            {p?.duplicate && <div className="notice info" style={{ marginTop: 8 }}><Copy size={15} style={{ flexShrink: 0 }} />Duplicate detected: the original payment was returned. Nothing was processed twice.</div>}
            {pay && !p.duplicate && <div className="steps4">{STEPS.map(([k, l]) => { const s = pay.progress?.find((x: any) => x.key === k)?.state || "waiting"; const done = pay.outcome ? true : s === "done"; const act = !pay.outcome && s === "active";
              return <div key={k} className={"s4" + (done ? " done" : act ? " act" : "")}><i>{done ? <Check size={11} strokeWidth={3} /> : act ? <Clock size={11} className="spin" /> : null}</i><span>{l}</span></div>; })}</div>}
            {pay?.outcome && !p.duplicate && <div className="live-msg">{pay.message}{pay.why?.length > 0 && pay.outcome !== "SUCCESSFUL" && pay.reason_category !== "INSUFFICIENT_FUNDS" ? <div className="mut" style={{ marginTop: 3 }}>Why: {pay.why.join("; ")}.</div> : null}
              <button className="link" onClick={() => onOpen(pay.txn_id)}>View receipt</button></div>}
          </div>); })}
        {finished && <div className="card fade-up" style={{ marginTop: 12 }}>
          <b style={{ fontSize: 13.5 }}>What happened</b>
          <div className="row" style={{ gap: 6, flexWrap: "wrap", margin: "8px 0" }}>{Object.entries(counts).map(([o, n]) => <span key={o} className={"pill " + o}>{n} {OUT_LABEL[o]}</span>)}{dups > 0 && <span className="tag dup">{dups} duplicate blocked</span>}</div>
          <div className="mut" style={{ lineHeight: 1.5, fontSize: 12.5 }}>{CLOSING[run.scenario]}</div></div>}
        <div className="row" style={{ marginTop: 14, gap: 10 }}>
          {finished && <><button className="btn ghost" onClick={onAgain}><RotateCcw size={14} style={{ verticalAlign: -2, marginRight: 6 }} />Run again</button><button className="btn" onClick={onClose}>Done</button></>}
        </div>
      </div></>
  );
}
