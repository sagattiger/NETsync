/** WAN links widget (wan plugin): the internet links side by side, which one carries the traffic, and the last change. */
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, fmtAgo, fmtBps, prefs } from "../api";
import { Empty, StateBadge } from "../components/ui";

export interface WanLink {
  interface: string; name: string; main: boolean; active: boolean; up: boolean; state: number; output: string;
  checks: number; checks_up: number; rtt: number | null; jitter: number | null; loss: number | null;
  in_bps: number | null; out_bps: number | null; address?: string | null;
  down_since: string | null; active_since: string | null; outages_30d: number; downtime_30d: number;
}
export interface WanSpan {
  id: number; kind: "active" | "down"; interface: string; name: string; note: string;
  started_at: string; ended_at: string | null; seen_at: string;
}
export interface WanData {
  enabled: boolean; configured: boolean; allowed: boolean; at: string | null; ok: boolean; error: string | null;
  router: string | null; device_id: number | null; active: string | null; links: WanLink[]; history: WanSpan[];
}

export const useWan = () => useQuery({
  queryKey: ["wan"], queryFn: () => api<WanData>("/plugins/wan/status"), refetchInterval: prefs.refreshMs(30_000),
});

export const fmtMs = (v: number | null) => (v == null ? "–" : `${v < 10 ? v.toFixed(1) : Math.round(v)} ms`);
export const fmtLoss = (v: number | null) => (v == null ? "–" : `${v < 10 && v % 1 ? v.toFixed(1) : Math.round(v)} %`);

/** One sentence about where the traffic goes, with its state. */
export function wanSummary(d: WanData): { state: number; text: string } {
  const on = d.links.find((l) => l.active);
  if (!d.active) return { state: 2, text: "No link carries the internet traffic" };
  if (!on) return { state: 1, text: `Traffic goes out through ${d.active}` };
  return on.main ? { state: on.state, text: `Traffic on ${on.name}` } : { state: 1, text: `Traffic moved to ${on.name} (backup)` };
}

export function InUse() {
  return <span className="pill text-xxs px-2 py-0.5 bg-accent/15 border-accent/40 text-strong whitespace-nowrap">In use</span>;
}

export function WanWidget({ compact }: { compact?: boolean }) {
  const { data, isLoading, error } = useWan();
  if (error) return <Empty>WAN links not available</Empty>;
  if (isLoading || !data) return <Empty>Loading…</Empty>;
  if (!data.allowed) return <Empty>You don't have access to this router.</Empty>;
  if (!data.links.length) return <Empty>{data.error ?? "No links yet."} <Link className="link" to="/wan">Set up</Link></Empty>;
  const last = data.history.find((h) => h.kind === "active" && !h.ended_at);
  const sum = wanSummary(data);
  return (
    <div className="px-4 pb-4 space-y-3">
      <div className="flex items-center gap-2 text-xs">
        <span className={sum.state === 0 ? "text-ok" : sum.state === 2 ? "text-crit font-medium" : "text-warn font-medium"}>{sum.text}</span>
        <span className={`ml-auto whitespace-nowrap ${data.ok ? "text-faint" : "text-crit"}`} title={data.error ?? undefined}>
          {data.ok ? fmtAgo(data.at) : "not up to date"}
        </span>
      </div>
      <div className="grid gap-3 grid-cols-[repeat(auto-fit,minmax(11rem,1fr))]">
        {data.links.map((l) => (
          <Link key={l.interface} to="/wan" className="rounded-lg bg-inset px-3 py-2.5 block hover:bg-active/40 min-w-0">
            <div className="flex items-center gap-2 min-w-0">
              <span className="text-sm font-semibold text-strong truncate">{l.name}</span>
              {l.active && <InUse />}
              <span className="ml-auto"><StateBadge state={l.state} small label={l.up ? "UP" : "DOWN"} /></span>
            </div>
            <div className="mt-1.5 text-xs text-fg2 tabular-nums">↓ {fmtBps(l.in_bps)} <span className="text-faint">·</span> ↑ {fmtBps(l.out_bps)}</div>
            {!compact && <div className="text-xs text-muted tabular-nums">{fmtMs(l.rtt)} · {fmtLoss(l.loss)} loss</div>}
            {!l.up && <div className="text-xs text-crit mt-1">{l.output}{l.down_since && ` · went down ${fmtAgo(l.down_since)}`}</div>}
          </Link>
        ))}
      </div>
      {!compact && last && <div className="text-xs text-muted">On {last.name} since {new Date(last.started_at).toLocaleString()}</div>}
    </div>
  );
}
