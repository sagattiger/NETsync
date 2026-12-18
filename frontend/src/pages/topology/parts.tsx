import { memo } from "react";
import { BaseEdge, EdgeLabelRenderer, Handle, Position, useInternalNode, type EdgeProps, type NodeProps } from "@xyflow/react";
import { brandIcon } from "../../components/VendorLogo";
import { logoSrc } from "../../api";
import {
  C, ICON_SVG, NODE_W, RX_DOT, STATE_COLOR, TX_DOT, rateDuration, shortBps, speedStep, utilColor,
  type Media, type Shape, type TFrag, type TIssue, type TLink, type TNode,
} from "./shared";

export const TILE = 64; // icon tile size; links meet at its centre

function Bubble({ n, color, title }: { n: number; color: string; title: string }) {
  return (
    <span title={title} className="min-w-[20px] h-5 px-1.5 rounded-full text-[11px] font-bold leading-5 text-center shadow"
      style={{ background: color, color: "#0b1220", boxShadow: `0 0 10px ${color}99` }}>{n > 99 ? "99+" : n}</span>
  );
}

function Brand({ d }: { d: TNode }) {
  const icon = brandIcon({ os: d.os ?? null, vendor: d.vendor ?? null, sys_descr: d.sys_descr ?? null,
    device_type: d.device_type ?? null, virtualization: d.virtualization });
  if (!icon) return null;
  return (
    <span title={icon.title} className="absolute -bottom-1.5 -right-1.5 w-6 h-6 rounded-full flex items-center justify-center"
      style={{ background: "#0b1220", border: `1px solid ${C.line}` }}>
      <svg viewBox="0 0 24 24" width={13} height={13} fill={`#${icon.hex}`} style={{ filter: "brightness(1.4)" }}>
        <path d={icon.path} />
      </svg>
    </span>
  );
}

function Apps({ d }: { d: TNode }) {
  const apps = d.apps ?? [];
  if (!apps.length) return null;
  return (
    <div className="mt-1 flex flex-wrap justify-center gap-1" title={apps.map((a) => a.name).filter(Boolean).join(", ")}>
      {apps.slice(0, 3).map((a, i) => {
        const src = logoSrc(a.logo);
        return (
          <span key={i} className="inline-flex items-center gap-1 max-w-[110px] h-[18px] px-1.5 rounded text-[10px]"
            style={{ background: "#111a2e", border: `1px solid ${C.line}`, color: "#cbd5e1" }}>
            {src && <img src={src} alt="" className="w-3 h-3 object-contain shrink-0" referrerPolicy="no-referrer" />}
            {a.name && <span className="truncate">{a.name}</span>}
          </span>
        );
      })}
      {apps.length > 3 && <span className="text-[10px] leading-[18px]" style={{ color: C.muted }}>+{apps.length - 3}</span>}
    </div>
  );
}

/** Worth a bubble: something failed, or a steady stream of fragments (a stray one is normal). */
const showFrag = (f?: TFrag | null) => !!f && (f.failed > 0 || f.fragmented + f.reassembled >= 1);
const perSec = (v: number) => `${v >= 10 ? v.toFixed(0) : v >= 0.1 ? v.toFixed(1) : "<0.1"}/s`;

export type DeviceNodeData = TNode & { edit: boolean; dim: boolean; hit: boolean };

