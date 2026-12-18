/** The weather on the map of sites: NASA pictures, warnings, fires, disasters, and the forecast of each site. */
import { useEffect, useRef, useState, type RefObject } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import L from "leaflet";
import { api } from "../../api";
import { C } from "./shared";

export interface WxHour { at: string; temp: number | null; humidity: number | null; wind: number; wind_from: number | null; rain: number; symbol: string }
export interface WxRisk { kind: string; level: number; text: string; start: string | null }
export interface WxSite { id: number; hours: WxHour[]; risks: WxRisk[] }
interface WxWarning { id: number; title: string; severity: string; level: number; start: string; end: string; text: string; area: number[][][][] }
interface WxEvent { kind: string; name: string; lat: number; lon: number; level: number; since: string | null; url: string | null }
interface Weather {
  on: boolean; sites?: WxSite[]; warnings?: WxWarning[]; fires?: [number, number, number][]; events?: WxEvent[];
  sources?: { name: string; ok: boolean; at: number | null }[];
}

const LEVEL = [C.muted, "#facc15", "#fb923c", "#fb7185"];
const KIND_ICON: Record<string, string> = { rain: "🌧️", snow: "❄️", wind: "💨", storm: "⛈️", warning: "⚠️", flood: "🌊", fire: "🔥", power: "⚡" };
const EVENT_ICON: Record<string, string> = { FL: "🌊", TC: "🌀", WF: "🔥" };
const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const when = (t: string | number) => new Date(t).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });

function symbolIcon(code: string): string {
  const night = code.endsWith("_night");
  if (code.includes("thunder")) return "⛈️";
  if (code.includes("snow") || code.includes("sleet")) return "🌨️";
  if (code.includes("rain")) return code.includes("showers") && !night ? "🌦️" : "🌧️";
  if (code.startsWith("fog")) return "🌫️";
  if (code.startsWith("cloudy")) return "☁️";
  if (code.startsWith("partlycloudy")) return night ? "☁️" : "⛅";
  return night ? "🌙" : "☀️";
}
/** The arrow points where the wind goes; MET Norway gives where it comes from. */
const windArrow = (from: number | null) => from == null ? ""
  : `<span style="display:inline-block;transform:rotate(${Math.round(from + 180)}deg)">↑</span>`;

// ---------------------------------------------------------------- layers

const LAYERS = [
  { key: "sites", label: "Forecast and wind at sites" },
  { key: "warnings", label: "Official warnings (Brazil)" },
  { key: "clouds", label: "Storm clouds" },
  { key: "rain", label: "Rain" },
  { key: "snow", label: "Snow cover" },
  { key: "flood", label: "Floods and cyclones" },
  { key: "fire", label: "Fires" },
] as const;
type LayerKey = (typeof LAYERS)[number]["key"];
type Shown = Record<LayerKey, boolean>;

/** NASA GIBS tiles. ``day``: a daily picture, yesterday's because today's is still being put together. */
const TILES: { layer: LayerKey; id: string; zoom: number; opacity: number; day?: boolean; bounds?: [[number, number], [number, number]] }[] = [
  { layer: "clouds", id: "GOES-East_ABI_Band13_Clean_Infrared", zoom: 6, opacity: 0.45, bounds: [[-60, -105], [60, -10]] },
  { layer: "clouds", id: "GOES-West_ABI_Band13_Clean_Infrared", zoom: 6, opacity: 0.45, bounds: [[-60, -180], [60, -105]] },
  { layer: "clouds", id: "Himawari_AHI_Band13_Clean_Infrared", zoom: 6, opacity: 0.45, bounds: [[-60, 80], [60, 180]] },
  { layer: "rain", id: "IMERG_Precipitation_Rate_30min", zoom: 6, opacity: 0.75 },
  { layer: "snow", id: "VIIRS_NOAA20_NDSI_Snow_Cover", zoom: 8, opacity: 0.7, day: true },
];
const tileUrl = (t: (typeof TILES)[number]) => {
  const time = t.day ? new Date(Date.now() - 86400_000).toISOString().slice(0, 10) : "default";
  const base = `https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/${t.id}/default/${time}/GoogleMapsCompatible_Level${t.zoom}`;
  return { tiles: `${base}/{z}/{y}/{x}.png?r=${Math.floor(Date.now() / 600_000)}`, first: `${base}/0/0/0.png` };
};

