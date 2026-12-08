import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertTriangle, Pause, Play, RotateCcw, SkipForward } from "lucide-react";
import { api, score, useLive } from "../../lib/api";
import { COLORS, Empty, Kpi, Meter, Panel, axis, tip } from "../ui";

const PHASES = ["Broadcast global model", "Local training (1 epoch)", "Upload local updates", "FedAvg aggregation"];
const kb = (b: number) => (b > 1e6 ? (b / 1e6).toFixed(2) + " MB" : (b / 1e3).toFixed(0) + " KB");

export default function Federated() {
  const { data: d } = useLive(() => api("/api/ops/federated"), [], []);
  const [step, setStep] = useState(0);
  const [play, setPlay] = useState(false);
  const rounds = d?.rounds || [];
  const total = rounds.length * 4;
  useEffect(() => { if (!play) return; const t = setInterval(() => setStep((s) => (s + 1 >= total ? (setPlay(false), total - 1) : s + 1)), 1300); return () => clearInterval(t); }, [play, total]);
  if (!d) return <Empty>Loading…</Empty>;
  if (!rounds.length) return <Empty>results/federated_rounds.csv not found. Run python train_pipeline.py to generate it.</Empty>;
  const ri = Math.floor(step / 4), ph = step % 4, R = rounds[ri];
  const sizes: number[] = R.client_sizes, N = sizes.reduce((a, b) => a + b, 0);
  const cum = rounds.map((r: any, i: number) => ({ round: `R${r.round}`, upload: r.upload_bytes, download: r.download_bytes, cumulative: rounds.slice(0, i + 1).reduce((a: number, x: any) => a + x.upload_bytes + x.download_bytes, 0) }));
  const times = rounds.map((r: any) => ({ round: `R${r.round}`, "Client 1": r.client_training_seconds[0], "Client 2": r.client_training_seconds[1], "Client 3": r.client_training_seconds[2], Aggregation: r.aggregation_seconds }));
  const cx = [90, 90, 90], cy = [70, 190, 310], ax = 520, ay = 190;
  const upl = ph === 2, dwn = ph === 0, trn = ph === 1, agg = ph === 3;
  const maxT = Math.max(...R.client_training_seconds);
  return (
    <div className="grid" style={{ gap: 16 }}>
      <div className="note"><AlertTriangle size={16} style={{ flexShrink: 0 }} /><div><b>SIMULATION.</b> {d.simulation_disclaimer} The animation replays the recorded per-round log of the research run (results/federated_rounds.csv); nothing is re-trained here. FedAvg trains the LSTM only and is not a risk-scoring term.</div></div>
      <div className="grid g4"><Kpi label="CLIENTS" value="3" sub="simulated, non-IID (Dirichlet α=0.3)" /><Kpi label="COMMUNICATION ROUNDS" value={rounds.length} sub="1 local epoch each" /><Kpi label="TOTAL COMMUNICATION" value={kb(rounds.reduce((a: number, r: any) => a + r.upload_bytes + r.download_bytes, 0))} sub="upload + download" /><Kpi label="MODEL UPDATE SIZE" value={kb(R.model_update_bytes)} sub="LSTM state per client per round" /></div>

      <Panel title={`Round ${R.round} of ${rounds.length} · ${PHASES[ph]}`} right={<span className="row"><button className="btn sm" onClick={() => { if (step >= total - 1) setStep(0); setPlay(!play); }}>{play ? <><Pause size={12} />Pause</> : <><Play size={12} />Play replay</>}</button><button className="btn ghost sm" onClick={() => setStep((s) => Math.min(total - 1, s + 1))}><SkipForward size={12} />Step</button><button className="btn ghost sm" onClick={() => { setStep(0); setPlay(false); }}><RotateCcw size={12} /></button></span>}>
        <div className="row" style={{ marginBottom: 10 }}>{rounds.map((r: any, i: number) => <span key={i} className={"badge " + (i === ri ? "b-info" : i < ri ? "b-ok" : "b-mut")}>Round {r.round}</span>)}<span className="dim" style={{ marginLeft: 10 }}>{PHASES.map((p, i) => <span key={i} style={{ color: i === ph ? "#67e8f9" : undefined, marginRight: 12 }}>{i + 1}. {p}</span>)}</span></div>
        <svg viewBox="0 0 760 390" style={{ width: "100%", height: 390 }}>
          <defs><marker id="ah" viewBox="0 0 8 8" refX="6" refY="4" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#22d3ee" /></marker></defs>
          {cy.map((y, i) => { const w = sizes[i] / N;
            return (<g key={i}>
              <line x1={cx[i] + 78} y1={y} x2={ax - 62} y2={ay} stroke={upl || dwn ? "#22d3ee" : "#243659"} strokeWidth={Math.max(1.5, w * 7)} className={upl || dwn ? "flowline" : ""} style={dwn ? { animationDirection: "reverse" } : undefined} markerEnd={upl ? "url(#ah)" : undefined} opacity={upl || dwn ? 1 : 0.6} />
              <rect x={cx[i] - 70} y={y - 52} width={150} height={104} rx={16} fill="#0e1628" stroke={trn ? "#22d3ee" : "#243659"} strokeWidth={trn ? 2 : 1} />
              <text x={cx[i] + 5} y={y - 28} textAnchor="middle" fill="#e7eefb" fontSize="13" fontWeight="700">Client {i + 1}</text>
              <text x={cx[i] + 5} y={y - 10} textAnchor="middle" fill="#8396b8" fontSize="11">{sizes[i].toLocaleString()} samples ({(w * 100).toFixed(1)}%)</text>
              <rect x={cx[i] - 50} y={y + 6} width={110} height={7} rx={4} fill="#14213b" /><rect x={cx[i] - 50} y={y + 6} width={trn ? 110 * (R.client_training_seconds[i] / maxT) : ph > 1 ? 110 * (R.client_training_seconds[i] / maxT) : 0} height={7} rx={4} fill="#22d3ee" style={{ transition: "width 1.1s ease" }} />
              <text x={cx[i] + 5} y={y + 36} textAnchor="middle" fill="#5b6e92" fontSize="10.5">{trn || ph > 1 ? `trained ${R.client_training_seconds[i].toFixed(2)} s` : "idle"}</text>
            </g>); })}
          <g><rect x={ax - 70} y={ay - 62} width={140} height={124} rx={20} fill="#10224a" stroke={agg ? "#22d3ee" : "#2f4f93"} strokeWidth={agg ? 2.5 : 1.2} style={agg ? { filter: "drop-shadow(0 0 14px #22d3ee)" } : undefined} />
            <text x={ax} y={ay - 30} textAnchor="middle" fill="#e7eefb" fontSize="14" fontWeight="800">Aggregator</text><text x={ax} y={ay - 12} textAnchor="middle" fill="#67e8f9" fontSize="11">FedAvg (weighted by n_k)</text>
            <text x={ax} y={ay + 12} textAnchor="middle" fill="#8396b8" fontSize="10.5">{agg ? `agg time ${(R.aggregation_seconds * 1000).toFixed(1)} ms` : "global model w_t"}</text>
            <text x={ax} y={ay + 36} textAnchor="middle" fill="#5b6e92" fontSize="10.5">simulated · single machine</text></g>
          <g transform="translate(655,150)"><rect width="95" height="80" rx="14" fill="#0e1628" stroke={agg ? "#34d399" : "#243659"} /><text x="47" y="32" textAnchor="middle" fill="#e7eefb" fontSize="12" fontWeight="700">Global</text><text x="47" y="48" textAnchor="middle" fill="#e7eefb" fontSize="12" fontWeight="700">LSTM</text><text x="47" y="66" textAnchor="middle" fill="#8396b8" fontSize="10.5">round {agg ? R.round : Math.max(0, R.round - 1)}</text></g>
          <line x1={ax + 72} y1={ay} x2={650} y2={ay} stroke={agg ? "#34d399" : "#243659"} strokeWidth={2} className={agg ? "flowline" : ""} />
        </svg>
        <div className="note info"><div className="mono">w<sub>t+1</sub> = Σ<sub>k</sub> (n<sub>k</sub>/N) · w<sub>k</sub> &nbsp;→&nbsp; weights: {sizes.map((s, i) => `C${i + 1} ${(s / N * 100).toFixed(1)}%`).join(", ")}. With such non-IID, imbalanced partitions the aggregate is dominated by Client 2.</div></div>
      </Panel>

      <div className="grid g3">
        <Panel title="Client sample distribution"><div style={{ height: 210 }}><ResponsiveContainer><BarChart data={sizes.map((s, i) => ({ c: `Client ${i + 1}`, s }))}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="c" {...axis} /><YAxis {...axis} /><Tooltip {...tip} /><Bar dataKey="s" fill={COLORS.vio} radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></div><div className="dim" style={{ fontSize: 11 }}>Dirichlet(α={d.config.fed_dirichlet_alpha}) partition of the 14,000-row training split. Per-client fraud counts were not recorded by the pipeline.</div></Panel>
        <Panel title="Communication overhead per round"><div style={{ height: 210 }}><ResponsiveContainer><BarChart data={cum}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="round" {...axis} /><YAxis {...axis} tickFormatter={(v) => (v / 1000).toFixed(0) + "k"} /><Tooltip {...tip} formatter={(v: any) => kb(v)} /><Legend wrapperStyle={{ fontSize: 11 }} /><Bar dataKey="upload" fill={COLORS.cyan} /><Bar dataKey="download" fill={COLORS.blue} /></BarChart></ResponsiveContainer></div></Panel>
        <Panel title="Time per round (s)"><div style={{ height: 210 }}><ResponsiveContainer><BarChart data={times}><CartesianGrid stroke="#16233f" vertical={false} /><XAxis dataKey="round" {...axis} /><YAxis {...axis} /><Tooltip {...tip} formatter={(v: any) => Number(v).toFixed(3) + " s"} /><Legend wrapperStyle={{ fontSize: 11 }} />{["Client 1", "Client 2", "Client 3", "Aggregation"].map((k, i) => <Bar key={k} dataKey={k} stackId="a" fill={[COLORS.cyan, COLORS.vio, COLORS.ok, COLORS.warn][i]} />)}</BarChart></ResponsiveContainer></div></Panel>
      </div>

      <Panel title="Federated vs centralized LSTM (same architecture, PaySim test split)">
        <table className="t"><thead><tr><th>Model</th><th>Precision</th><th>Recall</th><th>F1</th><th>ROC-AUC</th><th>PR-AUC</th><th>TP</th><th>FN</th></tr></thead><tbody>{d.comparison.map((c: any) => <tr key={c.Model}><td><b>{c.Model}</b></td>{["Precision", "Recall", "F1", "ROC-AUC", "PR-AUC"].map((k) => <td key={k} className="mono">{score(c[k])}</td>)}<td>{c.TP}</td><td>{c.FN}</td></tr>)}</tbody></table>
        <div className="dim" style={{ marginTop: 8, fontSize: 11.5 }}>Both sequence models are weak on this proxy dataset (ROC-AUC {score(d.comparison[0]?.["ROC-AUC"], 2)} federated vs {score(d.comparison[1]?.["ROC-AUC"], 2)} centralized). Not a claim of privacy or of real-bank deployment: secure aggregation, client authentication, poisoning defences and differential privacy were not evaluated.</div>
      </Panel>
    </div>
  );
}