export const DeviceNode = memo(function DeviceNode({ data, selected }: NodeProps) {
  const d = data as unknown as DeviceNodeData;
  const net = d.kind === "network";
  const state = d.kind === "device" ? d.state ?? 3 : null;
  const ring = state == null ? C.cyan : STATE_COLOR[state] ?? C.unknown;
  const hub = d.kind === "hub";
  const tint = d.kind === "device" ? (state === 0 ? C.cyan : ring) : net ? "#38bdf8" : hub ? "#94a3b8" : C.violet;
  const size = net ? 48 : TILE;
  const title = d.kind === "device" ? d.label || d.hostname : d.label;
  return (
    <div className="flex flex-col items-center select-none" style={{ width: NODE_W, opacity: d.dim ? 0.25 : 1 }}>
      <div className={`relative rounded-2xl flex items-center justify-center ${state === 2 ? "topo-crit" : ""}`}
        style={{
          width: size, height: size, color: tint, background: `radial-gradient(circle at 50% 35%, ${C.node}, #070b14)`,
          border: `1.5px ${hub ? "dashed" : "solid"} ${selected || d.hit ? "#f8fafc" : hub ? "#64748b" : ring}`,
          boxShadow: `0 0 ${state === 2 ? 22 : 12}px ${ring}${state === 0 ? "40" : "88"}, inset 0 0 12px ${ring}22`,
          marginTop: net ? (TILE - 48) / 2 : 0, marginBottom: net ? (TILE - 48) / 2 : 0,
        }}>
        <span className="block" style={{ width: size * 0.72, height: size * 0.72 }}
          dangerouslySetInnerHTML={{ __html: ICON_SVG[d.type] ?? ICON_SVG.other }} />
        {d.kind === "device" && <Brand d={d} />}
        {(d.crit || d.warn) ? (
          <span className="absolute -top-2.5 -right-3 flex gap-0.5">
            {!!d.crit && <Bubble n={d.crit} color={C.crit} title={`${d.crit} critical`} />}
            {!!d.warn && <Bubble n={d.warn} color={C.warn} title={`${d.warn} warning`} />}
          </span>
        ) : null}
        {showFrag(d.frag) && (
          <span className="absolute -top-2.5 -left-5 h-[18px] px-1.5 rounded-full text-[9.5px] font-bold leading-[18px]"
            title={`IP fragmentation: ${perSec(d.frag!.fragmented)} sent in pieces, ${perSec(d.frag!.reassembled)} pieces received, ${perSec(d.frag!.failed)} failed. Check the MTU.`}
            style={{ background: d.frag!.failed > 0 ? C.warn : "#38bdf8", color: "#0b1220" }}>FRAG</span>
        )}
        {!!d.guests && (
          <span className="absolute -bottom-2 -left-3 h-5 px-1.5 rounded-full text-[10px] font-semibold leading-5"
            title={`${d.guests} guests: double-click to open`}
            style={{ background: "#1e1b4b", color: C.violet, border: `1px solid ${C.violet}66` }}>{d.guests} ▸</span>
        )}
        {/* one centred handle: links are drawn centre to centre; in edit mode it becomes a visible connector */}
        <Handle type="source" position={Position.Right} id="c"
          className={d.edit ? "topo-handle" : "topo-handle-hidden"} />
      </div>
      <div className="mt-2 max-w-full text-center leading-tight">
        <div className="text-[12px] font-semibold truncate" style={{ color: C.text }} title={title ?? ""}>{title}</div>
        {d.kind === "device" && d.ip && <div className="text-[10.5px] font-mono" style={{ color: C.muted }}>{d.ip}</div>}
        {net && <div className="text-[10.5px]" style={{ color: C.muted }}>{d.members} devices</div>}
        {hub && <div className="text-[10.5px]" style={{ color: C.muted }}>behind {d.behind}</div>}
        <Apps d={d} />
      </div>
    </div>
  );
});

function centre(n: ReturnType<typeof useInternalNode>) {
  if (!n) return null;
  const w = n.measured?.width ?? NODE_W;
  return { x: n.internals.positionAbsolute.x + w / 2, y: n.internals.positionAbsolute.y + TILE / 2 };
}

type Pt = { x: number; y: number };

/** One cable from s to t, moved sideways by ``off`` px: its path both ways, and the point at 0–1 along it. */
export function cablePath(s: Pt, t: Pt, shape: Shape, off: number) {
  const dx = t.x - s.x, dy = t.y - s.y, len = Math.hypot(dx, dy) || 1;
  const n = { x: -dy / len, y: dx / len };
  if (shape === "step" && Math.abs(dx) > 1 && Math.abs(dy) > 1) {
    const side = -Math.sign(dx) * Math.sign(dy), my = (s.y + t.y) / 2 + side * off;
    const pts = [{ x: s.x + off, y: s.y }, { x: s.x + off, y: my }, { x: t.x + off, y: my }, { x: t.x + off, y: t.y }];
    const d = (p: Pt[]) => p.map((q, i) => `${i ? "L" : "M"} ${q.x} ${q.y}`).join(" ");
    const segs = pts.slice(1).map((q, i) => Math.hypot(q.x - pts[i].x, q.y - pts[i].y));
    const total = segs.reduce((a, b) => a + b, 0) || 1;
    return {
      len: total, fwd: d(pts), back: d([...pts].reverse()),
      at: (f: number): Pt => {
        let left = f * total, i = 0;
        while (i < segs.length - 1 && left > segs[i]) left -= segs[i++];
        const k = segs[i] ? left / segs[i] : 0;
        return { x: pts[i].x + (pts[i + 1].x - pts[i].x) * k, y: pts[i].y + (pts[i + 1].y - pts[i].y) * k };
      },
    };
  }
  const a = { x: s.x + n.x * off, y: s.y + n.y * off }, b = { x: t.x + n.x * off, y: t.y + n.y * off };
  if (shape === "curved") {
    const bend = len * 0.2, c = { x: (a.x + b.x) / 2 + n.x * bend, y: (a.y + b.y) / 2 + n.y * bend };
    return {
      len, fwd: `M ${a.x} ${a.y} Q ${c.x} ${c.y} ${b.x} ${b.y}`, back: `M ${b.x} ${b.y} Q ${c.x} ${c.y} ${a.x} ${a.y}`,
      at: (f: number): Pt => ({
        x: (1 - f) ** 2 * a.x + 2 * f * (1 - f) * c.x + f * f * b.x,
        y: (1 - f) ** 2 * a.y + 2 * f * (1 - f) * c.y + f * f * b.y,
      }),
    };
  }
  return {
    len, fwd: `M ${a.x} ${a.y} L ${b.x} ${b.y}`, back: `M ${b.x} ${b.y} L ${a.x} ${a.y}`,
    at: (f: number): Pt => ({ x: a.x + (b.x - a.x) * f, y: a.y + (b.y - a.y) * f }),
  };
}

