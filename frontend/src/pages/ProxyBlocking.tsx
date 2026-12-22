/** Blocking attackers on MikroTik routers: the routers, what is blocked now and what was. Admins set it up and unblock. */
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmtAgo, fmtDateTime, prefs } from "../api";
import { Card, Empty, hideMd, hideSm, Modal, StateDot } from "../components/ui";
import { useDdosWidget } from "./DdosWidget";

interface Info { version?: string; rule?: boolean; networks?: number; connections?: number | null }
interface BlockRouter {
  id: number; name: string; enabled: boolean; last_check: string | null; last_error: string | null; info: Info | null;
  url?: string; verify_tls?: boolean; username?: string; has_password?: boolean;
}
interface Block { id: number; ip: string; rps: number | null; routers: string[]; by: string | null; at: string; expires: string; unblocked: string | null; active: boolean }
export interface Blocking { list: string; auto: boolean; minutes: number; ip_rps: number; bad_allow: string[]; active: number; routers: BlockRouter[]; blocks: Block[] }

const MASK = "********";
const ROOT = "/plugins/proxies/blocking";

export function useBlocking() {
  return useQuery({ queryKey: ["proxy-blocking"], queryFn: () => api<Blocking>(ROOT), refetchInterval: prefs.refreshMs(30_000) }).data;
}

/** Blocks one address after a question. Returns false when the admin changed their mind. */
export async function blockAddress(ip: string, sourceId: number, minutes: number) {
  if (!confirm(`Block ${ip} on your router for ${minutes} minutes? It can't reach anything behind the router in that time.`)) return false;
  await api(`${ROOT}/block`, { body: { ip, source_id: sourceId } });
  return true;
}

const setup = (list: string) => `/user/group/add name=netsync policy=read,write,api,rest-api
/user/add name=netsync group=netsync address=NETSYNC-ADDRESS/32 password="A-LONG-PASSWORD"
/ip/firewall/raw/add chain=prerouting action=drop in-interface-list=WAN src-address-list=${list} comment="NETsync: attackers"`;

/** What a check of the router found, in words. */
function findings(i: Info, list: string): { ok: boolean; text: string }[] {
  return [
    { ok: true, text: `Connected, RouterOS ${i.version}` },
    i.rule ? { ok: true, text: "The drop rule is there" } : { ok: false, text: `The drop rule for the list ${list} is missing or off: nothing would be blocked` },
    ...(i.connections == null ? [{ ok: false, text: "No Zoraxy proxy to look for" }]
      : i.connections > 0 ? [{ ok: true, text: `It sees ${i.connections.toLocaleString()} visitor connections to the proxy` }]
      : [{ ok: false, text: "It sees no visitor connections to the proxy. If that stays so, the traffic doesn't pass this router and nothing is blocked automatically" }]),
  ];
}

