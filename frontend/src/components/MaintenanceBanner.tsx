/** Customers: maintenance planned on their devices (running now or in the next two weeks). */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, fmtDateTime } from "../api";
import { Icon } from "./Icon";

interface Upcoming { id: string; start: string; end: string; comment: string | null; active: boolean; devices: { id: number; hostname: string }[] }

export function MaintenanceBanner() {
  const { data } = useQuery({ queryKey: ["maintenance", "upcoming"], queryFn: () => api<Upcoming[]>("/maintenance/upcoming"),
    refetchInterval: 5 * 60_000 });
  const [hidden, setHidden] = useState<string[]>(() => JSON.parse(sessionStorage.getItem("netsync-maint-hidden") ?? "[]"));
  const shown = (data ?? []).filter((m) => !hidden.includes(m.id));
  if (!shown.length) return null;
  const hide = (id: string) => {
    const next = [...hidden, id];
    sessionStorage.setItem("netsync-maint-hidden", JSON.stringify(next));
    setHidden(next);
  };
  return (
    <div className="px-3 sm:px-5 pt-3 space-y-2">
      {shown.map((m) => (
        <div key={m.id} className={`card px-4 py-3 flex gap-3 items-start text-sm ${m.active ? "border-warn/60" : ""}`}>
          <Icon name="pause" className={`w-4 h-4 mt-0.5 shrink-0 ${m.active ? "text-warn" : "text-accent"}`} />
          <div className="flex-1 min-w-0">
            <div className="text-strong font-medium">{m.active ? "Maintenance in progress" : "Scheduled maintenance"}:
              {" "}{fmtDateTime(m.start)} to {fmtDateTime(m.end)}</div>
            {m.comment && <div className="text-fg2 mt-0.5 whitespace-pre-line">{m.comment}</div>}
            <div className="text-xs text-muted mt-1 truncate" title={m.devices.map((d) => d.hostname).join(", ")}>
              {m.devices.length === 1 ? m.devices[0].hostname : `${m.devices.length} devices: ${m.devices.map((d) => d.hostname).join(", ")}`}
            </div>
          </div>
          <button className="text-muted hover:text-fg" onClick={() => hide(m.id)} aria-label="Hide"><Icon name="x" className="w-4 h-4" /></button>
        </div>
      ))}
    </div>
  );
}
