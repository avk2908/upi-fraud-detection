import { useEffect, useMemo, useRef, useState } from "react";
import { LEVEL_COLOR } from "./ui";

type N = { id: string; type: "account" | "transaction"; label: string; x: number; y: number; vx: number; vy: number; r: number; fixed?: boolean; [k: string]: any };
type E = { source: string; target: string; relation: string };

/** Small dependency-free force layout of the Account–Transaction graph (the only two node types the HGNN uses). */
export default function Graph({ data, selected, onSelect, height = 520 }: { data: { nodes: any[]; edges: E[] }; selected: string | null; onSelect: (n: any | null) => void; height?: number }) {
  const W = 900, H = height;
  const [tick, setTick] = useState(0);
  const sim = useRef<{ nodes: N[]; byId: Map<string, N>; edges: E[]; alpha: number }>({ nodes: [], byId: new Map(), edges: [], alpha: 1 });
  const raf = useRef<number>(0);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const drag = useRef<{ id?: string; pan?: boolean; sx: number; sy: number; ox: number; oy: number } | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  useEffect(() => {
    const old = sim.current.byId;
    const nodes: N[] = data.nodes.map((n, i) => {
      const prev = old.get(n.id);
      const a = (i / Math.max(1, data.nodes.length)) * Math.PI * 2;
      return { ...n, x: prev?.x ?? W / 2 + Math.cos(a) * 200 * Math.random(), y: prev?.y ?? H / 2 + Math.sin(a) * 160 * Math.random(), vx: 0, vy: 0,
               r: n.type === "account" ? 15 + Math.min(10, Math.sqrt(n.degree || 1) * 2) : 5 + Math.min(6, Math.log10(Math.max(10, n.amount || 10)) * 1.2) };
    });
    sim.current = { nodes, byId: new Map(nodes.map((n) => [n.id, n])), edges: data.edges, alpha: 1 };
    cancelAnimationFrame(raf.current);
    const step = () => {
      const s = sim.current; const a = s.alpha;
      if (a < 0.015) return;
      const ns = s.nodes;
      for (let i = 0; i < ns.length; i++) for (let j = i + 1; j < ns.length; j++) {
        const A = ns[i], B = ns[j]; let dx = B.x - A.x, dy = B.y - A.y; let d2 = dx * dx + dy * dy + 0.01;
        if (d2 > 90000) continue;
        const f = ((A.type === "account" && B.type === "account" ? 5200 : 1500) / d2) * a; const d = Math.sqrt(d2);
        dx = (dx / d) * f; dy = (dy / d) * f; A.vx -= dx; A.vy -= dy; B.vx += dx; B.vy += dy;
      }
      for (const e of s.edges) {
        const A = s.byId.get(e.source), B = s.byId.get(e.target); if (!A || !B) continue;
        const dx = B.x - A.x, dy = B.y - A.y, d = Math.sqrt(dx * dx + dy * dy) + 0.01; const f = (d - 70) * 0.035 * a;
        A.vx += (dx / d) * f; A.vy += (dy / d) * f; B.vx -= (dx / d) * f; B.vy -= (dy / d) * f;
      }
      for (const n of ns) {
        n.vx += (W / 2 - n.x) * 0.004 * a; n.vy += (H / 2 - n.y) * 0.004 * a;
        if (!n.fixed) { n.x += n.vx; n.y += n.vy; } n.vx *= 0.82; n.vy *= 0.82;
      }
      s.alpha *= 0.985; setTick((t) => t + 1); raf.current = requestAnimationFrame(step);
    };
    raf.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf.current);
  }, [data]);

  const adj = useMemo(() => {
    const m = new Map<string, Set<string>>();
    data.edges.forEach((e) => { (m.get(e.source) || m.set(e.source, new Set()).get(e.source)!).add(e.target); (m.get(e.target) || m.set(e.target, new Set()).get(e.target)!).add(e.source); });
    return m;
  }, [data]);

  const pt = (ev: React.PointerEvent) => { const r = svg.current!.getBoundingClientRect(); return { x: ((ev.clientX - r.left) / r.width) * W, y: ((ev.clientY - r.top) / r.height) * H }; };
  const down = (ev: React.PointerEvent, id?: string) => { ev.stopPropagation(); (ev.target as Element).setPointerCapture?.(ev.pointerId); const p = pt(ev); drag.current = { id, pan: !id, sx: p.x, sy: p.y, ox: view.x, oy: view.y }; if (id) { sim.current.byId.get(id)!.fixed = true; sim.current.alpha = Math.max(sim.current.alpha, 0.3); cancelAnimationFrame(raf.current); loop(); } };
  const loop = () => { const s = sim.current; if (s.alpha > 0.015) { raf.current = requestAnimationFrame(() => { s.alpha *= 0.99; setTick((t) => t + 1); loop(); }); } };
  const move = (ev: React.PointerEvent) => {
    const d = drag.current; if (!d) return; const p = pt(ev);
    if (d.id) { const n = sim.current.byId.get(d.id)!; n.x = (p.x - view.x) / view.k; n.y = (p.y - view.y) / view.k; setTick((t) => t + 1); }
    else if (d.pan) setView((v) => ({ ...v, x: d.ox + (p.x - d.sx), y: d.oy + (p.y - d.sy) }));
  };
  const up = (ev: React.PointerEvent) => { const d = drag.current; if (d?.id) { const n = sim.current.byId.get(d.id)!; const p = pt(ev); if (Math.hypot(p.x - d.sx, p.y - d.sy) < 4) onSelect(n); n.fixed = false; } drag.current = null; };
  const wheel = (ev: React.WheelEvent) => { const k = Math.min(3, Math.max(0.35, view.k * (ev.deltaY < 0 ? 1.1 : 0.9))); setView((v) => ({ ...v, k })); };
  const hi = selected ? new Set([selected, ...(adj.get(selected) || [])]) : null;
  const color = (n: N) => n.type === "account" ? (n.kind === "merchant" ? "#a78bfa" : n.kind === "external" ? "#fbbf24" : "#3b82f6") : (n.level ? LEVEL_COLOR[n.level] : n.source === "seed" ? "#475b82" : "#64748b");

  return (
    <div style={{ position: "relative", borderRadius: 14, overflow: "hidden", border: "1px solid var(--line)", background: "radial-gradient(circle at 50% 40%, #0d1a33, #070d1b)" }}>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height, display: "block", touchAction: "none", cursor: drag.current?.pan ? "grabbing" : "grab" }}
        onPointerDown={(e) => { down(e); onSelect(null); }} onPointerMove={move} onPointerUp={up} onWheel={wheel}>
        <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
          {data.edges.map((e, i) => { const a = sim.current.byId.get(e.source), b = sim.current.byId.get(e.target); if (!a || !b) return null;
            const on = !hi || (hi.has(e.source) && hi.has(e.target)); return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={on ? "#3a5a99" : "#16233f"} strokeWidth={on ? 1.1 : 0.6} opacity={on ? 0.8 : 0.5} />; })}
          {sim.current.nodes.map((n) => { const on = !hi || hi.has(n.id); const sel = selected === n.id;
            return (<g key={n.id} transform={`translate(${n.x} ${n.y})`} opacity={on ? 1 : 0.22} style={{ cursor: "pointer" }} onPointerDown={(e) => down(e, n.id)}>
              {n.type === "account"
                ? <circle r={n.r} fill={color(n)} fillOpacity={0.9} stroke={sel ? "#fff" : n.kind === "external" ? "#fbbf24" : "#0a1226"} strokeWidth={sel ? 3 : 2} strokeDasharray={n.kind === "external" ? "3 2" : undefined} />
                : <rect x={-n.r} y={-n.r} width={n.r * 2} height={n.r * 2} rx={2} transform="rotate(45)" fill={color(n)} fillOpacity={0.9} stroke={sel ? "#fff" : "#0a1226"} strokeWidth={sel ? 2.5 : 1} />}
              {(n.type === "account" || sel) && <text y={n.type === "account" ? n.r + 12 : n.r + 14} textAnchor="middle" fontSize={10.5} fill="#cbd5e1" style={{ pointerEvents: "none" }}>{n.type === "account" ? n.label.split(" ")[0] : n.label}</text>}
              {n.type === "account" && <text y={4} textAnchor="middle" fontSize={9.5} fontWeight={700} fill="#fff" style={{ pointerEvents: "none" }}>{n.label.split(" ").map((x: string) => x[0]).slice(0, 2).join("")}</text>}
            </g>); })}
        </g>
      </svg>
      <div className="legend" style={{ position: "absolute", left: 12, bottom: 10, background: "rgba(7,13,27,.8)", padding: "6px 10px", borderRadius: 10 }}>
        <span><i style={{ background: "#3b82f6" }} />Customer</span><span><i style={{ background: "#a78bfa" }} />Merchant</span><span><i style={{ background: "#fbbf24" }} />External VPA</span>
        <span>◆ Transaction:</span><span><i style={{ background: "#34d399" }} />low</span><span><i style={{ background: "#fbbf24" }} />med</span><span><i style={{ background: "#fb923c" }} />high</span><span><i style={{ background: "#ef4444" }} />crit</span><span><i style={{ background: "#475b82" }} />seed history</span>
      </div>
      <div className="legend" style={{ position: "absolute", right: 12, top: 10 }}>drag nodes · scroll to zoom · drag canvas to pan</div>
    </div>
  );
}
