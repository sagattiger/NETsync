import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  Background, BackgroundVariant, ConnectionMode, Controls, MiniMap, Panel, ReactFlow, ReactFlowProvider,
  useEdgesState, useNodesInitialized, useNodesState, useReactFlow, useStore, type Connection, type Edge, type FinalConnectionState, type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "@dagrejs/dagre";
import { api } from "../api";
import { useMe } from "./probes/shared";
import { AddDevicesModal, AddNodeModal, Details, LinkModal, LinkPanel, nodeName } from "./topology/panels";
import { Cable, DeviceNode, LinkEdge } from "./topology/parts";
import {
  C, GRID, MEDIA_LABEL, NODE_W, SPEEDS, STATE_COLOR, snap, type Media, type TLink, type TNode, type TView,
} from "./topology/shared";

const nodeTypes = { dev: DeviceNode };
const edgeTypes = { link: LinkEdge };
const LAYERS = ["physical", "logical", "virtual"] as const;
type Layer = (typeof LAYERS)[number];
// room for the toolbar on top and the legend below
const FIT = { padding: { top: "110px", bottom: "80px", left: "40px", right: "40px" } as const, duration: 300 };

/** Positions for nodes that have none: a top-down tree from dagre. */
function layout(nodes: TNode[], links: TLink[], all: boolean): Record<string, { x: number; y: number }> {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "TB", nodesep: 48, ranksep: 128, marginx: 20, marginy: 20 });
  g.setDefaultEdgeLabel(() => ({}));
  nodes.forEach((n) => g.setNode(n.key, { width: NODE_W, height: 112 }));
  links.forEach((l) => g.hasNode(l.a) && g.hasNode(l.b) && g.setEdge(l.a, l.b));
  dagre.layout(g);
  const out: Record<string, { x: number; y: number }> = {};
  const placed = nodes.filter((n) => n.x != null);
  const maxX = placed.length ? Math.max(...placed.map((n) => n.x!)) + 260 : 0;
  for (const n of nodes) {
    if (!all && n.x != null && n.y != null) { out[n.key] = { x: snap(n.x), y: snap(n.y) }; continue; }
    const p = g.node(n.key);
    out[n.key] = { x: snap(p.x - NODE_W / 2 + (all ? 0 : maxX)), y: snap(p.y - 56) };
  }
  return out;
}

/** Place among the links between the same two nodes, so separate cables run side by side: 0, or -0.5 and 0.5… */
function lanes(links: TLink[]): Record<string, number> {
  const groups: Record<string, TLink[]> = {};
  links.forEach((l) => (groups[[l.a, l.b].sort().join("|")] ??= []).push(l));
  const out: Record<string, number> = {};
  Object.values(groups).forEach((g) => g.forEach((l, i) => { out[l.key] = (i - (g.length - 1) / 2) * (l.a < l.b ? 1 : -1); }));
  return out;
}

