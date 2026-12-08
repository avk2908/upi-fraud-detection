import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity, AlertTriangle, ArrowDownLeft, ArrowUpRight, Bell, Check, ChevronLeft, Clock, Copy, Delete, FlaskConical, Flag, HandCoins, History, Home, Landmark,
  Lock, PauseCircle, QrCode, ScanLine, Search, Send, ShieldAlert, ShieldCheck, Smartphone, Store, Wallet, X, Zap, TrendingUp, UserPlus, Shuffle, CopyCheck,
} from "lucide-react";
import { api, dateTime, inr, time, useEvents, useLive } from "../lib/api";
import "./pay.css";

const GRADS = ["#6366f1,#8b5cf6", "#0ea5e9,#6366f1", "#10b981,#0ea5e9", "#f59e0b,#ef4444", "#ec4899,#8b5cf6", "#14b8a6,#3b82f6", "#f97316,#db2777", "#84cc16,#10b981"];
const grad = (s: string) => { let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) >>> 0; return `linear-gradient(135deg,${GRADS[h % GRADS.length].replace(",", ",")})`; };
const initials = (n: string) => n.split(" ").map((x) => x[0]).slice(0, 2).join("").toUpperCase();
const Avatar = ({ name, sm }: { name: string; sm?: boolean }) => <div className={"avatar" + (sm ? " sm" : "")} style={{ background: grad(name) }}>{initials(name || "?")}</div>;
const uid = () => (crypto?.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2) + Date.now());
const OUT_LABEL: Record<string, string> = { SUCCESSFUL: "Successful", UNDER_REVIEW: "Under review", ON_HOLD: "On hold", DECLINED: "Declined", FAILED: "Failed" };
const OUT_TITLE: Record<string, string> = { SUCCESSFUL: "Payment successful", UNDER_REVIEW: "Payment under review", ON_HOLD: "Payment on hold", DECLINED: "Payment declined", FAILED: "Payment failed" };
const Pill = ({ o }: { o?: string | null }) => <span className={"pill " + (o || "PROCESSING")}>{o ? OUT_LABEL[o] : "Processing"}</span>;

type Tab = "home" | "history" | "simulate" | "security";
type Flow = { channel: string; to?: any; amount?: number; note?: string; step: "to" | "amount" | "review" | "pin" | "processing" | "result"; payment?: any; scan?: boolean };

export default function PayApp() {
  const embed = new URLSearchParams(location.hash.split("?")[1] || "").has("embed") || window.self !== window.top;
  const [account, setAccount] = useState<string | null>(() => localStorage.getItem("pg_account"));
  const [tab, setTab] = useState<Tab>("home");
  const [flow, setFlow] = useState<Flow | null>(null);
  const [detail, setDetail] = useState<string | null>(null);
  const [sheet, setSheet] = useState<"notif" | null>(null);
  const [toast, setToast] = useState<{ text: string; kind: string } | null>(null);
  const known = useRef<Record<string, string>>({});

  const home = useLive(() => (account ? api(`/api/pay/home/${account}`) : Promise.resolve(null)), [account], ["txn_update", "txn_created", "reset", "audit"], 400);

  useEvents((e) => {
    if (e.type === "reset") { setFlow(null); setDetail(null); }
    if (e.type === "txn_update" && account && e.data.sender_id === account) {
      const prev = known.current[e.data.txn_id];
      if (prev && prev !== e.data.outcome && e.data.outcome) {
        const t = e.data.outcome === "SUCCESSFUL" ? "Your held payment was approved and completed." : e.data.outcome === "DECLINED" ? "A payment was declined after review. No money moved." : "Payment status updated.";
        if (!flow || flow.step !== "processing") { setToast({ text: t, kind: e.data.outcome }); setTimeout(() => setToast(null), 5000); }
      }
      known.current[e.data.txn_id] = e.data.outcome;
    }
  });
  useEffect(() => { home.data?.recent?.forEach((t: any) => { if (!(t.txn_id in known.current)) known.current[t.txn_id] = t.outcome; }); }, [home.data]);

  if (!account) return <Shell embed={embed}><Picker onPick={(a) => { localStorage.setItem("pg_account", a); setAccount(a); }} /></Shell>;
  const h = home.data;
  if (!h) return <Shell embed={embed}><div className="empty" style={{ marginTop: 120 }}>{home.error ? <>Can’t reach the server.<br /><button className="link" onClick={() => { localStorage.removeItem("pg_account"); setAccount(null); }}>Switch profile</button></> : "Loading…"}</div></Shell>;
  const startFlow = (f: Partial<Flow>) => setFlow({ channel: "P2P", step: "to", ...f } as Flow);

  return (
    <Shell embed={embed}>
      {toast && <div className="toast"><Check size={18} /> <div>{toast.text}</div></div>}
      {flow ? (
        <PayFlow key={flow.channel + (flow.to?.vpa || "")} flow={flow} setFlow={setFlow} home={h} account={account} onClose={() => { setFlow(null); home.reload(); }} onOpenTxn={(id) => { setFlow(null); setDetail(id); }} />
      ) : detail ? (
        <TxnDetail id={detail} account={account} onBack={() => { setDetail(null); home.reload(); }} />
      ) : (
        <>
          <div className="pay-scroll" key={tab}>
            {tab === "home" && <HomeScreen h={h} onFlow={startFlow} onOpen={setDetail} onBell={() => setSheet("notif")} onSwitch={() => { localStorage.removeItem("pg_account"); setAccount(null); }} goTab={setTab} />}
            {tab === "history" && <HistoryScreen account={account} onOpen={setDetail} />}
            {tab === "simulate" && <Simulate account={account} home={h} onOpen={setDetail} />}
            {tab === "security" && <Security account={account} onOpen={setDetail} />}
          </div>
          <nav className="tabbar">
            {([["home", Home, "Home"], ["history", History, "Activity"], ["simulate", FlaskConical, "Simulate"], ["security", ShieldCheck, "Security"]] as const).map(([k, I, l]) => (
              <button key={k} className={"tab" + (tab === k ? " on" : "")} onClick={() => setTab(k)}><I size={22} />{l}</button>
            ))}
          </nav>
        </>
      )}
      {sheet === "notif" && <Notifications h={h} account={account} onClose={() => { setSheet(null); home.reload(); }} onOpen={(id) => { setSheet(null); setDetail(id); }} />}
    </Shell>
  );
}

