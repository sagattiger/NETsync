import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, fmtBps, logoSrc } from "../../api";
import { Modal } from "../../components/ui";
import { LogoPicker } from "../dashboards/WidgetEditor";
import { Cable } from "./parts";
import {
  C, ICON_LABEL, MEDIA_LABEL, SHAPE_LABEL, SOURCE_LABEL, SPEEDS, STATE_COLOR, speedStep,
  type LinkStyle, type TApp, type TIface, type TLink, type TNode,
} from "./shared";

const STATE_NAME = ["OK", "Warning", "Critical", "Unknown"];
const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
export const nodeName = (n: TNode | undefined, key: string) => (n ? n.label || n.hostname || n.cidr || key : key);

interface Port { index: string; name: string; alias: string | null; ipv4: string[]; speed: number; up: boolean | null; duplex: string | null; virtual: boolean }
function usePorts(key: string) {
  const id = key.startsWith("dev:") ? Number(key.slice(4)) : null;
  return useQuery({ queryKey: ["topology-ports", id], enabled: id != null, queryFn: () => api<Port[]>(`/plugins/topology/ports/${id}`) });
}

function Head({ children }: { children: ReactNode }) {
  return <div className="mt-4 mb-1 text-[11px] uppercase tracking-wider" style={{ color: C.muted }}>{children}</div>;
}

function DangerButton({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <button onClick={onClick} className="h-8 px-3 rounded-md text-xs font-medium"
      style={{ background: "#3f0d1a", color: "#fecdd3", border: `1px solid ${C.crit}66` }}>{children}</button>
  );
}

