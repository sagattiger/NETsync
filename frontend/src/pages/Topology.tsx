import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  Background, BackgroundVariant, ConnectionMode, Controls, MiniMap, Panel, ReactFlow, ReactFlowProvider,
  useEdgesState, useNodesInitialized, useNodesState, useReactFlow, type Connection, type Edge, type FinalConnectionState, type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "@dagrejs/dagre";
import { api, fmtBps } from "../api";
import { Modal } from "../components/ui";
import { useMe } from "./probes/shared";
import { DeviceNode, LinkEdge } from "./topology/parts";
import { C, ICON_LABEL, SOURCE_LABEL, STATE_COLOR, type TLink, type TNode, type TView } from "./topology/shared";

const nodeTypes = { dev: DeviceNode };
const edgeTypes = { link: LinkEdge };
const LAYERS = ["physical", "logical", "virtual"] as const;
type Layer = (typeof LAYERS)[number];
const STATE_NAME = ["OK", "Warning", "Critical", "Unknown"];
// room for the toolbar on top and the legend below
const FIT = { padding: { top: "100px", bottom: "60px", left: "40px", right: "40px" } as const, duration: 300 };

/** Positions for nodes that have none: a top-down tree from dagre. */
function layout(nodes: TNode[], links: TLink[], all: boolean): Record<string, { x: number; y: number }> {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "TB", nodesep: 40, ranksep: 110, marginx: 20, marginy: 20 });
  g.setDefaultEdgeLabel(() => ({}));
  nodes.forEach((n) => g.setNode(n.key, { width: 150, height: 110 }));
  links.forEach((l) => g.hasNode(l.a) && g.hasNode(l.b) && g.setEdge(l.a, l.b));
  dagre.layout(g);
  const out: Record<string, { x: number; y: number }> = {};
  const placed = nodes.filter((n) => n.x != null);
  const maxX = placed.length ? Math.max(...placed.map((n) => n.x!)) + 260 : 0;
  for (const n of nodes) {
    if (!all && n.x != null && n.y != null) { out[n.key] = { x: n.x, y: n.y }; continue; }
    const p = g.node(n.key);
    out[n.key] = { x: p.x - 75 + (all ? 0 : maxX), y: p.y - 55 };
  }
  return out;
}