function Shell({ children, embed }: { children: any; embed: boolean }) {
  return <div className={"pay-root" + (embed ? " embed" : "")}><div className="pay-phone">{children}</div></div>;
}

// ------------------------------------------------------------------------------- profile picker
function Picker({ onPick }: { onPick: (a: string) => void }) {
  const { data } = useLive(() => api("/api/pay/customers"), [], ["reset"]);
  return (
    <div className="pay-scroll" style={{ paddingTop: 28 }}>
      <div className="logo" style={{ fontSize: 22 }}><div className="logo-mark" style={{ width: 40, height: 40, borderRadius: 13 }}><ShieldCheck size={22} /></div><div>PAYGUARD<small>PAY</small></div></div>
      <h2 style={{ fontSize: 26, letterSpacing: "-.03em", margin: "26px 0 6px" }}>Choose a demo profile</h2>
      <p className="mut" style={{ fontSize: 13.5, lineHeight: 1.5, margin: "0 0 18px" }}>Everyone here is fictional. Pick a customer to sign in to the simulated UPI app. The demo UPI PIN is <b style={{ color: "#4f46e5" }}>{data?.demo_pin || "1234"}</b>.</p>
      {(data?.customers || []).map((c: any) => (
        <button key={c.account_id} className="pick fade-up" onClick={() => onPick(c.account_id)}>
          <Avatar name={c.name} />
          <div className="grow"><b style={{ fontSize: 15 }}>{c.name}</b><div className="mut">{c.upi_id} · {c.city}</div>{c.kyc_status !== "VERIFIED" && <span className="tag">Limited KYC</span>}</div>
          <div style={{ textAlign: "right", fontWeight: 700 }}>{inr(c.available)}<div className="mut" style={{ fontWeight: 500 }}>available</div></div>
        </button>
      ))}
      <p className="synth">Synthetic demo · not connected to UPI, NPCI or any bank</p>
    </div>
  );
}

// ------------------------------------------------------------------------------- home
function HomeScreen({ h, onFlow, onOpen, onBell, onSwitch, goTab }: any) {
  const p = h.profile;
  const max = Math.max(1, ...h.summary.daily.map((d: any) => d.value));
  const [copied, setCopied] = useState(false);
  const actions = [
    { l: "Scan & Pay", I: ScanLine, c: "linear-gradient(135deg,#6366f1,#8b5cf6)", f: () => onFlow({ channel: "MERCHANT", scan: true }) },
    { l: "Send Money", I: Send, c: "linear-gradient(135deg,#0ea5e9,#6366f1)", f: () => onFlow({ channel: "P2P" }) },
    { l: "Bank Transfer", I: Landmark, c: "linear-gradient(135deg,#14b8a6,#0ea5e9)", f: () => onFlow({ channel: "BANK_TRANSFER" }) },
    { l: "Request Money", I: HandCoins, c: "linear-gradient(135deg,#f59e0b,#ef4444)", f: () => onFlow({ channel: "REQUEST" }) },
  ];
  return (
    <div className="fade-up">
      <div className="pay-top" style={{ padding: "18px 0 6px" }}>
        <div className="logo"><div className="logo-mark"><ShieldCheck size={17} /></div><div>PAYGUARD<small>PAY</small></div></div>
        <div className="row" style={{ gap: 8 }}>
          <button className="icon-btn" onClick={onBell}><Bell size={18} />{h.unread > 0 && <span className="dot">{h.unread}</span>}</button>
          <button className="icon-btn" onClick={onSwitch} title="Switch profile"><Avatar name={p.name} sm /></button>
        </div>
      </div>
      <div className="balance-card">
        <div className="bc-row"><div><div className="bc-label">Hello, {p.name.split(" ")[0]}</div><div className="bc-label" style={{ marginTop: 10 }}>Available balance</div></div>
          <span className={"sec-chip " + h.security.status}>{h.security.status === "SECURE" ? "Protected" : h.security.status === "ATTENTION" ? "Reviewing activity" : h.security.status === "PROTECTED_PAUSED" ? "Payments paused" : "Action needed"}</span></div>
        <div className="bc-amount">{inr(h.available, 2)}</div>
        {h.held > 0 && <div className="bc-sub"><Lock size={12} /> {inr(h.held, 2)} reserved for payments under review</div>}
        <div className="row" style={{ marginTop: 14, position: "relative", zIndex: 1 }}>
          <span className="upi-chip" onClick={() => { navigator.clipboard?.writeText(p.upi_id); setCopied(true); setTimeout(() => setCopied(false), 1400); }}>{copied ? <Check size={13} /> : <Copy size={13} />} {p.upi_id}</span>
          <span className="bc-sub" style={{ marginLeft: "auto", marginTop: 0 }}>{p.bank.replace(" (simulated)", "")}</span>
        </div>
      </div>
      <div className="actions">{actions.map((a) => <button key={a.l} className="action" onClick={a.f}><span className="ai" style={{ background: a.c }}><a.I size={21} /></span>{a.l}</button>)}</div>
      <div className="sec-title"><h3>People</h3></div>
      <div className="contacts">
        {h.favourites.map((c: any) => <button key={c.account_id} className="contact" onClick={() => onFlow({ channel: "P2P", to: { name: c.name, vpa: c.upi_id, known: true } })}><Avatar name={c.name} />{c.name.split(" ")[0]}</button>)}
        <button className="contact" onClick={() => onFlow({ channel: "P2P" })}><div className="avatar" style={{ background: "#e0e7ff", color: "#4f46e5" }}><UserPlus size={20} /></div>New</button>
      </div>
      <div className="sec-title"><h3>Last 30 days</h3><button className="link" onClick={() => goTab("history")}>See activity</button></div>
      <div className="card fade-up">
        <div className="summary"><div className="stat"><b>{inr(h.summary.spent_30d)}</b><span>Spent</span></div><div className="stat"><b>{h.summary.payments_30d}</b><span>Payments</span></div></div>
        <div className="bars">{h.summary.daily.map((d: any) => <i key={d.day} title={`${d.day}: ${inr(d.value)}`} style={{ height: `${Math.max(6, (d.value / max) * 100)}%`, opacity: d.value ? 1 : 0.35 }} />)}</div>
        {h.summary.categories.slice(0, 3).map((c: any) => <div key={c.name} className="kv"><span>{c.name}</span><span>{inr(c.value)}</span></div>)}
      </div>
      <div className="sec-title"><h3>Recent transactions</h3></div>
      <div className="card" style={{ padding: "4px 14px" }}>{h.recent.length ? h.recent.map((t: any) => <TxnRow key={t.txn_id} t={t} onOpen={onOpen} />) : <div className="empty">No payments yet</div>}</div>
      <p className="synth">All balances and people are synthetic. SIMULATED UPI.</p>
    </div>
  );
}

