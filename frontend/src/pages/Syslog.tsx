import { Fragment, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api, fmtDateTime, SyslogMsg } from "../api";
import { AIResult, AskAIButton, useAI, useAIJob } from "../components/AskAI";
import { Icon } from "../components/Icon";
import { Page, PageHeader } from "../components/Layout";
import { Card, Empty, hideMd, hideSm } from "../components/ui";

const SEVERITY = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"];
const SEV_CLS = ["text-crit", "text-crit", "text-crit", "text-crit", "text-warn", "text-accent", "text-fg2", "text-muted"];

/** Who sent it: the device's name in NETsync, else the name in the message, else the address. */
const senderName = (m: SyslogMsg) => m.device_name ?? m.hostname ?? m.source_ip;

function Sender({ m, className = "" }: { m: SyslogMsg; className?: string }) {
  const from = `${m.device_id ? "" : "Not a device in NETsync · "}sent from ${m.source_ip}`;
  return m.device_id
    ? <Link className={`link font-medium ${className}`} title={from} to={`/devices/${m.device_id}/syslog`}>{senderName(m)}</Link>
    : <span className={`text-fg2 ${className}`} title={from}>{senderName(m)}{m.hostname && <span className="text-muted"> · {m.source_ip}</span>}</span>;
}

/** AI cell: sticker when an analysis exists, "Ask AI" for warning-or-worse lines. */
function SyslogAI({ m, onOpen }: { m: SyslogMsg; onOpen: () => void }) {
  const ai = useAI();
  if (!ai?.enabled) return null;
  const title = `AI · ${m.hostname ?? m.source_ip} · ${SEVERITY[m.severity]}`;
  if (m.ai) {
    const busy = m.ai.status === "pending" || m.ai.status === "running";
    return (
      <>
        <button onClick={onOpen} title={busy ? "AI is analysing" : m.ai.status === "error" ? "AI analysis failed" : "AI explanation"}
          className={`inline-flex items-center justify-center w-6 h-6 rounded-full ${m.ai.status === "error" ? "bg-crit/10 text-crit" : "bg-accent/15 text-accent"}`}>
          <Icon name="sparkles" className={`w-3.5 h-3.5 ${busy ? "animate-pulse" : ""}`} />
        </button>
      </>
    );
  }
  if (m.severity > 4) return null;
  return <AskAIButton compact target={{ kind: "syslog", syslog_id: m.id, syslog_time: m.time }} title={title} />;
}

/** Inline AI explanation under a syslog row. */
function SyslogAIDetail({ jobId }: { jobId: number }) {
  const ai = useAI();
  const { data: job } = useAIJob(jobId);
  return (
    <div className="max-w-3xl py-2 flex gap-3">
      <span className="w-7 h-7 rounded-full bg-accent/15 text-accent inline-flex items-center justify-center shrink-0">
        <Icon name="sparkles" className="w-3.5 h-3.5" />
      </span>
      <div className="flex-1 min-w-0">
        <div className="text-xs mb-1.5"><span className="font-medium text-strong">{ai?.name || "NETsync AI"}</span>
          <span className="ml-2 text-xxs font-semibold px-1.5 rounded bg-accent/15 text-accent">AI</span></div>
        <AIResult job={job} />
      </div>
    </div>
  );
}

