/** Router configs (admins): saved versions of every MikroTik router's configuration, what changed, and a download. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmtAgo, fmtDateTime } from "../api";
import { Page, PageHeader } from "../components/Layout";
import PluginSettingsModal from "../components/PluginSettingsModal";
import { Card, Empty, hideMd, Modal } from "../components/ui";
import { useMe } from "./probes/shared";

interface Version {
  id: number; taken_at: string; last_seen: string; lines: number; version: string;
  change: { added: number; removed: number; sections: string[] } | null;
}
interface RouterRow {
  key: string; name: string; removed: boolean; saved_at: string | null; tried_at: string | null; error: string | null; versions: Version[];
}
interface Data { enabled: boolean; interval_h: number; routers: RouterRow[] }
interface Changes { from: Version | null; to: Version; sections: { section: string; lines: [string, string][] }[] }

const SHOWN = 10;

function Counts({ c }: { c: { added: number; removed: number } }) {
  return <span className="tabular-nums whitespace-nowrap"><span className="text-ok">+{c.added}</span> <span className="text-crit">−{c.removed}</span></span>;
}

function ChangesModal({ router, id, onClose }: { router: RouterRow; id: number; onClose: () => void }) {
  const [since, setSince] = useState("");
  const older = router.versions.filter((v) => v.id < id);
  const { data, error } = useQuery({
    queryKey: ["configs", "changes", id, since],
    queryFn: () => api<Changes>(`/plugins/configs/versions/${id}/changes${since ? `?since=${since}` : ""}`),
  });
  return (
    <Modal title={`${router.name} · what changed`} onClose={onClose} wide>
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-2 text-sm text-fg2">
          <span>Compared with</span>
          <select className="input" aria-label="Older version" value={since || String(older[0]?.id ?? "")} onChange={(e) => setSince(e.target.value)}>
            {older.map((v) => <option key={v.id} value={v.id}>{fmtDateTime(v.taken_at)}</option>)}
          </select>
        </div>
        {error ? <div className="text-sm text-crit">{(error as Error).message}</div>
          : !data ? <Empty>Loading…</Empty>
          : !data.sections.length ? <Empty>No difference.</Empty>
          : data.sections.map((s) => (
            <div key={s.section}>
              <div className="font-mono text-xs font-semibold text-strong mb-1">{s.section}</div>
              <div className="rounded-lg border border-line overflow-hidden font-mono text-xs">
                {s.lines.map(([op, text], i) => (
                  <div key={i} className={`flex gap-2 px-3 py-1 ${op === "+" ? "bg-ok/10" : "bg-crit/10"}`}>
                    <span className={`select-none ${op === "+" ? "text-ok" : "text-crit"}`} aria-label={op === "+" ? "added" : "removed"}>{op === "+" ? "+" : "−"}</span>
                    <span className="whitespace-pre-wrap break-all text-fg">{text}</span>
                  </div>
                ))}
              </div>
            </div>
          ))}
      </div>
    </Modal>
  );
}

const fetchVersion = (id: number) => api<Version & { router: string; content: string }>(`/plugins/configs/versions/${id}`);

function ConfigModal({ router, id, onClose }: { router: RouterRow; id: number; onClose: () => void }) {
  const [q, setQ] = useState("");
  const { data, error } = useQuery({ queryKey: ["configs", "version", id], queryFn: () => fetchVersion(id), gcTime: 0 });
  const t = q.trim().toLowerCase();
  const text = !data ? "" : t ? data.content.split("\n").filter((l) => l.startsWith("/") || l.toLowerCase().includes(t))
    .filter((l, i, all) => !l.startsWith("/") || (all[i + 1] !== undefined && !all[i + 1].startsWith("/"))).join("\n") : data.content;
  return (
    <Modal title={`${router.name}${data ? ` · ${fmtDateTime(data.taken_at)}` : ""}`} onClose={onClose} wide>
      {error ? <div className="text-sm text-crit">{(error as Error).message}</div> : !data ? <Empty>Loading…</Empty> : (
        <div className="space-y-3">
          <input className="input w-full sm:w-72" placeholder="Search in this configuration" value={q} onChange={(e) => setQ(e.target.value)} />
          <pre className="rounded-lg border border-line bg-inset p-3 text-xs font-mono whitespace-pre-wrap break-all max-h-[60vh] overflow-y-auto">{text || "Nothing matches."}</pre>
        </div>
      )}
    </Modal>
  );
}

function RouterCard({ r }: { r: RouterRow }) {
  const [open, setOpen] = useState<{ what: "changes" | "config"; id: number } | null>(null);
  const [all, setAll] = useState(false);
  const [err, setErr] = useState("");
  const oldest = r.versions[r.versions.length - 1]?.id;

  async function download(id: number) {
    setErr("");
    try {
      const v = await fetchVersion(id);
      const url = URL.createObjectURL(new Blob([v.content], { type: "text/plain" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `${v.router.replace(/[^\w.-]+/g, "_")}-${v.taken_at.slice(0, 10)}.rsc`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e: any) { setErr(e.message); }
  }

  return (
    <Card title={r.name} actions={<span className="text-xs font-normal text-muted">
      {r.removed ? "Removed from NETsync" : r.saved_at ? `Saved ${fmtAgo(r.saved_at)}` : "Not saved yet"}</span>}>
      {r.error && <div className="px-4 pt-3 text-sm text-crit">Last try failed {fmtAgo(r.tried_at)}: {r.error}</div>}
      {err && <div className="px-4 pt-3 text-sm text-crit">{err}</div>}
      {!r.versions.length ? <Empty>No version yet.</Empty> : (
        <table className="tbl">
          <thead><tr><th>Version of</th><th>Changed</th><th className={hideMd}>Unchanged until</th><th className={hideMd}>RouterOS</th><th /></tr></thead>
          <tbody>
            {(all ? r.versions : r.versions.slice(0, SHOWN)).map((v, i) => (
              <tr key={v.id}>
                <td className="whitespace-nowrap">{fmtDateTime(v.taken_at)}{i === 0 && <div className="text-xs text-ok">current</div>}</td>
                <td className="min-w-0">
                  {v.id === oldest ? <span className="text-muted">Oldest version, {v.lines} lines</span> : v.change ? (
                    <><Counts c={v.change} /><div className="text-xs text-muted font-mono break-words">
                      {v.change.sections.slice(0, 4).join(", ")}{v.change.sections.length > 4 && ` and ${v.change.sections.length - 4} more`}</div></>
                  ) : <span className="text-muted">–</span>}
                </td>
                <td className={`${hideMd} whitespace-nowrap`}>{fmtDateTime(v.last_seen)}</td>
                <td className={hideMd}>{v.version}</td>
                <td>
                  <div className="flex flex-wrap sm:flex-nowrap gap-1.5 justify-end">
                    {v.id !== oldest && <button className="btn text-xs" onClick={() => setOpen({ what: "changes", id: v.id })}>Changes</button>}
                    <button className="btn text-xs" onClick={() => setOpen({ what: "config", id: v.id })}>Open</button>
                    <button className="btn text-xs" onClick={() => download(v.id)}>Download</button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {!all && r.versions.length > SHOWN && <div className="p-3 text-center"><button className="link text-sm" onClick={() => setAll(true)}>Show all {r.versions.length} versions</button></div>}
      {open?.what === "changes" && <ChangesModal router={r} id={open.id} onClose={() => setOpen(null)} />}
      {open?.what === "config" && <ConfigModal router={r} id={open.id} onClose={() => setOpen(null)} />}
    </Card>
  );
}

export default function Configs() {
  const me = useMe();
  const admin = me?.role === "admin";
  const qc = useQueryClient();
  const [settings, setSettings] = useState(false);
  const { data, isLoading, error } = useQuery({
    queryKey: ["configs"], queryFn: () => api<Data>("/plugins/configs"), refetchInterval: 60_000, enabled: admin,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["configs"] });
  const run = useMutation({ mutationFn: () => api<{ ok: boolean; message: string }>("/plugins/configs/run", { method: "POST" }), onSettled: refresh });

  return (
    <>
      <PageHeader title="Router configs" sub={`The configuration of each MikroTik router${data ? `, saved every ${data.interval_h} h` : ""}. A new version is kept when something changed.`}
        actions={admin && (
          <div className="flex gap-2">
            <button className="btn" onClick={() => setSettings(true)}>Settings</button>
            <button className="btn btn-primary" disabled={run.isPending || !data?.routers.length} onClick={() => run.mutate()}>{run.isPending ? "Saving…" : "Save now"}</button>
          </div>
        )} />
      <Page>
        {me && !admin ? <Card><Empty>Only admins can see router configurations.</Empty></Card>
          : error ? <Card><Empty>The Router configs plugin is disabled.</Empty></Card>
          : isLoading || !data ? <Card><Empty>Loading…</Empty></Card>
          : (
            <>
              {run.data && <div className={`text-sm ${run.data.ok ? "text-ok" : "text-crit"}`}>{run.data.message}</div>}
              {!data.routers.length
                ? <Card><Empty>No router yet. Add a MikroTik under <Link className="link" to="/proxies">Proxies → Blocking on MikroTik</Link>; its sign-in is reused.</Empty></Card>
                : data.routers.map((r) => <RouterCard key={r.key} r={r} />)}
              <div className="text-xs text-muted">
                Passwords and keys are not in these copies, so a restored router needs them entered again. For a full restore also keep
                an encrypted backup file made on the router itself.
              </div>
            </>
          )}
      </Page>
      {settings && <PluginSettingsModal name="configs" onClose={() => { setSettings(false); refresh(); }} />}
    </>
  );
}
