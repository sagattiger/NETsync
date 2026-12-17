import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, auth, Group } from "../api";
import { PageHeader } from "../components/Layout";
import { Card, Empty, Modal } from "../components/ui";

interface User {
  id: number; username: string; email: string | null; role: string; is_active: boolean; groups: Group[];
  customer: boolean; home_dashboard_id: number | null; totp_enabled?: boolean;
}
interface GroupRow extends Group { home_dashboard_id?: number | null; report_monthly?: boolean; report_to?: string | null }
interface DashRef { id: number; name: string }

export default function Users() {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [groupName, setGroupName] = useState("");
  const [busy, setBusy] = useState<number | null>(null);
  const [reportFor, setReportFor] = useState<GroupRow | null>(null);
  const { data: users = [] } = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users") });
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => api<GroupRow[]>("/groups") });
  const { data: dashboards = [] } = useQuery({ queryKey: ["dashboards"], queryFn: () => api<DashRef[]>("/dashboards") });
  const dashName = (id: number | null | undefined) => dashboards.find((d) => d.id === id)?.name;

  async function addGroup() {
    if (!groupName) return;
    await api("/groups", { body: { name: groupName } });
    setGroupName("");
    qc.invalidateQueries({ queryKey: ["groups"] });
  }

  async function setGroupHome(g: GroupRow, id: number | null) {
    await api(`/groups/${g.id}`, { method: "PATCH", body: { home_dashboard_id: id } });
    qc.invalidateQueries({ queryKey: ["groups"] });
  }

  async function buildFromGroup(g: GroupRow) {
    const home = confirm(`Build a dashboard from the devices of ${g.name}.\n\nAlso make it the Home page of everyone in ${g.name}?`);
    setBusy(g.id);
    try {
      const d = await api<DashRef>(`/dashboards/from-group/${g.id}`, { body: { home } });
      qc.invalidateQueries({ queryKey: ["dashboards"] });
      qc.invalidateQueries({ queryKey: ["groups"] });
      nav(`/dashboards/${d.id}`);
    } finally { setBusy(null); }
  }

  return (
    <>
      <PageHeader title="Users & groups" sub="Viewers and operators only see devices in their groups; customers also don't see internal tools"
        actions={<button className="btn btn-primary" onClick={() => setEditing("new")}>+ New user</button>} />
      <div className="px-4 sm:px-6 pb-8 grid xl:grid-cols-3 gap-4">
        <Card title="Users" className="xl:col-span-2">
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead><tr><th>User</th><th>Email</th><th>Role</th><th>Groups</th><th>Home</th><th></th></tr></thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id} className={u.is_active ? "" : "opacity-50"}>
                    <td className="font-medium">{u.username}</td><td>{u.email ?? "-"}</td>
                    <td className="whitespace-nowrap">
                      <span className="px-1.5 py-0.5 rounded bg-chip text-xxs uppercase">{u.role}</span>
                      {u.customer && <span className="ml-1 px-1.5 py-0.5 rounded bg-accent/15 text-accent text-xxs uppercase">customer</span>}
                      {u.totp_enabled && <span className="ml-1 px-1.5 py-0.5 rounded bg-ok/15 text-ok text-xxs uppercase" title="Two-factor login is on">2FA</span>}
                    </td>
                    <td className="text-xs">{u.role === "admin" ? "all" : u.groups.map((g) => g.name).join(", ") || "-"}</td>
                    <td className="text-xs text-muted">{dashName(u.home_dashboard_id) ?? "-"}</td>
                    <td className="text-right whitespace-nowrap">
                      <button className="text-xs text-muted hover:text-fg mr-3" onClick={() => setEditing(u)}>Edit</button>
                      <button className="text-xs text-muted hover:text-crit"
                        onClick={async () => {
                          if (!confirm(`Delete the user ${u.username}?`)) return;
                          await api(`/users/${u.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["users"] });
                        }}>
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <Card title="Device groups">
          {!groups.length && <Empty>No groups</Empty>}
          <div className="divide-y divide-line">
            {groups.map((g) => (
              <div key={g.id} className="p-3 space-y-2">
                <div className="flex items-center gap-2">
                  <span className="font-medium flex-1">{g.name}
                    {g.report_monthly && <span className="ml-1.5 px-1.5 py-0.5 rounded bg-chip text-xxs uppercase" title="Monthly availability report is emailed">report</span>}</span>
                  <button className="text-xs text-muted hover:text-fg" onClick={() => setReportFor(g)}>Report</button>
                  <button className="text-xs text-muted hover:text-fg" disabled={busy === g.id} onClick={() => buildFromGroup(g)}>
                    {busy === g.id ? "Building…" : "New dashboard"}
                  </button>
                  <button className="text-xs text-muted hover:text-crit"
                    onClick={async () => {
                      if (!confirm(`Delete the group ${g.name}?`)) return;
                      await api(`/groups/${g.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["groups"] });
                    }}>Delete</button>
                </div>
                <label className="flex items-center gap-2 text-xs text-muted">
                  Home page
                  <select className="input flex-1 py-1" value={g.home_dashboard_id ?? ""}
                    onChange={(e) => setGroupHome(g, e.target.value ? Number(e.target.value) : null)}>
                    <option value="">Their own</option>
                    {dashboards.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
                  </select>
                </label>
              </div>
            ))}
          </div>
          <div className="p-3 flex gap-2 border-t border-line">
            <input className="input flex-1" placeholder="New group name" value={groupName} onChange={(e) => setGroupName(e.target.value)} />
            <button className="btn" onClick={addGroup}>Add</button>
          </div>
        </Card>
      </div>
      {reportFor && <ReportSettings group={reportFor} onClose={() => { setReportFor(null); qc.invalidateQueries({ queryKey: ["groups"] }); }} />}
      {editing && <UserEditor user={editing === "new" ? null : editing} groups={groups} dashboards={dashboards}
        onClose={() => { setEditing(null); qc.invalidateQueries({ queryKey: ["users"] }); }} />}
    </>
  );
}

