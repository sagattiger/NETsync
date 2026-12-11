/** Scheduled maintenance: downtime for a whole group or some devices, optionally announced to the customers. */
import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, Device, fmtDateTime } from "../api";
import { Icon } from "../components/Icon";
import { Page, PageHeader } from "../components/Layout";
import { Card, Empty, Modal } from "../components/ui";
import { useMe } from "./probes/shared";

interface Maint {
  id: string; start: string; end: string; comment: string | null; author: string | null; notify: boolean;
  service_only: boolean; devices: { id: number; hostname: string }[];
}
interface Group { id: number; name: string }

/** "2026-12-11T14:30" for a datetime-local input, in the browser's time zone. */
const localInput = (d: Date) => new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);

function status(m: Maint, now: number): ["planned" | "running" | "done", string] {
  const s = new Date(m.start).getTime(), e = new Date(m.end).getTime();
  if (now < s) return ["planned", "pill text-accent bg-accent/[.12] border-accent/40"];
  if (now <= e) return ["running", "pill pill-warn"];
  return ["done", "pill text-muted bg-inset border-line"];
}

function ScheduleForm({ onClose, email }: { onClose: () => void; email: boolean }) {
  const qc = useQueryClient();
  const { data: groups } = useQuery({ queryKey: ["groups"], queryFn: () => api<Group[]>("/groups") });
  const { data: devices } = useQuery({ queryKey: ["devices"], queryFn: () => api<Device[]>("/devices") });
  const start0 = new Date(Date.now() + 60 * 60_000); start0.setMinutes(0, 0, 0);
  const [f, setF] = useState({ target: "group" as "group" | "devices", group_id: "", device_ids: [] as number[],
    start: localInput(start0), end: localInput(new Date(start0.getTime() + 2 * 3600_000)), comment: "", notify: true });
  const [filter, setFilter] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const shown = (devices ?? []).filter((d) => !filter || d.hostname.toLowerCase().includes(filter.toLowerCase()));
  const toggle = (id: number) => setF({ ...f, device_ids: f.device_ids.includes(id) ? f.device_ids.filter((x) => x !== id) : [...f.device_ids, id] });
  const ready = f.start && f.end && (f.target === "group" ? !!f.group_id : f.device_ids.length > 0);

  const save = async () => {
    setErr(""); setBusy(true);
    try {
      await api("/maintenance", { body: {
        group_id: f.target === "group" ? Number(f.group_id) : null, device_ids: f.target === "devices" ? f.device_ids : [],
        start: new Date(f.start).toISOString(), end: new Date(f.end).toISOString(), comment: f.comment || null, notify: f.notify } });
      qc.invalidateQueries({ queryKey: ["maintenance"] });
      onClose();
    } catch (e) { setErr((e as Error).message); }
    setBusy(false);
  };

  return (
    <Modal title="Schedule maintenance" onClose={onClose} wide>
      <div className="space-y-4 text-sm">
        <div className="flex gap-4">
          {(["group", "devices"] as const).map((t) => (
            <label key={t} className="flex items-center gap-2"><input type="radio" checked={f.target === t} onChange={() => setF({ ...f, target: t })} />
              {t === "group" ? "A whole group" : "Pick devices"}</label>
          ))}
        </div>
        {f.target === "group" ? (
          <div><label className="label">Group</label>
            <select className="input w-full" value={f.group_id} onChange={(e) => setF({ ...f, group_id: e.target.value })}>
              <option value="">Choose…</option>
              {(groups ?? []).map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
            </select>
            <p className="text-xs text-muted mt-1">Every device in the group, as it is now.</p></div>
        ) : (
          <div>
            <div className="flex items-center gap-2 mb-1.5"><label className="label mb-0 flex-1">Devices ({f.device_ids.length} picked)</label>
              <input className="input h-8 w-48" placeholder="Filter" value={filter} onChange={(e) => setFilter(e.target.value)} /></div>
            <div className="border border-line rounded-lg max-h-56 overflow-auto divide-y divide-line">
              {shown.map((d) => (
                <label key={d.id} className="flex items-center gap-2 px-3 py-1.5 hover:bg-inset cursor-pointer">
                  <input type="checkbox" checked={f.device_ids.includes(d.id)} onChange={() => toggle(d.id)} />
                  <span className="text-strong">{d.hostname}</span><span className="text-xs text-muted">{d.ip}</span>
                </label>
              ))}
              {!shown.length && <div className="px-3 py-2 text-muted">No devices</div>}
            </div>
          </div>
        )}
        <div className="grid sm:grid-cols-2 gap-3">
          <div><label className="label">Starts</label><input className="input w-full" type="datetime-local" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></div>
          <div><label className="label">Ends</label><input className="input w-full" type="datetime-local" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></div>
        </div>
        <div><label className="label">Message</label>
          <textarea className="input w-full h-20" placeholder="e.g. Router firmware upgrade. Internet may drop for up to 10 minutes."
            value={f.comment} onChange={(e) => setF({ ...f, comment: e.target.value })} /></div>
        <label className="flex items-start gap-2">
          <input type="checkbox" className="mt-0.5" checked={f.notify} onChange={(e) => setF({ ...f, notify: e.target.checked })} />
          <span>Tell the customers<span className="block text-xs text-muted">Customer accounts in these devices' groups see it in
            NETsync{email ? " and get an email with the time, the message and their devices" : ""}. They get another email if you cancel it.</span></span>
        </label>
        {f.notify && !email && <p className="text-xs text-warn">Email isn't set up on this server (NETSYNC_SMTP_* in .env), so customers only see it in NETsync.</p>}
        <p className="text-xs text-muted">During maintenance problems don't send alerts, and the time doesn't count against availability reports.</p>
        {err && <div className="text-crit text-xs">{err}</div>}
        <div className="flex justify-end gap-2"><button className="btn" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" disabled={!ready || busy} onClick={save}>Schedule</button></div>
      </div>
    </Modal>
  );
}

export default function Maintenance() {
  const qc = useQueryClient();
  const me = useMe();
  const canEdit = me?.role === "admin" || me?.role === "operator";
  const { data } = useQuery({ queryKey: ["maintenance", "list"], queryFn: () => api<{ maintenance: Maint[]; email: boolean }>("/maintenance"),
    refetchInterval: 60_000 });
  const [open, setOpen] = useState(false);
  const now = Date.now();
  const list = useMemo(() => {
    const rows = data?.maintenance ?? [];
    const rank = (m: Maint) => ({ running: 0, planned: 1, done: 2 })[status(m, now)[0]];
    return [...rows].sort((a, b) => rank(a) - rank(b) || (rank(a) === 2 ? b.start.localeCompare(a.start) : a.start.localeCompare(b.start)));
  }, [data, now]);

  const cancel = async (m: Maint) => {
    const future = new Date(m.end).getTime() > Date.now();
    if (!confirm(`${future ? "Cancel" : "Delete"} this maintenance on ${m.devices.length} device${m.devices.length === 1 ? "" : "s"}?`
      + (future && m.notify ? "\n\nThe customers who were told get a cancellation email." : ""))) return;
    try { await api(`/maintenance/${m.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["maintenance"] }); }
    catch (e) { alert((e as Error).message); }
  };

  return (
    <>
      <PageHeader title="Maintenance" sub="Planned work: no alerts, not counted against availability, and customers are told"
        actions={canEdit && <button className="btn btn-primary" onClick={() => setOpen(true)}><Icon name="plus" className="w-3.5 h-3.5" /> Schedule maintenance</button>} />
      <Page>
        <Card>
          {!list.length ? <Empty>No maintenance planned. Schedule one for a group or some devices.</Empty> : (
            <table className="tbl">
              <thead><tr><th>Status</th><th>When</th><th>Devices</th><th>Message</th><th>By</th><th /></tr></thead>
              <tbody>
                {list.map((m) => {
                  const [st, cls] = status(m, now);
                  return (
                    <tr key={m.id}>
                      <td><span className={cls}>{st}</span></td>
                      <td className="text-sm whitespace-nowrap">{fmtDateTime(m.start)}<div className="text-xs text-muted">to {fmtDateTime(m.end)}</div></td>
                      <td className="text-sm max-w-xs"><span title={m.devices.map((d) => d.hostname).join(", ")}>
                        {m.devices.length === 1 ? m.devices[0].hostname : `${m.devices.length} devices`}</span>
                        {m.devices.length > 1 && <div className="text-xs text-muted truncate">{m.devices.map((d) => d.hostname).join(", ")}</div>}</td>
                      <td className="text-sm max-w-sm"><div className="line-clamp-2">{m.comment ?? <span className="text-muted">-</span>}</div>
                        {m.notify && <div className="text-xs text-muted mt-0.5"><Icon name="bell" className="w-3 h-3 inline" /> customers told</div>}</td>
                      <td className="text-xs text-fg2">{m.author ?? "-"}</td>
                      <td className="text-right">{canEdit && <button className="btn h-7 text-xs" onClick={() => cancel(m)}>{st === "done" ? "Delete" : "Cancel"}</button>}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </Card>
      </Page>
      {open && <ScheduleForm onClose={() => setOpen(false)} email={!!data?.email} />}
    </>
  );
}