export interface WeatherState { on: boolean; loaded: boolean; data?: Weather; shown: Shown; toggle: (k: LayerKey) => void; site: (id: number) => WxSite | undefined }

export function useWeather(): WeatherState {
  const [shown, setShown] = useState<Shown>(() => {
    const start: Shown = { sites: true, warnings: true, clouds: false, rain: false, snow: false, flood: true, fire: true };
    try { return { ...start, ...JSON.parse(localStorage.getItem("netsync_topo_weather") ?? "{}") }; } catch { return start; }
  });
  const { data } = useQuery({ queryKey: ["topology-weather"], queryFn: () => api<Weather>("/plugins/topology/weather"), staleTime: 30_000,
    refetchInterval: (q) => (q.state.data?.sources?.some((s) => !s.ok) ? 60_000 : 300_000) }); // sooner while a source is late
  const toggle = (k: LayerKey) => setShown((s) => {
    const next = { ...s, [k]: !s[k] };
    localStorage.setItem("netsync_topo_weather", JSON.stringify(next));
    return next;
  });
  return { on: !!data?.on, loaded: !!data, data, shown, toggle, site: (id) => (data?.on ? data.sites?.find((s) => s.id === id) : undefined) };
}

/** Draws the weather under the sites. */
export function useWeatherLayers(map: RefObject<L.Map | null>, wx: WeatherState) {
  const group = useRef<L.LayerGroup | null>(null);
  const { on, data, shown } = wx;
  const { clouds, rain, snow, flood, fire, warnings } = shown;

  useEffect(() => {
    const m = map.current;
    if (!m || !on) return;
    if (!m.getPane("weather")) m.createPane("weather").style.zIndex = "250"; // above the streets, below lines and sites
    const pictures = L.layerGroup().addTo(m);
    const want: Partial<Shown> = { clouds, rain, snow };
    const draw = () => {
      pictures.clearLayers();
      TILES.filter((t) => want[t.layer]).forEach((t) => L.tileLayer(tileUrl(t).tiles, {
        pane: "weather", opacity: t.opacity, maxNativeZoom: t.zoom, maxZoom: 19, bounds: t.bounds,
        attribution: 'Imagery: <a href="https://earthdata.nasa.gov/gibs">NASA GIBS</a>',
      }).addTo(pictures));
    };
    draw();
    const timer = setInterval(draw, 600_000);
    return () => { clearInterval(timer); pictures.remove(); };
  }, [map, on, clouds, rain, snow]);

  useEffect(() => {
    const m = map.current;
    if (!m) return;
    group.current ??= L.layerGroup();
    const g = group.current.addTo(m);
    g.clearLayers();
    if (!on || !data) return;
    if (!m.getPane("weather")) m.createPane("weather").style.zIndex = "250";
    const credit = (text: string) => ({ pane: "weather", attribution: text });
    if (warnings) {
      for (const w of data.warnings ?? []) {
        const color = LEVEL[w.level], later = new Date(w.start).getTime() > Date.now();
        L.polygon(w.area.map((p) => p.map((ring) => ring.map(([x, y]) => [y, x] as [number, number]))), {
          ...credit('Warnings: <a href="https://avisos.inmet.gov.br">INMET</a>'), color, weight: 1, opacity: 0.7,
          fillColor: color, fillOpacity: later ? 0.04 : 0.12, dashArray: later ? "4 5" : undefined, bubblingMouseEvents: true,
        }).bindTooltip(`<b style="color:${color}">${esc(w.title)} · ${esc(w.severity)}</b><br>${when(w.start)} to ${when(w.end)}<div style="max-width:280px;white-space:normal">${esc(w.text)}</div>`,
          { sticky: true, className: "topo-tip" }).addTo(g);
      }
    }
    if (fire) {
      for (const [lat, lon, at] of data.fires ?? []) {
        L.circleMarker([lat, lon], { ...credit('Fires: <a href="https://terrabrasilis.dpi.inpe.br/queimadas/portal/">INPE</a>'),
          radius: 4, color: "#7c2d12", weight: 1, fillColor: "#f97316", fillOpacity: 0.9 })
          .bindTooltip(`Fire seen by satellite at ${when(at * 1000)}`, { className: "topo-tip" }).addTo(g);
      }
    }
    for (const e of data.events ?? []) {
      if (!(e.kind === "WF" ? fire : flood)) continue;
      const marker = L.marker([e.lat, e.lon], { attribution: 'Disasters: <a href="https://www.gdacs.org">GDACS</a>', zIndexOffset: -1000,
        icon: L.divIcon({ className: "", iconSize: [24, 24], html: `<div class="topo-wx-event" style="border-color:${LEVEL[e.level]}">${EVENT_ICON[e.kind] ?? "⚠️"}</div>` }) })
        .bindTooltip(`<b>${esc(e.name)}</b>${e.since ? `<br>since ${esc(e.since.slice(0, 10))}` : ""}${e.url ? "<br>click for the report" : ""}`, { className: "topo-tip" }).addTo(g);
      if (e.url) marker.on("click", () => window.open(e.url!, "_blank", "noopener,noreferrer"));
    }
  }, [map, on, data, warnings, fire, flood]);
}