/** How each cable type looks: copper a plain line, fiber a lit core, DAC a braid, wireless dots. */
export function Cable({ d, media, color, w }: { d: string; media: Media | null; color: string; w: number }) {
  const line = { d, fill: "none", strokeLinejoin: "round" as const };
  if (media === "fiber") {
    return (
      <>
        <path {...line} stroke={color} strokeWidth={w + 5} strokeOpacity={0.22} />
        <path {...line} stroke={color} strokeWidth={w + 0.5} />
        <path {...line} stroke="#ffffff" strokeWidth={Math.max(0.8, w * 0.35)} strokeOpacity={0.75} />
      </>
    );
  }
  if (media === "dac") {
    return (
      <>
        <path {...line} stroke={color} strokeWidth={w + 1.5} />
        <path {...line} stroke={C.bg} strokeWidth={w + 1.5} strokeDasharray="2 7" strokeOpacity={0.85} />
      </>
    );
  }
  if (media === "wireless") return <path {...line} stroke={color} strokeWidth={w + 1} strokeDasharray="0.1 8" strokeLinecap="round" />;
  return <path {...line} stroke={color} strokeWidth={w} />;
}

function Dots({ d, bps, color, w }: { d: string; bps: number | null; color: string; w: number }) {
  const dur = rateDuration(bps);
  if (!dur) return null;
  return (
    <path d={d} data-dir="" fill="none" stroke={color} strokeWidth={w + 1.5} strokeLinecap="round" strokeDasharray="0.1 29.9"
      style={{ animation: `topo-flow ${dur * 2}s linear infinite`, filter: `drop-shadow(0 0 2px ${color})` }} />
  );
}

const ISSUE: Record<TIssue["kind"], { short: string; long: string; color: string }> = {
  half_duplex: { short: "HALF DUPLEX", long: "half duplex", color: C.warn },
  errors: { short: "ERR", long: "errors", color: C.crit },
  discards: { short: "DISC", long: "discards", color: C.warn },
};

/** One bubble per kind of problem, with the sum of both ends. */
function Issues({ l }: { l: TLink }) {
  const kinds = (Object.keys(ISSUE) as TIssue["kind"][]).filter((k) => l.issues.some((i) => i.kind === k));
  if (!kinds.length) return null;
  return (
    <span className="flex gap-1">
      {kinds.map((k) => {
        const all = l.issues.filter((i) => i.kind === k), sum = all.reduce((n, i) => n + (i.rate ?? 0), 0);
        const where = all.map((i) => `${(i.end === "a" ? l.a_port_name : l.b_port_name) ?? "port"}${i.rate != null ? ` ${perSec(i.rate)}` : ""}`).join(", ");
        return (
          <span key={k} title={`${ISSUE[k].long}: ${where}`} className="px-1.5 h-4 rounded-full text-[9.5px] font-bold leading-4 pointer-events-auto cursor-help"
            style={{ background: ISSUE[k].color, color: "#0b1220", boxShadow: `0 0 8px ${ISSUE[k].color}88` }}>
            {ISSUE[k].short}{sum > 0 ? ` ${perSec(sum)}` : ""}
          </span>
        );
      })}
    </span>
  );
}

/** ``lane``: place among the links between the same two nodes (-1, 0, 1…), so separate cables don't overlap. */
export type LinkEdgeData = TLink & { dim: boolean; showLabel: boolean; showPorts: boolean; lane: number };

function EndLabel({ p, name, ips }: { p: Pt; name: string | null; ips: TLink["a_ips"] }) {
  if (!name && !ips.length) return null;
  return (
    <div className="absolute pointer-events-none px-1 rounded text-[9px] leading-[12px] font-mono text-center whitespace-nowrap"
      style={{ transform: `translate(-50%,-50%) translate(${p.x}px,${p.y}px)`, background: "#070b14cc", color: C.muted }}>
      {name && <div>{name}</div>}
      {ips.slice(0, 2).map((i) => (
        <div key={i.ip} style={{ color: "#a5b4fc" }}>{i.vlan ? `v${i.vlan} ` : ""}{i.ip}</div>
      ))}
      {ips.length > 2 && <div>+{ips.length - 2}</div>}
    </div>
  );
}