function TxnRow({ t, onOpen }: { t: any; onOpen: (id: string) => void }) {
  return (
    <button className="txn" onClick={() => onOpen(t.txn_id)}>
      <Avatar name={t.receiver_name || "?"} sm />
      <div className="meta"><b>{t.receiver_name}</b><span>{dateTime(t.created_at)} · {t.reference.slice(0, 14)}</span></div>
      <div className="amt">{inr(t.amount, 2)}<div><Pill o={t.in_progress ? null : t.outcome} /></div></div>
    </button>
  );
}

// ------------------------------------------------------------------------------- payment flow
function PayFlow({ flow, setFlow, home, account, onClose, onOpenTxn }: { flow: Flow; setFlow: (f: Flow) => void; home: any; account: string; onClose: () => void; onOpenTxn: (id: string) => void }) {
  const [vpa, setVpa] = useState("");
  const [lookup, setLookup] = useState<any>(null);
  const [amount, setAmount] = useState(flow.amount ? String(flow.amount) : "");
  const [note, setNote] = useState("");
  const [pin, setPin] = useState("");
  const [pinErr, setPinErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const idem = useRef(uid());
  const [req, setReq] = useState({ from: "", note: "", done: false });
  const set = (p: Partial<Flow>) => setFlow({ ...flow, ...p });
  const channelName = flow.channel === "BANK_TRANSFER" ? "Bank transfer" : flow.channel === "MERCHANT" ? "Scan & Pay" : flow.channel === "REQUEST" ? "Request money" : "Send money";

  useEffect(() => {
    if (!vpa.includes("@")) { setLookup(null); return; }
    const t = setTimeout(() => api(`/api/pay/lookup?account_id=${account}&vpa=${encodeURIComponent(vpa)}`).then(setLookup).catch(() => setLookup(null)), 350);
    return () => clearTimeout(t);
  }, [vpa, account]);

  const pickTo = (to: any) => set({ to, step: "amount" });
  const amt = parseFloat(amount) || 0;
  const available = home.available;
  const to = flow.to;

  const submit = async (code: string) => {
    setBusy(true); setPinErr(null);
    try {
      const auth = await api("/api/pay/auth", { account_id: account, pin: code });
      set({ step: "processing" });
      const res = await api("/api/pay/payments", { account_id: account, auth_id: auth.auth_id, receiver_vpa: to.vpa, amount: amt, note: note || null, channel: flow.channel, idempotency_key: idem.current });
      setFlow({ ...flow, step: "processing", payment: res.payment, to, amount: amt, note });
    } catch (e: any) { setPinErr(e.message); setPin(""); setBusy(false); setFlow({ ...flow, step: "pin" }); }
  };
  const press = (k: string) => {
    if (busy) return;
    if (k === "del") return setPin((p) => p.slice(0, -1));
    const n = (pin + k).slice(0, 4); setPin(n);
    if (n.length === 4) setTimeout(() => submit(n), 160);
  };

  const Header = ({ title, back }: { title: string; back: () => void }) => (
    <div className="header"><button className="icon-btn" onClick={back}><ChevronLeft size={20} /></button><h2>{title}</h2></div>
  );

  if (flow.step === "processing") return <Processing paymentId={flow.payment?.txn_id} flow={flow} onDone={(p) => setFlow({ ...flow, step: "result", payment: p })} />;
  if (flow.step === "result") return <Result p={flow.payment} onClose={onClose} onOpen={() => onOpenTxn(flow.payment.txn_id)} idem={idem.current} />;

  if (flow.channel === "REQUEST") {
    return (<div className="screen"><Header title="Request money" back={onClose} />
      <div className="pay-scroll" style={{ paddingTop: 8 }}>
        {req.done ? <div className="result"><div className="badge SUCCESSFUL"><Check size={46} color="#fff" strokeWidth={3} /></div><h2>Request sent</h2><p className="mut">They’ll get a notification (simulated).</p><button className="btn" onClick={onClose}>Done</button></div> : <>
          <div className="field"><Search size={18} color="#94a3b8" /><input placeholder="Their UPI ID (e.g. priya.nair@payguard)" value={req.from} onChange={(e) => setReq({ ...req, from: e.target.value })} /></div>
          <div className="contacts" style={{ margin: "14px 0" }}>{home.favourites.map((c: any) => <button key={c.account_id} className="contact" onClick={() => setReq({ ...req, from: c.upi_id })}><Avatar name={c.name} sm />{c.name.split(" ")[0]}</button>)}</div>
          <div className="amount-input"><span className="cur">₹</span><input inputMode="decimal" placeholder="0" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} /></div>
          <div className="field" style={{ marginBottom: 16 }}><input placeholder="Add a note (optional)" value={req.note} onChange={(e) => setReq({ ...req, note: e.target.value })} /></div>
          {pinErr && <div className="notice bad" style={{ marginBottom: 12 }}>{pinErr}</div>}
          <button className="btn" disabled={!req.from || amt <= 0} onClick={() => api("/api/pay/request-money", { account_id: account, from_vpa: req.from, amount: amt, note: req.note }).then(() => setReq({ ...req, done: true })).catch((e) => setPinErr(e.message))}>Send request</button></>}
      </div></div>);
  }

  if (flow.step === "to") {
    const list = [...home.favourites, ...(flow.channel === "MERCHANT" ? [] : home.merchants)];
    return (<div className="screen"><Header title={channelName} back={onClose} />
      <div className="pay-scroll" style={{ paddingTop: 8 }}>
        {flow.scan ? <>
          <div className="scanner"><div className="laser" /><QrCode size={90} color="#312e81" /></div>
          <p className="mut" style={{ textAlign: "center", margin: "0 0 10px" }}>Point at a QR code · or tap a merchant below to simulate scanning</p>
          {home.merchants.map((m: any) => <button key={m.account_id} className="pick" onClick={() => setFlow({ ...flow, channel: "MERCHANT", to: { name: m.name, vpa: m.upi_id, known: true, merchant: true }, step: "amount" })}><div className="avatar sm" style={{ background: "#e0e7ff", color: "#4f46e5" }}><Store size={18} /></div><div className="grow"><b>{m.name}</b><div className="mut">{m.upi_id}</div></div><ScanLine size={18} color="#4f46e5" /></button>)}
        </> : <>
          <div className="field"><Search size={18} color="#94a3b8" /><input autoFocus placeholder="Enter UPI ID (name@bank)" value={vpa} onChange={(e) => setVpa(e.target.value.trim())} /></div>
          {lookup && <div style={{ marginTop: 12 }}>
            {lookup.found ? <button className="pick" onClick={() => pickTo({ name: lookup.name || "Unverified UPI ID", vpa: lookup.vpa, known: lookup.known, external: !lookup.internal })}>
              <Avatar name={lookup.name || "?"} sm /><div className="grow"><b>{lookup.name || lookup.vpa}</b><div className="mut">{lookup.vpa}</div></div>{lookup.internal ? (lookup.known ? <span className="tag" style={{ background: "#d1fae5", color: "#047857" }}>Paid before</span> : <span className="tag new">New</span>) : <span className="tag">Unverified</span>}</button>
              : <div className="notice bad">{lookup.reason}</div>}
            {lookup.warning && <div className="notice warn" style={{ marginTop: 8 }}><AlertTriangle size={16} style={{ flexShrink: 0 }} />{lookup.warning}</div>}</div>}
          <div className="sec-title"><h3>Contacts</h3></div>
          {list.map((c: any) => <button key={c.account_id} className="pick" onClick={() => pickTo({ name: c.name, vpa: c.upi_id, known: null, merchant: c.kind === "merchant" })}><Avatar name={c.name} sm /><div className="grow"><b>{c.name}</b><div className="mut">{c.upi_id}</div></div></button>)}
        </>}
      </div></div>);
  }

  if (flow.step === "amount") {
    const presets = [100, 500, 1000, 2500];
    const over = amt > available;
    return (<div className="screen"><Header title={`Pay ${to.name.split(" ")[0]}`} back={() => set({ step: "to", scan: flow.channel === "MERCHANT" && to.merchant })} />
      <div className="pay-scroll" style={{ paddingTop: 8 }}>
        <div className="rcpt"><Avatar name={to.name} /><div className="grow"><b>{to.name}</b><div className="mut">{to.vpa}</div></div>{to.external && <span className="tag">Unverified</span>}</div>
        <div className="amount-input"><span className="cur">₹</span><input autoFocus inputMode="decimal" placeholder="0" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} /></div>
        <div className="mut" style={{ textAlign: "center" }}>Available {inr(available, 2)}</div>
        <div className="chips">{presets.map((x) => <button key={x} className={"chip" + (amt === x ? " on" : "")} onClick={() => setAmount(String(x))}>₹{x.toLocaleString("en-IN")}</button>)}</div>
        <div className="field" style={{ marginBottom: 14 }}><input placeholder="Add a note (optional)" maxLength={60} value={note} onChange={(e) => setNote(e.target.value)} /></div>
        {over && <div className="notice warn" style={{ marginBottom: 12 }}><Wallet size={16} style={{ flexShrink: 0 }} />This is more than your available balance. You can still try — account validation will decide.</div>}
        <button className="btn" disabled={amt <= 0} onClick={() => set({ step: "review", amount: amt, note })}>Review payment</button>
      </div></div>);
  }

  if (flow.step === "review") {
    return (<div className="screen"><Header title="Review payment" back={() => set({ step: "amount" })} />
      <div className="pay-scroll" style={{ paddingTop: 8 }}>
        <div className="card" style={{ textAlign: "center", padding: "26px 16px" }}><Avatar name={to.name} /><div style={{ marginTop: 10, fontWeight: 700 }}>{to.name}</div><div className="mut">{to.vpa}</div><div style={{ fontSize: 40, fontWeight: 800, letterSpacing: "-.04em", marginTop: 12 }}>{inr(flow.amount, 2)}</div></div>
        <div className="card"><div className="kv"><span>Method</span><span>{channelName} (simulated)</span></div><div className="kv"><span>From</span><span>{home.profile.upi_id}</span></div>{flow.note && <div className="kv"><span>Note</span><span>{flow.note}</span></div>}<div className="kv"><span>Fee</span><span>₹0.00</span></div></div>
        {to.external && <div className="notice warn" style={{ margin: "12px 0" }}><AlertTriangle size={16} style={{ flexShrink: 0 }} />This UPI ID is outside PAYGUARD and can’t be name-verified. Only pay people you trust.</div>}
        <div style={{ height: 14 }} /><button className="btn" onClick={() => { setPin(""); setPinErr(null); set({ step: "pin" }); }}><Lock size={15} style={{ verticalAlign: -2, marginRight: 6 }} />Confirm with UPI PIN</button>
      </div></div>);
  }

  return (<div className="screen"><Header title="Enter UPI PIN" back={() => set({ step: "review" })} />
    <div className="pin-wrap">
      <Avatar name={to.name} /><div style={{ marginTop: 10, fontWeight: 700 }}>Paying {to.name}</div><div style={{ fontSize: 28, fontWeight: 800, letterSpacing: "-.03em" }}>{inr(flow.amount, 2)}</div>
      <div className={"dots" + (pinErr ? " shake" : "")}>{[0, 1, 2, 3].map((i) => <i key={i} className={i < pin.length ? "on" : ""} />)}</div>
      <div style={{ minHeight: 40, fontSize: 13, color: "#dc2626" }}>{pinErr || <span className="mut">Demo PIN: 1234 (simulated authentication)</span>}</div>
      <div className="keypad">{["1", "2", "3", "4", "5", "6", "7", "8", "9", "", "0", "del"].map((k, i) => <button key={i} className={"key" + (k === "" ? " blank" : "")} onClick={() => k && press(k)}>{k === "del" ? <Delete size={22} style={{ verticalAlign: -4 }} /> : k}</button>)}</div>
    </div></div>);
}