function RouterForm({ router, list, onClose }: { router?: BlockRouter; list: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({
    name: router?.name ?? "", url: router?.url ?? "https://", verify_tls: router?.verify_tls ?? true, username: router?.username ?? "netsync",
    password: router?.has_password ? MASK : "", enabled: router?.enabled ?? true,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [found, setFound] = useState<Info | null>(null);

  async function test() {
    setBusy(true); setError(""); setFound(null);
    try {
      const r = await api<Info & { ok: boolean; message?: string }>(`${ROOT}/routers/test`, { body: { ...f, name: f.name || "test", router_id: router?.id ?? null } });
      if (r.ok) setFound(r); else setError(r.message ?? "failed");
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }
  async function save() {
    setBusy(true); setError("");
    try {
      await api(router ? `${ROOT}/routers/${router.id}` : `${ROOT}/routers`, { method: router ? "PUT" : "POST", body: f });
      qc.invalidateQueries({ queryKey: ["proxy-blocking"] });
      onClose();
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }
  return (
    <Modal title={router ? "Edit MikroTik router" : "Add MikroTik router"} onClose={onClose}>
      <div className="space-y-4">
        <div>
          <div className="label">1. Once, in the router's terminal</div>
          <pre className="text-xs font-mono p-3 rounded-lg bg-inset border border-line overflow-x-auto whitespace-pre">{setup(list)}</pre>
          <div className="text-xs text-muted mt-1">
            Use NETsync's address and your own password. WAN must be your interface list for the internet side. HTTPS also needs a certificate on
            the www-ssl service: <a className="link" target="_blank" rel="noopener noreferrer" href="https://manual.mikrotik.com/docs/developer-guides/rest-api">MikroTik's guide</a>.
          </div>
        </div>
        <div className="label !mb-0">2. Here</div>
        <div className="grid sm:grid-cols-2 gap-3">
          <div>
            <label className="label">Name</label>
            <input className="input w-full" maxLength={64} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="e.g. Border router" />
          </div>
          <div>
            <label className="label">Address</label>
            <input className="input w-full" value={f.url} onChange={(e) => setF({ ...f, url: e.target.value })} placeholder="https://192.0.2.1" />
          </div>
          <div>
            <label className="label">User name</label>
            <input className="input w-full" autoComplete="off" value={f.username} onChange={(e) => setF({ ...f, username: e.target.value })} />
          </div>
          <div>
            <label className="label">Password</label>
            <input className="input w-full" type="password" autoComplete="new-password" value={f.password}
              onFocus={() => f.password === MASK && setF({ ...f, password: "" })}
              onBlur={() => router?.has_password && f.password === "" && setF({ ...f, password: MASK })}
              onChange={(e) => setF({ ...f, password: e.target.value })} />
          </div>
        </div>
        <div className="text-xs text-muted">Stored encrypted and never shown again.</div>
        {f.url.startsWith("http://") && <div className="text-xs text-warn">Over http:// the password crosses the network unencrypted. Use https:// if you can.</div>}
        {f.url.startsWith("https://") && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={f.verify_tls} onChange={(e) => setF({ ...f, verify_tls: e.target.checked })} /> Check its certificate (turn off for a self-signed one)
          </label>
        )}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} /> Enabled
        </label>
        {found && <ul className="text-sm space-y-1">{findings(found, list).map((x) => <li key={x.text} className={x.ok ? "text-ok" : "text-warn"}>{x.text}</li>)}</ul>}
        {error && <div className="text-sm text-crit">{error}</div>}
        <div className="flex justify-end gap-2">
          <button className="btn" disabled={busy || !f.url} onClick={test}>{busy ? "Working…" : "Test"}</button>
          <button className="btn btn-primary" disabled={busy || !f.name.trim() || !f.url} onClick={save}>Save</button>
        </div>
      </div>
    </Modal>
  );
}

export function BlockingCard({ b, admin }: { b: Blocking; admin: boolean }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<{ router?: BlockRouter } | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["proxy-blocking"] });
  const totals = useDdosWidget(5).data;
  if (!b.routers.length && !admin) return null;

  async function unblock(x: Block) {
    setBusy(x.id); setError("");
    try { await api(`${ROOT}/blocks/${x.id}/unblock`, { method: "POST" }); } catch (e: any) { setError(e.message); } finally { setBusy(null); refresh(); }
  }
  async function remove(r: BlockRouter) {
    if (!confirm(`Remove "${r.name}" from NETsync? Addresses already blocked there stay blocked until their time is over.`)) return;
    try { await api(`${ROOT}/routers/${r.id}`, { method: "DELETE" }); } catch (e: any) { setError(e.message); }
    refresh();
  }
  return (
    <Card title={<>Blocking on MikroTik <span className="font-normal text-muted ml-1">{b.active} blocked now</span></>}
      actions={admin && <button className="btn btn-sm" onClick={() => setForm({})}>Add router</button>}>
      <div className="p-4 space-y-3">
        <div className="text-xs text-muted">
          {!b.routers.length ? "Add your border router and NETsync blocks the addresses of an attack on it."
            : b.auto ? `Automatic: during an attack, an address with ${b.ip_rps} requests per second or more is blocked for ${b.minutes} minutes, if the router sees its connections too.`
            : "Automatic blocking is off in Settings. Admins can block an address from the attack's list."}
        </div>
        {totals && totals.blocked > 0 && (
          <div className="text-xs text-muted">
            All time: <b className="text-strong">{totals.mitigated.toLocaleString()}</b> attacks mitigated
            of {totals.attacks.toLocaleString()} detected, <b className="text-strong">{totals.blocked.toLocaleString()}</b> addresses
            blocked. Add the <i>DDoS protection</i> widget to a dashboard to show it to customers.
          </div>
        )}
        {b.bad_allow.length > 0 && <div className="text-sm text-crit">Automatic blocking is paused: “Never block” in Settings has entries that are no address or network: {b.bad_allow.join(", ")}</div>}
        {b.routers.map((r) => {
          const bad = r.last_error ?? (r.info?.version && !r.info.rule ? `the drop rule for the list ${b.list} is missing or off` : null);
          return (
            <div key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
              <StateDot state={!r.enabled || (!r.info?.version && !bad) ? 3 : bad ? 1 : 0} />
              <span className="font-medium text-strong">{r.name}</span>
              {r.info?.version && <span className="text-xs text-muted">RouterOS {r.info.version}</span>}
              {!r.enabled ? <span className="text-xs text-muted">off</span>
                : bad ? <span className="text-xs text-warn">{bad}</span>
                : <span className="text-xs text-muted">{r.last_check ? `ready, checked ${fmtAgo(r.last_check)}` : "checking…"}</span>}
              {admin && (
                <span className="ml-auto flex gap-1">
                  <button className="btn btn-sm" onClick={() => setForm({ router: r })}>Edit</button>
                  <button className="btn btn-sm" onClick={() => remove(r)}>Remove</button>
                </span>
              )}
            </div>
          );
        })}
        {error && <div className="text-sm text-crit">{error}</div>}
      </div>
      {b.blocks.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="tbl">
            <thead><tr><th>Address</th><th className={hideSm}>Blocked</th><th>Until</th><th className={hideMd}>By</th><th className={`text-right ${hideMd}`}>Requests</th><th /></tr></thead>
            <tbody>
              {b.blocks.map((x) => (
                <tr key={x.id} className={x.active ? "" : "opacity-60"}>
                  <td className="font-mono">{x.ip}</td>
                  <td className={`text-xs ${hideSm}`}>{fmtDateTime(x.at)}</td>
                  <td className="text-xs">{x.unblocked ? "unblocked" : x.active ? fmtDateTime(x.expires) : "over"}</td>
                  <td className={`text-xs ${hideMd}`}>{x.by ?? "automatic"}</td>
                  <td className={`text-right tabular-nums ${hideMd}`}>{x.rps == null ? "–" : `${x.rps.toFixed(0)}/s`}</td>
                  <td className="text-right">{admin && x.active && <button className="btn btn-sm" disabled={busy === x.id} onClick={() => unblock(x)}>{busy === x.id ? "…" : "Unblock"}</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : b.routers.length > 0 && <Empty>No address was blocked in the last 30 days.</Empty>}
      {form && <RouterForm router={form.router} list={b.list} onClose={() => setForm(null)} />}
    </Card>
  );
}
