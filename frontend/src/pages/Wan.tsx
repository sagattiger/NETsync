/** WAN links: the internet links of a MikroTik router side by side, their graphs, and the failover history. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, fmtAgo, fmtBps, fmtDateTime, fmtElapsed } from "../api";
import { Page, PageHeader } from "../components/Layout";
import { MetricChart } from "../components/MetricChart";
import PluginSettingsModal from "../components/PluginSettingsModal";
import { Card, Empty, hideSm, Segmented, StateBadge, stateText } from "../components/ui";
import { useMe } from "./probes/shared";
import { fmtLoss, fmtMs, InUse, useWan, WanLink, WanSpan, wanSummary } from "./WanWidget";

const RANGES: [string, string][] = [["1h", "1h"], ["6h", "6h"], ["24h", "24h"], ["7d", "7d"], ["30d", "30d"], ["1y", "1y"]];

function Value({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-xxs text-muted">{label}</div>
      <div className="text-base font-semibold text-strong tabular-nums whitespace-nowrap">{children}</div>
    </div>
  );
}

function LinkCard({ l }: { l: WanLink }) {
  return (
    <Card flush={false} title={l.name} actions={<>{l.active && <InUse />}<StateBadge state={l.state} small label={l.up ? "UP" : "DOWN"} /></>}>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
        <Value label="Download">{fmtBps(l.in_bps)}</Value>
        <Value label="Upload">{fmtBps(l.out_bps)}</Value>
        <Value label="Latency">{fmtMs(l.rtt)}</Value>
        <Value label="Packet loss">{fmtLoss(l.loss)}</Value>
      </div>
      <div className="mt-3 text-xs text-muted space-y-0.5">
        <div className={l.state ? stateText(l.state) : undefined}>
          {l.output}{l.down_since && `, since ${fmtDateTime(l.down_since)}`}
        </div>
        <div>
          {l.main ? "Main link" : "Backup link"} · <span className="font-mono">{l.interface}</span>
          {l.address && <> · <span className="font-mono">{l.address}</span></>}
        </div>
        <div>Last 30 days: {l.outages_30d ? `${l.outages_30d} ${l.outages_30d === 1 ? "outage" : "outages"}, ${fmtElapsed(l.downtime_30d)} down` : "no outage seen"}</div>
        {!l.checks && <div className="text-warn">No Netwatch check on the router uses this link, so its latency and loss are not known.</div>}
      </div>
    </Card>
  );
}

function History({ rows }: { rows: WanSpan[] }) {
  if (!rows.length) return <Empty>Nothing yet.</Empty>;
  return (
    <table className="tbl">
      <thead><tr><th>What</th><th>Started</th><th className={hideSm}>Ended</th><th>Lasted</th></tr></thead>
      <tbody>
        {rows.map((s) => {
          const end = s.ended_at ?? s.seen_at;
          return (
            <tr key={s.id}>
              <td>
                {s.kind === "down" ? <span className="text-crit">{s.name} down</span> : <span className="text-strong">Traffic on {s.name}</span>}
                {s.note && <div className="text-xs text-muted">{s.note}</div>}
              </td>
              <td className="whitespace-nowrap">{fmtDateTime(s.started_at)}</td>
              <td className={`${hideSm} whitespace-nowrap`}>{s.ended_at ? fmtDateTime(s.ended_at) : <span className="text-ok">now</span>}</td>
              <td className="whitespace-nowrap tabular-nums">{fmtElapsed((new Date(end).getTime() - new Date(s.started_at).getTime()) / 1000)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export default function Wan() {
  const admin = useMe()?.role === "admin";
  const qc = useQueryClient();
  const [settings, setSettings] = useState(false);
  const [range, setRange] = useState("24h");
  const { data, isLoading, error } = useWan();
  const refresh = () => qc.invalidateQueries({ queryKey: ["wan"] });
  const run = useMutation({ mutationFn: () => api<{ ok: boolean; message: string }>("/plugins/wan/run", { method: "POST" }), onSettled: refresh });
  const dev = data?.device_id ?? undefined;
  const sum = data?.links.length ? wanSummary(data) : null;

  return (
    <>
      <PageHeader title="WAN links" sub="Your internet links: which one is in use, how good each one is, and when the traffic moved."
        actions={admin && (
          <div className="flex gap-2">
            <button className="btn" onClick={() => setSettings(true)}>Settings</button>
            {data?.configured && <button className="btn btn-primary" disabled={run.isPending} onClick={() => run.mutate()}>{run.isPending ? "Reading…" : "Read now"}</button>}
          </div>
        )} />
      <Page>
        {error ? <Card><Empty>The WAN links plugin is disabled.</Empty></Card>
          : isLoading || !data ? <Card><Empty>Loading…</Empty></Card>
          : !data.allowed ? <Card><Empty>You don't have access to this router.</Empty></Card>
          : !data.configured ? (
            <Card><Empty>
              Not set up yet. {admin ? <>Open <button className="link" onClick={() => setSettings(true)}>Settings</button> and list the router's internet interfaces.</>
                : "Ask an admin to add the links."}
            </Empty></Card>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                {sum && <span className={`font-medium ${stateText(sum.state)}`}>{sum.text}</span>}
                <span className={data.ok ? "text-muted" : "text-crit"}>
                  {!data.at ? "Not read yet" : data.ok ? `Read ${fmtAgo(data.at)}` : `Last read failed ${fmtAgo(data.at)}: ${data.error}. The values below are older.`}
                  {data.router && dev && <> · <Link className="link" to={`/devices/${dev}`}>{data.router}</Link></>}
                </span>
              </div>
              <div className="grid lg:grid-cols-2 gap-4 items-start">{data.links.map((l) => <LinkCard key={l.interface} l={l} />)}</div>
              {dev ? (
                <>
                  <div className="flex justify-end"><Segmented value={range} onChange={setRange} options={RANGES} /></div>
                  <div className="grid lg:grid-cols-2 gap-4 items-start">
                    {data.links.map((l) => (
                      <Card key={l.interface} title={`${l.name} · traffic`} flush={false}>
                        <MetricChart deviceId={dev} range={range} format={fmtBps}
                          metrics={[{ name: `wan_in.${l.interface}`, label: "Download" }, { name: `wan_out.${l.interface}`, label: "Upload" }]} />
                      </Card>
                    ))}
                    <Card title="Latency" flush={false}>
                      <MetricChart deviceId={dev} range={range} area={false} format={(v) => `${v.toFixed(1)} ms`}
                        metrics={data.links.map((l) => ({ name: `wan_rtt.${l.interface}`, label: l.name }))} />
                    </Card>
                    <Card title="Packet loss" flush={false}>
                      <MetricChart deviceId={dev} range={range} area={false} format={(v) => `${v.toFixed(0)} %`}
                        metrics={data.links.map((l) => ({ name: `wan_loss.${l.interface}`, label: l.name }))} />
                    </Card>
                  </div>
                </>
              ) : data.links.length > 0 && <div className="text-sm text-warn">This router is not a device in NETsync, so there are no graphs and no alerts. Add it under Devices.</div>}
              <Card title="History"><History rows={data.history} /></Card>
            </>
          )}
      </Page>
      {settings && <PluginSettingsModal name="wan" onClose={() => { setSettings(false); refresh(); }} />}
    </>
  );
}