// ------------------------------------------------------------------------------- processing + result
function usePayment(id?: string) {
  const [p, setP] = useState<any>(null);
  const load = useCallback(() => { if (id) api(`/api/pay/payments/${id}`).then(setP).catch(() => {}); }, [id]);
  useEffect(() => { load(); const t = setInterval(load, 600); return () => clearInterval(t); }, [load]);
  useEvents((e) => { if (e.type === "txn_update" && e.data.txn_id === id) load(); });
  return p;
}

function Processing({ paymentId, flow, onDone }: { paymentId?: string; flow: Flow; onDone: (p: any) => void }) {
  const p = usePayment(paymentId);
  const ps = Object.fromEntries((p?.progress || []).map((s: any) => [s.key, s.state]));
  const grp = [
    { l: "Verifying payment details", key: "verify" }, { l: "Running security checks", key: "security" },
    { l: "Applying payment policy", key: "policy" }, { l: "Completing with your bank", key: "complete" },
  ].map((g) => ({ ...g, state: ps[g.key] === "done" ? "done" : ps[g.key] === "active" ? "run" : "wait" }));
  const firstRun = grp.findIndex((g) => g.state !== "done");
  useEffect(() => { if (p && p.outcome) { const t = setTimeout(() => onDone(p), 650); return () => clearTimeout(t); } }, [p?.outcome]);
  return (
    <div className="screen"><div className="proc">
      <div className="ring"><div className="core"><Zap size={34} className="spin" style={{ animationDuration: "1.6s" }} /></div></div>
      <h2 style={{ margin: 0, fontSize: 21 }}>Processing {inr(flow.amount, 2)}</h2><p className="mut" style={{ marginTop: 6 }}>to {flow.to.name} · please don’t close the app</p>
      <div className="steps">{grp.map((g, i) => {
        const state = p?.outcome ? "done" : i < firstRun ? "done" : i === firstRun ? "run" : "wait";
        return <div key={g.l} className={"step " + (state === "done" ? "done" : state === "run" ? "run" : "")}><span className="sd">{state === "done" ? <Check size={13} strokeWidth={3} /> : state === "run" ? <Clock size={12} className="spin" /> : null}</span>{g.l}</div>;
      })}</div>
    </div></div>
  );
}

