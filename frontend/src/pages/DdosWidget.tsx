/** DDoS protection widget (proxies plugin): attacks mitigated and addresses blocked on MikroTik, for good, with the
 * country and reverse-DNS name of the latest blocked addresses. Same shape as the public API: admins and operators get
 * whole addresses, everybody else 203.0.113.x and only the domain of the name. */
import { useQuery } from "@tanstack/react-query";
import { api, fmtAgo, prefs } from "../api";
import { HBars, Kpi } from "../components/Charts";
import { Empty } from "../components/ui";

export interface DdosWidgetData {
  id: string; type: "ddos"; title: string; status: "ok" | "none"; attacking: boolean; since: string | null;
  attacks: number; mitigated: number; blocked: number; blocked_30d: number; active: number;
  months: [string, number, number][]; countries: { code: string; n: number }[];
  recent: { ip: string; country: string | null; name: string | null; at: string; auto: boolean; active: boolean }[];
  updated_at: string | null;
}

const fmt = (n: number | null | undefined) => (n == null ? "–" : Math.round(n).toLocaleString());

let regionNames: Intl.DisplayNames | null = null;
export function countryName(code: string | null) {
  if (!code) return "Unknown";
  try { regionNames ??= new Intl.DisplayNames(["en"], { type: "region" }); return regionNames.of(code) ?? code; } catch { return code; }
}

export function useDdosWidget(limit = 5) {
  return useQuery({
    queryKey: ["ddos", "widget", limit],
    queryFn: () => api<DdosWidgetData>(`/plugins/proxies/blocking/widget?limit=${limit}`),
    refetchInterval: prefs.refreshMs(60_000),
  });
}

function MonthBars({ months }: { months: [string, number, number][] }) {
  const max = Math.max(1, ...months.map(([, n]) => n));
  const label = (m: string) => new Date(`${m}-15T12:00:00`).toLocaleString(undefined, { month: "short" });
  return (
    <div className="flex items-end gap-1.5 h-20" role="img"
      aria-label={months.map(([m, n, a]) => `${m}: ${n} addresses blocked, ${a} attacks mitigated`).join(", ")}>
      {months.map(([m, n, a]) => (
        <div key={m} className="flex-1 flex flex-col items-center gap-1 min-w-0"
          title={`${m}: ${n.toLocaleString()} addresses blocked, ${a.toLocaleString()} attacks mitigated`}>
          <div className="w-full flex-1 flex items-end">
            <div className={`w-full rounded-t-[4px] ${n ? "bg-gradient-to-t from-ns-orange to-ns-amber" : "bg-ns-track"}`}
              style={{ height: `${n ? Math.max(6, (n / max) * 100) : 6}%` }} />
          </div>
          <span className="text-[10px] text-faint">{label(m)}</span>
        </div>
      ))}
    </div>
  );
}

export function DdosBody({ data, compact }: { data: DdosWidgetData; compact?: boolean }) {
  if (data.status === "none") return <Empty>No reverse proxy yet. Add one on the Proxies page.</Empty>;
  const since = data.since ? new Date(`${data.since}T12:00:00`).toLocaleDateString(undefined, { dateStyle: "medium" }) : null;
  const spark = data.months.map(([, n]) => n);
  return (
    <div>
      <div className="flex items-center gap-2 px-5 pt-1 text-xs text-muted">
        <span className={`h-2 w-2 rounded-full ${data.attacking ? "bg-crit animate-pulse" : "bg-ok"}`} />
        {data.attacking ? <span className="text-crit font-medium">Attack in progress: being mitigated</span> : <span>Protected</span>}
        {since && <span className="ml-auto">since {since}</span>}
      </div>
      <Kpi text={fmt(data.mitigated)} caption={`DDoS attacks mitigated · ${fmt(data.attacks)} detected`}
        spark={spark.some((v) => v) ? spark : undefined} />
      {!compact && (
        <div className="px-5 pb-5 space-y-4">
          <div className="grid grid-cols-3 gap-3 text-xs">
            {([["Addresses blocked", data.blocked], ["Blocked · 30 days", data.blocked_30d], ["Blocked now", data.active]] as [string, number][])
              .map(([label, n]) => (
                <div key={label} className="rounded-lg bg-inset px-3 py-2">
                  <div className="text-muted truncate">{label}</div>
                  <div className="text-base font-semibold text-strong tabular-nums">{fmt(n)}</div>
                </div>
              ))}
          </div>
          {data.months.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-muted mb-2">Addresses blocked per month</div>
              <MonthBars months={data.months} />
            </div>
          )}
          {data.countries.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-muted mb-2">Where the attackers were</div>
              <HBars items={data.countries.map((c) => ({ label: countryName(c.code), value: c.n, text: fmt(c.n) }))} />
            </div>
          )}
          {data.recent.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-muted mb-2">Latest blocked addresses</div>
              <ul className="divide-y divide-line text-xs">
                {data.recent.map((r, i) => (
                  <li key={`${r.ip}-${r.at}-${i}`} className="py-1.5 grid grid-cols-[auto_1fr_auto] items-center gap-x-3">
                    <span className="font-mono text-strong tabular-nums">{r.ip}</span>
                    <span className="text-muted truncate" title={r.name ?? undefined}>
                      {countryName(r.country)}{r.name ? ` · ${r.name}` : ""}
                    </span>
                    <span className="text-faint whitespace-nowrap" title={new Date(r.at).toLocaleString()}>
                      {r.active ? <span className="text-crit">blocked</span> : fmtAgo(r.at)}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function DdosWidget({ limit, compact }: { limit?: number | null; compact?: boolean }) {
  const { data, isLoading, error } = useDdosWidget(limit ?? 5);
  if (error) return <Empty>Reverse proxies plugin not available</Empty>;
  if (isLoading || !data) return <Empty>Loading…</Empty>;
  return <DdosBody data={data} compact={compact} />;
}
