/** Server health: clocks, time sync, restarts and disks of every server and router; and what came back after an outage. */
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, fmtAgo, fmtDateTime, fmtElapsed } from "../api";
import { Page, PageHeader } from "../components/Layout";
import { Card, Empty, hideMd, hideSm, Segmented, StateBadge, StateDot, stateText } from "../components/ui";

interface Item { state: number; output: string | null; name: string }
interface Server {
  id: number; hostname: string; status: number; uptime: number | null; state: number;
  clock?: Item; time_sync?: Item; restart?: Item; health_script?: Item; disks: Item[];
}
interface Outage { key: number; start: string; end: string | null; restarted: number; devices: number; missing: number }
interface Problem { device_id: number; hostname: string; name: string; state: number; output: string | null; since: string | null; last_check: string | null; acknowledged: boolean }
interface OutageRow { id: number; hostname: string; status: number; layer: number; gone: string; back: string | null; booted: string | null; restarted: boolean }
interface Detail extends Outage { rows: OutageRow[]; problems: Problem[]; silent: Problem[] }

const LAYERS = ["Network", "Proxmox hosts", "Servers and containers"];
const seconds = (a: string, b: string) => (new Date(b).getTime() - new Date(a).getTime()) / 1000;
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function Reading({ item }: { item?: Item }) {
  if (!item) return <span className="text-muted">–</span>;
  return <span className={item.state ? stateText(item.state) : "text-fg2"}>{item.output}</span>;
}

