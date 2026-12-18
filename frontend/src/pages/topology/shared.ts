import ap from "../../assets/topology/ap.svg?raw";
import cloud from "../../assets/topology/cloud.svg?raw";
import firewall from "../../assets/topology/firewall.svg?raw";
import lxc from "../../assets/topology/lxc.svg?raw";
import olt from "../../assets/topology/olt.svg?raw";
import proxmox from "../../assets/topology/proxmox.svg?raw";
import router from "../../assets/topology/router.svg?raw";
import server from "../../assets/topology/server.svg?raw";
import sw from "../../assets/topology/switch.svg?raw";
import vm from "../../assets/topology/vm.svg?raw";

// Device icons made with Magnific (outline, recoloured with currentColor). Our own static files.
export const ICON_SVG: Record<string, string> = {
  router, switch: sw, firewall, olt, proxmox, server, vm, lxc, docker: lxc, ap, cloud, internet: cloud, other: server,
};
export const ICON_LABEL: Record<string, string> = {
  router: "Router", switch: "Switch", firewall: "Firewall", olt: "OLT", proxmox: "Proxmox host", server: "Server",
  vm: "Virtual machine", lxc: "LXC container", docker: "Docker", ap: "Access point", cloud: "Network / cloud",
  internet: "Internet", other: "Other",
};

export interface TApp { name: string; logo: string | null; main?: boolean }
export interface TIface { port: string | null; name: string; vlan: number | null; ip: string | null; note?: string | null }
export interface TFrag { fragmented: number; reassembled: number; failed: number }

export interface TNode {
  key: string; kind: "device" | "network" | "custom" | "hub"; behind?: string; type: string; label?: string | null;
  x: number | null; y: number | null;
  device_id?: number; hostname?: string; ip?: string | null; auto_type?: string;
  os?: string | null; vendor?: string | null; sys_descr?: string | null; device_type?: string | null;
  virtualization?: string | null; state?: number; reason?: string | null; crit?: number; warn?: number;
  guests?: number; guest_id?: number | null; cidr?: string; members?: number; site_id?: number | null;
  apps?: TApp[]; ifaces?: TIface[]; frag?: TFrag | null;
}

export type Media = "copper" | "fiber" | "dac" | "wireless";
export type Shape = "straight" | "curved" | "step";
/** What an admin chose for a link; null = worked out from the ports. */
export interface LinkStyle { media: Media | null; shape: Shape | null; speed: number | null; members: number | null }
export interface TIssue { kind: "half_duplex" | "errors" | "discards"; end: "a" | "b"; rate: number | null }

export interface TLink {
  key: string; a: string; a_port: string | null; b: string; b_port: string | null;
  source: string; layer: "physical" | "logical" | "virtual"; manual: boolean; id?: number; label?: string | null;
  a_port_name: string | null; b_port_name: string | null;
  tx_bps: number | null; rx_bps: number | null; speed: number | null; util: number | null; up: boolean | null;
  media: Media | null; shape: Shape; cable_speed: number | null; members: number; issues: TIssue[]; style: LinkStyle;
  a_ips: { ip: string; vlan: number | null }[]; b_ips: { ip: string; vlan: number | null }[];
}

export interface TView { view: string; auto: boolean; nodes: TNode[]; links: TLink[]; hidden: { links: number; nodes: number } }

export const SOURCE_LABEL: Record<string, string> = {
  lldp: "LLDP", cdp: "CDP", mndp: "MikroTik neighbour", fdb: "MAC address table", subnet: "shared subnet",
  arp: "ARP table", proxmox: "Proxmox guest", manual: "drawn by hand",
};

// NOC palette: the canvas is always dark so it reads the same on a wall screen in either theme
export const C = {
  bg: "#070b14", grid: "rgba(148,163,184,0.09)", node: "#0d1526", line: "#1e293b", text: "#e2e8f0", muted: "#7c8ba1",
  cyan: "#22d3ee", ok: "#34d399", warn: "#fbbf24", crit: "#f43f5e", unknown: "#64748b", violet: "#a78bfa",
};
export const STATE_COLOR = [C.ok, C.warn, C.crit, C.unknown];

// the grid devices snap to; a node is a whole number of cells wide, so its icon's centre sits on a grid line
export const GRID = 16;
export const NODE_W = 160;
export const snap = (v: number) => Math.round(v / GRID) * GRID;

export const MEDIA_LABEL: Record<Media, string> = { copper: "Copper", fiber: "Fiber", dac: "DAC / twinax", wireless: "Wireless" };
export const SHAPE_LABEL: Record<Shape, string> = { straight: "Straight", curved: "Curved", step: "Right angles" };
/** Cable speeds: colour and width. Amber and red are left out: they mean a warning or a fault. */
export const SPEEDS: { bps: number; label: string; color: string; width: number }[] = [
  { bps: 10e6, label: "10M", color: "#78716c", width: 1.5 },
  { bps: 100e6, label: "100M", color: "#94a3b8", width: 1.75 },
  { bps: 1e9, label: "1G", color: "#4ade80", width: 2 },
  { bps: 2.5e9, label: "2.5G", color: "#bef264", width: 2.25 },
  { bps: 5e9, label: "5G", color: "#2dd4bf", width: 2.5 },
  { bps: 10e9, label: "10G", color: "#38bdf8", width: 2.75 },
  { bps: 25e9, label: "25G", color: "#6366f1", width: 3 },
  { bps: 40e9, label: "40G", color: "#a78bfa", width: 3.5 },
  { bps: 100e9, label: "100G", color: "#e879f9", width: 4.25 },
  { bps: 400e9, label: "400G", color: "#f8fafc", width: 5 },
];
/** The highest speed step a cable reaches (866 Mbit/s of Wi-Fi counts as 100M). */
export function speedStep(bps: number | null) {
  if (!bps) return { bps: 0, label: "", color: "#64748b", width: 1.75 };
  return [...SPEEDS].reverse().find((s) => bps >= s.bps * 0.99) ?? SPEEDS[0];
}
export const TX_DOT = "#ffffff", RX_DOT = "#67e8f9";

/** Link colour from how much of the port speed is used. */
export function utilColor(util: number | null, up: boolean | null): string {
  if (up === false) return C.crit;
  if (util == null) return C.cyan;
  return util >= 90 ? C.crit : util >= 70 ? C.warn : util >= 40 ? "#a3e635" : C.ok;
}

/** Line width 1.5–7 px on a log scale of the traffic. */
export function rateWidth(bps: number | null): number {
  if (!bps || bps < 1000) return 1.5;
  return Math.min(7, 1.5 + (Math.log10(bps) - 3) * 0.85);
}

/** Seconds for one dot to travel: busier links move faster. */
export function rateDuration(bps: number | null): number {
  if (!bps || bps < 1000) return 0;
  return Math.max(0.5, 4 - (Math.log10(bps) - 3) * 0.55);
}

export function shortBps(bps: number | null | undefined): string {
  if (bps == null) return "–";
  const u = ["", "K", "M", "G", "T"];
  let i = 0;
  while (bps >= 1000 && i < u.length - 1) { bps /= 1000; i++; }
  return `${bps >= 100 || i === 0 ? bps.toFixed(0) : bps.toFixed(1)}${u[i]}`;
}
