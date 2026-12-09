import { useEffect, useState } from "react";
import { Activity, BrainCircuit, Building2, ClipboardList, FlaskConical, Gauge, GitBranch, LayoutDashboard, Network, PlugZap, Radar, ScrollText, ShieldCheck, Siren, Sparkles, Users } from "lucide-react";
import { api, go, useEvents, useLive, useWsState } from "../lib/api";
import { Ctx } from "./ui";
import TxnDrawer from "./TxnDrawer";
import Command from "./modules/Command";
import Monitor from "./modules/Monitor";
import Engine from "./modules/Engine";
import Decisions from "./modules/Decisions";
import Cases from "./modules/Cases";
import Accounts from "./modules/Accounts";
import Analytics from "./modules/Analytics";
import Federated from "./modules/Federated";
import Integrations from "./modules/Integrations";
import Audit from "./modules/Audit";
import Demo from "./modules/Demo";
import Live from "./modules/Live";
import "./ops.css";

type NavItem = [string, string, any];
const NAV: { sec: string; items: NavItem[] }[] = [
  { sec: "OPERATIONS", items: [["", "Command Centre", LayoutDashboard], ["monitor", "Live Monitor", Radar], ["engine", "AI Fraud Engine", BrainCircuit], ["decisions", "Decision Engine", Gauge]] },
  { sec: "INVESTIGATION", items: [["cases", "Alerts & Cases", Siren], ["accounts", "Accounts & Graph", Network]] },
  { sec: "INTELLIGENCE", items: [["analytics", "Analytics", Activity], ["federated", "Federated Lab", GitBranch]] },
  { sec: "PLATFORM", items: [["integrations", "Integrations", PlugZap], ["audit", "Audit & Health", ScrollText], ["demo", "Demo Control", FlaskConical]] },
];

export default function OpsApp({ route }: { route: string }) {
  const [path, query] = route.replace(/^\/ops\/?/, "").split("?");
  const page = path.split("/")[0];
  const embed = new URLSearchParams(query || "").has("embed");
  const ws = useWsState();
  const [analyst, setAnalyst] = useState(() => localStorage.getItem("pg_analyst") || "Riya Kapoor");
  const [drawer, setDrawer] = useState<string | null>(null);
  const [accountFocus, setAccountFocus] = useState<string | null>(null);
  const analysts = useLive(() => api("/api/ops/analysts"), [], []).data || [];
  const demo = useLive(() => api("/api/demo/status"), [], ["demo", "reset"]).data;
  const counts = useLive(() => api("/api/ops/overview"), [], ["txn_update", "txn_created", "alert", "reset"], 600).data?.kpis;
  const [flash, setFlash] = useState(0);
  useEffect(() => localStorage.setItem("pg_analyst", analyst), [analyst]);
  useEvents((e) => { if (e.type === "txn_created") setFlash((n) => n + 1); });

  const openAccount = (id: string) => { setAccountFocus(id); setDrawer(null); go("/ops/accounts?focus=" + encodeURIComponent(id)); };
  const title = NAV.flatMap((s) => s.items).find((i) => i[0] === page)?.[1] || (page === "live" ? "Live analysis" : "Command Centre");
  const hot = counts ? counts.under_review + counts.on_hold : 0;

  return (
    <Ctx.Provider value={{ analyst, setAnalyst, openTxn: setDrawer, openAccount, analysts }}>
      <div className={"ops-root" + (embed ? " embed" : "")}>
        <aside className="side">
          <div className="brand"><div className="bm"><ShieldCheck size={19} /></div><div className="lbl"><b>PAYGUARD</b><small>FRAUD OPERATIONS CENTRE</small></div></div>
          {NAV.map((s) => (
            <div key={s.sec}><div className="nav-sec">{s.sec}</div>
              {s.items.map(([k, l, I]) => (
                <button key={k} className={"nav" + (page === k ? " on" : "")} onClick={() => go("/ops" + (k ? "/" + k : ""))}>
                  <I size={16} /><span className="lbl">{l}</span>
                  {k === "decisions" && hot > 0 && <span className="cnt hot">{hot}</span>}
                  {k === "cases" && counts?.active_investigations > 0 && <span className="cnt">{counts.active_investigations}</span>}
                </button>))}
            </div>))}
          <div style={{ flex: 1 }} />
          <button className="nav" onClick={() => go("/pay")}><Building2 size={16} /><span className="lbl">Customer app ↗</span></button>
          <button className="nav" onClick={() => go("/expo")}><Sparkles size={16} /><span className="lbl">Expo split view</span></button>
          <div className="chip sim" style={{ margin: "10px 8px 0", justifyContent: "center" }}>DEMO · SYNTHETIC DATA</div>
        </aside>
        <div className="main">
          <div className="topbar">
            <div><h1>{title}</h1><div className="sub">PAYGUARD Payments ↔ Fraud Operations · shared live state</div></div>
            <div style={{ flex: 1 }} />
            {demo?.mode && demo.mode !== "idle" && <span className="chip warn">{demo.paused ? "⏸ PAUSED" : "▶ " + demo.mode.toUpperCase()} {demo.done}/{demo.total}</span>}
            <span className="chip" title="Demo run ID">RUN {demo?.run_id?.slice(4) || "—"}</span>
            <span className={"chip " + (ws === "open" ? "live" : "off")}>{ws === "open" ? "LIVE" : ws === "connecting" ? "CONNECTING" : "OFFLINE"}</span>
            <label className="row" style={{ gap: 6 }}><span className="dim" style={{ fontSize: 11 }}>Acting analyst</span>
              <select className="select" value={analyst} onChange={(e) => setAnalyst(e.target.value)}>{analysts.map((a: any) => <option key={a.id} value={a.name}>{a.name} · {a.role}</option>)}</select></label>
          </div>
          <div className="page" key={page}>
            {page === "" && <Command />}
            {page === "monitor" && <Monitor />}
            {page === "engine" && <Engine />}
            {page === "decisions" && <Decisions />}
            {page === "cases" && <Cases />}
            {page === "accounts" && <Accounts focus={new URLSearchParams(query || "").get("focus") || accountFocus} />}
            {page === "analytics" && <Analytics />}
            {page === "federated" && <Federated />}
            {page === "integrations" && <Integrations />}
            {page === "audit" && <Audit />}
            {page === "demo" && <Demo />}
            {page === "live" && <Live />}
          </div>
        </div>
        {drawer && <TxnDrawer id={drawer} onClose={() => setDrawer(null)} />}
      </div>
    </Ctx.Provider>
  );
}
