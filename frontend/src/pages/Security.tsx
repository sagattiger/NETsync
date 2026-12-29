/** Security (admins): weak or forbidden services found by the port scan, signs of abuse in the router's connections. */
import { Fragment, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmtAgo, fmtDateTime } from "../api";
import { Icon } from "../components/Icon";
import { Page, PageHeader } from "../components/Layout";
import PluginSettingsModal from "../components/PluginSettingsModal";
import { Card, Empty, hideMd, hideSm, Modal, Segmented, StateBadge, stateText, Tile } from "../components/ui";
import { useMe } from "./probes/shared";

interface Finding {
  id: number; host_key: string; label: string; device_id: number | null; source: "scan" | "traffic"; rule: string; severity: number; title: string;
  detail: { ips?: string[]; examples?: string[]; addresses?: number; ports?: number[] };
  first_seen: string; last_seen: string; closed_at: string | null; times: number;
  accepted_at: string | null; accepted_by: string | null; note: string | null; why: string | null; todo: string | null; law: string | null;
}
interface Port { ip: string; port: number; service: string; product: string; version: string; probed: boolean; title: string; exposed: boolean; since: string; new: boolean }
interface Host { key: string; label: string; device_id: number | null; vmid: number | null; customer: boolean; ips: string[]; ports: Port[]; scanned_at: string | null; error: string | null }
interface Data {
  enabled: boolean; alerts: boolean; customers_set: boolean;
  scan: { on: boolean; hour: number; days: number; installed: boolean; online: boolean; running: boolean; done: number; total: number; ended: string | null; failed: number; error: string | null };
  traffic: { on: boolean; ok: boolean; at: string | null; error: string | null; router: string | null; connections: number; machines: number };
  findings: Finding[]; hosts: Host[];
}
type View = "findings" | "machines" | "history";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function SeverityBadge({ severity }: { severity: number }) {
  return severity ? <StateBadge state={severity} small /> : <span className="pill text-xxs px-2 py-0.5 text-muted bg-inset border-line">NOTICE</span>;
}

function MachineName({ x }: { x: { label: string; device_id: number | null } }) {
  return x.device_id ? <Link className="link" to={`/devices/${x.device_id}`} onClick={(e) => e.stopPropagation()}>{x.label}</Link> : <span className="text-strong">{x.label}</span>;
}

function AcceptModal({ f, onClose, onDone }: { f: Finding; onClose: () => void; onDone: () => void }) {
  const [note, setNote] = useState("");
  const save = useMutation({ mutationFn: () => api(`/plugins/security/findings/${f.id}/accept`, { body: { note } }), onSuccess: () => { onDone(); onClose(); } });
  return (
    <Modal title="Mark as expected" onClose={onClose}>
      <div className="space-y-4">
        <div className="text-sm text-fg2"><span className="text-strong">{f.label}</span>: {f.title}. It sends no more alerts, unless it gets more serious.</div>
        <div>
          <label className="label" htmlFor="sec-note">Why is this fine? (optional)</label>
          <input id="sec-note" className="input w-full" autoFocus maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} onKeyDown={(e) => e.key === "Enter" && save.mutate()} />
        </div>
        {save.error && <div className="text-sm text-crit">{(save.error as Error).message}</div>}
        <div className="flex justify-end gap-2">
          <button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" disabled={save.isPending} onClick={() => save.mutate()}>Mark as expected</button>
        </div>
      </div>
    </Modal>
  );
}

