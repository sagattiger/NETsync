import { BackLink } from "../components/Tabs";
import { Fragment, ReactNode, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, Component, Device, fmtAgo, fmtUptime, logoSrc, Me, PluginInfo, prefs, Service, SyslogMsg } from "../api";
import { LogoPicker } from "./dashboards/WidgetEditor";
import { Icon } from "../components/Icon";
import { MetricChart } from "../components/MetricChart";
import ServiceTable from "../components/ServiceTable";
import { osLabel, VendorLogo, VirtBadge } from "../components/VendorLogo";
import { Bar, Card, Empty, DeviceBadge, Segmented, StateDot, stateText, hostTone } from "../components/ui";
import { SyslogTable } from "./Syslog";
import EventsTab from "./device/EventsTab";
import NotesTab from "./device/NotesTab";
import NetstatTab from "./device/NetstatTab";
import HealthTab, { cpuLine, HealthSub } from "./device/HealthTab";
import GraphsTab from "./device/GraphsTab";
import PortsTab from "./device/PortsTab";
import ContainersTab from "./device/ContainersTab";
import ProxyCard from "./device/ProxyCard";
import { TerminalView } from "../components/TerminalView";
import { MEMORY_COLORS } from "./device/charts";
import { FORMATS } from "../presets";

const RANGES: [string, string][] = [["1h", "1h"], ["6h", "6h"], ["24h", "24h"], ["7d", "7d"], ["30d", "30d"], ["1y", "1y"]];

/** "pve001 · CT 100": the Proxmox host running this guest, linked, with how it was found. */
function HypervisorLink({ device, short }: { device: Device; short?: boolean }) {
  const { data: devices = [] } = useQuery({ queryKey: ["devices"], queryFn: () => api<Device[]>("/devices") });
  const host = devices.find((d) => d.id === device.hypervisor_id)?.hostname ?? `#${device.hypervisor_id}`;
  return (
    <>
      <Link className="link" to={`/devices/${device.hypervisor_id}`}>{short ? host.split(".")[0] : host}</Link>
      {device.guest_id != null && <span className="text-muted text-xs"> · {device.virtualization === "lxc" ? "CT" : "VM"} {device.guest_id}</span>}
      {!short && <span className="text-muted text-xs"> · {device.hypervisor_source === "manual" ? "set by hand" : "found automatically"}</span>}
    </>
  );
}

// rows of the Device card that are left out when empty (most devices have no application or Proxmox host)
const OPTIONAL_ROWS = new Set(["Application", "Application URL", "Listen port", "Runs on"]);

const hasApp = (d: Device) => !!(d.app_logo || d.app_name || d.app_url || d.app_port);