function Servers() {
  const { data, error } = useQuery({ queryKey: ["health", "servers"], queryFn: () => api<Server[]>("/plugins/health/servers"), refetchInterval: 60_000 });
  if (error) return <Card><Empty>The Server health plugin is disabled.</Empty></Card>;
  if (!data) return <Card><Empty>Loading…</Empty></Card>;
  if (!data.length) return <Card><Empty>Nothing read yet. The clocks appear after the next poll.</Empty></Card>;
  const bad = data.filter((s) => s.state > 0).length;
  const bare = data.filter((s) => !s.health_script).length;
  return (
    <>
      <div className={`text-sm font-medium ${bad ? "text-warn" : "text-ok"}`}>
        {bad ? `${plural(bad, "server")} ${bad === 1 ? "needs" : "need"} attention` : "All clocks, disks and restarts are fine"}
      </div>
      <Card>
        <table className="tbl">
          <thead><tr><th>Server</th><th>Clock</th><th className={hideSm}>Last restart</th><th className={hideMd}>Disks</th></tr></thead>
          <tbody>
            {data.map((s) => (
              <tr key={s.id}>
                <td>
                  <span className="inline-flex items-center gap-2"><StateDot state={s.state} /><Link className="link" to={`/devices/${s.id}`}>{s.hostname}</Link></span>
                  {!!s.health_script?.state && <div className={`text-xs ${stateText(s.health_script.state)}`}>Health script: {s.health_script.output}</div>}
                </td>
                <td>
                  <Reading item={s.clock} />
                  {s.time_sync && <div className={`text-xs ${s.time_sync.state ? stateText(s.time_sync.state) : "text-muted"}`}>{s.time_sync.output}</div>}
                  {s.restart && <div className="sm:hidden text-xs mt-1"><Reading item={s.restart} /></div>}
                  {s.disks.filter((d) => d.state).map((d) => <div key={d.name} className={`md:hidden text-xs mt-1 ${stateText(d.state)}`}>{d.name}: {d.output}</div>)}
                </td>
                <td className={hideSm}><Reading item={s.restart} /></td>
                <td className={hideMd}>
                  {!s.disks.length ? <span className="text-muted">–</span> : s.disks.map((d) => (
                    <div key={d.name} className="text-xs py-0.5"><span className="text-strong">{d.name.replace(/^Disk /, "")}</span>{" "}
                      <span className={d.state ? stateText(d.state) : "text-muted"}>{d.output}</span></div>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      {bare > 0 && <div className="text-xs text-muted">Containers use the clock and disks of their host, so they are not listed. A dash means the device doesn't report it: on Linux servers a small script adds it, see docs/SERVER-HEALTH.md.</div>}
    </>
  );
}

function ProblemList({ rows, silent }: { rows: Problem[]; silent?: boolean }) {
  return (
    <table className="tbl">
      <tbody>
        {rows.map((p) => (
          <tr key={`${p.device_id}-${p.name}`}>
            <td className="w-0"><StateBadge state={silent ? 3 : p.state} small /></td>
            <td>
              <span className="text-strong">{p.name}</span> on <Link className="link" to={`/devices/${p.device_id}`}>{p.hostname}</Link>
              <div className="text-xs text-muted">{silent ? `Last measured ${fmtDateTime(p.last_check)}` : <>{p.output} · since {fmtDateTime(p.since)}{p.acknowledged && " · acknowledged"}</>}</div>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function OutageDetail({ id }: { id: number }) {
  const { data: o, error } = useQuery({ queryKey: ["health", "outage", id], queryFn: () => api<Detail>(`/plugins/health/outages/${id}`), refetchInterval: 30_000 });
  if (error) return <Card><Empty>{(error as Error).message}</Empty></Card>;
  if (!o) return <Card><Empty>Loading…</Empty></Card>;
  const todo = o.problems.filter((p) => !p.acknowledged).length + o.silent.length;
  const tone = o.missing ? "text-crit" : todo ? "text-warn" : "text-ok";
  return (
    <>
      <div>
        <div className={`font-medium ${tone}`}>
          {o.missing ? `${plural(o.missing, "device")} of ${o.devices} still missing` : todo ? `All ${o.devices} devices are back, ${plural(todo, "thing")} to check` : `All ${o.devices} devices are back and nothing is left to check`}
        </div>
        <div className="text-sm text-muted">
          {fmtDateTime(o.start)} – {o.end ? `${fmtDateTime(o.end)}, ${fmtElapsed(seconds(o.start, o.end))}` : "now"} · {o.restarted ? `${plural(o.restarted, "device")} restarted` : "no device restarted: only the monitoring or the network was away"}
        </div>
      </div>
      {o.problems.length > 0 && <Card title="Problems that started with it"><ProblemList rows={o.problems} /></Card>}
      {o.silent.length > 0 && <Card title="Not measured since"><ProblemList rows={o.silent} silent /></Card>}
      {LAYERS.map((name, layer) => {
        const rows = o.rows.filter((r) => r.layer === layer);
        if (!rows.length) return null;
        const back = rows.filter((r) => r.back).length;
        return (
          <Card key={name} title={name} actions={<span className={`text-xs font-normal ${back < rows.length ? "text-crit" : "text-muted"}`}>{back} of {rows.length} back</span>}>
            <table className="tbl">
              <thead><tr><th>Device</th><th className={hideSm}>Last seen</th><th>Started</th><th>Seen again</th><th className={hideMd}>Away</th></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td><span className="inline-flex items-center gap-2"><StateDot state={r.status} /><Link className="link" to={`/devices/${r.id}`}>{r.hostname}</Link></span></td>
                    <td className={`${hideSm} whitespace-nowrap`}>{fmtDateTime(r.gone)}</td>
                    <td>{r.restarted && r.booted ? fmtDateTime(r.booted) : <span className="text-muted">{r.back ? "kept running" : "–"}</span>}</td>
                    <td>{r.back ? fmtDateTime(r.back) : <span className="text-crit">not yet</span>}</td>
                    <td className={`${hideMd} whitespace-nowrap tabular-nums`}>{fmtElapsed(seconds(r.gone, r.back ?? new Date().toISOString()))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        );
      })}
      <div className="text-xs text-muted">Devices are measured every 5 minutes, so "Seen again" can be up to 5 minutes late. "Started" is the device's own start time.</div>
    </>
  );
}

function Outages() {
  const [params, setParams] = useSearchParams();
  const { data, error } = useQuery({ queryKey: ["health", "outages"], queryFn: () => api<Outage[]>("/plugins/health/outages"), refetchInterval: 60_000 });
  if (error) return <Card><Empty>The Server health plugin is disabled.</Empty></Card>;
  if (!data) return <Card><Empty>Loading…</Empty></Card>;
  if (!data.length) return <Card><Empty>No outage seen. One is listed when three or more devices are away at the same time.</Empty></Card>;
  const key = Number(params.get("outage")) || data[0].key;
  return (
    <>
      <label className="flex flex-wrap items-center gap-2 text-sm text-fg2">Outage
        <select className="input w-auto max-w-full" value={key} onChange={(e) => setParams({ view: "outages", outage: e.target.value }, { replace: true })}>
          {data.map((o) => <option key={o.key} value={o.key}>{fmtDateTime(o.start)} · {plural(o.devices, "device")} · {o.end ? fmtElapsed(seconds(o.start, o.end)) : `going on, began ${fmtAgo(o.start)}`}</option>)}
        </select>
      </label>
      <OutageDetail id={key} />
    </>
  );
}

export default function Health() {
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "outages" ? "outages" : "servers";
  return (
    <>
      <PageHeader title="Server health" sub={view === "servers" ? "Wrong clocks, restarts after a power cut or crash, and failing disks." : "What came back after a power cut or network outage, when, and what still needs a look."}
        actions={<Segmented value={view} options={[["servers", "Servers"], ["outages", "Outages"]]} onChange={(v) => setParams(v === "outages" ? { view: v } : {})} />} />
      <Page>{view === "servers" ? <Servers /> : <Outages />}</Page>
    </>
  );
}