function UserEditor({ user, groups, dashboards, onClose }: { user: User | null; groups: Group[]; dashboards: DashRef[]; onClose: () => void }) {
  const [f, setF] = useState({
    username: user?.username ?? "", password: "", email: user?.email ?? "", role: user?.role ?? "viewer",
    group_ids: user?.groups.map((g) => g.id) ?? [] as number[], customer: user?.customer ?? false,
    home_dashboard_id: user?.home_dashboard_id ?? null as number | null, is_active: user?.is_active ?? true,
    reset_2fa: false,
  });
  const [error, setError] = useState("");
  const valid = user ? (!f.password || f.password.length >= 8) : (!!f.username && f.password.length >= 8);

  async function save() {
    try {
      const body = { email: f.email || null, role: f.role, group_ids: f.group_ids, customer: f.customer, home_dashboard_id: f.home_dashboard_id };
      if (user) {
        await api(`/users/${user.id}`, { method: "PATCH", body: { ...body, is_active: f.is_active, ...(f.password ? { password: f.password } : {}),
          ...(f.reset_2fa ? { reset_2fa: true } : {}) } });
      } else {
        await api("/users", { body: { ...body, username: f.username, password: f.password } });
      }
      onClose();
    } catch (e: any) { setError(e.message); }
  }

  return (
    <Modal title={user ? `Edit ${user.username}` : "New user"} onClose={onClose}>
      <div className="grid grid-cols-2 gap-3">
        <div><label className="label">Username</label>
          <input className="input w-full" value={f.username} disabled={!!user} onChange={(e) => setF({ ...f, username: e.target.value })} /></div>
        <div><label className="label">{user ? "New password (optional)" : "Password (min 8)"}</label>
          <input className="input w-full" type="password" autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></div>
        <div><label className="label">Email</label><input className="input w-full" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></div>
        <div><label className="label">Role</label>
          <select className="input w-full" value={f.role} disabled={f.customer} onChange={(e) => setF({ ...f, role: e.target.value })}>
            <option value="viewer">Viewer</option><option value="operator">Operator</option><option value="admin">Admin</option>
          </select></div>
        <label className="col-span-2 flex items-start gap-2 text-sm cursor-pointer">
          <input type="checkbox" className="mt-1" checked={f.customer}
            onChange={(e) => setF({ ...f, customer: e.target.checked, role: e.target.checked ? "viewer" : f.role })} />
          <span>Customer account
            <span className="block text-xs text-muted">Always a viewer. Sees only the devices, probes and syslog of their groups and the dashboards
              shared with them; no IP Book, Proxies, CrowdSec, Plugin store, Terminal or AI assistant.</span></span>
        </label>
        <div className="col-span-2"><label className="label">Groups</label>
          <div className="flex flex-wrap gap-2">
            {groups.map((g) => (
              <label key={g.id} className="btn cursor-pointer">
                <input type="checkbox" checked={f.group_ids.includes(g.id)}
                  onChange={(e) => setF({ ...f, group_ids: e.target.checked ? [...f.group_ids, g.id] : f.group_ids.filter((x) => x !== g.id) })} />
                {g.name}
              </label>
            ))}
            {!groups.length && <span className="text-xs text-muted">Create groups first to scope non-admin users</span>}
          </div></div>
        <div className="col-span-2"><label className="label">Home page</label>
          <select className="input w-full" value={f.home_dashboard_id ?? ""}
            onChange={(e) => setF({ ...f, home_dashboard_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">From their group, else their own</option>
            {dashboards.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
          <div className="text-xs text-muted mt-1">The dashboard is shared with them and they can't change it.</div></div>
        {user && <label className="col-span-2 flex items-center gap-2 text-sm cursor-pointer">
          <input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Active
        </label>}
        {user?.totp_enabled && <label className="col-span-2 flex items-start gap-2 text-sm cursor-pointer">
          <input type="checkbox" className="mt-1" checked={f.reset_2fa} onChange={(e) => setF({ ...f, reset_2fa: e.target.checked })} />
          <span>Turn off their two-factor login<span className="block text-xs text-muted">For a lost phone: they sign in with the password
            only and can set it up again in their profile.</span></span>
        </label>}
      </div>
      {error && <div className="text-crit text-xs mt-3">{error}</div>}
      <div className="mt-4 flex justify-end gap-2">
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn btn-primary" onClick={save} disabled={!valid}>{user ? "Save" : "Create"}</button>
      </div>
    </Modal>
  );
}

/** The last 12 months, newest first: ["2026-11", "November 2026"]. */
function months(): [string, string][] {
  const out: [string, string][] = [];
  const d = new Date(); d.setDate(1);
  for (let i = 0; i < 12; i++) {
    d.setMonth(d.getMonth() - 1);
    out.push([`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`, d.toLocaleDateString(undefined, { month: "long", year: "numeric" })]);
  }
  return out;
}

/** A group's monthly availability report: email on/off, extra addresses, preview and send now. */
function ReportSettings({ group, onClose }: { group: GroupRow; onClose: () => void }) {
  const [f, setF] = useState({ report_monthly: !!group.report_monthly, report_to: group.report_to ?? "" });
  const [month, setMonth] = useState(months()[0][0]);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const { data: rcpt, refetch } = useQuery({ queryKey: ["report-recipients", group.id],
    queryFn: () => api<{ to: string[]; email: boolean }>(`/reports/recipients/${group.id}`) });

  const save = async () => {
    setMsg(null);
    try {
      await api(`/groups/${group.id}`, { method: "PATCH", body: f });
      await refetch();
      setMsg({ ok: true, text: "Saved" });
    } catch (e) { setMsg({ ok: false, text: (e as Error).message }); }
  };
  const preview = async () => {
    const w = window.open("", "_blank");
    const r = await fetch(`/api/reports/groups/${group.id}/html?month=${month}`, { headers: { Authorization: `Bearer ${auth.token}` } });
    const html = await r.text();
    if (w) { w.document.open(); w.document.write(html); w.document.close(); }
  };
  const send = async () => {
    if (!confirm(`Email the ${months().find((m) => m[0] === month)?.[1]} report for ${group.name} now?`)) return;
    setBusy(true); setMsg(null);
    try {
      const r = await api<{ sent_to: string[] }>(`/reports/groups/${group.id}/send?month=${month}`, { method: "POST" });
      setMsg({ ok: true, text: `Sent to ${r.sent_to.join(", ")}` });
    } catch (e) { setMsg({ ok: false, text: (e as Error).message }); }
    setBusy(false);
  };

  return (
    <Modal title={`Availability report · ${group.name}`} onClose={onClose}>
      <div className="space-y-4 text-sm">
        <p className="text-xs text-muted">Uptime % per device and service, plus the month's problems. Scheduled maintenance
          doesn't count as down time.</p>
        <label className="flex items-start gap-2 cursor-pointer">
          <input type="checkbox" className="mt-0.5" checked={f.report_monthly} onChange={(e) => setF({ ...f, report_monthly: e.target.checked })} />
          <span>Email it every month<span className="block text-xs text-muted">On the 1st, for the month before.</span></span>
        </label>
        <div><label className="label">Also send to</label>
          <input className="input w-full" placeholder="noc@customer.com, manager@customer.com" value={f.report_to}
            onChange={(e) => setF({ ...f, report_to: e.target.value })} />
          <p className="text-xs text-muted mt-1">Members of the group who have an email address always get it
            {rcpt ? `: ${rcpt.to.length ? rcpt.to.join(", ") : "nobody yet"}` : ""}.</p></div>
        {rcpt && !rcpt.email && <p className="text-xs text-warn">Email isn't set up on this server (NETSYNC_SMTP_* in .env): nothing can be sent yet.</p>}
        <div className="flex justify-end"><button className="btn btn-primary" onClick={save}>Save</button></div>
        <div className="border-t border-line pt-4 flex flex-wrap items-center gap-2">
          <select className="input flex-1 min-w-[10rem]" value={month} onChange={(e) => setMonth(e.target.value)}>
            {months().map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <button className="btn" onClick={preview}>Preview</button>
          <button className="btn" onClick={send} disabled={busy || !rcpt?.email}>{busy ? "Sending…" : "Send now"}</button>
        </div>
        {msg && <div className={`text-xs ${msg.ok ? "text-ok" : "text-crit"}`}>{msg.text}</div>}
      </div>
    </Modal>
  );
}
