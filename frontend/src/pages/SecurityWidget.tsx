/** Security widget (security plugin): what to check, and which ports the internet can reach. Admins only, like the page. */
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, fmtAgo, prefs } from "../api";
import { Empty, StateBadge, stateText } from "../components/ui";
import { useMe } from "./probes/shared";

export interface Finding {
  id: number; host_key: string; label: string; device_id: number | null; source: "scan" | "traffic"; rule: string; severity: number; title: string;
  detail: { ips?: string[]; examples?: string[]; addresses?: number; ports?: number[] };
  first_seen: string; last_seen: string; closed_at: string | null; times: number;
  accepted_at: string | null; accepted_by: string | null; note: string | null; why: string | null; todo: string | null; law: string | null;
}
export interface Port { ip: string; port: number; service: string; product: string; version: string; probed: boolean; title: string; exposed: boolean; since: string; new: boolean }
export interface Host { key: string; label: string; device_id: number | null; vmid: number | null; customer: boolean; ips: string[]; ports: Port[]; scanned_at: string | null; error: string | null }
export interface SecurityData {
  enabled: boolean; alerts: boolean; customers_set: boolean;
  scan: { on: boolean; hour: number; days: number; installed: boolean; online: boolean; running: boolean; done: number; total: number; ended: string | null; failed: number; error: string | null };
  traffic: { on: boolean; ok: boolean; at: string | null; error: string | null; router: string | null; connections: number; machines: number };
  findings: Finding[]; hosts: Host[];
}

/** Each port once, also when the machine has it open on several addresses. */
export const portNumbers = (ports: Port[]) => [...new Set(ports.map((p) => p.port))].sort((a, b) => a - b);

export function SecurityBody({ data, limit = 5, compact }: { data: SecurityData; limit?: number; compact?: boolean }) {
  const open = data.findings.filter((f) => !f.closed_at && !f.accepted_at && f.severity > 0).sort((a, b) => b.severity - a.severity);
  const n = (severity: number) => open.filter((f) => f.severity === severity).length;
  const internet = data.hosts.map((h) => ({ ...h, open: portNumbers(h.ports.filter((p) => p.exposed)) })).filter((h) => h.open.length);
  const ports = data.hosts.reduce((sum, h) => sum + portNumbers(h.ports).length, 0);
  const fresh = data.hosts.flatMap((h) => portNumbers(h.ports.filter((p) => p.new)).map((port) => ({ h, port })));
  const { scan, traffic } = data;
  const trouble = scan.error ? "The port scan failed" : traffic.on && traffic.error ? "The router can't be read" : null;
  const tiles: [string, number, string, string][] = [
    ["Critical", n(2), n(2) ? stateText(2) : "text-strong", "/security"], ["Warnings", n(1), n(1) ? stateText(1) : "text-strong", "/security"],
    ["Open ports", ports, "text-strong", "/security?view=machines"], ["Internet", internet.reduce((s, h) => s + h.open.length, 0), "text-strong", "/security?view=machines"],
  ];
  return (
    <div className="px-5 pb-5 space-y-4">
      <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
        {trouble ? <span className="text-crit">{trouble}</span>
          : <span>{scan.running ? `Scanning ${scan.done} of ${scan.total}…` : scan.ended ? `Scanned ${fmtAgo(scan.ended)}` : "Not scanned yet"}</span>}
        {!data.alerts && <span className="ml-auto text-warn">Alerts are off</span>}
      </div>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(5.5rem,1fr))] gap-3 text-xs">
        {tiles.map(([label, value, tone, to]) => (
          <Link key={label} to={to} className="rounded-lg bg-inset px-3 py-2 min-w-0">
            <div className="text-muted truncate">{label}</div>
            <div className={`text-base font-semibold tabular-nums ${tone}`}>{value}</div>
          </Link>
        ))}
      </div>
      {!compact && (
        <>
          <div>
            <div className="text-xs font-semibold text-muted mb-1">To check</div>
            {!open.length ? <div className="text-sm text-muted">Nothing weak or suspicious found.</div> : (
              <ul className="divide-y divide-line text-sm">
                {open.slice(0, limit).map((f) => (
                  <li key={f.id} className="py-1.5 flex items-start gap-2.5">
                    <StateBadge state={f.severity} small />
                    <Link to="/security" className="min-w-0 flex-1 group">
                      <div className="text-fg group-hover:text-accent">{f.title}</div>
                      <div className="text-xs text-muted truncate">{f.label}</div>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
            {open.length > limit && <Link to="/security" className="link text-xs">{open.length - limit} more</Link>}
          </div>
          {internet.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-muted mb-1">Open to the internet</div>
              <ul className="divide-y divide-line text-xs">
                {internet.map((h) => (
                  <li key={h.key} className="py-1.5 flex justify-between gap-3">
                    <span className="text-fg truncate">{h.label}</span><span className="font-mono text-muted text-right">{h.open.join(" ")}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {fresh.length > 0 && (
            <div className="text-xs text-muted"><span className="font-semibold">New ports:</span>{" "}
              {fresh.slice(0, 6).map(({ h, port }) => `${h.label} ${port}`).join(", ")}{fresh.length > 6 && ` and ${fresh.length - 6} more`}</div>
          )}
        </>
      )}
    </div>
  );
}

export function SecurityWidget({ limit, compact }: { limit?: number | null; compact?: boolean }) {
  const me = useMe();
  const admin = me?.role === "admin";
  const { data, error } = useQuery({
    queryKey: ["security"], queryFn: () => api<SecurityData>("/plugins/security"), enabled: admin, refetchInterval: prefs.refreshMs(60_000),
  });
  if (me && !admin) return <Empty>Only admins can see security findings.</Empty>;
  if (error) return <Empty>Security plugin not available</Empty>;
  if (!data) return <Empty>Loading…</Empty>;
  return <SecurityBody data={data} limit={limit ?? 5} compact={compact} />;
}
