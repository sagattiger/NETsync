import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, Group } from "../api";
import { PageHeader } from "../components/Layout";
import { Card, Empty, Modal } from "../components/ui";

interface User {
  id: number; username: string; email: string | null; role: string; is_active: boolean; groups: Group[];
  customer: boolean; home_dashboard_id: number | null;
}
interface GroupRow extends Group { home_dashboard_id?: number | null }
interface DashRef { id: number; name: string }

export default function Users() {
  const qc = useQueryClient();
  const nav = useNavigate();
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [groupName, setGroupName] = useState("");
  const [busy, setBusy] = useState<number | null>(null);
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
                  <span className="font-medium flex-1">{g.name}</span>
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
  });
  const [error, setError] = useState("");
  const valid = user ? (!f.password || f.password.length >= 8) : (!!f.username && f.password.length >= 8);

  async function save() {
    try {
      const body = { email: f.email || null, role: f.role, group_ids: f.group_ids, customer: f.customer, home_dashboard_id: f.home_dashboard_id };
      if (user) {
        await api(`/users/${user.id}`, { method: "PATCH", body: { ...body, is_active: f.is_active, ...(f.password ? { password: f.password } : {}) } });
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
              shared with them; no IP Book, CrowdSec, Plugin store, Terminal or AI assistant.</span></span>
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
      </div>
      {error && <div className="text-crit text-xs mt-3">{error}</div>}
      <div className="mt-4 flex justify-end gap-2">
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn btn-primary" onClick={save} disabled={!valid}>{user ? "Save" : "Create"}</button>
      </div>
    </Modal>
  );
}
