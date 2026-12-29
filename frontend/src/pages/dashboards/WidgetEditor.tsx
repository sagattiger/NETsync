import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, logoSrc, RingItem, Widget, WidgetType, widgetCols } from "../../api";
import { Icon } from "../../components/Icon";
import { Modal, Segmented } from "../../components/ui";
import { Preset, usePresets } from "../../presets";
import { CHART_STYLES } from "../../lib/chartTheme";
import { autoTitle, useComponents, useDevices, useProbes } from "./WidgetView";
import { REGIONS } from "../../components/WorldMap";
import { MAP_STYLES, type MapStyle } from "../../lib/mapTheme";

const TYPES: [WidgetType, string, string][] = [
  ["graph", "Graph", "Interface traffic, CPU, latency, probes…"],
  ["device", "Device", "Status card with service counts"],
  ["services", "Services", "All services of a device"],
  ["problems", "Problems", "Open problems, one device or all"],
  ["uptime", "Uptime", "Heartbeat bar + uptime % of a probe"],
  ["kpi", "KPI", "Big number with a sparkline"],
  ["gauge", "Gauge", "Arc gauge with warn / crit thresholds"],
  ["rings", "Rings", "1–4 percentages side by side"],
  ["donut", "Donut", "Services or problems by state"],
  ["bars", "Top bars", "Top interfaces or probes by value"],
  ["crowdsec", "CrowdSec", "Blocked attackers: total, new bans per day, top reasons"],
  ["ddos", "DDoS protection", "Attacks mitigated and addresses blocked on MikroTik, all time, with countries"],
  ["wan", "WAN links", "Your internet links: which is in use, traffic, latency and loss"],
  ["security", "Security", "Weak services, signs of abuse and open ports, from the port scan"],
  ["map", "World map", "Devices and sites on a map, by state"],
  ["hero", "Welcome", "Greeting, search and shortcuts"],
  ["strip", "Shortcuts strip", "Syslog, API, AI, plugins, GitHub"],
  ["glance", "At a glance", "Devices, services and problems in numbers"],
  ["dashboards", "Dashboards list", "Your dashboards"],
  ["pinned", "Pinned events", "Events pinned by your team"],
  ["insights", "AI insights", "AI analyses, open problems, devices"],
  ["problem_counts", "Problem counters", "Active, unhandled, critical, new and resolved (24h)"],
];
/** Widgets that need no device, metric or probe. */
const STANDALONE = new Set(["crowdsec", "ddos", "wan", "security", "map", "hero", "strip", "glance", "dashboards", "pinned", "insights", "problem_counts"]);

/** Presets a widget type can read. */
function presetFilter(type: WidgetType): (p: Preset) => boolean {
  if (type === "rings") return (p) => p.unit === "pct";
  if (type === "bars") return (p) => !!p.kind || p.source === "probe";
  return () => true;
}

const numOrNull = (v: string) => (v.trim() === "" || Number.isNaN(+v) ? null : +v);