function OutIcon({ o }: { o: string }) {
  if (o === "SUCCESSFUL") return <svg className="draw" width="52" height="52" viewBox="0 0 52 52" fill="none"><path d="M12 27l9 9 19-20" stroke="#fff" strokeWidth="5" strokeLinecap="round" strokeLinejoin="round" /></svg>;
  if (o === "UNDER_REVIEW") return <Clock size={50} color="#fff" />;
  if (o === "ON_HOLD") return <PauseCircle size={50} color="#fff" />;
  if (o === "DECLINED") return <X size={52} color="#fff" strokeWidth={3} />;
  return <AlertTriangle size={48} color="#fff" />;
}

function Receipt({ p, journey = true }: { p: any; journey?: boolean }) {
  return (<>
    <div className="receipt">
      <div className="kv"><span>To</span><span>{p.receiver_name}</span></div><div className="kv"><span>UPI ID</span><span>{p.receiver_vpa}</span></div>
      <div className="kv"><span>Reference</span><span style={{ fontFamily: "JetBrains Mono, monospace", fontSize: 12 }}>{p.reference}</span></div>
      <div className="kv"><span>Date</span><span>{dateTime(p.created_at)}</span></div><div className="kv"><span>Status</span><span><Pill o={p.in_progress ? null : p.outcome} /></span></div>
      {p.note && <div className="kv"><span>Note</span><span>{p.note}</span></div>}
      <div className="kv"><span>Money</span><span>{p.settled ? "Moved to recipient" : p.funds_reserved ? "Reserved, not yet moved" : "Not moved"}</span></div>
    </div>
    {journey && p.journey?.length > 0 && <div className="card"><b style={{ fontSize: 14 }}>Payment journey</b><div className="timeline" style={{ marginTop: 12 }}>{p.journey.map((j: any, i: number) => <div className="tl" key={i}><i /><div>{j.label}<small>{time(j.ts)}</small></div></div>)}</div></div>}
  </>);
}