export const LinkEdge = memo(function LinkEdge({ id, source, target, data, selected }: EdgeProps) {
  const l = data as unknown as LinkEdgeData;
  const s = centre(useInternalNode(source));
  const t = centre(useInternalNode(target));
  if (!s || !t || !l) return null;
  const logical = l.layer === "logical", virtual = l.layer === "virtual", real = !logical && !virtual;
  const step = speedStep(l.cable_speed);
  const down = l.up === false;
  const color = down ? C.crit : real ? step.color : "#64748b";
  const w = real ? step.width : 1.4;
  const n = real ? Math.max(1, l.members) : 1;
  const gap = w + 3;
  const base = l.lane * 22;
  const strands = Array.from({ length: n }, (_, i) => cablePath(s, t, l.shape, base + (i - (n - 1) / 2) * gap));
  const mid = cablePath(s, t, l.shape, base);
  const at = mid.at(Math.min(0.8, Math.max(0.2, 0.5 + l.lane * 0.16)));
  const hasRate = l.tx_bps != null || l.rx_bps != null;
  // room for the icon, and below a device also for its name
  const room = (from: Pt, to: Pt) => {
    const slope = (to.y - from.y) / (Math.hypot(to.x - from.x, to.y - from.y) || 1);
    return Math.min(0.34, (slope > (l.shape === "step" ? 0.01 : 0.5) ? 104 : 58) / mid.len);
  };
  const pct = l.util == null ? null : l.util < 1 ? "<1%" : `${l.util.toFixed(0)}%`;
  return (
    <>
      <g style={{ opacity: l.dim ? 0.12 : 1 }}>
        {selected && <path d={mid.fwd} fill="none" stroke="#f8fafc" strokeOpacity={0.35} strokeWidth={n * gap + 8} strokeLinecap="round" />}
        {strands.map((p, i) => (
          <g key={i}>
            {down ? <path d={p.fwd} fill="none" stroke={C.crit} strokeWidth={w} strokeDasharray="7 5" />
              : real ? <Cable d={p.fwd} media={l.media} color={color} w={w} />
                : <path d={p.fwd} fill="none" stroke={color} strokeWidth={w} strokeDasharray={virtual ? "1.5 4" : "6 5"} />}
            {!down && (n === 1 || i % 2 === 0) && <Dots d={p.fwd} bps={l.tx_bps} color={TX_DOT} w={w} />}
            {!down && (n === 1 || i % 2 === 1) && <Dots d={p.back} bps={l.rx_bps} color={RX_DOT} w={w} />}
          </g>
        ))}
        <BaseEdge id={id} path={mid.fwd} interactionWidth={Math.max(18, n * gap + 10)} style={{ stroke: "transparent", strokeWidth: 1 }} />
      </g>
      {!l.dim && (
        <EdgeLabelRenderer>
          <div className="absolute pointer-events-none flex flex-col items-center gap-1"
            style={{ transform: `translate(-50%,-50%) translate(${at.x}px,${at.y}px)`, zIndex: selected ? 10 : 1 }}>
            {(l.showLabel || selected) && (hasRate || l.label || n > 1) && (
              <div className="px-1.5 py-0.5 rounded-md text-[10px] font-mono whitespace-nowrap text-center"
                style={{ background: "#070b14e6", border: `1px solid ${color}66`, color: C.text }}>
                {l.label && <div className="font-sans font-medium">{l.label}</div>}
                {(hasRate || n > 1) && (
                  <div>
                    {real && step.label && <span style={{ color }}>{n > 1 ? `${n}×` : ""}{step.label} </span>}
                    {real && !step.label && n > 1 && <span style={{ color }}>{n} cables </span>}
                    {hasRate && <><span style={{ color: TX_DOT }}>▲</span>{shortBps(l.tx_bps)} <span style={{ color: RX_DOT }}>▼</span>{shortBps(l.rx_bps)}</>}
                    {pct && <span style={{ color: (l.util ?? 0) >= 70 ? utilColor(l.util, l.up) : C.muted }}> · {pct}</span>}
                  </div>
                )}
              </div>
            )}
            <Issues l={l} />
          </div>
          {(l.showPorts || selected) && (
            <>
              <EndLabel p={mid.at(room(s, t))} name={l.a_port_name} ips={l.a_ips} />
              <EndLabel p={mid.at(1 - room(t, s))} name={l.b_port_name} ips={l.b_ips} />
            </>
          )}
        </EdgeLabelRenderer>
      )}
    </>
  );
});
