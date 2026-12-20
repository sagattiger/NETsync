import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmtAgo, fmtBytes } from "../api";
import { Page, PageHeader } from "../components/Layout";
import PluginSettingsModal from "../components/PluginSettingsModal";
import { Card, Empty, hideMd, hideSm, StateBadge, Tile } from "../components/ui";
import { useMe } from "./probes/shared";

interface Job { id: string; storage: string; schedule: string; comment?: string | null; next_run?: number | null }
interface Loc { storage: string; count: number; newest: number; size: number; verify?: string | null }
interface Guest {
  vmid: number; name: string; type: string; node: string | null; status: string | null;
  device_id: number | null; host_id: number | null; jobs: Job[]; locations: Loc[];
  state: number | null; output: string; watched: boolean; reason: string | null; age_h: number | null;
}
interface Data {
  enabled: boolean; configured: boolean; warn_hours: number; crit_hours: number;
  status: { at: string; ok: boolean; error: string | null; errors: string[]; guests?: number } | null;
  guests: Guest[];
}

const iso = (sec: number) => new Date(sec * 1000).toISOString();
const REASON: Record<string, string> = {
  skip: "Not needed", vmid: "VMID range", stopped: "Stopped",
};
type Filter = "all" | "problems" | "unwatched";

function Newest({ g }: { g: Guest }) {
  const n = g.locations[0];
  if (!n) return <span className="text-muted">none</span>;
  return (
    <span className="whitespace-nowrap" title={new Date(n.newest * 1000).toLocaleString()}>
      <span className="text-strong">{fmtAgo(iso(n.newest))}</span>
      <span className="text-muted"> · {n.storage} · {fmtBytes(n.size)}</span>
      {n.verify === "failed" && <span className="text-crit"> · verify failed</span>}
    </span>
  );
}

function Copies({ g }: { g: Guest }) {
  const main = new Set(g.jobs.map((j) => j.storage));
  const copies = g.locations.filter((l) => !main.has(l.storage));
  if (!g.jobs.length || !copies.length) return <span className="text-muted">–</span>;
  return (
    <span className="flex flex-col">
      {copies.map((c) => (
        <span key={c.storage} className="whitespace-nowrap" title={`${c.count} backups kept`}>{c.storage} <span className="text-muted">· {fmtAgo(iso(c.newest))}</span></span>
      ))}
    </span>
  );
}