/** 16 px cells with a stronger line every 5; the small cells go away when zoomed far out. */
function Grid() {
  const far = useStore((st) => st.transform[2] < 0.4);
  return (
    <>
      {!far && <Background id="minor" bgColor="transparent" variant={BackgroundVariant.Lines} gap={GRID} color={C.grid} />}
      <Background id="major" bgColor="transparent" variant={BackgroundVariant.Lines} gap={GRID * 5} color="rgba(148,163,184,0.17)" />
    </>
  );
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
  const [ports, setPorts] = useState(() => localStorage.getItem("netsync_topo_ports") !== "0");
  const [legend, setLegend] = useState(() => window.innerWidth >= 1400);
  const [picked, setPicked] = useState<string | null>(null);
  const [pickedLink, setPickedLink] = useState<string | null>(null);
  const [addDevices, setAddDevices] = useState(false);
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
  useEffect(() => { setNodes([]); setEdges([]); fitted.current = null; setPicked(null); setPickedLink(null); }, [view, setNodes, setEdges]);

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
  const hits = useMemo(() => new Set((data?.nodes ?? []).filter((n) => q && [n.hostname, n.label, n.ip, n.cidr, ...(n.apps ?? []).map((a) => a.name), ...(n.ifaces ?? []).map((x) => x.ip)]
    .some((v) => (v ?? "").toLowerCase().includes(q))).map((n) => n.key)), [data, q]);

  // data -> React Flow nodes/edges, keeping positions the user just dragged to
  useEffect(() => {
    if (!data) return;
    setNodes((cur) => {
      if (data.view !== view) return cur;
      const known = Object.fromEntries(cur.map((n) => [n.id, n.position]));
      const fresh = data.nodes.map((n) => (known[n.key] ? { ...n, x: known[n.key].x, y: known[n.key].y } : n));
      const pos = layout(fresh, data.links, false);
      // keep the selection and the measured sizes: without them React Flow measures everything again
      const old = Object.fromEntries(cur.map((n) => [n.id, n]));
      return fresh.map((n) => ({
        id: n.key, selected: old[n.key]?.selected ?? false, measured: old[n.key]?.measured,
        type: "dev", position: pos[n.key], draggable: edit, hidden: !!shown && !shown.near.has(n.key),
        data: { ...n, edit, dim: (!!q && !hits.has(n.key)) || (!!shown && !shown.inside.has(n.key)), hit: hits.has(n.key) } as unknown as Record<string, unknown>,
      }));
    });
    const visible = data.links.filter((l) => layers[l.layer]), lane = lanes(visible);
    setEdges((cur) => {
      const chosen = new Set(cur.filter((e) => e.selected).map((e) => e.id));
      return visible.map((l) => ({
        id: l.key, selected: chosen.has(l.key), source: l.a, target: l.b, type: "link", sourceHandle: "c", targetHandle: "c",
        deletable: edit, hidden: !!shown && !(shown.inside.has(l.a) || shown.inside.has(l.b)),
        data: { ...l, dim: !!q && !(hits.has(l.a) || hits.has(l.b)), showLabel: labels, showPorts: ports, lane: lane[l.key] ?? 0 } as unknown as Record<string, unknown>,
      }));
    });
  }, [data, view, edit, layers, q, hits, labels, ports, shown, setNodes, setEdges]);

  const measured = useNodesInitialized();
  useEffect(() => {
    const fitKey = `${view}|${siteId ?? ""}`;
    if (measured && nodes.length && fitted.current !== fitKey) {
      fitted.current = fitKey;
      setTimeout(() => rf.fitView({ ...FIT, duration: 0 }), 80);  // after hidden nodes (another site) are out of the measure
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
  const remove = (what: "nodes" | "links", key: string) =>
    call(() => api(`/plugins/topology/${what}?view=${encodeURIComponent(view)}&key=${encodeURIComponent(key)}`, { method: "DELETE" }));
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

  // the Delete key and every delete button end here
  const permanent = (key: string) => key.startsWith("custom:") || !!data?.links.find((l) => l.key === key)?.manual;
  const beforeDelete = async ({ nodes: ns, edges: es }: { nodes: Node[]; edges: Edge[] }) => {
    if (!edit) return false;
    const links = ns.length ? [] : es; // a removed device's links come back with it, so they aren't deleted
    const gone = [...ns, ...links].filter((x) => permanent(x.id)).length;
    if (gone && !confirm(gone === 1 ? "Delete this for good? It was added by hand, so Restore can't bring it back." : `Delete ${gone} items added by hand for good?`)) return false;
    return { nodes: ns, edges: links };
  };
  const pickNode = (key: string | null) => { setPicked(key); setPickedLink(null); };
  const pickLink = (key: string) => {
    setPickedLink(key); setPicked(null);
    setNodes((ns) => ns.map((n) => ({ ...n, selected: false })));
    setEdges((es) => es.map((e) => ({ ...e, selected: e.id === key })));
  };
  const setDiscovery = (on: boolean) => confirm(on
    ? "Turn discovery on? Every monitored device is added to the diagram, with the links found between them."
    : "Turn discovery off? Only the devices you added or moved stay on the diagram, with the links you drew.")
    && call(() => api("/plugins/topology/discovery", { method: "PUT", body: { on } }));
  const centre = () => {
    const r = wrap.current!.getBoundingClientRect();
    const p = rf.screenToFlowPosition({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
    return { x: snap(p.x - NODE_W / 2), y: snap(p.y - 32) };
  };
  const someSelected = nodes.some((n) => n.selected) || edges.some((e) => e.selected);

  const activeLink = data?.links.find((l) => l.key === pickedLink) ?? null;
  const pickedNode = data?.nodes.find((n) => n.key === picked) ?? null;
  const pickedLinks = data?.links.filter((l) => picked && (l.a === picked || l.b === picked)) ?? [];
  const nameOf = (key: string) => nodeName(data?.nodes.find((x) => x.key === key), key);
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
        snapToGrid snapGrid={[GRID, GRID]} onBeforeDelete={beforeDelete}
        deleteKeyCode={edit ? ["Delete", "Backspace"] : null}
        onNodeClick={(_, n) => pickNode(n.id)} onEdgeClick={(_, e) => { setPickedLink(e.id); setPicked(null); }} onPaneClick={() => pickNode(null)}
        onNodeDoubleClick={(_, n) => openNode(n.data as unknown as TNode)}
        onNodeDragStop={(_, __, moved) => edit && saveLayout(moved)}
        onNodesDelete={(del) => { pickNode(null); del.forEach((n) => remove("nodes", n.id)); }}
        onEdgesDelete={(del) => { setPickedLink(null); del.forEach((e) => remove("links", e.id)); }}
        style={{ background: C.bg }}
      >
        <Grid />
        <Controls showInteractive={false} position="bottom-left" style={{ marginBottom: 56 }} />
        <MiniMap pannable zoomable position="bottom-right" maskColor="rgba(7,11,20,0.75)"
          style={{ background: "#0b1220", border: `1px solid ${C.line}` }}
          nodeColor={(n) => { const d = n.data as unknown as TNode; return d.kind === "device" ? STATE_COLOR[d.state ?? 3] : "#38bdf8"; }} />

        <Panel position="top-left" style={{ maxWidth: "calc(100% - 350px)" }}>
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
                  if (n) rf.setCenter(n.position.x + NODE_W / 2, n.position.y + 40, { zoom: 1.3, duration: 400 });
                  pickNode(first);
                  setNodes((ns) => ns.map((x) => ({ ...x, selected: x.id === first })));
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
            <label className="flex items-center gap-1 text-xs cursor-pointer" style={{ color: ports ? C.text : C.muted }} title="Port names and IP addresses at both ends of each link">
              <input type="checkbox" checked={ports} onChange={() => { setPorts(!ports); localStorage.setItem("netsync_topo_ports", ports ? "0" : "1"); }} />ports &amp; IPs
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
              {view === "main" && <ToolButton onClick={() => setAddDevices(true)}>Add device</ToolButton>}
              <ToolButton onClick={() => setAddNode(true)} title="Something NETsync doesn't monitor">Add other node</ToolButton>
              <button disabled={!someSelected} title="Delete the selected device or link"
                onClick={() => rf.deleteElements({ nodes: nodes.filter((n) => n.selected), edges: edges.filter((e) => e.selected) })}
                className="h-8 px-2.5 rounded-md text-xs font-medium disabled:opacity-40"
                style={{ background: "#3f0d1a", color: "#fecdd3", border: `1px solid ${C.crit}66` }}>Delete selected</button>
              {view === "main" && data && (
                <ToolButton active={data.auto} onClick={() => setDiscovery(!data.auto)} title="Find devices and links by themselves">
                  Discovery: {data.auto ? "on" : "off"}
                </ToolButton>
              )}
              {data && (data.hidden.links + data.hidden.nodes) > 0 && (
                <ToolButton onClick={() => call(() => api(`/plugins/topology/restore?view=${encodeURIComponent(view)}`, { method: "POST" }))}
                  title="Show again the automatic links and devices you deleted">
                  Restore {data.hidden.links + data.hidden.nodes} deleted
                </ToolButton>
              )}
              <ToolButton onClick={() => confirm("Forget the saved positions of this view?")
                && call(async () => { await api(`/plugins/topology/layout?view=${encodeURIComponent(view)}`, { method: "DELETE" }); setNodes([]); })}>Reset layout</ToolButton>
              <span className="basis-full">Drag a device to move it: it snaps to the grid and is saved at once. Drag from the <span style={{ color: C.cyan }}>●</span> to another device to draw a link. Click a device or a link to edit or delete it.</span>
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
          <Legend open={legend} toggle={() => setLegend(!legend)} />
        </Panel>
      </ReactFlow>

      {isError && <Overlay>The topology could not be loaded.</Overlay>}
      {data && data.nodes.length === 0 && (
        <Overlay>
          <div className="text-center space-y-3">
            <div>{admin && view === "main" ? "The diagram is empty. Add the devices you want on it." : "Nothing on this diagram yet."}</div>
            {admin && view === "main" && (
              <div className="flex justify-center gap-2 pointer-events-auto">
                <ToolButton active onClick={() => { setEdit(true); setAddDevices(true); }}>Add devices</ToolButton>
                {!data.auto && <ToolButton onClick={() => setDiscovery(true)}>Turn on discovery</ToolButton>}
              </div>
            )}
          </div>
        </Overlay>
      )}

      {pickedNode && (
        <Details node={pickedNode} links={pickedLinks} nameOf={nameOf} admin={admin} edit={edit} view={view}
          onClose={() => pickNode(null)} onOpen={() => openNode(pickedNode)} onChanged={refresh}
          onRemove={() => rf.deleteElements({ nodes: [{ id: pickedNode.key }] })} onPickLink={pickLink}
          onRemoveLink={(key) => rf.deleteElements({ edges: [{ id: key }] })} />
      )}
      {activeLink && !pickedNode && (
        <LinkPanel key={activeLink.key} view={view} link={activeLink} nodes={data!.nodes} edit={edit} onClose={() => setPickedLink(null)}
          onChanged={async (key) => { await refresh(); pickLink(key); }} onRemove={() => rf.deleteElements({ edges: [{ id: activeLink.key }] })} />
      )}
      {linkDraft && <LinkModal view={view} draft={linkDraft} nodes={data?.nodes ?? []} onClose={() => setLinkDraft(null)} onSaved={refresh} />}
      {addNode && <AddNodeModal view={view} at={centre()} onClose={() => setAddNode(false)} onSaved={refresh} />}
      {addDevices && <AddDevicesModal at={centre()} onClose={() => setAddDevices(false)}
        onSaved={async () => { await refresh(); setTimeout(() => rf.fitView(FIT), 150); }} />}
    </div>
  );
}

function Legend({ open, toggle }: { open: boolean; toggle: () => void }) {
  const box = { background: "#0b1220d9", border: `1px solid ${C.line}`, color: C.muted };
  if (!open) return <button className="rounded-full px-3 py-1 text-[11px]" style={box} onClick={toggle}>Legend</button>;
  const item = "flex items-center gap-1 whitespace-nowrap";
  return (
    <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-0.5 rounded-xl px-3 py-1.5 text-[11px] max-w-[620px]" style={box}>
      {SPEEDS.slice(1).map((x) => <span key={x.label} className={item}><span className="w-3 rounded" style={{ background: x.color, height: x.width }} />{x.label}</span>)}
      <span className="basis-full h-0" />
      {(Object.keys(MEDIA_LABEL) as Media[]).map((m) => (
        <span key={m} className={item}><svg width={26} height={10}><Cable d="M 2 5 L 25 5" media={m} color="#38bdf8" w={2.5} /></svg>{MEDIA_LABEL[m]}</span>
      ))}
      <span className={item}><svg width={26} height={10}><path d="M 1 2.5 H 25 M 1 7.5 H 25" stroke="#38bdf8" strokeWidth={2} /></svg>Bond</span>
      <span className={item}><span className="w-5 border-t border-dashed" style={{ borderColor: "#94a3b8" }} />Logical</span>
      <span className={item}><span className="w-5 border-t border-dotted" style={{ borderColor: "#94a3b8" }} />Guest</span>
      <span className={item}><span className="w-5 border-t-2 border-dashed" style={{ borderColor: C.crit }} />Down</span>
      <button onClick={toggle} aria-label="Hide the legend">✕</button>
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

export default function TopologyPage() {
  return <ReactFlowProvider><Topology /></ReactFlowProvider>;
}