function Details({ f, onAccept, onUndo }: { f: Finding; onAccept: () => void; onUndo: () => void }) {
  const { ips = [], examples = [], addresses = 0, ports = [] } = f.detail;
  const Line = ({ k, children }: { k: string; children: ReactNode }) => (
    <div className="sm:flex gap-3"><div className="w-28 shrink-0 text-muted">{k}</div><div className="min-w-0 break-words text-fg2">{children}</div></div>
  );
  return (
    <div className="space-y-1.5 text-sm py-1">
      {f.why && <Line k="Why">{f.why}</Line>}
      {f.todo && <Line k="What to do">{f.todo}</Line>}
      {f.law && <Line k="Law">{f.law}. A sign, not proof: a person has to judge it.</Line>}
      {ips.length > 0 && <Line k="Address"><span className="font-mono text-xs">{ips.join(", ")}</span></Line>}
      {examples.length > 0 && <Line k="Contacted"><span className="font-mono text-xs">{examples.join(", ")}</span>{addresses > examples.length && ` and ${addresses - examples.length} more`}{ports.length > 0 && ` · port ${ports.join(", ")}`}</Line>}
      <Line k="Seen">{fmtDateTime(f.first_seen)} – {fmtDateTime(f.last_seen)}{f.times > 1 && ` · came back ${f.times - 1}×`}</Line>
      {f.accepted_at && <Line k="Expected">Marked by {f.accepted_by} {fmtAgo(f.accepted_at)}{f.note && `: ${f.note}`}</Line>}
      {!f.closed_at && <div className="pt-1">{f.accepted_at ? <button className="btn text-xs" onClick={onUndo}>Not expected after all</button> : <button className="btn text-xs" onClick={onAccept}>Mark as expected</button>}</div>}
    </div>
  );
}

function Findings({ rows, empty, refresh }: { rows: Finding[]; empty: string; refresh: () => void }) {
  const [open, setOpen] = useState<number | null>(null);
  const [accept, setAccept] = useState<Finding | null>(null);
  const undo = useMutation({ mutationFn: (id: number) => api(`/plugins/security/findings/${id}/accept`, { method: "DELETE" }), onSettled: refresh });
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <>
      <table className="tbl">
        <thead><tr><th className="w-28">Level</th><th>Finding</th><th className={hideSm}>Machine</th><th className={hideMd}>Found by</th><th className={hideMd}>Since</th></tr></thead>
        <tbody>
          {rows.map((f) => (
            <Fragment key={f.id}>
              <tr className={`cursor-pointer ${f.accepted_at || f.closed_at ? "opacity-70" : ""}`} onClick={() => setOpen(open === f.id ? null : f.id)}>
                <td>
                  <button className="flex items-center gap-1.5" aria-expanded={open === f.id} aria-label={`Details: ${f.title}`}>
                    <Icon name="chevron" className={`w-3.5 h-3.5 text-muted transition-transform shrink-0 ${open === f.id ? "rotate-90" : ""}`} />
                    <SeverityBadge severity={f.severity} />
                  </button>
                </td>
                <td><span className="text-strong">{f.title}</span><div className="sm:hidden text-xs"><MachineName x={f} /></div></td>
                <td className={hideSm}><MachineName x={f} /></td>
                <td className={`${hideMd} text-muted`}>{f.source === "scan" ? "Port scan" : "Traffic"}</td>
                <td className={`${hideMd} text-muted whitespace-nowrap`}>{fmtAgo(f.first_seen)}</td>
              </tr>
              {open === f.id && <tr><td colSpan={5} className="bg-inset/40 px-4 sm:pl-10"><Details f={f} onAccept={() => setAccept(f)} onUndo={() => undo.mutate(f.id)} /></td></tr>}
            </Fragment>
          ))}
        </tbody>
      </table>
      {accept && <AcceptModal f={accept} onClose={() => setAccept(null)} onDone={refresh} />}
    </>
  );
}

