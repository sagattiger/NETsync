import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { api, fmtBps } from "../api";
import { useMe } from "./probes/shared";
import { C, ICON_SVG, STATE_COLOR, rateDuration, rateWidth, shortBps, utilColor } from "./topology/shared";
import { SiteWeather, WeatherMenu, siteChip, useWeather, useWeatherLayers, type WeatherState } from "./topology/weather";

interface GeoHost { id: number; hostname: string; state: number | null; type: string; crit: number; warn: number }
interface GeoSite {
  id: number; key: string; name: string; kind: string; lat: number; lon: number; address: string | null;
  devices: number; crit: number; warn: number; down: number; state: number | null; hosts: GeoHost[];
}
interface GeoMember { a: string; a_port: string | null; b: string; b_port: string | null; source: string; layer: string }
interface GeoLink {
  key: string; a: number; b: number; count: number; physical: number; tx_bps: number | null; rx_bps: number | null;
  util: number | null; up: boolean | null; manual: boolean; label?: string | null; members: GeoMember[];
}
interface Geo { sites: GeoSite[]; links: GeoLink[]; unplaced_sites: number; devices_without_site: number }

const KIND = { datacenter: { icon: "server", label: "Data center" }, pop: { icon: "router", label: "POP" },
  site: { icon: "switch", label: "Site" } } as Record<string, { icon: string; label: string }>;

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/** The marker of a site, as HTML for a Leaflet divIcon (names are escaped). */
function markerHtml(s: GeoSite, selected: boolean, chip: string): string {
  const ring = s.state == null ? C.unknown : STATE_COLOR[s.state] ?? C.unknown;
  const tint = s.state === 0 ? C.cyan : ring;
  const bubble = (n: number, color: string) => n
    ? `<span style="min-width:18px;height:18px;padding:0 5px;border-radius:9px;background:${color};color:#0b1220;font:700 10px/18px system-ui;text-align:center;box-shadow:0 0 8px ${color}99">${n > 99 ? "99+" : n}</span>` : "";
  return `<div class="topo-site${s.state === 2 ? " topo-crit-site" : ""}" style="--ring:${ring}">
    <div class="topo-site-tile" style="color:${tint};border-color:${selected ? "#f8fafc" : ring};box-shadow:0 0 ${s.state === 2 ? 20 : 10}px ${ring}${s.state === 0 ? "44" : "99"}">
      <span class="topo-site-icon">${ICON_SVG[KIND[s.kind]?.icon ?? "switch"]}</span>
      <span class="topo-site-bubbles">${bubble(s.crit, C.crit)}${bubble(s.warn, C.warn)}</span>
    </div>
    <div class="topo-site-name">${esc(s.name)}</div>
    <div class="topo-site-sub">${esc(KIND[s.kind]?.label ?? "Site")} · ${s.devices} device${s.devices === 1 ? "" : "s"}</div>
    ${chip}
  </div>`;
}