export function SyslogTable({ rows, showDevice }: { rows: SyslogMsg[]; showDevice?: boolean }) {
  const ai = useAI();
  const [open, setOpen] = useState<number | null>(null);
  const cols = 4 + (showDevice ? 1 : 0) + (ai?.enabled ? 1 : 0);
  return (
    <table className="tbl text-xs">
      <thead><tr>
        <th className={`w-40 ${showDevice ? hideSm : ""}`}>Time</th>{showDevice && <th className={hideSm}>Server</th>}
        <th className={`w-20 ${showDevice ? hideSm : ""}`}>Severity</th><th className={`w-36 ${hideMd}`}>Program</th><th>Message</th>
        {ai?.enabled && <th className="w-12 text-right">AI</th>}
      </tr></thead>
      <tbody>
        {rows.map((m) => {
          const hasAI = !!m.ai && ai?.enabled;
          const isOpen = hasAI && open === m.id;
          return (
            <Fragment key={m.id}>
              <tr className={hasAI ? "cursor-pointer" : ""} onClick={() => hasAI && setOpen(isOpen ? null : m.id)}>
                <td className={`whitespace-nowrap text-muted tabular-nums ${showDevice ? hideSm : ""}`}>
                  <div className="flex items-center gap-1.5">
                    {hasAI && <Icon name="chevron" className={`w-3 h-3 transition-transform ${isOpen ? "rotate-90" : ""}`} />}
                    {fmtDateTime(m.time)}
                  </div>
                </td>
                {showDevice && (
                  <td className={`whitespace-nowrap ${hideSm}`} onClick={(e) => e.stopPropagation()}>
                    <Sender m={m} />
                  </td>
                )}
                <td className={`font-medium ${SEV_CLS[m.severity]} ${showDevice ? hideSm : ""}`}>{SEVERITY[m.severity]}</td>
                <td className={`truncate max-w-[9rem] text-fg2 ${hideMd}`}>{m.program}</td>
                <td className="[overflow-wrap:anywhere] font-mono text-fg">
                  {showDevice && (
                    <div className="sm:hidden font-sans mb-1">
                      <div className="flex justify-between gap-3">
                        <span onClick={(e) => e.stopPropagation()}><Sender m={m} /></span>
                        <span className={`font-medium ${SEV_CLS[m.severity]}`}>{SEVERITY[m.severity]}</span>
                      </div>
                      <div className="text-muted">{fmtDateTime(m.time)}{m.program && ` · ${m.program}`}</div>
                    </div>
                  )}
                  {m.message}
                </td>
                {ai?.enabled && <td className="text-right" onClick={(e) => e.stopPropagation()}><SyslogAI m={m} onOpen={() => setOpen(m.id)} /></td>}
              </tr>
              {isOpen && m.ai && (
                <tr><td colSpan={cols} className="bg-inset/40 px-4 sm:pl-10"><SyslogAIDetail jobId={m.ai.job_id} /></td></tr>
              )}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}

interface Filters {
  senders: { device_id: number | null; source_ip: string | null; name: string; count: number }[];
  programs: { name: string; count: number }[];
}

const PERIODS: [string, string][] = [["1", "Last hour"], ["24", "Last 24 hours"], ["168", "Last 7 days"], ["720", "Last 30 days"], ["", "All time"]];
/** "4-" = warning and worse, "4" = only warning. */
const LEVELS: [string, string][] = [["", "All severities"],
  ...[2, 3, 4, 5].map((n): [string, string] => [`${n}-`, `${SEVERITY[n]} and worse`]),
  ...SEVERITY.map((s, n): [string, string] => [String(n), `only ${s}`])];
const STEP = 200;
const MAX = 2000;

export default function Syslog() {
  // filters live in the address, so a filtered view can be bookmarked or shared
  const [params, setParams] = useSearchParams();
  const get = (k: string) => params.get(k) ?? "";
  const server = get("server"), program = get("program"), level = get("level"), search = get("q");
  const hours = params.get("hours") ?? "24";
  const [q, setQ] = useState(search);
  const [limit, setLimit] = useState(STEP);
  const set = (change: Record<string, string>) => {
    setLimit(STEP);
    setParams((old) => {
      const p = new URLSearchParams(old);
      for (const [k, v] of Object.entries(change)) if (v || k === "hours") p.set(k, v); else p.delete(k);
      return p;
    }, { replace: true });
  };

  const sender: Record<string, string> = server.startsWith("ip:") ? { source_ip: server.slice(3) } : server ? { device_id: server } : {};
  const query = (o: Record<string, string>) => new URLSearchParams(Object.entries(o).filter(([, v]) => v)).toString();
  const { data: f } = useQuery({
    queryKey: ["syslog-filters", hours, server],
    queryFn: () => api<Filters>(`/syslog/filters?${query({ hours: hours || String(24 * 3650), ...sender })}`),
    refetchInterval: 60_000, placeholderData: keepPreviousData,
  });
  const { data = [], isLoading } = useQuery({
    queryKey: ["syslog", "all", hours, server, program, level, search, limit],
    queryFn: () => api<SyslogMsg[]>(`/syslog?${query({
      limit: String(limit), hours, program, q: search, ...sender,
      ...(level.endsWith("-") ? { max_severity: level.slice(0, -1) } : { severity: level }),
    })}`),
    refetchInterval: 10_000, placeholderData: keepPreviousData,
  });

  const active = !!(server || program || level || search || hours !== "24");
  const senders = f?.senders ?? [], programs = f?.programs ?? [];
  const key = (s: Filters["senders"][number]) => (s.device_id ? String(s.device_id) : `ip:${s.source_ip}`);
  const box = "input py-1.5 text-xs w-full sm:w-auto sm:max-w-[16rem]";

  return (
    <>
      <PageHeader title="Syslog" sub="Messages received on UDP/TCP 514" />
      <Page>
        <div className="grid grid-cols-2 sm:flex sm:flex-wrap items-center gap-2 mb-3">
          <select aria-label="Server" className={box} value={server} onChange={(e) => set({ server: e.target.value, program: "" })}>
            <option value="">All servers</option>
            {server && !senders.some((s) => key(s) === server) && <option value={server}>Selected server (no messages)</option>}
            {senders.map((s) => <option key={key(s)} value={key(s)}>{s.name} ({s.count})</option>)}
          </select>
          <select aria-label="Severity" className={box} value={level} onChange={(e) => set({ level: e.target.value })}>
            {LEVELS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <select aria-label="Program" className={box} value={program} onChange={(e) => set({ program: e.target.value })}>
            <option value="">All programs</option>
            {program && !programs.some((p) => p.name === program) && <option value={program}>{program} (0)</option>}
            {programs.map((p) => <option key={p.name} value={p.name}>{p.name} ({p.count})</option>)}
          </select>
          <select aria-label="Period" className={box} value={hours} onChange={(e) => set({ hours: e.target.value })}>
            {PERIODS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <form onSubmit={(e) => { e.preventDefault(); set({ q: q.trim() }); }} className="col-span-2 sm:flex-1 sm:min-w-[12rem]">
            <input aria-label="Search messages" className="input py-1.5 text-xs w-full" placeholder="Search messages, then Enter…" value={q}
              onChange={(e) => { setQ(e.target.value); if (!e.target.value && search) set({ q: "" }); }} />
          </form>
          {active && <button className="btn text-xs py-1.5 col-span-2" onClick={() => { setQ(""); setLimit(STEP); setParams({}, { replace: true }); }}>Clear filters</button>}
        </div>
        <Card>
          {isLoading ? <Empty>Loading…</Empty> : data.length ? <SyslogTable rows={data} showDevice />
            : <Empty>{active ? "No messages match these filters" : "No messages in the last 24 hours"}</Empty>}
        </Card>
        {data.length >= limit && limit < MAX && (
          <div className="text-center mt-3"><button className="btn text-xs" onClick={() => setLimit(Math.min(limit + 300, MAX))}>Show more</button></div>
        )}
      </Page>
    </>
  );
}