function Side({ title, sub, onClose, children }: { title: string; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  return (
    <aside className="absolute top-3 right-3 bottom-3 w-80 max-w-[90vw] overflow-y-auto rounded-2xl p-4 z-10 text-sm"
      style={{ background: "#0b1220f2", border: `1px solid ${C.line}`, color: C.text, marginTop: 64 }}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="font-semibold text-base truncate" title={title}>{title}</div>
          {sub && <div className="text-xs" style={{ color: C.muted }}>{sub}</div>}
        </div>
        <button onClick={onClose} aria-label="Close" style={{ color: C.muted }}>✕</button>
      </div>
      {children}
    </aside>
  );
}

// ---------------------------------------------------------------- a device or node

export function Details({ node, links, nameOf, admin, edit, view, onClose, onOpen, onChanged, onRemove, onPickLink, onRemoveLink }: {
  node: TNode; links: TLink[]; nameOf: (k: string) => string; admin: boolean; edit: boolean; view: string;
  onClose: () => void; onOpen: () => void; onChanged: () => void; onRemove: () => void;
  onPickLink: (key: string) => void; onRemoveLink: (key: string) => void;
}) {
  const [label, setLabel] = useState(node.label ?? ""), [icon, setIcon] = useState(node.type);
  const [apps, setApps] = useState(false), [err, setErr] = useState<string | null>(null);
  useEffect(() => { setLabel(node.label ?? ""); setIcon(node.type); setErr(null); }, [node.key, node.label, node.type]);
  const save = async () => {
    try {
      await api("/plugins/topology/nodes", { method: "PATCH", body: { view, key: node.key, label, icon } });
      onChanged();
    } catch (e) { setErr(message(e)); }
  };
  const st = node.state ?? 3, f = node.frag;
  return (
    <Side title={nodeName(node, node.key)} sub={node.ip && <span className="font-mono">{node.ip}</span>} onClose={onClose}>
      {node.kind === "device" && (
        <div className="mt-3 space-y-1 text-xs">
          <div><span style={{ color: STATE_COLOR[st] }}>●</span> {STATE_NAME[st]}{node.reason ? ` · ${node.reason}` : ""}</div>
          <div style={{ color: C.muted }}>{ICON_LABEL[node.type] ?? node.type}{node.vendor ? ` · ${node.vendor}` : ""}{node.os ? ` · ${node.os}` : ""}</div>
          <div><span style={{ color: C.crit }}>{node.crit ?? 0} critical</span> · <span style={{ color: C.warn }}>{node.warn ?? 0} warning</span></div>
          {f && (
            <div style={{ color: f.failed > 0 ? C.warn : C.muted }}>
              IP fragments: {f.fragmented.toFixed(1)}/s sent, {f.reassembled.toFixed(1)}/s received, {f.failed.toFixed(1)}/s failed
            </div>
          )}
          <div className="flex gap-2 pt-2">
            <button className="h-8 px-3 rounded-md text-xs font-medium" style={{ background: C.cyan, color: "#070b14" }}
              onClick={onOpen}>{node.guests ? `Show ${node.guests} guests` : "Open device"}</button>
            {!!node.guests && <Link className="h-8 px-3 rounded-md text-xs leading-8" style={{ border: `1px solid ${C.line}` }} to={`/devices/${node.device_id}`}>Open device</Link>}
          </div>
        </div>
      )}
      {node.kind === "network" && <div className="mt-2 text-xs" style={{ color: C.muted }}>Subnet {node.cidr} · {node.members} devices</div>}
      {node.kind === "hub" && (
        <div className="mt-2 text-xs" style={{ color: C.muted }}>
          {node.members} devices are learned on {node.behind}: there is a switch NETsync doesn't monitor in between.
          Rename it or change its icon below.
        </div>
      )}
      {edit && <div className="mt-3"><DangerButton onClick={onRemove}>Remove from diagram</DangerButton></div>}

      {node.kind !== "network" && (
        <>
          <Head>Apps and services</Head>
          <div className="flex flex-wrap items-center gap-1.5">
            {(node.apps ?? []).map((a, i) => <AppChip key={i} app={a} />)}
            {!node.apps?.length && <span className="text-xs" style={{ color: C.muted }}>None</span>}
            {admin && <button className="text-xs underline" style={{ color: C.cyan }} onClick={() => setApps(true)}>{node.apps?.length ? "Edit apps" : "Add app"}</button>}
          </div>
          <Interfaces key={node.key} node={node} admin={admin} onChanged={onChanged} />
        </>
      )}

      <Head>Links ({links.length})</Head>
      <ul className="space-y-2">
        {links.map((l) => {
          const mine = l.a === node.key, other = nameOf(mine ? l.b : l.a);
          const myPort = mine ? l.a_port_name : l.b_port_name, theirPort = mine ? l.b_port_name : l.a_port_name;
          const out = mine ? l.tx_bps : l.rx_bps, inn = mine ? l.rx_bps : l.tx_bps;
          return (
            <li key={l.key} className="rounded-lg flex items-stretch" style={{ background: "#070b14", border: `1px solid ${C.line}` }}>
              <button className="flex-1 min-w-0 text-left px-2.5 py-2" onClick={() => onPickLink(l.key)} title="Show this link">
                <div className="font-medium truncate">{other}</div>
                <div className="text-[11px] font-mono" style={{ color: C.muted }}>{myPort ?? "?"} ↔ {theirPort ?? "?"}</div>
                {(out != null || inn != null) && (
                  <div className="text-[11px] font-mono">out {fmtBps(out)} · in {fmtBps(inn)}{l.util != null ? ` · ${l.util.toFixed(1)}%` : ""}</div>
                )}
                <div className="text-[10.5px]" style={{ color: l.up === false ? C.crit : C.muted }}>
                  {l.up === false ? "down · " : ""}{l.layer} · {SOURCE_LABEL[l.source] ?? l.source}{l.label ? ` · ${l.label}` : ""}
                </div>
              </button>
              {edit && <button className="px-2.5" style={{ color: C.crit }} title="Delete this link" aria-label={`Delete the link to ${other}`} onClick={() => onRemoveLink(l.key)}>✕</button>}
            </li>
          );
        })}
      </ul>

      {admin && node.kind !== "network" && (
        <div className="space-y-2">
          <Head>Display</Head>
          <input className="input w-full" value={label} placeholder={node.hostname ?? "Name"} aria-label="Display name" onChange={(e) => setLabel(e.target.value)} maxLength={64} />
          <select className="input w-full" value={icon} onChange={(e) => setIcon(e.target.value)} aria-label="Icon">
            {Object.entries(ICON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <button className="btn btn-sm" onClick={save}>Save</button>
          {err && <p className="text-xs" style={{ color: C.crit }}>{err}</p>}
        </div>
      )}
      {apps && <AppsModal node={node} onClose={() => setApps(false)} onSaved={onChanged} />}
    </Side>
  );
}

function AppChip({ app }: { app: TApp }) {
  const src = logoSrc(app.logo);
  return (
    <span className="inline-flex items-center gap-1.5 h-6 px-2 rounded-md text-xs" style={{ background: "#111a2e", border: `1px solid ${C.line}` }}>
      {src && <img src={src} alt="" className="w-3.5 h-3.5 object-contain" referrerPolicy="no-referrer" />}{app.name || "App"}
    </span>
  );
}

function AppsModal({ node, onClose, onSaved }: { node: TNode; onClose: () => void; onSaved: () => void }) {
  const main = (node.apps ?? []).find((a) => a.main);
  const [list, setList] = useState<TApp[]>((node.apps ?? []).filter((a) => !a.main));
  const [name, setName] = useState(""), [logo, setLogo] = useState<string | null>(null), [err, setErr] = useState<string | null>(null);
  const draft = name.trim() ? [{ name: name.trim(), logo }] : [];
  const save = async () => {
    try {
      const apps = [...list, ...draft].map((a) => ({ name: a.name, logo: a.logo }));
      await api("/plugins/topology/meta", { method: "PUT", body: { key: node.key, apps } });
      onSaved(); onClose();
    } catch (e) { setErr(message(e)); }
  };
  return (
    <Modal title={`Apps on ${nodeName(node, node.key)}`} onClose={onClose}>
      <div className="space-y-3 text-sm">
        {main && <p className="text-xs text-muted">Main app: {main.name || "logo only"}. Change it in the device's settings.</p>}
        {list.map((a, i) => (
          <div key={i} className="flex items-center gap-2">
            {logoSrc(a.logo) && <img src={logoSrc(a.logo)!} alt="" className="w-5 h-5 object-contain" referrerPolicy="no-referrer" />}
            <span className="flex-1 truncate">{a.name}</span>
            <button className="text-xs text-crit" onClick={() => setList(list.filter((_, x) => x !== i))}>Remove</button>
          </div>
        ))}
        <div className="space-y-2 border-t border-line pt-3">
          <input className="input w-full" value={name} maxLength={64} autoFocus placeholder="App or service, e.g. Grafana" aria-label="App name" onChange={(e) => setName(e.target.value)} />
          <LogoPicker value={logo} onChange={setLogo} />
          <button className="btn btn-sm" disabled={!draft.length} onClick={() => { setList([...list, ...draft]); setName(""); setLogo(null); }}>Add another</button>
        </div>
        {err && <p className="text-xs text-crit">{err}</p>}
        <div className="flex justify-end gap-2"><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" onClick={save}>Save</button></div>
      </div>
    </Modal>
  );
}

/** Addresses per interface and VLAN: discovered ones, and those an admin adds. */
function Interfaces({ node, admin, onChanged }: { node: TNode; admin: boolean; onChanged: () => void }) {
  const { data: ports = [] } = usePorts(node.key);
  const [open, setOpen] = useState(false), [err, setErr] = useState<string | null>(null);
  const [port, setPort] = useState(""), [name, setName] = useState(""), [vlan, setVlan] = useState(""), [ip, setIp] = useState("");
  const own = node.ifaces ?? [], learned = ports.filter((p) => p.ipv4.length);
  const put = async (ifaces: TIface[]) => {
    setErr(null);
    try {
      await api("/plugins/topology/meta", { method: "PUT", body: { key: node.key, ifaces } });
      onChanged();
      return true;
    } catch (e) { setErr(message(e)); return false; }
  };
  const add = async () => {
    const p = ports.find((x) => x.index === port);
    const item = { port: p?.index ?? null, name: p?.name ?? name.trim(), vlan: vlan ? Number(vlan) : null, ip: ip.trim() || null };
    if (await put([...own, item])) { setIp(""); setVlan(""); }
  };
  const row = "flex items-baseline gap-2 text-[11px] font-mono";
  return (
    <>
      <Head>Interfaces and VLANs</Head>
      <div className="space-y-1 max-h-48 overflow-y-auto">
        {learned.map((p) => (
          <div key={p.index} className={row}><span className="truncate" style={{ color: C.muted }}>{p.name}</span><span className="ml-auto text-right">{p.ipv4.join(", ")}</span></div>
        ))}
        {own.map((i, n) => (
          <div key={n} className={row}>
            <span className="truncate" style={{ color: C.muted }}>{i.name}{i.vlan ? ` · VLAN ${i.vlan}` : ""}</span>
            <span className="ml-auto text-right" style={{ color: "#a5b4fc" }}>{i.ip ?? "no IP"}</span>
            {admin && <button style={{ color: C.crit }} title="Remove" aria-label={`Remove ${i.name} ${i.ip ?? ""}`} onClick={() => put(own.filter((_, x) => x !== n))}>✕</button>}
          </div>
        ))}
        {!learned.length && !own.length && <span className="text-xs" style={{ color: C.muted }}>No addresses</span>}
      </div>
      {admin && !open && <button className="mt-1 text-xs underline" style={{ color: C.cyan }} onClick={() => setOpen(true)}>Add address</button>}
      {open && (
        <div className="mt-2 space-y-2">
          {ports.length > 0 && (
            <select className="input w-full" value={port} aria-label="Interface" onChange={(e) => setPort(e.target.value)}>
              <option value="">Other interface…</option>
              {ports.map((p) => <option key={p.index} value={p.index}>{p.name}{p.alias ? ` (${p.alias})` : ""}</option>)}
            </select>
          )}
          {!port && <input className="input w-full" placeholder="Interface name, e.g. eth0" aria-label="Interface name" value={name} maxLength={64} onChange={(e) => setName(e.target.value)} />}
          <div className="flex gap-2">
            <input className="input w-20" placeholder="VLAN" aria-label="VLAN" inputMode="numeric" value={vlan} onChange={(e) => setVlan(e.target.value.replace(/\D/g, "").slice(0, 4))} />
            <input className="input flex-1 min-w-0 font-mono" placeholder="10.0.0.1/24" aria-label="IP address" value={ip} maxLength={64} onChange={(e) => setIp(e.target.value)} />
          </div>
          <div className="flex gap-2">
            <button className="btn btn-sm" disabled={(!port && !name.trim()) || (!ip.trim() && !vlan)} onClick={add}>Add</button>
            <button className="btn btn-sm" onClick={() => setOpen(false)}>Done</button>
          </div>
        </div>
      )}
      {err && <p className="text-xs mt-1" style={{ color: C.crit }}>{err}</p>}
    </>
  );
}

// ---------------------------------------------------------------- links

function PortSelect({ node, nodeKey, value, onChange }: { node?: TNode; nodeKey: string; value: string; onChange: (v: string) => void }) {
  const { data = [] } = usePorts(nodeKey);
  const named = [...new Set((node?.ifaces ?? []).filter((i) => !i.port).map((i) => i.name))];
  if (!data.length && !named.length) return <div className="text-xs text-muted">No interfaces known. Add an address in its details to pick its interface here.</div>;
  return (
    <select className="input w-full" value={value} aria-label="Port" onChange={(e) => onChange(e.target.value)}>
      <option value="">Any port</option>
      {data.map((p) => <option key={p.index} value={p.index}>{p.name}{p.alias ? ` (${p.alias})` : ""}{p.ipv4[0] ? ` · ${p.ipv4[0]}` : ""}</option>)}
      {named.map((n) => <option key={n} value={n}>{n}</option>)}
    </select>
  );
}

const NO_STYLE: LinkStyle = { media: null, shape: null, speed: null, members: null };

function StyleFields({ v, set, found }: { v: LinkStyle; set: (s: LinkStyle) => void; found?: TLink }) {
  // what the ports say, shown next to "Auto"; not known once an admin's choice was saved over it
  const auto = (k: keyof LinkStyle, text: string | null | undefined) => (found && found.style[k] == null && text ? `Auto (${text})` : "Auto");
  const media = v.media ?? found?.media ?? null, step = speedStep(v.speed ?? found?.cable_speed ?? null);
  const n = v.members ?? found?.members ?? 1;
  const sel = "input w-full mt-1";
  return (
    <>
      <svg viewBox="0 0 240 40" className="w-full h-10 rounded-lg" style={{ background: C.bg }} role="img" aria-label="Preview of the cable">
        {Array.from({ length: n }, (_, i) => {
          const y = 20 + (i - (n - 1) / 2) * Math.min(step.width + 3, 34 / n);
          const d = v.shape === "curved" ? `M 12 ${y + 5} Q 120 ${y - 13} 228 ${y + 5}`
            : v.shape === "step" ? `M 12 ${y + 5} L 120 ${y + 5} L 120 ${y - 5} L 228 ${y - 5}` : `M 12 ${y} L 228 ${y}`;
          return <Cable key={i} d={d} media={media} color={step.color} w={step.width} />;
        })}
      </svg>
      <div className="grid grid-cols-2 gap-2 text-xs">
        <label>Cable
          <select className={sel} value={v.media ?? ""} onChange={(e) => set({ ...v, media: (e.target.value || null) as LinkStyle["media"] })}>
            <option value="">{auto("media", found?.media && MEDIA_LABEL[found.media].toLowerCase())}</option>
            {Object.entries(MEDIA_LABEL).map(([k, t]) => <option key={k} value={k}>{t}</option>)}
          </select>
        </label>
        <label>Speed per cable
          <select className={sel} value={v.speed ?? ""} onChange={(e) => set({ ...v, speed: Number(e.target.value) || null })}>
            <option value="">{auto("speed", speedStep(found?.cable_speed ?? null).label)}</option>
            {SPEEDS.map((s) => <option key={s.label} value={s.bps}>{s.label.replace("G", " Gbps").replace("M", " Mbps")}</option>)}
          </select>
        </label>
        <label>Shape
          <select className={sel} value={v.shape ?? "straight"} onChange={(e) => set({ ...v, shape: e.target.value === "straight" ? null : e.target.value as LinkStyle["shape"] })}>
            {Object.entries(SHAPE_LABEL).map(([k, t]) => <option key={k} value={k}>{t}</option>)}
          </select>
        </label>
        <label>Bonding
          <select className={sel} value={v.members ?? ""} onChange={(e) => set({ ...v, members: Number(e.target.value) || null })}>
            <option value="">{auto("members", found && (found.members > 1 ? `bond of ${found.members}` : "one cable"))}</option>
            <option value={1}>One cable</option>
            {[2, 3, 4, 5, 6, 7, 8].map((k) => <option key={k} value={k}>Bond of {k} cables</option>)}
          </select>
        </label>
      </div>
    </>
  );
}

export function LinkModal({ view, draft, nodes, onClose, onSaved }: {
  view: string; draft: { a: string; b: string }; nodes: TNode[]; onClose: () => void; onSaved: () => void;
}) {
  const [ap, setAp] = useState(""), [bp, setBp] = useState(""), [label, setLabel] = useState("");
  const [style, setStyle] = useState<LinkStyle>(NO_STYLE), [err, setErr] = useState<string | null>(null);
  const a = nodes.find((n) => n.key === draft.a), b = nodes.find((n) => n.key === draft.b);
  const save = async () => {
    try {
      await api("/plugins/topology/links", { method: "POST", body: { view, a: draft.a, a_port: ap || null, b: draft.b, b_port: bp || null, label: label || null, ...style } });
      onSaved(); onClose();
    } catch (e) { setErr(message(e)); }
  };
  return (
    <Modal title="New link" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <div><div className="font-medium mb-1">{nodeName(a, draft.a)}</div><PortSelect node={a} nodeKey={draft.a} value={ap} onChange={setAp} /></div>
        <div><div className="font-medium mb-1">{nodeName(b, draft.b)}</div><PortSelect node={b} nodeKey={draft.b} value={bp} onChange={setBp} /></div>
        <StyleFields v={style} set={setStyle} />
        <input className="input w-full" placeholder="Label (optional)" aria-label="Label" value={label} maxLength={64} onChange={(e) => setLabel(e.target.value)} />
        <p className="text-xs text-muted">With a port at either end the link shows its live traffic, and its speed and cable type are filled in.</p>
        {err && <p className="text-xs text-crit">{err}</p>}
        <div className="flex justify-end gap-2"><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" onClick={save}>Add link</button></div>
      </div>
    </Modal>
  );
}

/** Give it ``key={link.key}``: a refresh every 30 s must not undo what is being edited, another link must. */
export function LinkPanel({ view, link, nodes, edit, onClose, onChanged, onRemove }: {
  view: string; link: TLink; nodes: TNode[]; edit: boolean; onClose: () => void; onChanged: (key: string) => void; onRemove: () => void;
}) {
  const [style, setStyle] = useState<LinkStyle>(link.style), [label, setLabel] = useState(link.label ?? "");
  const [ap, setAp] = useState(link.a_port ?? ""), [bp, setBp] = useState(link.b_port ?? ""), [err, setErr] = useState<string | null>(null);
  const a = nodes.find((n) => n.key === link.a), b = nodes.find((n) => n.key === link.b);
  const an = nodeName(a, link.a), bn = nodeName(b, link.b);
  const save = async () => {
    setErr(null);
    try {
      const body = { view, key: link.key, label: label || null, ...style, ...(link.manual ? { a_port: ap || null, b_port: bp || null } : {}) };
      onChanged((await api<{ key: string }>("/plugins/topology/links", { method: "PATCH", body })).key);
    } catch (e) { setErr(message(e)); }
  };
  const ends = [
    { name: an, port: link.a_port_name, ips: link.a_ips }, { name: bn, port: link.b_port_name, ips: link.b_ips },
  ];
  const real = link.layer === "physical";
  const cable = !real ? "" : [link.members > 1 ? `bond of ${link.members}` : "", speedStep(link.cable_speed).label, link.media ? MEDIA_LABEL[link.media].toLowerCase() : ""].filter(Boolean).join(" · ");
  return (
    <Side title={`${an} ↔ ${bn}`} sub={`${link.layer} link · ${SOURCE_LABEL[link.source] ?? link.source}`} onClose={onClose}>
      <div className="mt-3 space-y-1.5 text-xs">
        <div style={{ color: C.muted }}>
          {link.up != null && <span style={{ color: link.up ? C.ok : C.crit }}>● {link.up ? "Up" : "Down"} </span>}{cable}
        </div>
        {ends.map((e, i) => (
          <div key={i}>
            <span className="font-medium">{e.name}</span> <span className="font-mono" style={{ color: C.muted }}>{e.port ?? "port not known"}</span>
            {e.ips.map((x) => <div key={x.ip} className="font-mono pl-2" style={{ color: "#a5b4fc" }}>{x.vlan ? `VLAN ${x.vlan} ` : ""}{x.ip}</div>)}
          </div>
        ))}
        {(link.tx_bps != null || link.rx_bps != null) && (
          <div className="font-mono">
            <div>to {bn}: {fmtBps(link.tx_bps)}</div><div>to {an}: {fmtBps(link.rx_bps)}</div>
            {link.util != null && <div style={{ color: C.muted }}>{link.util.toFixed(1)}% of {fmtBps(link.speed)}</div>}
          </div>
        )}
        {link.issues.map((i, n) => (
          <div key={n} style={{ color: i.kind === "errors" ? C.crit : C.warn }}>
            {i.kind === "half_duplex" ? "Half duplex" : `${i.kind === "errors" ? "Errors" : "Discards"} ${i.rate}/s`} on {i.end === "a" ? `${an} ${link.a_port_name ?? ""}` : `${bn} ${link.b_port_name ?? ""}`}
          </div>
        ))}
      </div>
      {edit && (
        <div className="space-y-2">
          <Head>Edit link</Head>
          {link.manual && ([[an, a, link.a, ap, setAp], [bn, b, link.b, bp, setBp]] as const).map(([name, node, key, value, set]) => (
            <div key={key} className="text-xs">{name}<div className="mt-1"><PortSelect node={node} nodeKey={key} value={value} onChange={set} /></div></div>
          ))}
          {real && <StyleFields v={style} set={setStyle} found={link} />}
          <input className="input w-full" placeholder="Label (optional)" aria-label="Label" value={label} maxLength={64} onChange={(e) => setLabel(e.target.value)} />
          {err && <p className="text-xs" style={{ color: C.crit }}>{err}</p>}
          <div className="flex justify-between pt-1">
            <button className="h-8 px-3 rounded-md text-xs font-medium" style={{ background: C.cyan, color: "#070b14" }} onClick={save}>Save</button>
            <DangerButton onClick={onRemove}>Delete link</DangerButton>
          </div>
        </div>
      )}
    </Side>
  );
}

// ---------------------------------------------------------------- adding

interface AddProps { at: { x: number; y: number }; onClose: () => void; onSaved: () => void }

export function AddNodeModal({ view, at, onClose, onSaved }: AddProps & { view: string }) {
  const [label, setLabel] = useState(""), [icon, setIcon] = useState("internet"), [err, setErr] = useState<string | null>(null);
  const save = async () => {
    try {
      await api("/plugins/topology/nodes", { method: "POST", body: { view, label, icon, x: at.x, y: at.y } });
      onSaved(); onClose();
    } catch (e) { setErr(message(e)); }
  };
  return (
    <Modal title="Add other node" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <input className="input w-full" placeholder="Name, e.g. ISP upstream" aria-label="Name" value={label} maxLength={64} onChange={(e) => setLabel(e.target.value)} autoFocus />
        <select className="input w-full" value={icon} onChange={(e) => setIcon(e.target.value)} aria-label="Icon">
          {Object.entries(ICON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <p className="text-xs text-muted">For things NETsync doesn't monitor: an upstream provider, an unmanaged switch, a customer site.</p>
        {err && <p className="text-xs text-crit">{err}</p>}
        <div className="flex justify-end gap-2"><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!label.trim()} onClick={save}>Add</button></div>
      </div>
    </Modal>
  );
}

interface Addable { id: number; hostname: string; ip: string | null; state: number; host: string | null }

export function AddDevicesModal({ at, onClose, onSaved }: AddProps) {
  const { data, error } = useQuery({ queryKey: ["topology-addable"], gcTime: 0, queryFn: () => api<Addable[]>("/plugins/topology/devices") });
  const [q, setQ] = useState(""), [on, setOn] = useState<Set<number>>(new Set()), [err, setErr] = useState<string | null>(null);
  const rows = useMemo(() => (data ?? []).filter((d) => `${d.hostname} ${d.ip ?? ""} ${d.host ?? ""}`.toLowerCase().includes(q.trim().toLowerCase())), [data, q]);
  const all = rows.length > 0 && rows.every((d) => on.has(d.id));
  const toggle = (ids: number[], v: boolean) => setOn((s) => { const n = new Set(s); ids.forEach((i) => (v ? n.add(i) : n.delete(i))); return n; });
  const save = async () => {
    try {
      await api("/plugins/topology/devices", { method: "POST", body: { ids: [...on], x: at.x, y: at.y } });
      onSaved(); onClose();
    } catch (e) { setErr(message(e)); }
  };
  return (
    <Modal title="Add devices" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <input className="input w-full" placeholder="Find by name, IP or host" aria-label="Find devices" value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
        <div className="max-h-72 overflow-y-auto rounded-lg border border-line">
          {rows.length > 1 && (
            <label className="flex items-center gap-2 px-3 py-1.5 border-b border-line text-xs text-muted cursor-pointer">
              <input type="checkbox" checked={all} onChange={() => toggle(rows.map((d) => d.id), !all)} />All {rows.length}
            </label>
          )}
          {rows.map((d) => (
            <label key={d.id} className="flex items-center gap-2 px-3 py-1.5 cursor-pointer">
              <input type="checkbox" checked={on.has(d.id)} onChange={() => toggle([d.id], !on.has(d.id))} />
              <span style={{ color: STATE_COLOR[d.state] ?? C.unknown }}>●</span>
              <span className="truncate">{d.hostname}</span>
              <span className="ml-auto text-xs text-muted whitespace-nowrap">{d.host ? `on ${d.host}` : d.ip}</span>
            </label>
          ))}
          {data && !rows.length && <p className="px-3 py-4 text-center text-xs text-muted">{data.length ? "No match" : "Every device is on the diagram"}</p>}
        </div>
        {(err || error) && <p className="text-xs text-crit">{err ?? message(error)}</p>}
        <div className="flex justify-end gap-2"><button className="btn" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={!on.size} onClick={save}>Add{on.size ? ` ${on.size}` : ""}</button></div>
      </div>
    </Modal>
  );
}