export default function TopologyMap() {
  const me = useMe();
  const admin = me?.role === "admin";
  const nav = useNavigate();
  const qc = useQueryClient();
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  const fitted = useRef(false);
  const [picked, setPicked] = useState<number | null>(null);
  const [labels, setLabels] = useState(true);
  const { data, isError } = useQuery({ queryKey: ["topology-geo"], queryFn: () => api<Geo>("/plugins/topology/geo"), refetchInterval: 30_000 });

  useEffect(() => {
    if (!box.current || map.current) return;
    const m = L.map(box.current, { zoomControl: false, attributionControl: true, worldCopyJump: true }).setView([-15, -50], 4);
    L.control.zoom({ position: "bottomright" }).addTo(m);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(m);
    layer.current = L.layerGroup().addTo(m);
    m.on("click", () => setPicked(null));
    map.current = m;
    return () => { m.remove(); map.current = null; };
  }, []);

  const wx = useWeather();
  useWeatherLayers(map, wx);

  // draw sites and links again whenever the numbers change
  useEffect(() => {
    const m = map.current, g = layer.current;
    if (!m || !g || !data) return;
    g.clearLayers();
    const at = Object.fromEntries(data.sites.map((s) => [s.id, s]));
    for (const l of data.links) {
      const a = at[l.a], b = at[l.b];
      if (!a || !b) continue;
      const line: L.LatLngExpression[] = [[a.lat, a.lon], [b.lat, b.lon]];
      const color = l.manual ? C.violet : utilColor(l.util, l.up);
      const tip = l.manual ? esc(l.label || "Link drawn by hand")
        : `<b>${esc(a.name)} ↔ ${esc(b.name)}</b><br>${l.count} link${l.count === 1 ? "" : "s"}`
          + (l.tx_bps != null || l.rx_bps != null ? `<br>▲ ${fmtBps(l.tx_bps)} to ${esc(b.name)}<br>▼ ${fmtBps(l.rx_bps)} to ${esc(a.name)}` : "")
          + (l.util != null ? `<br>busiest port ${l.util.toFixed(1)}% used` : "")
          + l.members.slice(0, 6).map((x) => `<br><span style="color:${C.muted}">${esc(x.a)} ${esc(x.a_port ?? "")} ↔ ${esc(x.b)} ${esc(x.b_port ?? "")}</span>`).join("");
      const base = L.polyline(line, {
        color, weight: l.manual ? 2 : rateWidth(Math.max(l.tx_bps ?? 0, l.rx_bps ?? 0)) + 1, opacity: l.up === false || l.manual ? 0.9 : 0.45,
        dashArray: l.up === false ? "8 6" : l.manual ? "3 6" : undefined, interactive: true,
      }).bindTooltip(tip, { sticky: true, className: "topo-tip" }).addTo(g);
      base.on("click", (e) => L.DomEvent.stopPropagation(e));
      for (const [bps, coords] of [[l.tx_bps, line], [l.rx_bps, [...line].reverse()]] as const) {
        const dur = rateDuration(bps);
        if (!dur || l.up === false) continue;
        const flow = L.polyline(coords as L.LatLngExpression[], { color, weight: Math.max(2, rateWidth(bps) * 0.8), opacity: 1,
          dashArray: "1 16", lineCap: "round", interactive: false, className: "topo-geo-flow" }).addTo(g);
        const el = flow.getElement() as SVGElement | undefined;
        if (el) el.style.animationDuration = `${dur * 1.4}s`;
      }
      if (labels && !l.manual && (l.tx_bps != null || l.rx_bps != null)) {
        L.marker([(a.lat + b.lat) / 2, (a.lon + b.lon) / 2], {
          interactive: false, icon: L.divIcon({ className: "", iconSize: [0, 0],
            html: `<div class="topo-geo-rate" style="border-color:${color}66"><span style="color:${color}">▲</span>${shortBps(l.tx_bps)} <span style="color:${color}">▼</span>${shortBps(l.rx_bps)}</div>` }),
        }).addTo(g);
      }
    }
    for (const s of data.sites) {
      L.marker([s.lat, s.lon], {
        icon: L.divIcon({ className: "", html: markerHtml(s, s.id === picked, siteChip(wx, s.id)), iconSize: [140, 100], iconAnchor: [70, 28] }),
        riseOnHover: true, zIndexOffset: s.state === 2 ? 1000 : 0,
      }).on("click", (e) => { L.DomEvent.stopPropagation(e); setPicked(s.id); }).addTo(g);
    }
    if (!fitted.current && data.sites.length) {
      fitted.current = true;
      if (data.sites.length === 1) m.setView([data.sites[0].lat, data.sites[0].lon], 12);
      else m.fitBounds(L.latLngBounds(data.sites.map((s) => [s.lat, s.lon] as [number, number])), { padding: [90, 90] });
    }
  }, [data, picked, labels, wx.data, wx.shown]); // eslint-disable-line react-hooks/exhaustive-deps

  const site = data?.sites.find((s) => s.id === picked) ?? null;
  const siteLinks = useMemo(() => (data?.links ?? []).filter((l) => picked != null && (l.a === picked || l.b === picked)), [data, picked]);
  const nameOf = (id: number) => data?.sites.find((s) => s.id === id)?.name ?? `#${id}`;
  const totals = useMemo(() => ({
    sites: data?.sites.length ?? 0, devices: (data?.sites ?? []).reduce((n, s) => n + s.devices, 0),
    crit: (data?.sites ?? []).filter((s) => s.state === 2).length, links: data?.links.length ?? 0,
  }), [data]);
  const refresh = () => qc.invalidateQueries({ queryKey: ["topology-geo"] });

  return (
    <div className="relative mx-2 sm:mx-4 mb-3 h-[calc(100vh-4.5rem)] min-h-[520px] rounded-2xl overflow-hidden topo-map"
      style={{ background: C.bg, border: `1px solid ${C.line}` }}>
      <div ref={box} className="absolute inset-0" />

      <div className="absolute top-3 left-3 z-[500] flex flex-wrap items-center gap-2 rounded-xl px-3 py-2"
        style={{ background: "#0b1220d9", border: `1px solid ${C.line}`, color: C.text }}>
        <Link to="/topology" className="h-8 px-2.5 rounded-md text-xs font-medium leading-8" style={{ background: "#111a2e", border: `1px solid ${C.line}` }}>Diagram</Link>
        <span className="h-8 px-2.5 rounded-md text-xs font-medium leading-8" style={{ background: C.cyan, color: "#070b14" }}>Map</span>
        <label className="flex items-center gap-1 text-xs cursor-pointer" style={{ color: labels ? C.text : C.muted }}>
          <input type="checkbox" checked={labels} onChange={() => setLabels(!labels)} />rates
        </label>
        <button className="h-8 px-2.5 rounded-md text-xs font-medium" style={{ background: "#111a2e", border: `1px solid ${C.line}` }}
          onClick={() => { fitted.current = false; refresh(); }}>Fit</button>
        <WeatherMenu wx={wx} admin={admin} />
      </div>

      <div className="absolute top-3 right-3 z-[500] flex gap-2">
        {[["Sites", totals.sites], ["Devices", totals.devices], ["Sites critical", totals.crit], ["Links", totals.links]].map(([l, v]) => (
          <div key={l} className="rounded-xl px-3 py-1.5 text-center min-w-[72px]"
            style={{ background: "#0b1220d9", border: `1px solid ${l === "Sites critical" && v ? C.crit : C.line}` }}>
            <div className="text-lg font-bold leading-tight" style={{ color: l === "Sites critical" && v ? C.crit : C.text }}>{v}</div>
            <div className="text-[10px] uppercase tracking-wider" style={{ color: C.muted }}>{l}</div>
          </div>
        ))}
      </div>

      {data && (data.sites.length === 0 || data.unplaced_sites > 0 || data.devices_without_site > 0) && (
        <div className="absolute bottom-8 left-3 z-[500] max-w-md rounded-xl px-3 py-2 text-xs" style={{ background: "#0b1220e6", border: `1px solid ${C.line}`, color: C.muted }}>
          {data.sites.length === 0 && <div className="mb-1" style={{ color: C.text }}>No sites with a position yet.</div>}
          {data.unplaced_sites > 0 && <div>{data.unplaced_sites} site{data.unplaced_sites === 1 ? " has" : "s have"} no position.</div>}
          {data.devices_without_site > 0 && <div>{data.devices_without_site} device{data.devices_without_site === 1 ? " is" : "s are"} at no site.</div>}
          <Link to="/settings/sites" className="underline" style={{ color: C.cyan }}>Set sites, POPs and data centers</Link>
        </div>
      )}
      {isError && <div className="absolute inset-0 z-[600] flex items-center justify-center text-sm" style={{ color: C.muted }}>The map could not be loaded.</div>}

      {site && (
        <SitePanel site={site} links={siteLinks} nameOf={nameOf} admin={admin} wx={wx} others={(data?.sites ?? []).filter((s) => s.id !== site.id)}
          onClose={() => setPicked(null)} onDiagram={() => nav(`/topology?site=${site.id}`)} onChanged={refresh} />
      )}
    </div>
  );
}