// ---------------------------------------------------------------- at a site

/** The line under a site's name on the map, as HTML. A site whose devices are all unreachable shows even with the forecast off. */
export function siteChip(wx: WeatherState, id: number): string {
  const s = wx.site(id);
  if (!s) return "";
  const risks = wx.shown.sites ? s.risks : s.risks.filter((r) => r.kind === "power");
  const icons = [...new Set(risks.filter((r) => !r.start).map((r) => r.kind))].slice(0, 4).map((k) => KIND_ICON[k] ?? "⚠️").join("");
  const h = wx.shown.sites ? s.hours[0] : undefined;
  if (!h && !icons) return "";
  const worst = Math.max(0, ...risks.filter((r) => !r.start).map((r) => r.level));
  const now = h ? `${symbolIcon(h.symbol)} ${h.temp == null ? "" : `${Math.round(h.temp)}°`} ${windArrow(h.wind_from)}${h.wind} km/h${h.rain ? ` · ${h.rain} mm` : ""}` : "";
  return `<div class="topo-wx-chip" style="border-color:${worst ? LEVEL[worst] : C.line}">${now}${icons ? ` <b>${icons}</b>` : ""}</div>`;
}

export function SiteWeather({ wx, id }: { wx: WeatherState; id: number }) {
  const s = wx.site(id);
  if (!s) return null;
  return (
    <>
      <div className="mt-4 text-[11px] uppercase tracking-wider" style={{ color: C.muted }}>Weather</div>
      <ul className="mt-1 space-y-1 text-xs">
        {s.risks.map((r, i) => (
          <li key={i} className="rounded-lg px-2.5 py-1.5" style={{ background: "#070b14", border: `1px solid ${LEVEL[r.level]}66` }}>
            <span aria-hidden>{KIND_ICON[r.kind] ?? "⚠️"}</span> <span style={{ color: LEVEL[r.level] }}>{r.text}</span>
            {r.start && <span style={{ color: C.muted }}> · from {when(r.start)}</span>}
          </li>
        ))}
      </ul>
      {s.hours.length > 0 ? (
        <div className="mt-2 flex gap-1 overflow-x-auto pb-1">
          {s.hours.map((h) => (
            <div key={h.at} className="rounded-lg px-1.5 py-1 text-center text-[10.5px] shrink-0 w-[52px]" style={{ background: "#070b14", border: `1px solid ${C.line}` }}
              title={`${h.symbol.replace(/_/g, " ")}${h.humidity != null ? `, humidity ${Math.round(h.humidity)}%` : ""}`}>
              <div style={{ color: C.muted }}>{new Date(h.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>
              <div className="text-base leading-tight">{symbolIcon(h.symbol)}</div>
              <div className="font-semibold">{h.temp == null ? "" : `${Math.round(h.temp)}°`}</div>
              <div style={{ color: h.rain ? "#38bdf8" : C.muted }}>{h.rain} mm</div>
              <div style={{ color: C.muted }}><span className="inline-block" style={{ transform: `rotate(${(h.wind_from ?? 0) + 180}deg)` }}>↑</span>{h.wind}</div>
            </div>
          ))}
        </div>
      ) : <p className="mt-1 text-xs" style={{ color: C.muted }}>No forecast right now.</p>}
      <p className="text-[10.5px]" style={{ color: C.muted }}>Wind in km/h. Forecast: MET Norway.</p>
    </>
  );
}

// ---------------------------------------------------------------- the button and its menu

const LEGEND: Partial<Record<LayerKey, string>> = {
  clouds: "Cloud tops by infrared: coloured means tall, cold storm clouds", rain: "Measured by satellite, green light to red heavy",
  snow: "Yesterday's picture", flood: "Current events worldwide, from GDACS",
  fire: "Spots seen in the last 3 hours in South America; large fires worldwide",
};

/** How old the newest picture of a NASA layer is. */
function Age({ layer }: { layer: LayerKey }) {
  const t = TILES.find((x) => x.layer === layer && !x.day);
  const { data } = useQuery({
    queryKey: ["topology-weather-age", layer], enabled: !!t, staleTime: 300_000, refetchInterval: 600_000, retry: false,
    queryFn: async () => (await fetch(tileUrl(t!).first)).headers.get("layer-time-actual"),
  });
  if (!data) return null;
  const min = Math.round((Date.now() - new Date(data).getTime()) / 60_000);
  return <span className="ml-auto whitespace-nowrap" style={{ color: min > 120 ? C.warn : C.muted }}>{min < 90 ? `${min} min ago` : `${Math.round(min / 60)} h ago`}</span>;
}

export function WeatherMenu({ wx, admin }: { wx: WeatherState; admin: boolean }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false), [err, setErr] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const turn = async (on: boolean) => {
    setBusy(true); setErr(null);
    try {
      await api("/plugins/topology/weather", { method: "PUT", body: { on } });
      await qc.invalidateQueries({ queryKey: ["topology-weather"] });
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    setBusy(false);
  };
  if (!wx.loaded || (!wx.on && !admin)) return null;
  const failed = (wx.data?.sources ?? []).filter((s) => !s.ok);
  return (
    <div className="relative">
      <button className="h-8 px-2.5 rounded-md text-xs font-medium" aria-expanded={open} onClick={() => setOpen(!open)}
        style={{ background: wx.on ? "#0e3a4a" : "#111a2e", border: `1px solid ${wx.on ? C.cyan : C.line}` }}>Weather ▾</button>
      {open && (
        <div className="absolute top-10 left-0 w-80 max-w-[80vw] rounded-xl p-3 text-xs space-y-2" style={{ background: "#0b1220f5", border: `1px solid ${C.line}` }}>
          {!wx.on ? (
            <>
              <p>Forecast, wind, rain, snow, floods, fires and official warnings around your sites.</p>
              <p style={{ color: C.muted }}>
                The position of each site, rounded to about 1 km, is sent to <a className="underline" href="https://api.met.no/doc/TermsOfService" target="_blank" rel="noreferrer">MET Norway</a> for
                its forecast; by turning it on you accept its terms. Pictures are loaded by your browser from NASA.
              </p>
              <button className="h-8 px-3 rounded-md font-medium" disabled={busy} style={{ background: C.cyan, color: "#070b14" }} onClick={() => turn(true)}>{busy ? "Loading…" : "Turn on weather"}</button>
            </>
          ) : (
            <>
              {LAYERS.map((l) => (
                <label key={l.key} className="block cursor-pointer">
                  <span className="flex items-center gap-2">
                    <input type="checkbox" checked={wx.shown[l.key]} onChange={() => wx.toggle(l.key)} />{l.label}
                    {wx.shown[l.key] && <Age layer={l.key} />}
                  </span>
                  {wx.shown[l.key] && LEGEND[l.key] && <span className="block pl-5 text-[10.5px]" style={{ color: C.muted }}>{LEGEND[l.key]}</span>}
                </label>
              ))}
              {failed.length > 0 && <p style={{ color: C.warn }}>Not answering right now: {failed.map((s) => s.name).join(", ")}. NETsync keeps trying.</p>}
              {admin && <button className="underline" disabled={busy} style={{ color: C.muted }} onClick={() => turn(false)}>Turn off weather for everyone</button>}
            </>
          )}
          {err && <p style={{ color: C.crit }}>{err}</p>}
        </div>
      )}
    </div>
  );
}