function PortChip({ p }: { p: Port }) {
  const what = [p.product || p.service || "unknown", p.version].filter(Boolean).join(" ");
  return (
    <span title={`${p.ip}:${p.port} · ${what}${p.title ? ` · “${p.title}”` : ""}${p.probed ? "" : " (guessed from the number)"} · open since ${fmtDateTime(p.since)}`}
      className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs ${p.exposed ? "border-warn/50 bg-warn/10" : "border-line bg-inset"}`}>
      <span className="font-mono text-strong">{p.port}</span><span className="text-muted">{p.service || "?"}</span>
      {p.exposed && <span className="text-warn">internet</span>}{p.new && <span className="text-accent">new</span>}
    </span>
  );
}

function Machines({ hosts, busy, onScan }: { hosts: Host[]; busy: boolean; onScan: (ips: string[]) => void }) {
  const [q, setQ] = useState("");
  const [only, setOnly] = useState<"all" | "customers" | "internet">("all");
  const t = q.trim().toLowerCase();
  const rows = hosts.filter((h) => (only === "all" || (only === "customers" ? h.customer : h.ports.some((p) => p.exposed)))
    && (!t || `${h.label} ${h.ips.join(" ")} ${h.vmid ?? ""} ${h.ports.map((p) => `${p.port} ${p.service} ${p.product}`).join(" ")}`.toLowerCase().includes(t)));
  return (
    <>
      <div className="flex flex-wrap gap-2 items-center">
        <input className="input w-full sm:w-72" placeholder="Search a machine, address, port or program" aria-label="Search" value={q} onChange={(e) => setQ(e.target.value)} />
        <Segmented value={only} options={[["all", "All"], ["customers", "Customers"], ["internet", "Open to the internet"]]} onChange={setOnly} />
      </div>
      <Card>
        {!rows.length ? <Empty>{hosts.length ? "Nothing matches." : "Nothing scanned yet."}</Empty> : (
          <table className="tbl">
            <thead><tr><th>Machine</th><th>Open ports</th><th className={hideMd}>Scanned</th><th /></tr></thead>
            <tbody>
              {rows.map((h) => (
                <tr key={h.key}>
                  <td className="align-top">
                    <MachineName x={h} />{h.customer && <span className="ml-2 text-xxs text-accent">CUSTOMER</span>}
                    <div className="text-xs text-muted font-mono">{h.ips.join(" ")}</div>
                    {h.error && <div className="text-xs text-warn">{h.error}</div>}
                  </td>
                  <td>
                    <div className="flex flex-wrap gap-1">
                      {h.ports.filter((p, i, all) => all.findIndex((x) => x.port === p.port && x.exposed === p.exposed) === i).map((p) => <PortChip key={`${p.ip}-${p.port}`} p={p} />)}
                      {!h.ports.length && <span className="text-muted text-sm">{h.scanned_at ? "None" : "–"}</span>}
                    </div>
                  </td>
                  <td className={`${hideMd} text-muted whitespace-nowrap align-top`}>{h.scanned_at ? fmtAgo(h.scanned_at) : "never"}</td>
                  <td className="text-right align-top"><button className="btn text-xs" disabled={busy} onClick={() => onScan(h.ips)}>Scan</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

export default function Security() {
  const me = useMe();
  const admin = me?.role === "admin";
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [settings, setSettings] = useState(false);
  const view = (["machines", "history"].includes(params.get("view") ?? "") ? params.get("view") : "findings") as View;
  const { data, error } = useQuery({
    queryKey: ["security"], queryFn: () => api<Data>("/plugins/security"), enabled: admin,
    refetchInterval: (query) => (query.state.data?.scan.running ? 5_000 : 30_000),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["security"] });
  const scan = useMutation({ mutationFn: (ips: string[] | null) => api("/plugins/security/scan", { body: { ips } }), onSettled: () => { refresh(); setTimeout(refresh, 12_000); } });

  const open = data?.findings.filter((f) => !f.closed_at && !f.accepted_at) ?? [];
  const expected = data?.findings.filter((f) => !f.closed_at && f.accepted_at) ?? [];
  const history = (data?.findings.filter((f) => f.closed_at) ?? []).sort((a, b) => b.closed_at!.localeCompare(a.closed_at!));
  const serious = open.filter((f) => f.severity > 0), notices = open.filter((f) => !f.severity);
  const s = data?.scan, busy = !!s?.running || scan.isPending;

  return (
    <>
      <PageHeader title="Security" sub="Weak or forbidden services on your network, and machines that send spam, attack others or share files."
        actions={admin && data && (
          <div className="flex flex-wrap gap-2">
            <Segmented value={view} options={[["findings", "Findings"], ["machines", "Machines"], ["history", "History"]]} onChange={(v) => setParams(v === "findings" ? {} : { view: v })} />
            <button className="btn" onClick={() => setSettings(true)}>Settings</button>
            <button className="btn btn-primary" disabled={busy || !s?.online} onClick={() => scan.mutate(null)}>{s?.running ? `Scanning ${s.done} of ${s.total}…` : "Scan now"}</button>
          </div>
        )} />
      <Page>
        {me && !admin ? <Card><Empty>Only admins can see security findings.</Empty></Card>
          : error ? <Card><Empty>The Security plugin is disabled.</Empty></Card>
          : !data || !s ? <Card><Empty>Loading…</Empty></Card>
          : (
            <>
              {scan.error && <div className="text-sm text-crit">{(scan.error as Error).message}</div>}
              {!s.installed && <div className="card p-4 text-sm">To scan ports, install the <strong>Nmap scanner</strong> from the <Link className="link" to="/setup/store">Plugin store</Link>.</div>}
              {!data.alerts && <div className="text-sm text-warn">Alerts are off: findings are only shown here. Turn them on in Settings.</div>}
              {view === "findings" && (
                <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                  <Tile label="Critical" value={<span className={serious.some((f) => f.severity === 2) ? stateText(2) : ""}>{serious.filter((f) => f.severity === 2).length}</span>} />
                  <Tile label="Warnings" value={<span className={serious.some((f) => f.severity === 1) ? stateText(1) : ""}>{serious.filter((f) => f.severity === 1).length}</span>} />
                  <Tile label="Port scan" value={s.running ? `${s.done} of ${s.total}` : s.ended ? fmtAgo(s.ended) : "Never"}
                    hint={s.error ? <span className="text-crit">{s.error}</span> : `${plural(data.hosts.length, "machine")}${s.failed ? `, ${plural(s.failed, "address", "addresses")} failed` : ""}${s.on ? ` · nightly at ${s.hour}:00` : " · not scheduled"}`} />
                  <Tile label="Traffic watch" value={!data.traffic.on ? "Off" : data.traffic.ok ? "On" : data.traffic.at ? "Failing" : "Starting"}
                    hint={data.traffic.error ? <span className="text-crit">{data.traffic.error}</span> : data.traffic.ok ? `${data.traffic.connections} connections on ${data.traffic.router}, ${fmtAgo(data.traffic.at)}` : undefined} />
                </div>
              )}
              {view === "findings" && (
                <>
                  <Card title="To check"><Findings rows={serious} empty="Nothing weak or suspicious found." refresh={refresh} /></Card>
                  {notices.length > 0 && <Card title="Good to know" actions={<span className="text-xs font-normal text-muted">never alerted</span>}><Findings rows={notices} empty="" refresh={refresh} /></Card>}
                  {expected.length > 0 && <Card title="Marked as expected"><Findings rows={expected} empty="" refresh={refresh} /></Card>}
                  <div className="text-xs text-muted">NETsync sees ports, addresses and counters, never the content of a connection. Findings are signs for a person to check, not proof.</div>
                </>
              )}
              {view === "machines" && <Machines hosts={data.hosts} busy={busy || !s.online} onScan={(ips) => scan.mutate(ips)} />}
              {view === "history" && <Card title="Closed findings"><Findings rows={history} empty="Nothing closed yet." refresh={refresh} /></Card>}
            </>
          )}
      </Page>
      {settings && <PluginSettingsModal name="security" onClose={() => { setSettings(false); refresh(); }} />}
    </>
  );
}