function Result({ p, onClose, onOpen, idem }: { p: any; onClose: () => void; onOpen: () => void; idem: string }) {
  const live = usePayment(p.txn_id) || p;
  return (<div className="screen"><div className="pay-scroll" style={{ paddingTop: 16 }}>
    <div className="result">
      <div className={"badge " + live.outcome}><OutIcon o={live.outcome} /></div>
      <h2>{OUT_TITLE[live.outcome]}</h2><div className="big">{inr(live.amount, 2)}</div>
      <p className="mut" style={{ lineHeight: 1.5, margin: "6px 6px 0" }}>{live.message}</p>
      {live.why?.length > 0 && <div className={"notice " + (live.outcome === "DECLINED" ? "bad" : "warn")} style={{ margin: "14px 0 0", textAlign: "left" }}><ShieldAlert size={18} style={{ flexShrink: 0 }} /><div><b>Why?</b> {live.why.map((w: string) => w).join("; ")}.{live.outcome === "ON_HOLD" || live.outcome === "UNDER_REVIEW" ? " You'll get a notification once it’s reviewed." : ""}</div></div>}
    </div>
    <Receipt p={live} journey={false} />
    <button className="btn" onClick={onClose}>Done</button>
    <div style={{ height: 10 }} /><button className="btn ghost" onClick={onOpen}>View payment journey</button>
  </div></div>);
}

function TxnDetail({ id, account, onBack }: { id: string; account: string; onBack: () => void }) {
  const p = usePayment(id);
  const [reported, setReported] = useState(false);
  const [pinOpen, setPinOpen] = useState(false);
  if (!p) return <div className="screen"><div className="empty">Loading…</div></div>;
  const report = async () => {
    try { const a = await api("/api/pay/auth", { account_id: account, pin: "1234" }); await api("/api/pay/report", { account_id: account, txn_id: id, auth_id: a.auth_id }); setReported(true); } catch { /* ignore */ }
  };
  return (<div className="screen"><div className="header"><button className="icon-btn" onClick={onBack}><ChevronLeft size={20} /></button><h2>Payment details</h2></div>
    <div className="pay-scroll" style={{ paddingTop: 6 }}>
      <div className="result" style={{ paddingTop: 12 }}><div className={"badge " + p.outcome} style={{ width: 76, height: 76 }}><OutIcon o={p.outcome || "UNDER_REVIEW"} /></div><div className="big" style={{ fontSize: 30 }}>{inr(p.amount, 2)}</div><Pill o={p.in_progress ? null : p.outcome} /><p className="mut" style={{ lineHeight: 1.5 }}>{p.message || "Processing…"}</p>
        {p.why?.length > 0 && <div className="notice warn" style={{ textAlign: "left" }}><ShieldAlert size={18} style={{ flexShrink: 0 }} /><div><b>Why?</b> {p.why.join("; ")}.</div></div>}</div>
      <Receipt p={p} />
      {!reported ? <button className="btn ghost" onClick={report}><Flag size={14} style={{ verticalAlign: -2, marginRight: 6 }} />I don’t recognise this payment</button> : <div className="notice ok"><Check size={16} style={{ flexShrink: 0 }} />Thanks - we’ve opened an investigation.</div>}
    </div></div>);
}

// ------------------------------------------------------------------------------- history / notifications
function HistoryScreen({ account, onOpen }: { account: string; onOpen: (id: string) => void }) {
  const { data } = useLive(() => api(`/api/pay/history/${account}`), [account], ["txn_update", "txn_created", "reset"]);
  const [f, setF] = useState("ALL");
  const list = (data?.payments || []).filter((t: any) => f === "ALL" || (f === "PENDING" ? ["UNDER_REVIEW", "ON_HOLD"].includes(t.outcome) : t.outcome === f));
  return (<div className="fade-up">
    <div className="header" style={{ padding: "18px 0 8px" }}><h2>Activity</h2></div>
    <div className="chips" style={{ justifyContent: "flex-start" }}>{[["ALL", "All"], ["SUCCESSFUL", "Successful"], ["PENDING", "In review"], ["DECLINED", "Declined"], ["FAILED", "Failed"]].map(([k, l]) => <button key={k} className={"chip" + (f === k ? " on" : "")} onClick={() => setF(k)}>{l}</button>)}</div>
    <div className="card" style={{ padding: "4px 14px" }}>{list.length ? list.map((t: any) => <TxnRow key={t.txn_id} t={t} onOpen={onOpen} />) : <div className="empty">Nothing here</div>}</div>
    {data?.received?.length > 0 && <><div className="sec-title"><h3>Received</h3></div><div className="card" style={{ padding: "4px 14px" }}>{data.received.map((r: any) => <div className="txn" key={r.txn_id} style={{ cursor: "default" }}><Avatar name={r.from} sm /><div className="meta"><b>{r.from}</b><span>{dateTime(r.created_at)}</span></div><div className="amt" style={{ color: "#059669" }}><ArrowDownLeft size={13} /> {inr(r.amount, 2)}</div></div>)}</div></>}
  </div>);
}

