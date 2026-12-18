import { memo } from "react";
import { BaseEdge, EdgeLabelRenderer, Handle, Position, useInternalNode, type EdgeProps, type NodeProps } from "@xyflow/react";
import { brandIcon } from "../../components/VendorLogo";
import { C, ICON_SVG, STATE_COLOR, rateDuration, rateWidth, shortBps, utilColor, type TLink, type TNode } from "./shared";

export const TILE = 64; // icon tile size; links meet at its centre
const NODE_W = 150;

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
      </div>
    </div>
  );
});

function centre(n: ReturnType<typeof useInternalNode>) {
  if (!n) return null;
  const w = n.measured?.width ?? NODE_W;
  return { x: n.internals.positionAbsolute.x + w / 2, y: n.internals.positionAbsolute.y + TILE / 2 };
}

export type LinkEdgeData = TLink & { dim: boolean; showLabel: boolean };

function Lane({ d, path, bps, color, w, dash }: { d: string; path: string; bps: number | null; color: string; w: number; dash?: string }) {
  const dur = rateDuration(bps);
  return (
    <g>
      <path d={path} fill="none" stroke={color} strokeOpacity={0.35} strokeWidth={w} strokeDasharray={dash} strokeLinecap="round" />
      {dur > 0 && (
        <path d={path} fill="none" stroke={color} strokeWidth={Math.max(1.5, w * 0.7)} strokeLinecap="round"
          strokeDasharray="1 14" style={{ animation: `topo-flow ${dur}s linear infinite`, filter: `drop-shadow(0 0 3px ${color})` }}
          data-dir={d} />
      )}
    </g>
  );
}

export const LinkEdge = memo(function LinkEdge({ id, source, target, data, selected }: EdgeProps) {
  const l = data as unknown as LinkEdgeData;
  const s = centre(useInternalNode(source));
  const t = centre(useInternalNode(target));
  if (!s || !t || !l) return null;
  const dx = t.x - s.x, dy = t.y - s.y;
  const len = Math.hypot(dx, dy) || 1;
  const ox = (-dy / len) * 3.5, oy = (dx / len) * 3.5; // the two lanes, side by side
  const fwd = `M ${s.x + ox} ${s.y + oy} L ${t.x + ox} ${t.y + oy}`;
  const back = `M ${t.x - ox} ${t.y - oy} L ${s.x - ox} ${s.y - oy}`;
  const mid = { x: (s.x + t.x) / 2, y: (s.y + t.y) / 2 };
  const color = utilColor(l.util, l.up);
  const opacity = l.dim ? 0.12 : 1;
  const logical = l.layer === "logical", virtual = l.layer === "virtual";
  const hasRate = l.tx_bps != null || l.rx_bps != null;
  return (
    <>
      <g style={{ opacity }}>
        <BaseEdge id={id} path={`M ${s.x} ${s.y} L ${t.x} ${t.y}`} interactionWidth={18}
          style={{ stroke: selected ? "#f8fafc" : "transparent", strokeWidth: 1 }} />
        {l.up === false ? (
          <path d={`M ${s.x} ${s.y} L ${t.x} ${t.y}`} stroke={C.crit} strokeWidth={2} strokeDasharray="6 5" fill="none" />
        ) : virtual ? (
          <path d={`M ${s.x} ${s.y} L ${t.x} ${t.y}`} stroke={C.violet} strokeOpacity={0.55} strokeWidth={1.2} strokeDasharray="2 4" fill="none" />
        ) : hasRate ? (
          <>
            <Lane d="tx" path={fwd} bps={l.tx_bps} color={color} w={rateWidth(l.tx_bps)} dash={logical ? "5 4" : undefined} />
            <Lane d="rx" path={back} bps={l.rx_bps} color={color} w={rateWidth(l.rx_bps)} dash={logical ? "5 4" : undefined} />
          </>
        ) : (
          <path d={`M ${s.x} ${s.y} L ${t.x} ${t.y}`} stroke={logical ? "#475569" : "#64748b"} strokeWidth={1.3}
            strokeDasharray={logical ? "5 4" : undefined} fill="none" />
        )}
      </g>
      {(l.showLabel || selected) && hasRate && !l.dim && (
        <EdgeLabelRenderer>
          <div className="absolute pointer-events-none px-1.5 py-0.5 rounded-md text-[10px] font-mono whitespace-nowrap"
            style={{ transform: `translate(-50%,-50%) translate(${mid.x}px,${mid.y}px)`, background: "#070b14e6",
              border: `1px solid ${color}55`, color: C.text }}>
            <span style={{ color }}>▲</span>{shortBps(l.tx_bps)} <span style={{ color }}>▼</span>{shortBps(l.rx_bps)}
            {l.util != null && <span style={{ color: C.muted }}> · {l.util < 1 ? "<1" : l.util.toFixed(0)}%</span>}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
});