function Topology() {
  const me = useMe();
  const admin = me?.role === "admin";
  const nav = useNavigate();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") || "main";
  const siteId = view === "main" && params.get("site") ? Number(params.get("site")) : null;
  const rf = useReactFlow();
  const wrap = useRef<HTMLDivElement>(null);
  const [edit, setEdit] = useState(false);
  const [layers, setLayers] = useState<Record<Layer, boolean>>({ physical: true, logical: true, virtual: true });
  const [search, setSearch] = useState("");
  const [labels, setLabels] = useState(true);
  const [picked, setPicked] = useState<string | null>(null);
  const [linkDraft, setLinkDraft] = useState<{ a: string; b: string } | null>(null);
  const [addNode, setAddNode] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { data, isError } = useQuery({
    queryKey: ["topology", view], queryFn: () => api<TView>(`/plugins/topology/view?view=${encodeURIComponent(view)}`),
    refetchInterval: 30_000,
  });
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const fitted = useRef<string | null>(null);
  useEffect(() => { setNodes([]); setEdges([]); fitted.current = null; setPicked(null); }, [view, setNodes, setEdges]);

  const host = view.startsWith("host:") ? data?.nodes.find((n) => n.device_id === Number(view.slice(5))) : null;
  const { data: siteList } = useQuery({ queryKey: ["sites"], queryFn: () => api<{ id: number; name: string }[]>("/sites"), enabled: siteId != null });
  const siteName = siteList?.find((s) => s.id === siteId)?.name;
  // one site: its devices, plus whatever they connect to outside it (shown faded)
  const shown = useMemo(() => {
    if (siteId == null || !data) return null;
    const inside = new Set(data.nodes.filter((n) => n.site_id === siteId).map((n) => n.key));
    const near = new Set(inside);
    data.links.forEach((l) => { if (inside.has(l.a)) near.add(l.b); if (inside.has(l.b)) near.add(l.a); });
    return { inside, near };
  }, [data, siteId]);
  const q = search.trim().toLowerCase();
  const hits = useMemo(() => new Set((data?.nodes ?? []).filter((n) => q && [n.hostname, n.label, n.ip, n.cidr]
    .some((v) => (v ?? "").toLowerCase().includes(q))).map((n) => n.key)), [data, q]);

  // data -> React Flow nodes/edges, keeping positions the user just dragged to
  useEffect(() => {
    if (!data) return;
    setNodes((cur) => {
      if (data.view !== view) return cur;
      const known = Object.fromEntries(cur.map((n) => [n.id, n.position]));
      const fresh = data.nodes.map((n) => (known[n.key] ? { ...n, x: known[n.key].x, y: known[n.key].y } : n));
      const pos = layout(fresh, data.links, false);
      return fresh.map((n) => ({
        id: n.key, type: "dev", position: pos[n.key], draggable: edit, hidden: !!shown && !shown.near.has(n.key),
        data: { ...n, edit, dim: (!!q && !hits.has(n.key)) || (!!shown && !shown.inside.has(n.key)), hit: hits.has(n.key) } as unknown as Record<string, unknown>,
      }));
    });
    setEdges(data.links.filter((l) => layers[l.layer]).map((l) => ({
      id: l.key, source: l.a, target: l.b, type: "link", sourceHandle: "c", targetHandle: "c", deletable: edit,
      hidden: !!shown && !(shown.inside.has(l.a) || shown.inside.has(l.b)),
      data: { ...l, dim: !!q && !(hits.has(l.a) || hits.has(l.b)), showLabel: labels } as unknown as Record<string, unknown>,
    })));
  }, [data, view, edit, layers, q, hits, labels, shown, setNodes, setEdges]);

  const measured = useNodesInitialized();
  useEffect(() => {
    const fitKey = `${view}|${siteId ?? ""}`;
    if (measured && nodes.length && fitted.current !== fitKey) {
      fitted.current = fitKey;
      setTimeout(() => rf.fitView(FIT), 80);  // after hidden nodes (another site) are out of the measure
    }
  }, [measured, nodes, view, siteId, rf]);

  const refresh = () => qc.invalidateQueries({ queryKey: ["topology", view] });
  const call = async (fn: () => Promise<unknown>) => {
    setError(null);
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    refresh();
  };

  const saveLayout = (list: Node[]) => call(() => api("/plugins/topology/layout", {
    method: "PUT", body: { view, positions: list.map((n) => ({ key: n.id, x: n.position.x, y: n.position.y })) },
  }));
  const autoLayout = () => {
    if (!data) return;
    const cur = data.nodes.filter((n) => nodes.some((x) => x.id === n.key));
    const pos = layout(cur, data.links.filter((l) => layers[l.layer]), true);
    const moved = nodes.map((n) => ({ ...n, position: pos[n.id] ?? n.position }));
    setNodes(moved);
    requestAnimationFrame(() => rf.fitView(FIT));
    if (edit) saveLayout(moved);
  };
  const openNode = (n: TNode) => {
    if (n.kind !== "device") return;
    if (n.guests) setParams({ view: `host:${n.device_id}` });
    else nav(`/devices/${n.device_id}`);
  };
  const fullscreen = () => (document.fullscreenElement ? document.exitFullscreen() : wrap.current?.requestFullscreen());
  const onConnect = useCallback((c: Connection) => c.source && c.target && c.source !== c.target
    && setLinkDraft({ a: c.source, b: c.target }), []);

  // dropping a new link anywhere on a device (not only on its small connector) connects to it
  const onConnectEnd = useCallback((e: MouseEvent | TouchEvent, st: FinalConnectionState) => {
    if (st.isValid || !st.fromNode) return;
    const p = "changedTouches" in e ? e.changedTouches[0] : e;
    const el = document.elementFromPoint(p.clientX, p.clientY)?.closest(".react-flow__node");
    const to = el?.getAttribute("data-id");
    if (to && to !== st.fromNode.id) setLinkDraft({ a: st.fromNode.id, b: to });
  }, []);

  const pickedNode = data?.nodes.find((n) => n.key === picked) ?? null;
  const pickedLinks = data?.links.filter((l) => picked && (l.a === picked || l.b === picked)) ?? [];
  const nameOf = (key: string) => {
    const n = data?.nodes.find((x) => x.key === key);
    return n ? (n.label || n.hostname || n.cidr || key) : key;
  };
  const counts = useMemo(() => {
    const devs = (data?.nodes ?? []).filter((n) => n.kind === "device" && (!shown || shown.inside.has(n.key)));
    const links = (data?.links ?? []).filter((l) => !shown || shown.inside.has(l.a) || shown.inside.has(l.b));
    return { devices: devs.length, crit: devs.filter((n) => n.state === 2).length, warn: devs.filter((n) => n.state === 1).length,
      links: links.length };
  }, [data, shown]);

  return (
    <div ref={wrap} className="relative mx-2 sm:mx-4 mb-3 h-[calc(100vh-4.5rem)] min-h-[520px] rounded-2xl overflow-hidden" style={{ background: C.bg, border: `1px solid ${C.line}` }}>
      <ReactFlow
        nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
        onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} colorMode="dark"
        connectionMode={ConnectionMode.Loose} onConnect={edit ? onConnect : undefined} onConnectEnd={edit ? onConnectEnd : undefined} nodesConnectable={edit}
        nodesDraggable={edit} elementsSelectable zoomOnDoubleClick={false} minZoom={0.1} maxZoom={2.5} proOptions={{ hideAttribution: true }}
        deleteKeyCode={edit ? ["Delete", "Backspace"] : null}
        onNodeClick={(_, n) => setPicked(n.id)} onPaneClick={() => setPicked(null)}
        onNodeDoubleClick={(_, n) => openNode(n.data as unknown as TNode)}
        onNodeDragStop={(_, __, moved) => edit && saveLayout(moved)}
        onNodesDelete={(del) => del.forEach((n) => call(() => api(`/plugins/topology/nodes?view=${encodeURIComponent(view)}&key=${encodeURIComponent(n.id)}`, { method: "DELETE" })))}
        onEdgesDelete={(del) => del.forEach((e) => call(() => api(`/plugins/topology/links?view=${encodeURIComponent(view)}&key=${encodeURIComponent(e.id)}`, { method: "DELETE" })))}
        style={{ background: C.bg }}
      >
        <Background variant={BackgroundVariant.Lines} gap={32} color={C.grid} />
        <Background id="major" variant={BackgroundVariant.Lines} gap={160} color="rgba(148,163,184,0.16)" />
        <Controls showInteractive={false} position="bottom-left" style={{ marginBottom: 56 }} />
        <MiniMap pannable zoomable position="bottom-right" maskColor="rgba(7,11,20,0.75)"
          style={{ background: "#0b1220", border: `1px solid ${C.line}` }}
          nodeColor={(n) => { const d = n.data as unknown as TNode; return d.kind === "device" ? STATE_COLOR[d.state ?? 3] : "#38bdf8"; }} />

        <Panel position="top-left">
          <div className="flex flex-wrap items-center gap-2 rounded-xl px-3 py-2 backdrop-blur"
            style={{ background: "#0b1220d9", border: `1px solid ${C.line}`, color: C.text }}>
            <button className="text-sm font-semibold hover:underline" onClick={() => setParams({})}>Network</button>
            {host && <><span style={{ color: C.muted }}>›</span><span className="text-sm font-semibold">{host.hostname} guests</span></>}
            {siteId != null && <><span style={{ color: C.muted }}>›</span><span className="text-sm font-semibold">{siteName ?? "Site"}</span></>}
            <Link to="/topology/map" className="h-8 px-2.5 ml-1 rounded-md text-xs font-medium leading-8"
              style={{ background: "#111a2e", color: C.text, border: `1px solid ${C.line}` }} title="Sites, POPs and data centers on a map">Map</Link>
            <span className="w-px h-5 mx-1" style={{ background: C.line }} />
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Find device, IP…"
              className="h-8 w-44 rounded-md px-2 text-sm outline-none" aria-label="Find a device"
              style={{ background: "#070b14", border: `1px solid ${C.line}`, color: C.text }}
              onKeyDown={(e) => {
                const first = [...hits][0];
                if (e.key === "Enter" && first) {
                  const n = nodes.find((x) => x.id === first);
                  if (n) rf.setCenter(n.position.x + 75, n.position.y + 40, { zoom: 1.3, duration: 400 });
                  setPicked(first);
                }
              }} />
            {LAYERS.map((l) => (
              <label key={l} className="flex items-center gap-1 text-xs capitalize cursor-pointer" style={{ color: layers[l] ? C.text : C.muted }}>
                <input type="checkbox" checked={layers[l]} onChange={() => setLayers({ ...layers, [l]: !layers[l] })} />{l}
              </label>
            ))}
            <label className="flex items-center gap-1 text-xs cursor-pointer" style={{ color: labels ? C.text : C.muted }}>
              <input type="checkbox" checked={labels} onChange={() => setLabels(!labels)} />rates
            </label>
            <span className="w-px h-5 mx-1" style={{ background: C.line }} />
            <ToolButton onClick={autoLayout} title="Arrange automatically">Auto layout</ToolButton>
            <ToolButton onClick={() => rf.fitView(FIT)} title="Fit to screen">Fit</ToolButton>
            <ToolButton onClick={fullscreen} title="Full screen (NOC wall)">Full screen</ToolButton>
            {admin && <ToolButton active={edit} onClick={() => setEdit(!edit)} title="Move devices, draw and delete links">{edit ? "Done editing" : "Edit"}</ToolButton>}
          </div>
          {edit && (
            <div className="mt-2 flex flex-wrap items-center gap-2 rounded-xl px-3 py-2 text-xs"
              style={{ background: "#0b1220d9", border: `1px solid ${C.cyan}55`, color: C.muted }}>
              <span>Drag devices to move them (saved at once) · drag from the <span style={{ color: C.cyan }}>●</span> to another device to draw a link · select and press Delete to remove</span>
              <ToolButton onClick={() => setAddNode(true)}>Add node</ToolButton>
              {data && (data.hidden.links + data.hidden.nodes) > 0 && (
                <ToolButton onClick={() => call(() => api(`/plugins/topology/restore?view=${encodeURIComponent(view)}`, { method: "POST" }))}
                  title="Show again the automatic links and devices you deleted">
                  Restore {data.hidden.links + data.hidden.nodes} deleted
                </ToolButton>
              )}
              <ToolButton onClick={() => confirm("Forget the saved positions of this view?")
                && call(async () => { await api(`/plugins/topology/layout?view=${encodeURIComponent(view)}`, { method: "DELETE" }); setNodes([]); })}>Reset layout</ToolButton>
            </div>
          )}
          {error && <div className="mt-2 rounded-lg px-3 py-2 text-xs" style={{ background: "#3f0d1a", color: "#fecdd3" }}>{error}</div>}
        </Panel>

        <Panel position="top-right">
          <div className="flex gap-2">
            <Stat label="Devices" value={counts.devices} />
            <Stat label="Critical" value={counts.crit} color={counts.crit ? C.crit : undefined} />
            <Stat label="Warning" value={counts.warn} color={counts.warn ? C.warn : undefined} />
            <Stat label="Links" value={counts.links} />
          </div>
        </Panel>

        <Panel position="bottom-center">
          <div className="flex items-center gap-3 rounded-full px-3 py-1 text-[11px]" style={{ background: "#0b1220d9", border: `1px solid ${C.line}`, color: C.muted }}>
            <span>Link use</span>
            {[["<40%", C.ok], ["40–70%", "#a3e635"], ["70–90%", C.warn], [">90% / down", C.crit]].map(([t, c]) => (
              <span key={t} className="flex items-center gap-1"><span className="w-4 h-1 rounded" style={{ background: c }} />{t}</span>
            ))}
            <span className="flex items-center gap-1"><span className="w-4 border-t border-dashed" style={{ borderColor: "#64748b" }} />logical</span>
            <span className="flex items-center gap-1"><span className="w-4 border-t border-dotted" style={{ borderColor: C.violet }} />virtual</span>
          </div>
        </Panel>
      </ReactFlow>

      {isError && <Overlay>The topology could not be loaded.</Overlay>}
      {data && data.nodes.length === 0 && <Overlay>No devices yet. Add devices: links appear after their next discovery.</Overlay>}

      {pickedNode && (
        <Details node={pickedNode} links={pickedLinks} nameOf={nameOf} admin={admin} view={view}
          onClose={() => setPicked(null)} onOpen={() => openNode(pickedNode)} onChanged={refresh} />
      )}
      {linkDraft && <LinkModal view={view} draft={linkDraft} nameOf={nameOf} onClose={() => setLinkDraft(null)} onSaved={refresh} />}
      {addNode && <AddNodeModal view={view} at={rf.screenToFlowPosition({ x: window.innerWidth / 2, y: window.innerHeight / 2 })}
        onClose={() => setAddNode(false)} onSaved={refresh} />}
    </div>
  );
}

