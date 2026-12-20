/** Reverse proxies (Zoraxy, Traefik): sites and their backends, requests, errors, response times and certificates,
 * next to the TCP retransmissions of the server each proxy runs on. Admins add and edit them; passwords are write-only. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, Device, fmtAgo, fmtDateTime, prefs } from "../api";
import { Page, PageHeader } from "../components/Layout";
import { Card, Empty, hideMd, hideSm, Modal, Segmented, StateBadge, StateDot, Tile } from "../components/ui";
import PluginSettingsModal from "../components/PluginSettingsModal";
import { usePresets } from "../presets";
import { PresetCard, PresetGrid, useMetricNames } from "./device/charts";
import { useMe } from "./probes/shared";
import { blockAddress, Blocking, BlockingCard, useBlocking } from "./ProxyBlocking";

type Kind = "zoraxy" | "traefik";
interface Backend { target: string | null; up: boolean | null; code: number | null; ms: number | null }
interface Site {
  key: string; name: string; hosts: string[]; enabled: boolean; backends: Backend[]; state: "up" | "part" | "down" | null;
  px_requests: number | null; px_server_err: number | null; px_error_pct: number | null; px_latency_ms: number | null;
}
interface Origin { ip: string; requests: number; bot: boolean; public: boolean; country: string | null; name: string | null }
interface Origins { addresses: number; requests: number; ips: Origin[]; countries: { code: string | null; requests: number }[] }
interface Attack {
  limit: number | null; normal: number | null; learned: boolean; hours: number; visitors: number | null;
  episode: { since: number; level: string; kind: string; rps: number; peak: number; visitors: number; site: string | null; text: string;
    ips: { ip: string; rps: number; country: string | null; name: string | null; public: boolean }[] } | null;
  recent: { since: number; end: number; peak: number; level: string; kind: string; site: string | null; visitors: number }[];
}
interface Source {
  id: number; kind: Kind; name: string; enabled: boolean; device_id: number; host_device: { id: number; hostname: string } | null;
  url?: string; metrics_url?: string | null; verify_tls?: boolean; username?: string; has_password?: boolean;
  last_run: string | null; last_ok: string | null; last_ms: number | null; last_error: string | null;
  view: { version: string | null; sites: Site[]; notes: string[]; certs: { name: string; days: number }[];
    config_errors: string[]; now: Record<string, number>; origins?: Origins | null } | null;
  attack: Attack | null;
  services: { id: number; name: string; check: string; state: string; output: string | null }[];
}

const STATE_NUM: Record<string, number> = { OK: 0, WARN: 1, CRIT: 2, UNKNOWN: 3 };
const SITE_STATE = { up: 0, part: 1, down: 2 } as const;
const LABEL: Record<Kind, string> = { zoraxy: "Zoraxy", traefik: "Traefik" };
const MASK = "********";
const CHARTS = ["proxy_codes", "proxy_requests", "proxy_error_pct", "proxy_latency", "proxy_visitors", "proxy_open", "proxy_down"];
const TCP_CHARTS = ["tcp_rtx_types", "tcp_half_open"];

const rate = (v: number | null | undefined) => (v == null ? "–" : v >= 10 ? `${v.toFixed(0)}/s` : `${v.toFixed(2)}/s`);
const ms = (v: number | null | undefined) => (v == null ? "–" : `${v >= 10 ? v.toFixed(0) : v.toFixed(1)} ms`);
const pct = (v: number | null | undefined) => (v == null ? "–" : `${v.toFixed(1)}%`);

function SourceForm({ source, onClose }: { source?: Source; onClose: () => void }) {
  const qc = useQueryClient();
  const { data: devices = [] } = useQuery({ queryKey: ["devices"], queryFn: () => api<Device[]>("/devices") });
  const [f, setF] = useState({
    kind: source?.kind ?? ("zoraxy" as Kind), name: source?.name ?? "", url: source?.url ?? "http://", metrics_url: source?.metrics_url ?? "",
    verify_tls: source?.verify_tls ?? true, username: source?.username ?? "", password: source?.has_password ? MASK : "",
    enabled: source?.enabled ?? true, host_device_id: source?.host_device?.id ?? null as number | null,
  });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const zoraxy = f.kind === "zoraxy";
  const body = { ...f, metrics_url: zoraxy ? null : f.metrics_url || null };

  async function test() {
    setBusy(true); setMsg(null);
    try {
      const r = await api<any>("/plugins/proxies/test", { body: { ...body, source_id: source?.id ?? null } });
      setMsg(r.ok ? { ok: true, text: [`Connected${r.version ? `, version ${r.version}` : ""}: ${r.sites} sites, ${r.certs} certificates.`, ...r.notes].join(" ") }
        : { ok: false, text: r.message || "failed" });
    } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(false); }
  }
  async function save() {
    setBusy(true); setMsg(null);
    try {
      await api(source ? `/plugins/proxies/sources/${source.id}` : "/plugins/proxies/sources", { method: source ? "PUT" : "POST", body });
      qc.invalidateQueries({ queryKey: ["proxies"] });
      onClose();
    } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(false); }
  }
  return (
    <Modal title={source ? "Edit proxy" : "Add proxy"} onClose={onClose}>
      <div className="space-y-4">
        <Segmented<Kind> value={f.kind} options={[["zoraxy", "Zoraxy"], ["traefik", "Traefik"]]} onChange={(kind) => setF({ ...f, kind })} />
        <div>
          <label className="label">Name</label>
          <input className="input w-full" maxLength={64} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. Edge proxy" />
        </div>
        <div>
          <label className="label">{zoraxy ? "Admin page address" : "API address"}</label>
          <input className="input w-full" value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })}
            placeholder={zoraxy ? "http://zoraxy.lan:8000" : "http://traefik.lan:8080"} />
          <div className="text-xs text-muted mt-1">{zoraxy
            ? "Where you open Zoraxy's management page, not a site it serves."
            : "Where Traefik's dashboard and API answer. The API must be turned on (api: in traefik.yml)."}</div>
        </div>
        {!zoraxy && (
          <div>
            <label className="label">Metrics address (optional)</label>
            <input className="input w-full" value={f.metrics_url} onChange={(e) => setF({ ...f, metrics_url: e.target.value })} placeholder="empty = /metrics at the same address" />
            <div className="text-xs text-muted mt-1">Requests, errors and response times need <code>metrics: prometheus: {"{}"}</code> in traefik.yml.</div>
          </div>
        )}
        <div className="grid sm:grid-cols-2 gap-3">
          <div>
            <label className="label">User name{zoraxy ? "" : " (if it asks for one)"}</label>
            <input className="input w-full" autoComplete="off" value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} />
          </div>
          <div>
            <label className="label">Password</label>
            <input className="input w-full" type="password" autoComplete="new-password" value={f.password}
              onFocus={() => f.password === MASK && setF({ ...f, password: "" })}
              onBlur={() => source?.has_password && f.password === "" && setF({ ...f, password: MASK })}
              onChange={(e) => setF({ ...f, password: e.target.value })} />
          </div>
        </div>
        <div className="text-xs text-muted">
          {zoraxy ? "Zoraxy has no read-only access, so this is its admin sign-in. NETsync only reads with it. " : ""}
          Stored encrypted and never shown again.
        </div>
        <div>
          <label className="label">Runs on (optional)</label>
          <select className="input w-full" value={f.host_device_id ?? ""} onChange={(e) => setF({ ...f, host_device_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">–</option>
            {devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
          </select>
          <div className="text-xs text-muted mt-1">Shows that device's TCP retransmissions next to the proxy's numbers.</div>
        </div>
        {f.url.startsWith("https://") && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={f.verify_tls} onChange={(e) => setF({ ...f, verify_tls: e.target.checked })} /> Check its certificate (turn off for a self-signed one)
          </label>
        )}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} /> Enabled
        </label>
        {msg && <div className={`text-sm ${msg.ok ? "text-ok" : "text-crit"}`}>{msg.text}</div>}
        <div className="flex justify-end gap-2">
          <button className="btn" disabled={busy || !f.url} onClick={test}>{busy ? "Working…" : "Test"}</button>
          <button className="btn btn-primary" disabled={busy || !f.name.trim() || !f.url} onClick={save}>Save</button>
        </div>
      </div>
    </Modal>
  );
}

const order = (s: Site) => (s.state === "down" ? 0 : s.state === "part" ? 1 : s.enabled ? 2 : 3);

function SitesTable({ sites }: { sites: Site[] }) {
  const [all, setAll] = useState(false);
  const sorted = [...sites].sort((a, b) => order(a) - order(b) || (b.px_requests ?? 0) - (a.px_requests ?? 0) || a.name.localeCompare(b.name));
  const shown = all ? sorted : sorted.slice(0, 15);
  return (
    <>
      <div className="overflow-x-auto">
        <table className="tbl">
          <thead><tr><th>Site</th><th className={hideSm}>Backends</th><th className="text-right">Requests</th>
            <th className={`text-right ${hideMd}`}>5xx</th><th className={`text-right ${hideMd}`}>Response</th></tr></thead>
          <tbody>
            {shown.map((s) => {
              const tested = s.backends.filter((b) => b.up).map((b) => b.ms).filter((v): v is number => v != null);
              return (
                <tr key={s.key} className={s.enabled ? "" : "opacity-50"}>
                  <td>
                    <div className="flex items-center gap-2 min-w-0">
                      <StateDot state={s.state ? SITE_STATE[s.state] : 3} />
                      <span className={`font-medium break-all ${s.state === "down" ? "text-crit" : s.state === "part" ? "text-warn" : "text-strong"}`}>{s.name}</span>
                      {!s.enabled && <span className="text-xxs text-muted">off</span>}
                    </div>
                    {s.hosts.length > 1 && <div className="text-xs text-muted pl-4">+ {s.hosts.filter((h) => h !== s.name).join(", ")}</div>}
                  </td>
                  <td className={`text-xs ${hideSm}`}>
                    {s.backends.map((b, i) => (
                      <div key={i} className={b.up === false ? "text-crit" : "text-fg2"}>
                        <span className="font-mono break-all">{b.target ?? `backend ${i + 1}`}</span>
                        {b.up === false ? ` down${b.code ? ` (HTTP ${b.code})` : ""}` : b.up == null ? <span className="text-muted"> not checked</span> : ""}
                      </div>
                    ))}
                  </td>
                  <td className="text-right tabular-nums">{rate(s.px_requests)}</td>
                  <td className={`text-right tabular-nums ${hideMd} ${(s.px_server_err ?? 0) > 0 ? "text-warn" : ""}`}>{pct(s.px_error_pct)}</td>
                  <td className={`text-right tabular-nums ${hideMd}`}>{ms(s.px_latency_ms ?? (tested.length ? Math.max(...tested) : null))}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {sorted.length > 15 && <button className="btn btn-sm m-3" onClick={() => setAll(!all)}>{all ? "Show less" : `Show all ${sorted.length}`}</button>}
    </>
  );
}

let regionNames: Intl.DisplayNames | null = null;
function countryName(code: string | null) {
  if (!code) return "unknown";
  try { regionNames ??= new Intl.DisplayNames(["en"], { type: "region" }); return regionNames.of(code) ?? code; } catch { return code; }
}

/** Where today's requests come from (Zoraxy counts per day): busiest addresses with their name and country. */
function OriginsCard({ o }: { o: Origins }) {
  const share = (n: number) => (o.requests ? `${((n / o.requests) * 100).toFixed(1)}%` : "–");
  return (
    <Card title={<>Top origins <span className="font-normal text-muted ml-1">today · {o.addresses.toLocaleString()} addresses</span></>}>
      {o.countries.length > 0 && (
        <div className="flex flex-wrap gap-1.5 px-4 pt-3 pb-1">
          {o.countries.map((c) => (
            <span key={c.code ?? "?"} className="text-xs px-2 py-0.5 rounded-pill bg-chip text-fg2" title={`${c.requests.toLocaleString()} requests`}>
              {countryName(c.code)} <span className="text-muted tabular-nums">{share(c.requests)}</span>
            </span>
          ))}
        </div>
      )}
      {o.ips.length ? (
        <div className="overflow-x-auto">
          <table className="tbl">
            <thead><tr><th>Address</th><th className={hideSm}>Name</th><th>Country</th><th className="text-right">Requests</th><th className={`text-right ${hideMd}`}>Share</th></tr></thead>
            <tbody>
              {o.ips.map((r) => (
                <tr key={r.ip}>
                  <td>
                    <span className="font-mono">{r.ip}</span>
                    {r.bot && <span className="ml-2 text-xxs px-1.5 py-0.5 rounded-pill bg-chip text-warn" title="Zoraxy saw a bot or script user agent">bot</span>}
                    {!r.public && <span className="ml-2 text-xxs px-1.5 py-0.5 rounded-pill bg-chip text-muted">local</span>}
                    <div className={`text-xs text-muted break-all sm:hidden`}>{r.name}</div>
                  </td>
                  <td className={`text-xs text-fg2 break-all ${hideSm}`}>{r.name ?? <span className="text-muted">–</span>}</td>
                  <td className="text-xs whitespace-nowrap">{r.public ? countryName(r.country) : "–"}</td>
                  <td className="text-right tabular-nums">{r.requests.toLocaleString()}</td>
                  <td className={`text-right tabular-nums text-muted ${hideMd}`}>{share(r.requests)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <Empty>{o.addresses ? "Addresses are shown to operators and admins." : "No visitors yet today."}</Empty>}
    </Card>
  );
}

const ATTACK_KIND: Record<string, string> = {
  distributed: "Possible DDoS attack", single: "Flood from one address", flood: "Flood of requests", connections: "Flood of open connections",
};
const iso = (ts: number) => new Date(ts * 1000).toISOString();

/** A running attack: what it is, since when and who sends it (addresses for operators and admins). */
function AttackBanner({ a, output, sourceId, blocking, admin }: { a: Attack; output: string | null; sourceId: number; blocking?: Blocking; admin: boolean }) {
  const qc = useQueryClient();
  const [error, setError] = useState("");
  const e = a.episode;
  if (!e) return null;
  const crit = e.level === "CRIT";
  const blocked = new Set(blocking?.blocks.filter((b) => b.active).map((b) => b.ip));
  async function block(ip: string) {
    setError("");
    try { await blockAddress(ip, sourceId, blocking!.minutes); } catch (err: any) { setError(err.message); }
    qc.invalidateQueries({ queryKey: ["proxy-blocking"] });
  }
  return (
    <div role="alert" className={`border rounded-lg p-4 space-y-3 ${crit ? "border-crit/40 bg-crit/10" : "border-warn/40 bg-warn/10"}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <StateBadge state={STATE_NUM[e.level]} small />
        <span className={`font-semibold ${crit ? "text-crit" : "text-warn"}`}>{ATTACK_KIND[e.kind] ?? "Attack"}</span>
        <span className="text-xs text-muted">since {fmtDateTime(iso(e.since))} · peak {rate(e.peak)}</span>
      </div>
      <div className="text-sm text-fg2">{output ?? e.text}</div>
      {e.ips.length > 0 && (
        <div className="overflow-x-auto">
          <table className="tbl">
            <thead><tr><th>Busiest addresses</th><th className={hideSm}>Name</th><th>Country</th><th className="text-right">Peak requests</th>{!!blocking?.routers.length && <th />}</tr></thead>
            <tbody>
              {e.ips.map((r) => (
                <tr key={r.ip}>
                  <td className="font-mono break-all">{r.ip}{!r.public && <span className="ml-2 text-xxs px-1.5 py-0.5 rounded-pill bg-chip text-muted">local</span>}</td>
                  <td className={`text-xs text-fg2 break-all ${hideSm}`}>{r.name ?? "–"}</td>
                  <td className="text-xs whitespace-nowrap">{r.country ? countryName(r.country) : "–"}</td>
                  <td className="text-right tabular-nums">{rate(r.rps)}</td>
                  {!!blocking?.routers.length && (
                    <td className="text-right">{blocked.has(r.ip) ? <span className="text-xs text-ok">blocked</span>
                      : admin && r.public && !r.ip.includes(":") && <button className="btn btn-sm" onClick={() => block(r.ip)}>Block</button>}</td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {error && <div className="text-sm text-crit">{error}</div>}
    </div>
  );
}

/** What attack detection is doing while nothing happens, and the attacks it saw before. */
function AttackStatus({ s }: { s: Source }) {
  const a = s.attack;
  if (!s.view) return null;
  if (!a) return s.view.now.px_requests == null && s.kind === "traefik"
    ? <div className="text-xs text-muted">Attack detection: not possible without request numbers. Turn on Prometheus metrics in Traefik.</div> : null;
  const minutes = (r: { since: number; end: number }) => Math.max(1, Math.round((r.end - r.since) / 60));
  return (
    <div className="text-xs text-muted space-y-1">
      {!a.episode && <div>Attack detection: {a.learned ? `on. Normally up to ${rate(a.normal)}, an attack from ${rate(a.limit)}.`
        : `learning what is normal (${Math.min(a.hours, 24)} of 24 hours). Until then only a flood over ${rate(a.limit)} counts.`}</div>}
      {a.recent.length > 0 && (
        <details>
          <summary className="cursor-pointer">Earlier attacks ({a.recent.length})</summary>
          <ul className="mt-1 space-y-0.5">
            {a.recent.map((r) => (
              <li key={r.since}><span className={r.level === "CRIT" ? "text-crit" : "text-warn"}>{ATTACK_KIND[r.kind] ?? r.kind}</span>,
                {" "}{fmtDateTime(iso(r.since))}, {minutes(r)} min, peak {rate(r.peak)}{r.visitors ? `, ${r.visitors.toLocaleString()} addresses` : ""}{r.site ? `, mostly ${r.site}` : ""}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function HostTcp({ host, range }: { host: { id: number; hostname: string }; range: string }) {
  const { byId } = usePresets();
  const names = useMetricNames(host.id);
  if (!names) return null;
  const split = names.includes("tcp_rtx_syn");
  const ids = split ? TCP_CHARTS : ["tcp_retrans"];
  return (
    <div className="space-y-2">
      <div className="text-xs text-muted">
        TCP on <Link className="link" to={`/devices/${host.id}`}>{host.hostname}</Link>
        {!split && <>. To split retransmissions by type, set up <a className="link" target="_blank" rel="noopener noreferrer"
          href="https://github.com/sagattiger/NETsync/blob/main/docs/TCP-RETRANSMITS.md">netsync-tcp</a> there.</>}
      </div>
      <div className="grid lg:grid-cols-2 gap-4">
        {ids.map((id) => { const p = byId(id); return p && <PresetCard key={id} deviceId={host.id} preset={p} range={range} height={180} />; })}
      </div>
    </div>
  );
}

function SourceSection({ s, admin, range, onEdit, first, last, blocking }: { blocking?: Blocking; s: Source; admin: boolean; range: string; onEdit: () => void; first: boolean; last: boolean }) {
  const qc = useQueryClient();
  const names = useMetricNames(s.device_id);
  const [running, setRunning] = useState(false);
  const apiService = s.services.find((x) => x.check === "proxy_api");
  const v = s.view;
  const now = v?.now ?? {};
  const cert = v?.certs.find((c) => c.days > -30);
  async function run() {
    setRunning(true);
    try { await api(`/plugins/proxies/sources/${s.id}/run`, { method: "POST" }); } finally { setRunning(false); qc.invalidateQueries({ queryKey: ["proxies"] }); }
  }
  async function move(direction: "up" | "down") {
    await api(`/plugins/proxies/sources/${s.id}/move`, { body: { direction } });
    qc.invalidateQueries({ queryKey: ["proxies"] });
  }
  async function remove() {
    if (!confirm(`Remove the proxy "${s.name}" and its history from NETsync? The proxy itself is not changed.`)) return;
    await api(`/plugins/proxies/sources/${s.id}`, { method: "DELETE" });
    qc.invalidateQueries({ queryKey: ["proxies"] });
  }
  return (
    <section className="space-y-4">
      <Card title={<span className="flex items-center gap-2">{s.name}<span className="text-xxs px-2 py-0.5 rounded-pill bg-chip text-fg2">{LABEL[s.kind]}{v?.version ? ` ${v.version}` : ""}</span>
        {!s.enabled && <span className="text-xxs px-2 py-0.5 rounded-pill bg-chip text-muted">paused</span>}</span>}
        actions={admin && (
          <div className="flex gap-1">
            <button className="btn btn-sm" disabled={first} onClick={() => move("up")} title="Move up" aria-label="Move up">↑</button>
            <button className="btn btn-sm" disabled={last} onClick={() => move("down")} title="Move down" aria-label="Move down">↓</button>
            <button className="btn btn-sm" disabled={running} onClick={run}>{running ? "Reading…" : "Read now"}</button>
            <button className="btn btn-sm" onClick={onEdit}>Edit</button>
            <button className="btn btn-sm" onClick={remove}>Remove</button>
          </div>
        )}>
        <div className="p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
            <StateBadge state={STATE_NUM[apiService?.state ?? "UNKNOWN"]} small label={apiService ? undefined : "pending"} />
            {s.url && <span className="font-mono truncate max-w-[18rem]" title={s.url}>{s.url}</span>}
            <span>last read {s.last_run ? fmtAgo(s.last_run) : "never"}</span>
            {s.last_error && <span className="text-crit">{s.last_error}</span>}
            <Link className="link" to={`/devices/${s.device_id}`}>services &amp; graphs</Link>
          </div>
          {s.enabled && s.attack && <AttackBanner a={s.attack} sourceId={s.id} blocking={blocking} admin={admin} output={s.services.find((x) => x.check === "proxy_attack")?.output ?? null} />}
          {v && (
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <Tile label="Requests" value={rate(now.px_requests)} />
              <Tile label="Server errors (5xx)" value={pct(now.px_error_pct)} tone={(now.px_error_pct ?? 0) >= 10 ? 1 : undefined} />
              <Tile label="Backend response" value={ms(now.px_latency_ms)} />
              <Tile label="Sites down" value={`${now.px_sites_down ?? 0} of ${v.sites.length}`} tone={now.px_sites_down ? 2 : undefined} />
              <Tile label="Next certificate" value={cert ? `${cert.days} days` : "–"} hint={cert?.name} tone={cert && cert.days <= 14 ? 1 : undefined} />
            </div>
          )}
          {s.enabled && <AttackStatus s={s} />}
          {v?.notes.map((n) => <div key={n} className="text-xs text-muted">{n}</div>)}
          {v?.config_errors.map((e) => <div key={e} className="text-xs text-warn break-all">{e}</div>)}
        </div>
        {v ? (v.sites.length ? <SitesTable sites={v.sites} /> : <Empty>No sites</Empty>) : <Empty>No successful read yet.</Empty>}
      </Card>
      {v?.origins && <OriginsCard o={v.origins} />}
      {v && <PresetGrid deviceId={s.device_id} ids={CHARTS} range={range} names={names ?? []} />}
      {s.host_device && <HostTcp host={s.host_device} range={range} />}
    </section>
  );
}

export default function Proxies() {
  const admin = useMe()?.role === "admin";
  const [form, setForm] = useState<{ source?: Source } | null>(null);
  const [settings, setSettings] = useState(false);
  const [range, setRange] = useState("24h");
  const blocking = useBlocking();
  const { data, isLoading, error } = useQuery({
    queryKey: ["proxies"], queryFn: () => api<{ sources: Source[] }>("/plugins/proxies/overview"), refetchInterval: prefs.refreshMs(30_000),
  });
  const showBlocking = !!blocking && (admin || blocking.routers.length > 0) && !!data?.sources.some((s) => s.kind === "zoraxy");
  return (
    <>
      <PageHeader title="Proxies" sub="Zoraxy and Traefik: sites, backends, requests and certificates"
        actions={
          <div className="flex flex-wrap gap-2">
            {!!data?.sources.length && <Segmented value={range} options={[["6h", "6h"], ["24h", "24h"], ["7d", "7d"], ["30d", "30d"]]} onChange={setRange} />}
            {showBlocking && <button className="btn" onClick={() => document.getElementById("blocking")?.scrollIntoView({ behavior: "smooth" })}>Blocking</button>}
            {admin && <button className="btn" onClick={() => setSettings(true)}>Settings</button>}
            {admin && <button className="btn btn-primary" onClick={() => setForm({})}>Add proxy</button>}
          </div>
        } />
      <Page>
        {error ? <Card><Empty>The reverse proxies plugin is disabled or not available to you.</Empty></Card>
          : isLoading || !data ? <Card><Empty>Loading…</Empty></Card>
          : !data.sources.length ? <Card><Empty>No proxy yet. {admin ? "Add your Zoraxy or Traefik." : "Ask an admin to add one."}</Empty></Card>
          : data.sources.map((s, i) => <SourceSection key={s.id} s={s} admin={admin} range={range} onEdit={() => setForm({ source: s })}
              first={i === 0} last={i === data.sources.length - 1} blocking={blocking} />)}
        {showBlocking && <div id="blocking" className="scroll-mt-20"><BlockingCard b={blocking} admin={admin} /></div>}
      </Page>
      {form && <SourceForm source={form.source} onClose={() => setForm(null)} />}
      {settings && <PluginSettingsModal name="proxies" onClose={() => setSettings(false)} />}
    </>
  );
}