export default function Backups() {
  const me = useMe();
  const admin = me?.role === "admin";
  const qc = useQueryClient();
  const [settings, setSettings] = useState(false);
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState("");
  const { data, isLoading, error } = useQuery({
    queryKey: ["backups"], queryFn: () => api<Data>("/plugins/backups/guests"), refetchInterval: 60_000,
  });
  const run = useMutation({
    mutationFn: () => api<{ ok: boolean; message: string }>("/plugins/backups/run", { method: "POST" }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["backups"] }),
  });

  const guests = data?.guests ?? [];
  const watched = guests.filter((g) => g.watched);
  const count = (s: number) => watched.filter((g) => g.state === s).length;
  const shown = useMemo(() => guests.filter((g) => {
    if (filter === "problems" && !(g.watched && (g.state ?? 0) > 0)) return false;
    if (filter === "unwatched" && g.watched) return false;
    const t = q.trim().toLowerCase();
    return !t || `${g.vmid} ${g.name} ${g.node} ${g.jobs.map((j) => j.storage).join(" ")}`.toLowerCase().includes(t);
  }), [guests, filter, q]);

  return (
    <>
      <PageHeader title="Backups"
        sub={data ? `Newest backup of every Proxmox guest. Late after ${data.warn_hours} h (warning) and ${data.crit_hours} h (critical).` : "Newest backup of every Proxmox guest"}
        actions={admin && (
          <div className="flex gap-2">
            <button className="btn" onClick={() => setSettings(true)}>Settings</button>
            {data?.configured && <button className="btn btn-primary" disabled={run.isPending} onClick={() => run.mutate()}>{run.isPending ? "Reading…" : "Read now"}</button>}
          </div>
        )} />
      <Page>
        {error ? <Card><Empty>The Backups plugin is disabled.</Empty></Card>
          : isLoading || !data ? <Card><Empty>Loading…</Empty></Card>
          : !data.configured ? (
            <Card><Empty>
              Not set up yet. {admin
                ? <>Open <button className="link" onClick={() => setSettings(true)}>Settings</button> and add the Proxmox address and a read-only API token (role PVEAuditor).</>
                : "Ask an admin to connect the Proxmox cluster."}
            </Empty></Card>
          ) : (
            <>
              {data.status && (
                <div className={`text-sm ${data.status.ok ? "text-muted" : "text-crit"}`}>
                  {data.status.ok ? `Read ${fmtAgo(data.status.at)}` : `Last read failed ${fmtAgo(data.status.at)}: ${data.status.error}`}
                  {data.status.errors.length > 0 && <span className="text-warn"> · not read: {data.status.errors.join("; ")}</span>}
                </div>
              )}
              {run.data && !run.data.ok && <div className="text-sm text-crit">{run.data.message}</div>}
              <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
                <Tile label="Backed up" value={count(0)} tone={0} hint="newest backup in time" />
                <Tile label="Late" value={count(1)} tone={count(1) ? 1 : undefined} hint="warning" />
                <Tile label="Missing or very late" value={count(2)} tone={count(2) ? 2 : undefined} hint="critical" />
                <Tile label="Not alerted" value={guests.length - watched.length} hint="no backup needed, stopped or VMID range" />
              </div>
              <Card title={`Guests (${shown.length})`} actions={
                <div className="flex gap-2 items-center">
                  <input className="input w-40" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} />
                  <select className="input" value={filter} onChange={(e) => setFilter(e.target.value as Filter)}>
                    <option value="all">All</option><option value="problems">Problems</option><option value="unwatched">Not alerted</option>
                  </select>
                </div>}>
                {!shown.length ? <Empty>{guests.length ? "Nothing matches." : "No guests read yet."}</Empty> : (
                  <table className="table w-full">
                    <thead><tr>
                      <th>State</th><th>Guest</th><th className={hideMd}>Node</th><th className={hideSm}>Job</th>
                      <th>Newest backup</th><th className={hideMd}>Copies</th><th className={hideMd}>Kept</th>
                    </tr></thead>
                    <tbody>
                      {shown.map((g) => (
                        <tr key={g.vmid} className={g.watched ? "" : "opacity-70"}>
                          <td>{g.watched && g.state !== null
                            ? <StateBadge state={g.state} small />
                            : <span className="text-xxs text-muted whitespace-nowrap" title="Shown here, never alerted (plugin settings)">{REASON[g.reason ?? ""] ?? "–"}</span>}</td>
                          <td className="max-w-md">
                            <div className="flex items-baseline gap-2">
                              <span className="text-xxs text-muted tabular-nums w-14 shrink-0 whitespace-nowrap">{g.type === "qemu" ? "VM" : "CT"} {g.vmid}</span>
                              {g.device_id ? <Link className="link font-medium" to={`/devices/${g.device_id}`}>{g.name}</Link>
                                : <span className="text-fg2">{g.name}</span>}
                            </div>
                            {(g.state ?? 0) > 0 && <div className="text-xs text-muted pl-16">{g.output}</div>}
                          </td>
                          <td className={hideMd}>{g.host_id ? <Link className="link" to={`/devices/${g.host_id}`}>{g.node}</Link> : g.node}</td>
                          <td className={hideSm}>{g.jobs.length
                            ? g.jobs.map((j) => <div key={j.id} className="whitespace-nowrap" title={j.comment ?? ""}>{j.schedule} <span className="text-muted">→ {j.storage}</span></div>)
                            : <span className="text-muted">none</span>}</td>
                          <td><Newest g={g} /></td>
                          <td className={hideMd}><Copies g={g} /></td>
                          <td className={`${hideMd} tabular-nums`}>{g.locations.reduce((n, l) => n + l.count, 0)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </Card>
              <div className="text-xs text-muted">
                A guest counts as backed up by its newest backup on any storage, copies included. Each alerted guest has a
                "Backup" service on its device (or on its Proxmox host when NETsync does not monitor it), so problems,
                notifications and threshold rules (check "Backup age") work as for any other service.
              </div>
            </>
          )}
      </Page>
      {settings && <PluginSettingsModal name="backups" onClose={() => { setSettings(false); qc.invalidateQueries({ queryKey: ["backups"] }); }} />}
    </>
  );
}