function ToolButton({ children, onClick, title, active }: { children: React.ReactNode; onClick: () => void; title?: string; active?: boolean }) {
  return (
    <button onClick={onClick} title={title} className="h-8 px-2.5 rounded-md text-xs font-medium transition-colors"
      style={{ background: active ? C.cyan : "#111a2e", color: active ? "#070b14" : C.text, border: `1px solid ${active ? C.cyan : C.line}` }}>
      {children}
    </button>
  );
}

function Stat({ label, value, color }: { label: string; value: number; color?: string }) {
  return (
    <div className="rounded-xl px-3 py-1.5 text-center min-w-[72px]" style={{ background: "#0b1220d9", border: `1px solid ${color ?? C.line}` }}>
      <div className="text-lg font-bold leading-tight" style={{ color: color ?? C.text }}>{value}</div>
      <div className="text-[10px] uppercase tracking-wider" style={{ color: C.muted }}>{label}</div>
    </div>
  );
}

function Overlay({ children }: { children: React.ReactNode }) {
  return (
    <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
      <div className="rounded-xl px-4 py-3 text-sm" style={{ background: "#0b1220", border: `1px solid ${C.line}`, color: C.muted }}>{children}</div>
    </div>
  );
}

function Details({ node, links, nameOf, admin, view, onClose, onOpen, onChanged }: {
  node: TNode; links: TLink[]; nameOf: (k: string) => string; admin: boolean; view: string;
  onClose: () => void; onOpen: () => void; onChanged: () => void;
}) {
  const [label, setLabel] = useState(node.label ?? "");
  const [icon, setIcon] = useState(node.type);
  useEffect(() => { setLabel(node.label ?? ""); setIcon(node.type); }, [node.key, node.label, node.type]);
  const save = async () => {
    await api("/plugins/topology/nodes", { method: "PATCH", body: { view, key: node.key, label, icon } });
    onChanged();
  };
  const st = node.state ?? 3;
  return (
    <aside className="absolute top-3 right-3 bottom-3 w-80 max-w-[90vw] overflow-y-auto rounded-2xl p-4 z-10 text-sm"
      style={{ background: "#0b1220f2", border: `1px solid ${C.line}`, color: C.text, marginTop: 64 }}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="font-semibold text-base truncate">{node.label || node.hostname || node.cidr}</div>
          {node.ip && <div className="font-mono text-xs" style={{ color: C.muted }}>{node.ip}</div>}
        </div>
        <button onClick={onClose} aria-label="Close" style={{ color: C.muted }}>✕</button>
      </div>
      {node.kind === "device" && (
        <div className="mt-3 space-y-1 text-xs">
          <div><span style={{ color: STATE_COLOR[st] }}>●</span> {STATE_NAME[st]}{node.reason ? ` · ${node.reason}` : ""}</div>
          <div style={{ color: C.muted }}>{ICON_LABEL[node.type] ?? node.type}{node.vendor ? ` · ${node.vendor}` : ""}{node.os ? ` · ${node.os}` : ""}</div>
          <div>
            <span style={{ color: C.crit }}>{node.crit ?? 0} critical</span> · <span style={{ color: C.warn }}>{node.warn ?? 0} warning</span>
          </div>
          <div className="flex gap-2 pt-2">
            <button className="h-8 px-3 rounded-md text-xs font-medium" style={{ background: C.cyan, color: "#070b14" }}
              onClick={onOpen}>{node.guests ? `Show ${node.guests} guests` : "Open device"}</button>
            {!!node.guests && <a className="h-8 px-3 rounded-md text-xs leading-8" style={{ border: `1px solid ${C.line}` }} href={`/devices/${node.device_id}`}>Open device</a>}
          </div>
        </div>
      )}
      {node.kind === "network" && <div className="mt-2 text-xs" style={{ color: C.muted }}>Subnet {node.cidr} · {node.members} devices</div>}
      {node.kind === "hub" && (
        <div className="mt-2 text-xs" style={{ color: C.muted }}>
          {node.members} devices are learned on {node.behind}: there is a switch NETsync doesn't monitor in between.
          Rename it or change its icon below.
        </div>
      )}

      <div className="mt-4 text-[11px] uppercase tracking-wider" style={{ color: C.muted }}>Links ({links.length})</div>
      <ul className="mt-1 space-y-2">
        {links.map((l) => {
          const mine = l.a === node.key;
          const other = mine ? l.b : l.a;
          const myPort = mine ? l.a_port_name : l.b_port_name, theirPort = mine ? l.b_port_name : l.a_port_name;
          const out = mine ? l.tx_bps : l.rx_bps, inn = mine ? l.rx_bps : l.tx_bps;
          return (
            <li key={l.key} className="rounded-lg px-2.5 py-2" style={{ background: "#070b14", border: `1px solid ${C.line}` }}>
              <div className="font-medium truncate">{nameOf(other)}</div>
              <div className="text-[11px] font-mono" style={{ color: C.muted }}>{myPort ?? "?"} ↔ {theirPort ?? "?"}</div>
              {(out != null || inn != null) && (
                <div className="text-[11px] font-mono">out {fmtBps(out)} · in {fmtBps(inn)}{l.util != null ? ` · ${l.util.toFixed(1)}%` : ""}</div>
              )}
              <div className="text-[10.5px]" style={{ color: l.up === false ? C.crit : C.muted }}>
                {l.up === false ? "down · " : ""}{l.layer} · {SOURCE_LABEL[l.source] ?? l.source}{l.label ? ` · ${l.label}` : ""}
              </div>
            </li>
          );
        })}
      </ul>

      {admin && node.kind !== "network" && (
        <div className="mt-4 space-y-2">
          <div className="text-[11px] uppercase tracking-wider" style={{ color: C.muted }}>Display</div>
          <input className="input w-full" value={label} placeholder={node.hostname ?? "Name"} onChange={(e) => setLabel(e.target.value)} maxLength={64} />
          <select className="input w-full" value={icon} onChange={(e) => setIcon(e.target.value)} aria-label="Icon">
            {Object.entries(ICON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <button className="btn btn-sm" onClick={save}>Save</button>
        </div>
      )}
    </aside>
  );
}

function PortSelect({ deviceKey, value, onChange }: { deviceKey: string; value: string; onChange: (v: string) => void }) {
  const id = deviceKey.startsWith("dev:") ? Number(deviceKey.slice(4)) : null;
  const { data } = useQuery({ queryKey: ["topology-ports", id], enabled: id != null,
    queryFn: () => api<{ index: string; name: string; alias: string | null }[]>(`/plugins/topology/ports/${id}`) });
  if (id == null) return <div className="text-xs text-muted">No ports</div>;
  return (
    <select className="input w-full" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">Any port</option>
      {(data ?? []).map((p) => <option key={p.index} value={p.index}>{p.name}{p.alias ? ` (${p.alias})` : ""}</option>)}
    </select>
  );
}

function LinkModal({ view, draft, nameOf, onClose, onSaved }: {
  view: string; draft: { a: string; b: string }; nameOf: (k: string) => string; onClose: () => void; onSaved: () => void;
}) {
  const [ap, setAp] = useState(""), [bp, setBp] = useState(""), [label, setLabel] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    try {
      await api("/plugins/topology/links", { method: "POST", body: { view, a: draft.a, a_port: ap || null, b: draft.b, b_port: bp || null, label: label || null } });
      onSaved(); onClose();
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <Modal title="New link" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <div><div className="font-medium mb-1">{nameOf(draft.a)}</div><PortSelect deviceKey={draft.a} value={ap} onChange={setAp} /></div>
        <div><div className="font-medium mb-1">{nameOf(draft.b)}</div><PortSelect deviceKey={draft.b} value={bp} onChange={setBp} /></div>
        <input className="input w-full" placeholder="Label (optional)" value={label} maxLength={64} onChange={(e) => setLabel(e.target.value)} />
        <p className="text-xs text-muted">With a port at either end the link shows that port's live traffic.</p>
        {err && <p className="text-xs text-crit">{err}</p>}
        <div className="flex justify-end gap-2"><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" onClick={save}>Add link</button></div>
      </div>
    </Modal>
  );
}

function AddNodeModal({ view, at, onClose, onSaved }: { view: string; at: { x: number; y: number }; onClose: () => void; onSaved: () => void }) {
  const [label, setLabel] = useState(""), [icon, setIcon] = useState("internet");
  const save = async () => {
    await api("/plugins/topology/nodes", { method: "POST", body: { view, label, icon, x: at.x - 75, y: at.y - 40 } });
    onSaved(); onClose();
  };
  return (
    <Modal title="Add node" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <input className="input w-full" placeholder="Name, e.g. ISP upstream" value={label} maxLength={64} onChange={(e) => setLabel(e.target.value)} autoFocus />
        <select className="input w-full" value={icon} onChange={(e) => setIcon(e.target.value)} aria-label="Icon">
          {Object.entries(ICON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <p className="text-xs text-muted">For things NETsync doesn't monitor: an upstream provider, an unmanaged switch, a customer site.</p>
        <div className="flex justify-end gap-2"><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!label.trim()} onClick={save}>Add</button></div>
      </div>
    </Modal>
  );
}

export default function TopologyPage() {
  return <ReactFlowProvider><Topology /></ReactFlowProvider>;
}