function Notifications({ h, account, onClose, onOpen }: any) {
  useEffect(() => { api(`/api/pay/notifications/${account}/read`, {}).catch(() => {}); }, [account]);
  return (<><div className="sheet-back" onClick={onClose} /><div className="sheet"><div className="row" style={{ marginBottom: 12 }}><h3 style={{ margin: 0, flex: 1 }}>Notifications</h3><button className="icon-btn" onClick={onClose}><X size={18} /></button></div>
    {h.notifications.map((n: any) => <button key={n.id} className="pick" style={{ marginBottom: 8, alignItems: "flex-start" }} onClick={() => n.txn_id && onOpen(n.txn_id)}><div className="avatar sm" style={{ background: "#e0e7ff", color: "#4f46e5" }}><Bell size={16} /></div><div className="grow"><b style={{ fontSize: 14 }}>{n.title}</b><div className="mut" style={{ lineHeight: 1.4 }}>{n.body}</div><div className="mut" style={{ marginTop: 3 }}>{dateTime(n.ts)} · simulated push/SMS</div></div></button>)}</div></>);
}

// ------------------------------------------------------------------------------- security
function Security({ account, onOpen }: { account: string; onOpen: (id: string) => void }) {
  const { data, reload } = useLive(() => api(`/api/pay/security/${account}`), [account], ["txn_update", "alert", "reset", "audit"]);
  const [err, setErr] = useState<string | null>(null);
  if (!data) return <div className="empty">Loading…</div>;
  const act = async (action: string, value: any) => {
    try { const a = await api("/api/pay/auth", { account_id: account, pin: "1234" }); await api(`/api/pay/security/${account}/action`, { auth_id: a.auth_id, action, value }); reload(); setErr(null); } catch (e: any) { setErr(e.message); }
  };
  const Icon = data.status === "SECURE" ? ShieldCheck : data.status === "PROTECTED_PAUSED" ? PauseCircle : ShieldAlert;
  return (<div className="fade-up">
    <div className="header" style={{ padding: "18px 0 8px" }}><h2>Security centre</h2></div>
    <div className={"sec-hero " + data.status}><Icon size={38} /><div><b style={{ fontSize: 17 }}>{data.label}</b><div style={{ fontSize: 12.5, opacity: .9, marginTop: 3 }}>{data.pending_reviews} payment{data.pending_reviews === 1 ? "" : "s"} in review · {data.active_alerts} active alert{data.active_alerts === 1 ? "" : "s"}</div></div></div>
    {data.alerts.length > 0 && <><div className="sec-title"><h3>Active alerts</h3></div>{data.alerts.map((a: any) => <button key={a.alert_id} className="pick" onClick={() => onOpen(a.txn_id)} style={{ marginBottom: 8, alignItems: "flex-start" }}><AlertTriangle size={20} color="#d97706" style={{ flexShrink: 0, marginTop: 2 }} /><div className="grow"><div style={{ fontSize: 13.5, lineHeight: 1.4 }}>{a.text}</div><div className="mut" style={{ marginTop: 4 }}>{dateTime(a.created_at)} · {a.status}</div></div></button>)}</>}
    <div className="sec-title"><h3>Protection</h3></div>
    <div className="card">
      <div className="row"><PauseCircle size={22} color="#4f46e5" /><div className="grow"><b style={{ fontSize: 14 }}>Pause all payments</b><div className="mut">Instantly stop outgoing payments</div></div><button className={"toggle" + (data.protection.payments_paused ? " on" : "")} onClick={() => act("pause_payments", !data.protection.payments_paused)} /></div>
      <div className="kv" style={{ marginTop: 10 }}><span>Per-payment limit</span><span>{inr(data.protection.per_txn_limit)}</span></div>
      <div className="chips" style={{ justifyContent: "flex-start", margin: "6px 0 0" }}>{[5000, 25000, 100000].map((l) => <button key={l} className={"chip" + (data.protection.per_txn_limit === l ? " on" : "")} onClick={() => act("set_limit", l)}>{inr(l)}</button>)}</div>
      <div className="kv"><span>KYC</span><span>{data.protection.kyc_status.replace(/_/g, " ")}</span></div>
      {err && <div className="notice bad" style={{ marginTop: 8 }}>{err}</div>}
    </div>
    <div className="sec-title"><h3>Recent unusual activity</h3></div>
    <div className="card" style={{ padding: "4px 14px" }}>{data.unusual_activity.length ? data.unusual_activity.map((t: any) => <TxnRow key={t.txn_id} t={t} onOpen={onOpen} />) : <div className="empty">Nothing unusual</div>}</div>
    <div className="sec-title"><h3>Sessions</h3></div>
    <div className="card" style={{ padding: "4px 14px" }}>{data.sessions.map((s: any) => <div key={s.id} className="txn" style={{ cursor: "default" }}><div className="avatar sm" style={{ background: "#e0e7ff", color: "#4f46e5" }}><Smartphone size={16} /></div><div className="meta"><b>{s.device}</b><span>{s.ip} · {dateTime(s.ts)}</span></div><span className="pill" style={{ background: s.status === "ACTIVE" ? "#d1fae5" : "#f1f5f9", color: s.status === "ACTIVE" ? "#047857" : "#64748b" }}>{s.status}</span></div>)}</div>
  </div>);
}