function SitePanel({ site, links, nameOf, admin, wx, others, onClose, onDiagram, onChanged }: {
  site: GeoSite; links: GeoLink[]; nameOf: (id: number) => string; admin: boolean; wx: WeatherState; others: GeoSite[];
  onClose: () => void; onDiagram: () => void; onChanged: () => void;
}) {
  const [to, setTo] = useState(""), [label, setLabel] = useState(""), [err, setErr] = useState<string | null>(null);
  const call = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try { await fn(); onChanged(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <aside className="absolute top-20 right-3 bottom-24 z-[500] w-80 max-w-[90vw] overflow-y-auto rounded-2xl p-4 text-sm"
      style={{ background: "#0b1220f2", border: `1px solid ${C.line}`, color: C.text }}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="font-semibold text-base truncate">{site.name}</div>
          <div className="text-xs" style={{ color: C.muted }}>{KIND[site.kind]?.label ?? "Site"}{site.address ? ` · ${site.address}` : ""}</div>
        </div>
        <button onClick={onClose} aria-label="Close" style={{ color: C.muted }}>✕</button>
      </div>
      <div className="mt-2 text-xs">
        <span style={{ color: C.crit }}>{site.crit} critical</span> · <span style={{ color: C.warn }}>{site.warn} warning</span>
        {site.down > 0 && <> · <span style={{ color: C.crit }}>{site.down} device{site.down === 1 ? "" : "s"} critical</span></>}
      </div>
      <button className="mt-3 h-8 px-3 rounded-md text-xs font-medium" style={{ background: C.cyan, color: "#070b14" }} onClick={onDiagram}>
        Open in the diagram
      </button>
      <SiteWeather wx={wx} id={site.id} />

      <div className="mt-4 text-[11px] uppercase tracking-wider" style={{ color: C.muted }}>Devices ({site.devices})</div>
      <ul className="mt-1 space-y-1">
        {site.hosts.map((h) => (
          <li key={h.id}>
            <Link to={`/devices/${h.id}`} className="flex items-center gap-2 rounded-md px-2 py-1 hover:bg-white/5">
              <span style={{ color: STATE_COLOR[h.state ?? 3] }}>●</span>
              <span className="truncate flex-1">{h.hostname}</span>
              {!!h.crit && <span className="text-[10px] font-bold" style={{ color: C.crit }}>{h.crit}</span>}
              {!!h.warn && <span className="text-[10px] font-bold" style={{ color: C.warn }}>{h.warn}</span>}
            </Link>
          </li>
        ))}
      </ul>

      <div className="mt-4 text-[11px] uppercase tracking-wider" style={{ color: C.muted }}>Links to other sites ({links.length})</div>
      <ul className="mt-1 space-y-2">
        {links.map((l) => {
          const mine = l.a === site.id;
          return (
            <li key={l.key} className="rounded-lg px-2.5 py-2" style={{ background: "#070b14", border: `1px solid ${C.line}` }}>
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium truncate">{nameOf(mine ? l.b : l.a)}</span>
                {l.manual && admin && (
                  <button className="text-[11px]" style={{ color: C.crit }} onClick={() => call(() =>
                    api(`/plugins/topology/links?view=geo&key=${encodeURIComponent(l.key)}`, { method: "DELETE" }))}>Delete</button>
                )}
              </div>
              {l.manual ? <div className="text-[11px]" style={{ color: C.violet }}>{l.label || "drawn by hand"}</div> : (
                <>
                  <div className="text-[11px] font-mono">out {fmtBps(mine ? l.tx_bps : l.rx_bps)} · in {fmtBps(mine ? l.rx_bps : l.tx_bps)}</div>
                  <div className="text-[10.5px]" style={{ color: l.up === false ? C.crit : C.muted }}>
                    {l.up === false ? "a link is down · " : ""}{l.count} link{l.count === 1 ? "" : "s"}{l.util != null ? ` · busiest ${l.util.toFixed(1)}%` : ""}
                  </div>
                </>
              )}
            </li>
          );
        })}
      </ul>

      {admin && others.length > 0 && (
        <div className="mt-4 space-y-2">
          <div className="text-[11px] uppercase tracking-wider" style={{ color: C.muted }}>Draw a link to another site</div>
          <select className="input w-full" value={to} onChange={(e) => setTo(e.target.value)} aria-label="Other site">
            <option value="">Pick a site…</option>
            {others.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          <input className="input w-full" placeholder="Label, e.g. 10G dark fibre" value={label} maxLength={64} onChange={(e) => setLabel(e.target.value)} />
          <button className="btn btn-sm" disabled={!to} onClick={() => call(async () => {
            await api("/plugins/topology/links", { method: "POST", body: { view: "geo", a: site.key, b: `site:${to}`, label: label || null } });
            setTo(""); setLabel("");
          })}>Add link</button>
          <p className="text-[11px]" style={{ color: C.muted }}>For links NETsync can't see (fibre between POPs, a carrier circuit). Links between devices at different sites appear by themselves.</p>
          {err && <p className="text-xs" style={{ color: C.crit }}>{err}</p>}
        </div>
      )}
    </aside>
  );
}
