/** Admins: the addresses CrowdSec blocks right now, read live (never stored), with a search. */
import { useEffect, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api, prefs } from "../../api";
import { Card, Empty } from "../../components/ui";
import { fmtInt, scenarioLabel } from "./shared";

interface Ban { id: number; address: string; reason: string; origin: string; local: boolean; seconds_left: number | null; source: string }
interface Bans { total: number; bans: Ban[]; errors: string[]; sources: number }

function left(s: number | null) {
  if (s == null) return "–";
  if (s < 60) return "under 1 min";
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}

export default function BansCard() {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [all, setAll] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setQuery(text.trim()), 350);
    return () => clearTimeout(t);
  }, [text]);
  const everything = all || query !== ""; // a search always looks in both lists
  const { data, isLoading, error, isFetching } = useQuery({
    queryKey: ["crowdsec", "bans", query, everything],
    queryFn: () => api<Bans>("/plugins/crowdsec/bans", { method: "POST", body: { query, local_only: !everything } }),
    refetchInterval: prefs.refreshMs(60_000), placeholderData: keepPreviousData,
  });
  const complete = data && !data.errors.length;
  return (
    <Card title="Blocked addresses" flush={false}>
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <input className="input w-full sm:w-80" value={text} onChange={(e) => setText(e.target.value)} maxLength={64}
          aria-label="Search blocked addresses" placeholder="IP address or reason" autoComplete="off" spellCheck={false} />
        <label className={`flex items-center gap-2 text-sm ${query ? "text-muted" : "text-fg2"}`}>
          <input type="checkbox" checked={everything} disabled={query !== ""} onChange={(e) => setAll(e.target.checked)} />
          Include the community blocklist
        </label>
        <span className="text-xs text-muted" role="status">{isFetching ? "Reading…" : data ? `${fmtInt(data.total)} ${query ? "found" : "blocked"}` : ""}</span>
      </div>
      {data?.errors.map((e) => <div key={e} className="text-sm text-crit mb-2">{e}</div>)}
      {error ? <Empty>The list could not be read.</Empty>
        : isLoading || !data ? <Empty>Loading…</Empty>
        : !data.bans.length ? <Empty>{!complete ? "Not every source could be read, so this may be incomplete."
          : query ? `Nothing blocked matches "${query}".` : everything ? "Nothing is blocked now." : "None of your own detections is blocked now."}</Empty>
        : (
          <>
            <div className="overflow-auto max-h-[28rem]">
              <table className="tbl">
                <thead><tr><th>Address</th><th>Reason</th><th>List</th><th>Time left</th>{data.sources > 1 && <th>Source</th>}</tr></thead>
                <tbody>
                  {data.bans.map((b) => (
                    <tr key={`${b.source}-${b.address}`}>
                      <td className="font-mono text-xs">{b.address}</td>
                      <td className="text-xs" title={b.reason}>{scenarioLabel(b.reason)}</td>
                      <td className="text-xs">{b.local ? "Our detection" : "Community"}</td>
                      <td className="text-xs tabular-nums whitespace-nowrap">{left(b.seconds_left)}</td>
                      {data.sources > 1 && <td className="text-xs text-muted">{b.source}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {data.total > data.bans.length && <div className="text-xs text-muted mt-2">Showing the first {fmtInt(data.bans.length)} of {fmtInt(data.total)}. Search to find one.</div>}
          </>
        )}
    </Card>
  );
}