// ------------------------------------------------------------------------------- simulation lab
const SIM_ICON: Record<string, any> = { check: Check, trend: TrendingUp, user: UserPlus, zap: Zap, shuffle: Shuffle, alert: ShieldAlert, wallet: Wallet, copy: CopyCheck };

function Simulate({ account, home, onOpen }: { account: string; home: any; onOpen: (id: string) => void }) {
  const { data } = useLive(() => api(`/api/pay/scenarios?account_id=${account}`), [account], ["reset"]);
  const [sel, setSel] = useState<string | null>(null);
  const [pin, setPin] = useState(false);
  const [runs, setRuns] = useState<any[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [amount, setAmount] = useState("500");
  const run = async (code: string) => {
    try {
      const auth = await api("/api/pay/auth", { account_id: account, pin: code });
      const res = await api("/api/pay/simulate", { account_id: account, auth_id: auth.auth_id, scenario_id: sel, amount: sel === "normal" && amount ? parseFloat(amount) : null });
      setRuns([{ sel, at: Date.now(), payments: res.payments }, ...runs]); setPin(false); setErr(null);
    } catch (e: any) { setErr(e.message); }
  };
  if (!data) return <div className="empty">Loading…</div>;
  const scn = data.scenarios.find((s: any) => s.id === sel);
  return (<div className="fade-up">
    <div className="header" style={{ padding: "18px 0 4px" }}><h2>Payment simulation lab</h2></div>
    <div className="notice info" style={{ margin: "6px 0 14px" }}><FlaskConical size={18} style={{ flexShrink: 0 }} /><div>These are <b>test conditions</b>, not fraud labels. Outcomes come from the live risk models and the payment policy engine. Typical payment for this account: <b>{inr(data.context.typical)}</b>.</div></div>
    {data.scenarios.map((s: any) => { const I = SIM_ICON[s.icon] || Activity; return (
      <button key={s.id} className={"sim" + (sel === s.id ? " on" : "")} onClick={() => setSel(s.id)}><div className="si"><I size={19} /></div><div><b>{s.name}</b><span>{s.expectation}</span></div></button>); })}
    {scn && <div className="card fade-up" style={{ marginTop: 14 }}>
      <b style={{ fontSize: 14 }}>Planned payments ({scn.count})</b>
      {scn.preview.map((p: any, i: number) => <div key={i} className="kv"><span>{i + 1}. {p.to}</span><span>{inr(p.amount)}</span></div>)}
      {scn.id === "normal" && <div className="field" style={{ margin: "10px 0" }}><span className="mut">₹</span><input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} placeholder="Amount (try 500)" /></div>}
      <div style={{ height: 8 }} /><button className="btn" onClick={() => { setErr(null); setPin(true); }}>Run scenario</button></div>}
    {runs.map((r) => <RunCard key={r.at} run={r} scn={data.scenarios.find((s: any) => s.id === r.sel)} onOpen={onOpen} />)}
    {pin && <PinSheet onCancel={() => setPin(false)} onPin={run} err={err} />}
  </div>);
}

function PinSheet({ onCancel, onPin, err }: { onCancel: () => void; onPin: (p: string) => void; err: string | null }) {
  const [pin, setPin] = useState("");
  const press = (k: string) => { if (k === "del") return setPin((p) => p.slice(0, -1)); const n = (pin + k).slice(0, 4); setPin(n); if (n.length === 4) setTimeout(() => { onPin(n); setPin(""); }, 150); };
  return (<><div className="sheet-back" onClick={onCancel} /><div className="sheet"><div className="pin-wrap" style={{ padding: 4 }}><b>Confirm scenario with UPI PIN</b>
    <div className={"dots" + (err ? " shake" : "")}>{[0, 1, 2, 3].map((i) => <i key={i} className={i < pin.length ? "on" : ""} />)}</div><div style={{ minHeight: 22, fontSize: 13, color: "#dc2626" }}>{err || <span className="mut">Demo PIN 1234</span>}</div>
    <div className="keypad" style={{ marginTop: 6 }}>{["1", "2", "3", "4", "5", "6", "7", "8", "9", "", "0", "del"].map((k, i) => <button key={i} className={"key" + (k === "" ? " blank" : "")} style={{ height: 54 }} onClick={() => k && press(k)}>{k === "del" ? <Delete size={20} /> : k}</button>)}</div></div></div></>);
}

function RunCard({ run, scn, onOpen }: { run: any; scn: any; onOpen: (id: string) => void }) {
  return (<div className="card fade-up" style={{ marginTop: 14 }}><b style={{ fontSize: 14 }}>{scn?.name}</b><div className="mut">{time(new Date(run.at).toISOString())} · live results</div>
    {run.payments.map((p: any, i: number) => <RunRow key={i} p={p} onOpen={onOpen} />)}</div>);
}
function RunRow({ p, onOpen }: { p: any; onOpen: (id: string) => void }) {
  const t = usePayment(p.txn_id);
  return (<button className="txn" onClick={() => onOpen(p.txn_id)}><div className="meta"><b>{p.to} {p.duplicate && <span className="tag dup">DUPLICATE BLOCKED</span>}</b><span>{t?.message ? t.message.slice(0, 90) : "Processing…"}</span></div><div className="amt">{inr(p.amount)}<div><Pill o={t?.in_progress === false ? t.outcome : null} /></div></div></button>);
}
