/** On the device page: the reverse proxies (Zoraxy, Traefik) that run on this device, from the proxies plugin. */
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, fmtAgo, prefs } from "../../api";
import { Card, StateDot } from "../../components/ui";

interface Hosted {
  id: number; name: string; kind: "zoraxy" | "traefik"; enabled: boolean; device_id: number; state: string;
  version: string | null; sites: number; last_run: string | null; last_error: string | null; now: Record<string, number>;
}

const STATE_NUM: Record<string, number> = { OK: 0, WARN: 1, CRIT: 2, UNKNOWN: 3 };
const LABEL = { zoraxy: "Zoraxy", traefik: "Traefik" };

export default function ProxyCard({ deviceId }: { deviceId: number }) {
  const { data = [] } = useQuery({
    queryKey: ["proxies-hosted", deviceId], queryFn: () => api<Hosted[]>(`/plugins/proxies/hosted/${deviceId}`),
    refetchInterval: prefs.refreshMs(60_000), retry: false,  // plugin off or no access: no card
  });
  if (!data.length) return null;
  return (
    <Card title="Reverse proxy" actions={<Link className="link text-xs" to="/proxies">Proxies</Link>}>
      <table className="tbl"><tbody>
        {data.map((p) => {
          const n = p.now;
          const req = n.px_requests;
          return (
            <tr key={p.id}>
              <td>
                <div className="flex items-center gap-2">
                  <StateDot state={p.enabled ? STATE_NUM[p.state] ?? 3 : 3} />
                  <Link className="link font-medium" to={`/devices/${p.device_id}`}>{p.name}</Link>
                  <span className="text-xxs px-2 py-0.5 rounded-pill bg-chip text-fg2">{LABEL[p.kind]}{p.version ? ` ${p.version}` : ""}</span>
                  {!p.enabled && <span className="text-xxs text-muted">paused</span>}
                </div>
                <div className="text-xs text-muted mt-1 pl-4">
                  {p.sites} sites
                  {n.px_sites_down ? <span className="text-crit"> · {n.px_sites_down} down</span> : null}
                  {n.px_backends_down ? <span className="text-warn"> · {n.px_backends_down} backends down</span> : null}
                  {req != null && <> · {req >= 10 ? req.toFixed(0) : req.toFixed(2)} req/s</>}
                  {n.px_error_pct != null && <> · {n.px_error_pct.toFixed(1)}% 5xx</>}
                  {" · "}read {p.last_run ? fmtAgo(p.last_run) : "never"}
                </div>
                {p.last_error && <div className="text-xs text-crit pl-4">{p.last_error}</div>}
              </td>
            </tr>
          );
        })}
      </tbody></table>
    </Card>
  );
}