/** The device's main application: its logo (Dashboard Icons or https), name, link and port. */
export function AppLabel({ device, size = 20, link }: {
  device: Pick<Device, "app_logo" | "app_name" | "app_url" | "app_port">; size?: number; link?: boolean;
}) {
  const src = logoSrc(device.app_logo);
  const name = device.app_name || (device.app_url ? device.app_url.replace(/^https?:\/\//, "").replace(/\/$/, "") : null);
  const body = (
    <>
      {src && <img src={src} alt="" width={size} height={size} className="object-contain shrink-0" style={{ width: size, height: size }}
        loading="lazy" referrerPolicy="no-referrer" />}
      {name && <span className="truncate">{name}</span>}
      {link && device.app_url && <Icon name="external" className="w-3 h-3 shrink-0 opacity-70" />}
    </>
  );
  return (
    <span className="inline-flex items-center gap-2 min-w-0 align-middle" title={[device.app_name, device.app_url].filter(Boolean).join(" · ") || undefined}>
      {link && device.app_url
        ? <a className="inline-flex items-center gap-2 min-w-0 link" href={device.app_url} target="_blank" rel="noopener noreferrer">{body}</a>
        : body}
      {device.app_port != null && <span className="text-muted text-xs tabular-nums shrink-0">:{device.app_port}</span>}
    </span>
  );
}

function Meta({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-xxs text-muted">{label}</div>
      <div className="text-sm text-fg truncate">{children || "-"}</div>
    </div>
  );
}

export default function DevicePage() {
  const params = useParams();
  const id = Number(params.id);
  const [tab, subPath] = (params["*"] || "overview").split("/");
  const healthSub = (subPath || "overview") as HealthSub;
  const nav = useNavigate();
  const qc = useQueryClient();
  const [range, setRange] = useState(() => prefs.get().default_range ?? "24h");
  const [busy, setBusy] = useState<null | "discover" | "poll">(null);
  const [actionMsg, setActionMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const { data: me } = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me") });
  const { data: device } = useQuery({ queryKey: ["device", id], queryFn: () => api<Device>(`/devices/${id}`), refetchInterval: 30_000 });
  const { data: components = [] } = useQuery({ queryKey: ["components", id], queryFn: () => api<Component[]>(`/devices/${id}/components`), refetchInterval: 60_000 });
  const { data: services = [] } = useQuery({ queryKey: ["services", id], queryFn: () => api<Service[]>(`/devices/${id}/services`), refetchInterval: 30_000 });
  const { data: plugins = [] } = useQuery({ queryKey: ["plugins"], queryFn: () => api<PluginInfo[]>("/plugins") });
  const { data: termAccess } = useQuery({ queryKey: ["terminal-access", id], queryFn: () => api<{ level: string; available: boolean }>(`/terminal/access/${id}`), staleTime: 60_000, retry: false });
  const canTerminal = !!termAccess?.available && termAccess.level !== "none";

  if (!device) return <Empty>Loading…</Empty>;

  const ports = components.filter((c) => c.kind === "port");
  const health = components.filter((c) => ["processor", "mempool", "storage", "sensor", "disk"].includes(c.kind));
  const netstat = components.find((c) => c.kind === "netstat");
  const containers = components.filter((c) => c.kind === "container").length;
  const pluginTabs = plugins.flatMap((p) => p.ui_tabs);
  const canEdit = me?.role !== "viewer";
  const tabs: [string, string, number?][] = [
    ["overview", "Overview"],
    ["ports", "Ports", ports.length],
    ["health", "Health", health.length],
    ["graphs", "Graphs"],
    ["services", "Services", services.length],
    ...(netstat ? [["netstat", "Network stack"] as [string, string]] : []),
    ...(containers ? [["containers", "Containers", containers] as [string, string, number]] : []),
    ...pluginTabs.map((t) => [t.id, t.label] as [string, string]),
    ...(canTerminal ? [["terminal", "Terminal"] as [string, string]] : []),
    ["events", "Events"],
    ["notes", "Notes"],
    ["syslog", "Syslog"],
    ...(canEdit ? [["settings", "Settings"] as [string, string]] : []),
  ];
  const worst = device.disabled ? 0 : services.reduce((w, s) => Math.max(w, s.state), 0);
  const showRange = ["overview", "ports", "health", "graphs", "netstat", ...pluginTabs.map((t) => t.id)].includes(tab);

  /** Ask the worker to rediscover / poll, then wait until it has finished before refreshing the page. */
  async function action(kind: "discover" | "poll") {
    const field = kind === "discover" ? "last_discovered" : "last_polled";
    const before = device?.[field] ?? null;
    setBusy(kind);
    setActionMsg(null);
    try {
      await api(`/devices/${id}/${kind}`, { method: "POST" });
      const deadline = Date.now() + 120_000;
      let done = false;
      while (Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 2000));
        const d = await api<Device>(`/devices/${id}`);
        if (d[field] && d[field] !== before) { done = true; break; }
      }
      await qc.invalidateQueries();
      setActionMsg(done
        ? { ok: true, text: kind === "discover" ? "Rediscovery finished" : "Poll finished" }
        : { ok: false, text: kind === "discover"
          ? "Rediscovery didn't finish within 2 minutes: the device may be unreachable (see its status)"
          : "The poll didn't finish within 2 minutes" });
    } catch (e) {
      setActionMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      {/* device header */}
      <div className="px-4 sm:px-6 pt-5 pb-4 border-b border-line">
        <div className="flex flex-col md:flex-row md:items-start gap-4">
          <div className="flex items-start gap-4 flex-1 min-w-0">
            <VendorLogo device={device} size={56} />
            <div className="min-w-0 flex-1">
              <BackLink to="/devices" label="Devices" />
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <h1 className={`text-xl font-semibold text-strong tracking-tight truncate ${hostTone({ ...device, services_warn: services.filter((x) => x.state === 1).length, services_crit: services.filter((x) => x.state === 2).length })}`}>{device.hostname}</h1>
                <DeviceBadge device={device} />
                <VirtBadge virtualization={device.virtualization} />
              </div>
              <div className="text-xs text-muted mt-1 line-clamp-2 md:line-clamp-1">{device.sys_descr}</div>
            </div>
          </div>
          {canEdit && (
            <div className="flex gap-2 shrink-0">
              {actionMsg && (
                <span role="status" className={`self-center text-xs ${actionMsg.ok ? "text-ok" : "text-warn"} max-w-[16rem]`}>{actionMsg.text}</span>
              )}
              <button className="btn" disabled={!!busy} onClick={() => action("poll")}>
                <Icon name="play" className="w-3.5 h-3.5" /> {busy === "poll" ? "Polling…" : "Poll now"}
              </button>
              <button className="btn" disabled={!!busy} onClick={() => action("discover")}>
                <Icon name="refresh" className={`w-3.5 h-3.5 ${busy === "discover" ? "animate-spin" : ""}`} /> {busy === "discover" ? "Rediscovering…" : "Rediscover"}
              </button>
            </div>
          )}
        </div>
        <div className={`grid grid-cols-2 sm:grid-cols-3 ${["lg:grid-cols-6", "lg:grid-cols-7", "lg:grid-cols-8"][(hasApp(device) ? 1 : 0) + (device.hypervisor_id ? 1 : 0)]} gap-x-6 gap-y-3 mt-5`}>
          {hasApp(device) && <Meta label="Application"><AppLabel device={device} link /></Meta>}
          {device.hypervisor_id && (
            <Meta label="Runs on"><HypervisorLink device={device} short /></Meta>
          )}
          <Meta label="IP address">{device.ip}</Meta>
          <Meta label="Platform">{[device.vendor, device.hardware].filter(Boolean).join(" ")}</Meta>
          <Meta label="Operating system">{osLabel(device.os, device.version)}</Meta>
          <Meta label="Uptime">{fmtUptime(device.uptime)}</Meta>
          <Meta label="Location">{device.sys_location}</Meta>
          <Meta label="Last polled">{fmtAgo(device.last_polled)}<span className="text-muted text-xs"> · discovered {fmtAgo(device.last_discovered)}</span></Meta>
        </div>
      </div>

      {/* tabs */}
      <div className="sticky top-14 z-20 bg-gap/95 backdrop-blur border-b border-line px-4 sm:px-6 flex items-center gap-4">
        <div className="flex gap-1 overflow-x-auto -mb-px flex-1 min-w-0">
          {tabs.map(([key, label, count]) => (
            <button key={key} onClick={() => nav(`/devices/${id}/${key === "overview" ? "" : key}`)}
              className={`px-3 py-3 text-sm border-b-2 whitespace-nowrap transition-colors ${tab === key ? "border-accent text-strong font-medium" : "border-transparent text-muted hover:text-fg"}`}>
              {label}
              {key === "services" && worst > 0 && <StateDot state={worst} className="ml-1.5 align-middle" />}
              {count !== undefined && <span className="ml-1.5 text-xxs text-muted">{count}</span>}
            </button>
          ))}
        </div>
        {showRange && <div className="hidden sm:block py-2"><Segmented value={range} onChange={setRange} options={RANGES} /></div>}
      </div>
      {showRange && <div className="sm:hidden px-4 pt-3"><Segmented value={range} onChange={setRange} options={RANGES} /></div>}

      <div className="px-4 sm:px-6 py-5 space-y-4">
        {tab === "overview" && <OverviewTab device={device} components={components} services={services} range={range} />}
        {tab === "ports" && <PortsTab deviceId={id} ports={ports} range={range} />}
        {tab === "health" && (
          <HealthTab deviceId={id} components={components} services={services} range={range} sub={healthSub}
            onSub={(sub) => nav(`/devices/${id}/health${sub === "overview" ? "" : `/${sub}`}`)} />
        )}
        {tab === "graphs" && <GraphsTab deviceId={id} range={range} />}
        {tab === "services" && <Card><ServiceTable services={services} canAck={canEdit} /></Card>}
        {tab === "syslog" && <DeviceSyslog deviceId={id} />}
        {tab === "terminal" && canTerminal && <TerminalView deviceId={id} className="h-[70vh] min-h-[22rem]" />}
        {tab === "events" && <EventsTab deviceId={id} />}
        {tab === "notes" && <NotesTab deviceId={id} canEdit={canEdit} />}
        {tab === "netstat" && <NetstatTab deviceId={id} component={netstat} range={range} />}
        {tab === "containers" && <ContainersTab deviceId={id} components={components} services={services} range={range} />}
        {tab === "settings" && <SettingsTab device={device} isAdmin={me?.role === "admin"} />}
        {pluginTabs.filter((t) => t.id === tab).map((t) =>
          t.view === "iframe" && t.url ? (
            <iframe key={t.id} src={t.url.replace("{device_id}", String(id))} className="w-full h-[70vh] card" />
          ) : t.id === "latency" ? (
            <Fragment key={t.id}>
              <Card title="Average" flush={false}>
                <MetricChart deviceId={id} range={range} format={FORMATS.ms} height={200} area={false}
                  metrics={[{ name: "ping_avg", label: "avg" }]} />
              </Card>
              <Card title="Aggregate · min / avg / max" flush={false}>
                <MetricChart deviceId={id} range={range} format={FORMATS.ms} height={260} style="range"
                  metrics={[{ name: "ping_avg", label: "avg" }]} band={{ min: "ping_min", max: "ping_max" }} />
              </Card>
              <Card title="Packet loss" flush={false}>
                <MetricChart deviceId={id} range={range} unit="%" height={150} metrics={[{ name: "ping_loss", label: "loss" }]} />
              </Card>
            </Fragment>
          ) : (
            <Card key={t.id} title={t.label} flush={false}>
              <MetricChart deviceId={id} range={range} height={260} metrics={t.metrics.map((m) => ({ name: m }))} />
            </Card>
          ),
        )}
      </div>
    </>
  );
}

/** A Proxmox host's running guests (from its process table), each linked to its NETsync device when known. */
function GuestsCard({ device, components }: { device: Device; components: Component[] }) {
  const { data: devices = [] } = useQuery({ queryKey: ["devices"], queryFn: () => api<Device[]>("/devices") });
  const guests = components.filter((c) => c.kind === "pve_guest")
    .sort((a, b) => ((a.attrs.vmid as number) ?? 0) - ((b.attrs.vmid as number) ?? 0));
  if (!guests.length) return null;
  const mine = devices.filter((d) => d.hypervisor_id === device.id);
  return (
    <Card title={`Running guests · ${guests.length}`}>
      <table className="tbl"><tbody>
        {guests.map((g) => {
          const lxc = g.attrs.type === "lxc";
          const d = mine.find((x) => x.guest_id === g.attrs.vmid) ?? mine.find((x) => (x.hostname.split(".")[0] === (g.attrs.guest_name as string | null)?.split(".")[0]));
          return (
            <tr key={g.id}>
              <td className="text-muted text-xs whitespace-nowrap w-16">{lxc ? "CT" : "VM"} {g.attrs.vmid as number}</td>
              <td className="truncate max-w-[14rem]">
                {d ? <Link className="link" to={`/devices/${d.id}`}>{d.hostname}</Link> : <span className="text-fg2">{g.name}</span>}
              </td>
              <td className="text-right">{d && <AppLabel device={d} size={16} />}</td>
            </tr>
          );
        })}
      </tbody></table>
      <div className="px-4 py-2 text-xxs text-muted">From the host's process list; guests without a link aren't monitored in NETsync yet.</div>
    </Card>
  );
}

function OverviewTab({ device, components, services, range }: { device: Device; components: Component[]; services: Service[]; range: string }) {
  const ports = components.filter((c) => c.kind === "port");
  const up = ports.filter((p) => p.values.oper === 1).length;
  const mem = components.find((c) => c.kind === "mempool");
  const storage = components.filter((c) => c.kind === "storage");
  const { data: problems = [] } = useQuery({
    queryKey: ["problems", "device", device.id],
    queryFn: () => api<Service[]>(`/problems?device_id=${device.id}`),
    refetchInterval: prefs.refreshMs(30_000),
  });
  const stats = components.find((c) => c.kind === "system_stats");
  // a container has no per-core table: its own CPU use comes from the time split (system_stats)
  const hasCpu = components.some((c) => c.kind === "processor") || stats?.values.cpu_util != null;
  const memTotal = stats?.values.mem_total as number | undefined;
  const counts = [0, 1, 2, 3].map((st) => services.filter((s) => s.state === st).length);

  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
      <div className="space-y-4">
        <Card title="Summary" flush={false}>
          <div className="grid grid-cols-2 gap-4">
            <div>
              <div className="text-xxs text-muted">Services</div>
              <div className="flex items-baseline gap-3 mt-1">
                {counts.map((n, st) => n > 0 && (
                  <span key={st} className={`text-lg font-semibold tabular-nums ${stateText(st)}`}>{n}</span>
                ))}
              </div>
            </div>
            <div>
              <div className="text-xxs text-muted">Ports up</div>
              <div className="text-lg font-semibold text-strong tabular-nums mt-1">{up}<span className="text-muted font-normal text-sm"> / {ports.length}</span></div>
            </div>
          </div>
        </Card>
        <Card title="Device">
          <table className="tbl"><tbody>
            {([
              ["Application", hasApp(device) ? <AppLabel device={device} link /> : null],
              ["Application URL", device.app_url
                ? <a className="link break-all" href={device.app_url} target="_blank" rel="noopener noreferrer">{device.app_url}</a> : null],
              ["Listen port", device.app_port != null ? String(device.app_port) : null],
              ["Runs on", device.hypervisor_id ? <HypervisorLink device={device} /> : null],
              ["System name", device.sys_name], ["Hardware", device.hardware], ["Processor", cpuLine(components)],
              ["Kernel", device.kernel], ["Serial", device.serial],
              ["Location", device.sys_location], ["Contact", device.sys_contact], ["Object ID", device.sys_object_id],
              ["SNMP", `v${device.snmp_version} · port ${device.snmp_port}`],
              ["Poll time", device.poll_duration != null ? `${device.poll_duration.toFixed(2)} s` : null],
            ] as [string, ReactNode][]).filter(([k, v]) => v != null || !OPTIONAL_ROWS.has(k)).map(([k, v]) => (
              <tr key={k}><td className="text-muted w-32 whitespace-nowrap">{k}</td><td className="break-all text-fg">{v || "-"}</td></tr>
            ))}
          </tbody></table>
        </Card>
        <ProxyCard deviceId={device.id} />
        {device.os === "proxmox" && <GuestsCard device={device} components={components} />}
        {(mem || storage.length > 0) && (
          <Card title="Memory & storage">
            <table className="tbl"><tbody>
              {[mem, ...storage].filter(Boolean).map((c) => (
                <tr key={c!.id}>
                  <td className="max-w-[9rem] truncate text-fg" title={c!.name}>{c!.name}</td>
                  <td><Bar pct={c!.values.pct} /></td>
                </tr>
              ))}
            </tbody></table>
          </Card>
        )}
      </div>
      <div className="xl:col-span-2 space-y-4">
        <Card title={`Problems · ${problems.filter((p) => !p.resolved).length}`}>
          {problems.length ? <ServiceTable services={problems} problems /> : <Empty>{device.disabled ? "This device is ignored. The values on this page are from its last check." : "No problems on this device"}</Empty>}
        </Card>
        {hasCpu && (
          <Card title={<>Processor <span className="font-normal text-muted ml-1">{cpuLine(components) ?? (device.virtualization === "lxc" ? "used by this container" : "")}</span></>} flush={false}>
            <MetricChart deviceId={device.id} range={range} unit="%" metrics={[{ name: "cpu_util", label: "CPU" }]} />
          </Card>
        )}
        {memTotal ? (
          <Card title="Memory" flush={false}>
            <MetricChart deviceId={device.id} range={range} format={FORMATS.bytes} stack rulerMetric="mem_total" colors={MEMORY_COLORS()}
              metrics={[{ name: "mem_used", label: "used" }, { name: "mem_buffers", label: "buffers" },
                { name: "mem_cached", label: "cached" }, { name: "mem_free", label: "free" }]} />
          </Card>
        ) : mem && (
          <Card title="Memory" flush={false}>
            <MetricChart deviceId={device.id} componentId={mem.id} range={range} unit="%" metrics={[{ name: "used_pct", label: "used" }]} />
          </Card>
        )}
        <Card title="Latency" flush={false}>
          <MetricChart deviceId={device.id} range={range} unit=" ms" height={170} area={false}
            metrics={[{ name: "ping_avg", label: "avg" }, { name: "ping_max", label: "max" }]} />
        </Card>
      </div>
    </div>
  );
}

function DeviceSyslog({ deviceId }: { deviceId: number }) {
  const { data = [] } = useQuery({
    queryKey: ["syslog", deviceId],
    queryFn: () => api<SyslogMsg[]>(`/syslog?device_id=${deviceId}&limit=300`),
    refetchInterval: 15_000,
  });
  return <Card title="Syslog">{data.length ? <SyslogTable rows={data} /> : <Empty>No syslog messages from this device yet</Empty>}</Card>;
}

function SettingsTab({ device, isAdmin }: { device: Device; isAdmin: boolean }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [community, setCommunity] = useState("");
  const [ip, setIp] = useState(device.ip ?? "");
  const [appLogo, setAppLogo] = useState<string | null>(device.app_logo ?? null);
  const [appName, setAppName] = useState(device.app_name ?? "");
  const [appUrl, setAppUrl] = useState(device.app_url ?? "");
  const [appPort, setAppPort] = useState(device.app_port != null ? String(device.app_port) : "");
  const [location, setLocation] = useState(device.location_manual ?? "");
  const [contact, setContact] = useState(device.contact_manual ?? "");
  const [hyper, setHyper] = useState<string>(device.hypervisor_source === "manual" ? (device.hypervisor_id ? String(device.hypervisor_id) : "none") : "auto");
  const { data: devices = [] } = useQuery({ queryKey: ["devices"], queryFn: () => api<Device[]>("/devices") });
  const hosts = devices.filter((d) => d.os === "proxmox" && d.id !== device.id);
  const [msg, setMsg] = useState("");

  async function save() {
    const body: any = {
      ip: ip || null, app_logo: appLogo, app_name: appName.trim() || null, app_url: appUrl.trim() || null,
      app_port: appPort.trim() ? +appPort : null, location: location.trim(), contact: contact.trim(),
      ...(hyper === "auto" ? { hypervisor_auto: true } : { hypervisor_id: hyper === "none" ? null : +hyper }),
    };
    if (community) body.snmp_community = community;
    try {
      await api(`/devices/${device.id}`, { method: "PATCH", body });
      setMsg("Saved");
    } catch (e: any) { setMsg(e.message); }
    qc.invalidateQueries({ queryKey: ["device", device.id] });
    qc.invalidateQueries({ queryKey: ["devices"] });
  }
  async function toggle() {
    await api(`/devices/${device.id}`, { method: "PATCH", body: { disabled: !device.disabled } });
    for (const key of ["device", "devices", "overview", "problems", "problem-history", "map"]) qc.invalidateQueries({ queryKey: [key] });
  }
  async function remove() {
    if (!confirm(`Delete ${device.hostname} and all its data?`)) return;
    await api(`/devices/${device.id}`, { method: "DELETE" });
    nav("/devices");
  }

  return (
    <Card title="Device settings" flush={false}>
      <div className="grid gap-4 max-w-md">
        <div><label className="label">IP address</label><input className="input w-full" value={ip} onChange={(e) => setIp(e.target.value)} /></div>
        <div>
          <label className="label">Application (what runs on this device)</label>
          <input className="input w-full mb-2" maxLength={64} value={appName} onChange={(e) => setAppName(e.target.value)} placeholder="e.g. Observium" />
          <LogoPicker value={appLogo} onChange={setAppLogo} />
          <div className="grid grid-cols-[1fr_7rem] gap-2 mt-2">
            <input className="input w-full" maxLength={512} value={appUrl} onChange={(e) => setAppUrl(e.target.value)} placeholder="https://observium.example.net" />
            <input className="input w-full" inputMode="numeric" value={appPort} onChange={(e) => setAppPort(e.target.value.replace(/\D/g, "").slice(0, 5))} placeholder="Port" />
          </div>
          <div className="text-xs text-muted mt-1">Shown in the header (the address opens the app) and the device list. The OS logo stays as it is.</div>
        </div>
        <div className="grid sm:grid-cols-2 gap-2">
          <div><label className="label">SNMP location</label>
            <input className="input w-full" maxLength={255} value={location} onChange={(e) => setLocation(e.target.value)} placeholder={device.sys_location || "e.g. DC1, rack 4"} /></div>
          <div><label className="label">SNMP contact</label>
            <input className="input w-full" maxLength={255} value={contact} onChange={(e) => setContact(e.target.value)} placeholder={device.sys_contact || "e.g. noc@example.net"} /></div>
          <div className="sm:col-span-2 text-xs text-muted">Kept in NETsync and shown instead of what the SNMP agent reports. Empty: the agent's value. The agent's snmpd.conf is not changed.</div>
        </div>
        <div>
          <label className="label">Runs on (Proxmox host)</label>
          <select className="input w-full" value={hyper} onChange={(e) => setHyper(e.target.value)}>
            <option value="auto">Automatic{device.hypervisor_source !== "manual" && device.hypervisor_id
              ? ` (found: ${devices.find((d) => d.id === device.hypervisor_id)?.hostname ?? `#${device.hypervisor_id}`})` : " (from the Proxmox hosts' process lists)"}</option>
            <option value="none">None</option>
            {hosts.map((h) => <option key={h.id} value={h.id}>{h.hostname}</option>)}
          </select>
          <div className="text-xs text-muted mt-1">Automatic matches VMs by name and containers by their ID in the hostname (lxc100 → CT 100), at each discovery.</div>
        </div>
        <div><label className="label">New SNMP community (leave empty to keep the current one)</label>
          <input className="input w-full" type="password" value={community} onChange={(e) => setCommunity(e.target.value)} /></div>
        <div className="flex flex-wrap gap-2 items-center">
          <button className="btn btn-primary" onClick={save}>Save</button>
          <button className="btn" onClick={toggle}>{device.disabled ? "Monitor again" : "Ignore this device"}</button>
          {isAdmin && <button className="btn text-crit hover:bg-crit/10 border-crit/40" onClick={remove}>Delete device</button>}
          {msg && <span className="text-ok text-xs">{msg}</span>}
        </div>
        <div className="text-xs text-muted">{device.disabled
          ? "This device is ignored: it isn't checked, sends no alerts and doesn't appear in problems or on the map."
          : "An ignored device isn't checked, sends no alerts and doesn't appear in problems or on the map. Its history is kept, and the ignored time doesn't count in monthly reports."}</div>
        <div className="text-xs text-muted">Thresholds are managed centrally in <Link className="link" to="/setup/rules">Threshold rules</Link>.</div>
        <div className="border-t border-line pt-4">
          <label className="label">Position on the world map</label>
          <div className="text-sm text-fg2">
            {device.site_id ? "At a site (it takes the site's position)" : device.lat != null && device.lon != null
              ? <span className="font-mono">{device.lat.toFixed(5)}, {device.lon.toFixed(5)}</span> : "Not set"}
          </div>
          <Link className="link text-xs" to="/settings/sites">Set the site or the position in Settings → Sites</Link>
        </div>
      </div>
    </Card>
  );
}