/** One ring: metric, device/component or probe, label, colour. */
function RingRow({ it, onChange, onRemove }: { it: RingItem; onChange: (patch: Partial<RingItem>) => void; onRemove: () => void }) {
  const { presets, byId } = usePresets();
  const devices = useDevices();
  const probes = useProbes();
  const preset = byId(it.preset);
  const isProbe = preset?.source === "probe";
  const components = useComponents(isProbe ? null : it.device_id ?? null, preset?.kind);
  return (
    <div className="rounded-xl border border-line p-3 space-y-2">
      <div className="flex gap-2">
        <select className="input flex-1 min-w-0" value={it.preset} onChange={(e) => onChange({ preset: e.target.value, component_id: null, probe_id: null })}>
          {presets.filter((p) => p.unit === "pct").map((p) => <option key={p.id} value={p.id}>{p.group} · {p.label}</option>)}
        </select>
        <button className="btn btn-ghost px-2 text-muted hover:text-crit" onClick={onRemove} title="Remove ring"><Icon name="trash" className="w-3.5 h-3.5" /></button>
      </div>
      <div className="grid sm:grid-cols-2 gap-2">
        {isProbe ? (
          <select className="input w-full" value={it.probe_id ?? ""} onChange={(e) => onChange({ probe_id: e.target.value ? +e.target.value : null, device_id: null })}>
            <option value="">Choose a probe…</option>
            {probes.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        ) : (
          <select className="input w-full" value={it.device_id ?? ""} onChange={(e) => onChange({ device_id: e.target.value ? +e.target.value : null, component_id: null })}>
            <option value="">Choose a device…</option>
            {devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
          </select>
        )}
        {!isProbe && preset?.kind ? (
          <select className="input w-full" value={it.component_id ?? ""} disabled={!it.device_id} onChange={(e) => onChange({ component_id: e.target.value ? +e.target.value : null })}>
            <option value="">{it.device_id ? "Choose…" : "Pick a device first"}</option>
            {components.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        ) : <div className="hidden sm:block" />}
      </div>
      <div className="flex gap-2">
        <input className="input flex-1 min-w-0" maxLength={24} value={it.label ?? ""} onChange={(e) => onChange({ label: e.target.value || null })} placeholder="Label (e.g. pve001)" />
        <input type="color" className="w-9 h-9 rounded-md border border-line bg-transparent cursor-pointer shrink-0" value={(it.color ?? "#2DD4BF").toLowerCase()}
          onChange={(e) => onChange({ color: e.target.value.toUpperCase() })} title={it.color ?? "Theme colour"} />
      </div>
    </div>
  );
}

const COLS: [string, string][] = [["3", "¼"], ["4", "⅓"], ["6", "½"], ["8", "⅔"], ["12", "Full"]];
// Used to fill earlier series when only a later one gets a custom colour.
const DEFAULT_COLORS = ["#00ABFA", "#F58A07", "#5B8DEF", "#F5A524", "#3DD68C", "#A78BFA"];
const HEX = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
const full = (hex: string) => (hex.length === 4 ? `#${hex[1]}${hex[1]}${hex[2]}${hex[2]}${hex[3]}${hex[3]}` : hex);

export const newWidgetId = () => Math.random().toString(36).slice(2, 10);

interface IconHit { slug: string; name: string; logo: string; src: string; formats: string[] }

export function LogoPicker({ value, onChange }: { value: string | null | undefined; onChange: (v: string | null) => void }) {
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [url, setUrl] = useState(value && !value.startsWith("di:") ? value : "");
  useEffect(() => { const t = setTimeout(() => setDebounced(q.trim()), 250); return () => clearTimeout(t); }, [q]);
  const { data = [], isFetching, error } = useQuery({
    queryKey: ["icons", debounced],
    queryFn: () => api<IconHit[]>(`/icons?q=${encodeURIComponent(debounced)}&limit=30`),
    enabled: debounced.length > 0,
    staleTime: Infinity,
  });
  const src = logoSrc(value);
  const urlOk = !url || /^https:\/\/[^\s"'<>`\\]+$/.test(url);

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-3">
        <div className="w-10 h-10 rounded-lg border border-line bg-inset flex items-center justify-center shrink-0">
          {src ? <img src={src} alt="" className="w-7 h-7 object-contain" referrerPolicy="no-referrer" /> : <Icon name="globe" className="w-4 h-4 text-muted" />}
        </div>
        <div className="flex-1 min-w-0 text-xs text-muted truncate">{value ? value.replace(/^di:/, "Dashboard Icons: ") : "No logo"}</div>
        {value && <button className="btn btn-ghost px-2 py-1 text-xs" onClick={() => { onChange(null); setUrl(""); }}>Remove</button>}
      </div>
      <input className="input w-full" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search Dashboard Icons (google, cloudflare, proxmox…)" />
      {debounced && (
        <div className="max-h-40 overflow-y-auto rounded-lg border border-line p-1.5 grid grid-cols-6 sm:grid-cols-8 gap-1">
          {error ? <div className="col-span-full text-xs text-crit p-2">{(error as Error).message}</div>
            : !data.length ? <div className="col-span-full text-xs text-muted p-2">{isFetching ? "Searching…" : "No icons found"}</div>
            : data.map((i) => (
              <button key={i.slug} title={i.name} onClick={() => { onChange(i.logo); setUrl(""); }}
                className={`aspect-square rounded-md flex items-center justify-center hover:bg-inset ${value === i.logo ? "ring-2 ring-accent" : ""}`}>
                <img src={i.src} alt={i.name} className="w-7 h-7 object-contain" loading="lazy" referrerPolicy="no-referrer" />
              </button>
            ))}
        </div>
      )}
      <div className="flex gap-2">
        <input className="input flex-1 min-w-0" value={url} onChange={(e) => setUrl(e.target.value.trim())} placeholder="…or paste an https:// image URL" />
        <button className="btn" disabled={!url || !urlOk} onClick={() => onChange(url)}>Use URL</button>
      </div>
      {!urlOk && <div className="text-xs text-crit">Only https:// image URLs are allowed.</div>}
    </div>
  );
}

export default function WidgetEditor({ initial, isPublic, onSave, onClose }: {
  initial?: Widget; isPublic?: boolean; onSave: (w: Widget) => void; onClose: () => void;
}) {
  const devices = useDevices();
  const probes = useProbes();
  const [w, setW] = useState<Widget>(initial ?? {
    id: newWidgetId(), type: "graph", title: "", size: "m", device_id: null, component_id: null, preset: "port_traffic",
  });
  const [showLook, setShowLook] = useState(!!(initial && (initial.logo || initial.colors || initial.labels || initial.compact || initial.cols || initial.height)));
  const { presets, byId: presetById, groups } = usePresets();
  const preset = presetById(w.preset);
  const uptimeKpi = w.type === "kpi" && w.stat === "uptime";
  const usesPreset = (w.type === "graph" || w.type === "kpi" || w.type === "gauge" || w.type === "bars") && !uptimeKpi;
  const probeBars = w.type === "bars" && preset?.source === "probe";
  const isProbe = ((w.type === "graph" || w.type === "kpi" || w.type === "gauge") && preset?.source === "probe") || w.type === "uptime" || uptimeKpi;
  const withComponent = w.type === "graph" || w.type === "kpi" || w.type === "gauge";
  const components = useComponents(isProbe || probeBars ? null : w.device_id, withComponent ? preset?.kind : undefined);
  const set = (patch: Partial<Widget>) => setW((p) => ({ ...p, ...patch }));
  const allowed = presetFilter(w.type);
  function setType(type: WidgetType) {
    const ok = presetFilter(type);
    const keep = preset && ok(preset);
    const first = presets.find(ok);
    set({ type, ...(keep ? {} : { preset: first?.id ?? null, component_id: null }),
      ...(type === "rings" && !(w.items ?? []).length ? { items: [{ preset: presets.find(ok)?.id ?? "cpu" }] } : {}) });
  }

  const needsDevice = !["problems", "donut", "rings"].includes(w.type) && !STANDALONE.has(w.type) && !isProbe && !probeBars;
  const needsComponent = withComponent && !isProbe && !!preset?.kind;
  const series = w.type === "graph" && preset ? preset.metrics.map((m) => m.label ?? m.name) : [];
  const metricKeys = (w.type === "kpi" || w.type === "gauge" || w.type === "bars") && !uptimeKpi && preset ? preset.metrics.map((m) => m.label ?? m.name) : [];
  const ringsOk = w.type !== "rings" || ((w.items ?? []).length > 0 && (w.items ?? []).every((it) => {
    const p = presetById(it.preset);
    return p && (p.source === "probe" ? it.probe_id : it.device_id && (!p.kind || it.component_id));
  }));
  const gaugeOk = w.type !== "gauge" || (w.max ?? 100) > (w.min ?? 0);
  const valid = (!needsDevice || w.device_id) && (!usesPreset || preset) && (!needsComponent || w.component_id)
    && (!isProbe || w.probe_id) && (!probeBars || (w.probe_ids ?? []).length > 0) && ringsOk && gaugeOk
    && (w.type !== "bars" || !preset || preset.source === "probe" || !!preset.kind)
    && (w.colors ?? []).every((c) => HEX.test(c));

  function setColor(i: number, hex: string) {
    const cs = [...(w.colors ?? [])];
    while (cs.length < i) cs.push(DEFAULT_COLORS[cs.length % DEFAULT_COLORS.length]);
    cs[i] = hex.toUpperCase();
    set({ colors: cs });
  }
  function setLabel(key: string, label: string) {
    const ls = { ...(w.labels ?? {}), [key]: label.slice(0, 16) };
    if (!label.trim()) delete ls[key];
    set({ labels: Object.keys(ls).length ? ls : null });
  }

  function save() {
    const out: Widget = { ...w };
    if (isProbe) { out.device_id = null; out.component_id = null; } else out.probe_id = null;
    if (w.type !== "graph") { out.labels = null; out.style = null; }
    if (w.type !== "graph" && w.type !== "uptime" && w.type !== "kpi") { out.colors = null; }
    if (w.type !== "graph" && w.type !== "uptime" && w.type !== "crowdsec" && w.type !== "ddos" && w.type !== "wan" && w.type !== "security") { out.compact = null; }
    if (w.type === "uptime" || uptimeKpi || ["rings", "donut", "problems", "services", "device"].includes(w.type) || STANDALONE.has(w.type)) out.preset = null;
    if (STANDALONE.has(w.type)) { out.device_id = null; out.component_id = null; out.probe_id = null; }
    if (w.type !== "map") { out.center = null; out.zoom = null; out.map_style = null; out.hide_sites = null; }
    if (w.type !== "kpi") { out.stat = null; out.window = null; out.caption = null; }
    if (!["kpi", "gauge", "bars"].includes(w.type) || uptimeKpi) out.metric = null;
    if (w.type !== "gauge") { out.min = null; out.max = null; out.warn = null; out.crit = null; }
    if (w.type !== "rings") out.items = null;
    else { out.device_id = null; out.component_id = null; out.probe_id = null; }
    if (w.type !== "donut") out.count = null;
    if (w.type !== "crowdsec") out.crowdsec_ids = null;
    if (w.type !== "bars") { if (w.type !== "crowdsec" && w.type !== "ddos" && w.type !== "security") out.limit = null; out.probe_ids = null; }
    else { out.component_id = null; if (probeBars) { out.device_id = null; out.probe_id = null; } else out.probe_ids = null; }
    if (w.type === "kpi" && out.colors) out.colors = out.colors.slice(0, 1);
    if (out.labels) out.labels = Object.fromEntries(Object.entries(out.labels).filter(([k, v]) => series.includes(k) && v.trim()));
    if (out.colors) out.colors = out.colors.slice(0, Math.max(series.length, 1));
    onSave(out);
  }

  return (
    <Modal title={initial ? "Edit widget" : "Add widget"} onClose={onClose}>
      <div className="space-y-5">
        <div className="grid grid-cols-2 gap-2">
          {TYPES.map(([t, label, hint]) => (
            <button key={t} onClick={() => setType(t)}
              className={`text-left p-3 rounded-xl border transition-colors ${w.type === t ? "border-accent bg-accent/5" : "border-edge hover:bg-inset"}`}>
              <div className="text-sm font-medium text-strong">{label}</div>
              <div className="text-xxs text-muted mt-0.5">{hint}</div>
            </button>
          ))}
        </div>

        {w.type === "kpi" && (
          <div>
            <label className="label">Value</label>
            <Segmented value={w.stat ?? "last"} onChange={(stat) => set({ stat: stat === "last" ? null : stat })}
              options={[["last", "Latest value of a metric"], ["uptime", "Probe uptime %"]]} />
          </div>
        )}

        {usesPreset && (
          <div>
            <label className="label">{w.type === "graph" ? "Graph" : w.type === "bars" ? "Rank by" : "Metric"}</label>
            <select className="input w-full" value={w.preset ?? ""} onChange={(e) => set({ preset: e.target.value, component_id: null, labels: null, colors: null, metric: null, probe_ids: null })}>
              {groups.map((g) => {
                const list = presets.filter((p) => p.group === g && allowed(p));
                return list.length ? (
                  <optgroup key={g} label={g}>
                    {list.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
                  </optgroup>
                ) : null;
              })}
            </select>
            {w.type === "bars" && preset && !probeBars && <div className="text-xs text-muted mt-1">Every {preset.kind === "port" ? "interface" : preset.kind} of the device, highest value first.</div>}
          </div>
        )}

        {metricKeys.length > 1 && (
          <div>
            <label className="label">Series</label>
            <Segmented value={w.metric ?? metricKeys[0]} onChange={(metric) => set({ metric: metric === metricKeys[0] ? null : metric })}
              options={metricKeys.map((k) => [k, k] as [string, string])} />
          </div>
        )}

        {STANDALONE.has(w.type) ? null : w.type === "rings" ? (
          <div className="space-y-2">
            <label className="label">Rings (percentages)</label>
            {(w.items ?? []).map((it, i) => (
              <RingRow key={i} it={it}
                onChange={(patch) => set({ items: (w.items ?? []).map((x, j) => (j === i ? { ...x, ...patch } : x)) })}
                onRemove={() => set({ items: (w.items ?? []).filter((_, j) => j !== i) })} />
            ))}
            {(w.items ?? []).length < 4 && (
              <button className="btn w-full" onClick={() => set({ items: [...(w.items ?? []), { preset: presets.find(allowed)?.id ?? "cpu" }] })}>
                <Icon name="plus" className="w-3.5 h-3.5" /> Add ring
              </button>
            )}
          </div>
        ) : probeBars ? (
          <div>
            <label className="label">Probes (up to 10)</label>
            <div className="max-h-48 overflow-y-auto rounded-lg border border-line p-1.5 space-y-0.5">
              {!probes.length && <div className="text-xs text-muted p-2">No probes yet: add one on the Probes page</div>}
              {probes.map((p) => {
                const on = (w.probe_ids ?? []).includes(p.id);
                return (
                  <label key={p.id} className="flex items-center gap-2 px-2 py-1 rounded-md hover:bg-inset text-sm cursor-pointer">
                    <input type="checkbox" checked={on} disabled={!on && (w.probe_ids ?? []).length >= 10}
                      onChange={() => set({ probe_ids: on ? (w.probe_ids ?? []).filter((x) => x !== p.id) : [...(w.probe_ids ?? []), p.id] })} />
                    <span className="truncate">{p.name}</span><span className="text-xxs text-muted truncate">{p.target}</span>
                  </label>
                );
              })}
            </div>
          </div>
        ) : isProbe ? (
          <div>
            <label className="label">Probe</label>
            <select className="input w-full" value={w.probe_id ?? ""} onChange={(e) => set({ probe_id: e.target.value ? +e.target.value : null })}>
              <option value="">{probes.length ? "Choose a probe…" : "No probes yet: add one on the Probes page"}</option>
              {probes.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.target})</option>)}
            </select>
          </div>
        ) : (
          <div>
            <label className="label">Device {w.type === "problems" && "(leave empty for all devices)"}{w.type === "donut" && "(leave empty for the whole dashboard)"}</label>
            <select className="input w-full" value={w.device_id ?? ""} onChange={(e) => set({ device_id: e.target.value ? +e.target.value : null, component_id: null })}>
              <option value="">{w.type === "problems" ? "All devices" : w.type === "donut" ? "All devices on this dashboard" : "Choose a device…"}</option>
              {devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
            </select>
          </div>
        )}

        {needsComponent && (
          <div>
            <label className="label">{preset?.kind === "port" ? "Interface" : preset?.kind === "storage" ? "Filesystem" : "Component"}</label>
            <select className="input w-full" value={w.component_id ?? ""} disabled={!w.device_id}
              onChange={(e) => set({ component_id: e.target.value ? +e.target.value : null })}>
              <option value="">{w.device_id ? "Choose…" : "Pick a device first"}</option>
              {components.map((c) => <option key={c.id} value={c.id}>{c.name}{c.descr ? ` — ${c.descr}` : ""}</option>)}
            </select>
          </div>
        )}

        {uptimeKpi && (
          <div>
            <label className="label">Uptime over</label>
            <Segmented value={w.window ?? "30d"} onChange={(window) => set({ window: window === "30d" ? null : window })}
              options={[["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"]]} />
          </div>
        )}

        {w.type === "kpi" && (
          <div>
            <label className="label">Caption (optional)</label>
            <input className="input w-full" maxLength={64} value={w.caption ?? ""} onChange={(e) => set({ caption: e.target.value || null })}
              placeholder={uptimeKpi ? "e.g. last 30 days" : preset?.label ?? "e.g. transferred today"} />
          </div>
        )}

        {w.type === "gauge" && (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {([["min", "Min", "0"], ["max", "Max", "100"], ["warn", "Warn at", "e.g. 80"], ["crit", "Critical at", "e.g. 90"]] as const).map(([k, label, ph]) => (
              <div key={k}>
                <label className="label">{label}</label>
                <input className="input w-full" inputMode="decimal" value={w[k] ?? ""} placeholder={ph}
                  onChange={(e) => set({ [k]: numOrNull(e.target.value) } as Partial<Widget>)} />
              </div>
            ))}
            <div className="col-span-full text-xs text-muted -mt-1">
              {gaugeOk ? "Turns amber and red past the thresholds. Set warn above crit when lower is worse (e.g. uptime)." : <span className="text-crit">Max must be greater than min.</span>}
            </div>
          </div>
        )}

        {w.type === "donut" && (
          <div>
            <label className="label">Count</label>
            <Segmented value={w.count ?? "services"} onChange={(count) => set({ count: count === "services" ? null : count })}
              options={[["services", "Services by state"], ["problems", "Open problems"]]} />
          </div>
        )}

        {w.type === "crowdsec" && <CrowdSecOptions w={w} set={set} />}

        {w.type === "wan" && (
          <div className="space-y-2">
            <label className="flex items-center gap-2.5 cursor-pointer select-none text-sm text-fg">
              <input type="checkbox" checked={!!w.compact} onChange={(e) => set({ compact: e.target.checked || null })} />
              Compact: only state and traffic
            </label>
            <div className="text-xs text-muted">The links are set up on the WAN links page. Only your team sees this widget:
              customers and public pages don't.</div>
          </div>
        )}

        {w.type === "security" && (
          <div className="space-y-3">
            <div>
              <label className="label">Findings listed</label>
              <Segmented value={String(w.limit ?? 5)} onChange={(n) => set({ limit: n === "5" ? null : +n })}
                options={[["3", "3"], ["5", "5"], ["8", "8"], ["10", "10"]]} />
            </div>
            <label className="flex items-center gap-2.5 cursor-pointer select-none text-sm text-fg">
              <input type="checkbox" checked={!!w.compact} onChange={(e) => set({ compact: e.target.checked || null })} />
              Compact: only the numbers
            </label>
            <div className="text-xs text-muted">Only admins see this widget's content. Public pages leave it out.</div>
          </div>
        )}

        {w.type === "ddos" && (
          <div>
            <label className="label">Latest blocked addresses listed</label>
            <Segmented value={String(w.limit ?? 5)} onChange={(n) => set({ limit: n === "5" ? null : +n })}
              options={[["3", "3"], ["5", "5"], ["8", "8"], ["10", "10"]]} />
            <div className="text-xs text-muted mt-1">Only admins and operators see whole addresses. Everybody else, and public
              pages, see 203.0.113.x and only the domain of the name.</div>
          </div>
        )}

        {w.type === "bars" && (
          <div>
            <label className="label">Show the top</label>
            <Segmented value={String(w.limit ?? 5)} onChange={(n) => set({ limit: n === "5" ? null : +n })}
              options={[["3", "3"], ["5", "5"], ["8", "8"], ["10", "10"]]} />
          </div>
        )}

        {isPublic && (
          <div>
            <label className="label">Public title (shown on the website)</label>
            <input className="input w-full" maxLength={128} value={w.public_title ?? ""}
              onChange={(e) => set({ public_title: e.target.value || null })} placeholder={isProbe ? "e.g. Ping to Google" : "e.g. Core router · Uplink 1"} />
            <div className="text-xs text-muted mt-1">Leave empty to show a generic title (graph name, without the hostname{isProbe ? " or probe target" : ""}).</div>
          </div>
        )}

        {w.type === "map" && (
          <div className="grid sm:grid-cols-2 gap-4">
            <div>
              <label className="label">Area</label>
              <select className="input w-full" value={Object.entries(REGIONS).find(([, r]) => r.center[0] === w.center?.[0] && r.center[1] === w.center?.[1])?.[0] ?? (w.center ? "custom" : "world")}
                onChange={(e) => { const r = REGIONS[e.target.value]; if (r) set({ center: e.target.value === "world" ? null : r.center, zoom: e.target.value === "world" ? null : r.zoom }); }}>
                {Object.entries(REGIONS).map(([k, r]) => <option key={k} value={k}>{r.label}</option>)}
                {w.center && !Object.values(REGIONS).some((r) => r.center[0] === w.center?.[0] && r.center[1] === w.center?.[1]) && <option value="custom">Custom</option>}
              </select>
              <div className="text-xs text-muted mt-1">You can still zoom and drag the map.</div>
            </div>
            <div>
              <label className="label">Colours</label>
              <select className="input w-full" value={w.map_style ?? "auto"} onChange={(e) => set({ map_style: e.target.value === "auto" ? null : e.target.value as MapStyle })}>
                {MAP_STYLES.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
              </select>
              <div className="text-xs text-muted mt-1">Chart colours follows your palette in Settings → Charts.</div>
            </div>
            <label className="flex items-center gap-2 text-sm cursor-pointer select-none">
              <input type="checkbox" className="accent-accent" checked={!w.hide_sites} onChange={(e) => set({ hide_sites: e.target.checked ? null : true })} />
              Show sites and data centers
            </label>
          </div>
        )}

        <div className="grid sm:grid-cols-[1fr_auto] gap-4">
          <div>
            <label className="label">Title (optional)</label>
            <input className="input w-full" value={w.title} onChange={(e) => set({ title: e.target.value })}
              placeholder={autoTitle(w, devices, components, presetById, probes)} />
          </div>
          <div>
            <label className="label">Width</label>
            <Segmented value={String(widgetCols(w))} options={COLS}
              onChange={(c) => { const cols = +c as Widget["cols"] & number; set({ cols, size: cols <= 4 ? "s" : cols >= 12 ? "l" : "m" }); }} />
          </div>
        </div>

        <div className="border-t border-line pt-4">
          <button className="flex items-center gap-2 text-sm font-medium text-strong" onClick={() => setShowLook((v) => !v)}>
            <Icon name="chevron" className={`w-3.5 h-3.5 transition-transform ${showLook ? "rotate-90" : ""}`} /> Appearance
            <span className="text-xs font-normal text-muted">logo, colours, labels, height</span>
          </button>
          {showLook && (
            <div className="space-y-5 mt-4">
              <div>
                <label className="label">Logo</label>
                <LogoPicker value={w.logo} onChange={(logo) => set({ logo })} />
              </div>

              {w.type === "graph" && series.length > 0 && (
                <div>
                  <div className="flex items-center justify-between">
                    <label className="label">Series</label>
                    {(w.colors || w.labels) && <button className="text-xs text-muted hover:text-strong" onClick={() => set({ colors: null, labels: null })}>Reset colours &amp; labels</button>}
                  </div>
                  <div className="space-y-2">
                    {series.slice(0, 6).map((key, i) => (
                      <div key={key} className="flex items-center gap-2">
                        <input type="color" className="w-9 h-9 rounded-md border border-line bg-transparent cursor-pointer shrink-0"
                          value={full(w.colors?.[i] ?? DEFAULT_COLORS[i % DEFAULT_COLORS.length]).toLowerCase()}
                          onChange={(e) => setColor(i, e.target.value)} title={w.colors?.[i] ? w.colors[i] : "Theme colour"} />
                        <input className="input flex-1 min-w-0" maxLength={16} value={w.labels?.[key] ?? ""}
                          onChange={(e) => setLabel(key, e.target.value)}
                          placeholder={isProbe && series.length === 1 ? probes.find((p) => p.id === w.probe_id)?.name ?? key : key} />
                        <span className="text-xxs text-muted w-16 truncate">{w.colors?.[i] ? w.colors[i] : "default"}</span>
                      </div>
                    ))}
                  </div>
                  <div className="text-xs text-muted mt-1">Short labels (max 16 characters), e.g. Rx / Tx.</div>
                </div>
              )}

              <div className="grid sm:grid-cols-2 gap-4">
                <div>
                  <label className="label">Height</label>
                  <Segmented value={w.height ?? "normal"} onChange={(height) => set({ height: height === "normal" ? null : height, h: null })}
                    options={[["compact", "Compact"], ["normal", "Normal"], ["tall", "Tall"], ...(w.type === "map" ? [["xl", "Extra tall"] as [string, string]] : [])] as any} />
                </div>
                {w.type === "graph" && (
                  <div>
                    <label className="label">Style</label>
                    <Segmented value={w.style ?? (preset?.area === false ? "line" : "area")}
                      onChange={(style) => set({ style: style === (preset?.area === false ? "line" : "area") ? null : style })}
                      options={CHART_STYLES} />
                  </div>
                )}
                {w.type === "graph" && (
                  <label className="flex items-start gap-2.5 cursor-pointer select-none sm:pt-6">
                    <input type="checkbox" className="mt-0.5" checked={!!w.compact} onChange={(e) => set({ compact: e.target.checked || null })} />
                    <span className="text-sm text-fg">Compact<span className="block text-xs text-muted">Logo, title, current value and a small chart only</span></span>
                  </label>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
      <div className="mt-6 flex justify-end gap-2">
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn btn-primary" disabled={!valid} onClick={save}>{initial ? "Update" : "Add widget"}</button>
      </div>
    </Modal>
  );
}

/** CrowdSec widget: which sources (none ticked = every enabled one) and how many reasons to list. */
function CrowdSecOptions({ w, set }: { w: Widget; set: (p: Partial<Widget>) => void }) {
  const { data } = useQuery({ queryKey: ["crowdsec", "overview"], queryFn: () => api<{ sources: { id: number; name: string }[] }>("/plugins/crowdsec/overview") });
  const ids = w.crowdsec_ids ?? [];
  const toggle = (id: number) => {
    const next = ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
    set({ crowdsec_ids: next.length ? next : null });
  };
  return (
    <div className="space-y-4">
      <div>
        <label className="label">Sources</label>
        {!data?.sources.length ? <div className="text-xs text-muted">No CrowdSec source yet: add one on the CrowdSec page.</div> : (
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {data.sources.map((s) => (
              <label key={s.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={ids.includes(s.id)} onChange={() => toggle(s.id)} />{s.name}
              </label>
            ))}
          </div>
        )}
        <div className="text-xs text-muted mt-1">None ticked: every enabled source, added up. Public pages never show source names or addresses.</div>
      </div>
      <div>
        <label className="label">Top reasons</label>
        <Segmented value={String(w.limit ?? 5)} onChange={(n) => set({ limit: n === "5" ? null : +n })}
          options={[["3", "3"], ["5", "5"], ["8", "8"], ["10", "10"]]} />
      </div>
    </div>
  );
}
