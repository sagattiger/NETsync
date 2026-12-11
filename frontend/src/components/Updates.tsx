/** NETsync updates (admins): newer code on GitHub, and the Update now button. */
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmtAgo } from "../api";
import { Icon } from "./Icon";
import { Card } from "./ui";

export interface UpdateCheck {
  version: string; commit: string | null; checked_at: number; error: string | null;
  available: boolean | null; behind: number | null; latest: string | null; diverged?: boolean;
  commits: { sha: string; message: string; date: string | null }[];
}
interface Progress {
  status: "idle" | "running" | "done" | "error"; log: string; exit_code: number | null;
  started: string | null; finished: string | null; supported?: boolean; reason?: string;
}

/** The update check, shared by the About page and the dot on the About icon. The server asks GitHub at most hourly. */
export function useUpdateCheck(enabled = true) {
  return useQuery({ queryKey: ["updates"], queryFn: () => api<UpdateCheck>("/updates"), enabled,
    staleTime: 15 * 60_000, refetchInterval: 60 * 60_000, retry: false });
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** After the update: wait until the restarted API answers, then load the new UI. */
async function reloadWhenBack() {
  for (let i = 0; i < 120; i++) {
    await sleep(3000);
    try {
      const r = await fetch("/api/health", { cache: "no-store" });
      if (r.ok) { window.location.reload(); return; }
    } catch { /* still restarting */ }
  }
}

export function UpdatesCard({ github }: { github: string }) {
  const qc = useQueryClient();
  const { data: u } = useUpdateCheck();
  const [checking, setChecking] = useState(false);
  const [started, setStarted] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const reloading = useRef(false);
  const { data: p } = useQuery({
    queryKey: ["updates", "progress"], queryFn: () => api<Progress>("/updates/progress"), retry: false,
    // while it runs the API and installer restart, so failed polls are expected: keep asking
    refetchInterval: (q) => (started || q.state.data?.status === "running" ? 2000 : false),
  });
  const running = p?.status === "running" || (started && p?.status !== "done" && p?.status !== "error");

  useEffect(() => {
    if (started && p?.status === "done" && !reloading.current) { reloading.current = true; reloadWhenBack(); }
    if (started && p?.status === "error") setStarted(false);
  }, [started, p?.status]);

  const check = async () => {
    setChecking(true); setErr(null);
    try { qc.setQueryData(["updates"], await api<UpdateCheck>("/updates?refresh=true")); }
    catch (e) { setErr((e as Error).message); }
    setChecking(false);
  };
  const update = async () => {
    if (!confirm("Update NETsync now?\n\nIt downloads the new code, rebuilds and restarts NETsync. This takes a few minutes, "
      + "and NETsync is unavailable for about a minute while it restarts. Monitoring resumes by itself.")) return;
    setErr(null);
    try { await api("/updates/apply", { method: "POST" }); setStarted(true); qc.invalidateQueries({ queryKey: ["updates", "progress"] }); }
    catch (e) { setErr((e as Error).message); }
  };

  const supported = p?.supported !== false;
  const log = (p?.log ?? "").trim().split("\n").slice(-40).join("\n");

  return (
    <Card title={<span className="flex items-center gap-2"><Icon name="download" className="w-4 h-4" /> Updates</span>}>
      <div className="p-4 space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex-1 min-w-[14rem] text-sm">
            {running ? <span className="text-strong">Updating… NETsync reloads by itself when it's done.</span>
              : !u ? <span className="text-muted">Checking GitHub…</span>
              : u.error ? <span className="text-warn">{u.error}</span>
              : u.available ? <span className="text-strong">{u.behind} new {u.behind === 1 ? "change" : "changes"} on GitHub (latest {u.latest})</span>
              : u.available === false ? <span className="text-fg2">NETsync is up to date.</span>
              : <span className="text-fg2">This build has no commit, so it can't compare. Latest on GitHub: {u.latest}</span>}
            {u && !running && <div className="text-xs text-muted mt-0.5">Checked {fmtAgo(new Date(u.checked_at * 1000).toISOString())}</div>}
          </div>
          <button className="btn" onClick={check} disabled={checking || running}>{checking ? "Checking…" : "Check now"}</button>
          <button className={`btn ${u?.available ? "btn-primary" : ""}`} onClick={update}
            disabled={running || !supported || u?.available === false}
            title={!supported ? p?.reason : undefined}>Update now</button>
        </div>
        {!supported && <div className="text-xs text-muted">{p?.reason}</div>}
        {u?.diverged && <div className="text-xs text-warn">This server has commits GitHub doesn't: the update will stop rather than overwrite them.</div>}
        {err && <div className="text-sm text-crit">{err}</div>}
        {u?.available && !running && u.commits.length > 0 && (
          <ul className="text-sm divide-y divide-line border border-line rounded-md max-h-64 overflow-auto">
            {u.commits.map((c) => (
              <li key={c.sha} className="px-3 py-1.5 flex gap-3">
                <a href={`${github}/commit/${c.sha}`} target="_blank" rel="noopener noreferrer" className="font-mono text-xs text-accent hover:underline shrink-0 pt-0.5">{c.sha}</a>
                <span className="flex-1 text-fg">{c.message}</span>
                <span className="text-xs text-muted shrink-0 pt-0.5">{fmtAgo(c.date)}</span>
              </li>
            ))}
          </ul>
        )}
        {log && (running || p?.status === "error" || p?.status === "done") && (
          <div>
            {p?.status === "error" && <div className="text-sm text-crit mb-1">The last update failed (exit code {p.exit_code}). NETsync keeps running the old version.</div>}
            {p?.status === "done" && !started && <div className="text-xs text-muted mb-1">Last update finished {fmtAgo(p.finished)}.</div>}
            <pre className="text-xs bg-bg border border-line rounded-md p-2 max-h-64 overflow-auto whitespace-pre-wrap">{log}</pre>
          </div>
        )}
      </div>
    </Card>
  );
}
