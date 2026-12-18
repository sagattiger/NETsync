"""REST endpoints of the topology plugin, mounted at /api/plugins/topology.

Staff (viewer and up) see the topology of the devices they may see; customer accounts are refused. Admins edit it:
positions, links and nodes they add, and automatic links or nodes they delete (kept hidden, so discovery doesn't bring
them back). Automatic links are built on every read from the last discovery (logic.build), never stored.

The main diagram holds the devices admins put on it. With the plugin's "Discover devices and links" setting on it also
holds every other device and the links found between them. A Proxmox host's view always fills itself with its guests.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select

from netsync.api.deps import Session, StaffUser, device_scope, require
from netsync.models import (
    Component,
    Device,
    PluginSetting,
    Role,
    Service,
    Site,
    State,
    TopoLink,
    TopoMeta,
    TopoNode,
    monitored,
    real_device,
)
from netsync.plugins.builtin.topology import logic
from netsync.plugins.builtin.topology.neighbors import KIND as NBR_KIND

router = APIRouter()
NETSTAT = "netstat"  # the component that holds a device's IP counters (plugins/builtin/netstats.py)
ADD_COLS, ADD_STEP = 5, (192, 160)  # devices added together: five per row, on the grid
VIEW_RE = re.compile(r"^(main|host:\d+|geo)$")  # geo: links drawn between sites on the map
KEY_RE = re.compile(r"^(dev:\d+|net:[0-9./]{9,18}|custom:\d+|hub:\d+\.\d+|site:\d+)$")
ICONS = ("router", "switch", "firewall", "olt", "proxmox", "server", "vm", "lxc", "docker", "ap", "cloud", "internet",
         "other")


def check_view(view: str) -> str:
    if not VIEW_RE.match(view):
        raise HTTPException(422, "view must be 'main' or 'host:<device id>'")
    return view


def check_key(key: str) -> str:
    if not KEY_RE.match(key):
        raise HTTPException(422, "unknown node")
    return key


def _port(c: Component) -> dict:
    a, v = c.attrs or {}, c.values or {}
    return {"index": c.index, "name": c.name, "type": a.get("if_type"), "descr": a.get("if_descr"), "mac": a.get("mac"), "ipv4": a.get("ipv4") or [],
            "speed": a.get("speed") or 0, "oper": v.get("oper"), "in_bps": v.get("in_bps"), "out_bps": v.get("out_bps"),
            "duplex": a.get("duplex"), "lag_members": a.get("lag_members") or [],
            "errors": (v.get("in_errors_rate") or 0) + (v.get("out_errors_rate") or 0),
            "discards": (v.get("in_discards_rate") or 0) + (v.get("out_discards_rate") or 0)}


def traffic(link: dict, ports: dict[str, dict], style: dict | None = None) -> dict:
    """Live numbers of a link, as seen from its "a" end: tx = a -> b, rx = b -> a (from whichever end is polled),
    and how its cable is drawn. A speed set by an admin replaces the port speed."""
    pa = ports.get(f"{link['a']}#{link['a_port']}") if link["a_port"] else None
    pb = ports.get(f"{link['b']}#{link['b_port']}") if link["b_port"] else None
    tx = rx = None
    if pa and pa.get("out_bps") is not None:
        tx, rx = pa["out_bps"], pa.get("in_bps")
    elif pb and pb.get("in_bps") is not None:
        tx, rx = pb["in_bps"], pb.get("out_bps")
    speeds = [p["speed"] for p in (pa, pb) if p and p.get("speed")]
    speed = min(speeds) if speeds else None
    drawn = logic.cable(pa, pb, style)
    if (style or {}).get("speed"):
        speed = style["speed"] * drawn["members"]
    util = max(tx or 0, rx or 0) / speed * 100 if speed and (tx is not None or rx is not None) else None
    opers = [p.get("oper") for p in (pa, pb) if p and p.get("oper") is not None]
    # a node NETsync doesn't poll has no ports: its end is the interface name an admin gave
    names = {e: p["name"] if p else (link[f"{e}_port"] if not (link[f"{e}_port"] or "").isdigit() else None)
             for e, p in (("a", pa), ("b", pb))}
    return {**drawn, "a_port_name": names["a"], "b_port_name": names["b"],
            "tx_bps": tx, "rx_bps": rx, "speed": speed, "util": round(util, 2) if util is not None else None,
            "up": None if not opers else all(o == 1 for o in opers)}


def end_ips(port: dict | None, index: str | None, ifaces: list[dict]) -> list[dict]:
    """The addresses at one end of a link: discovered on the port, then written by an admin for it."""
    if not index:
        return []
    out = [{"ip": ip, "vlan": None} for ip in (port or {}).get("ipv4") or []]
    for i in ifaces:
        if (i.get("port") or i.get("name")) == index and i.get("ip") and i["ip"] not in {x["ip"] for x in out}:
            out.append({"ip": i["ip"], "vlan": i.get("vlan")})
    return out


async def auto_discovery(session) -> bool:
    row = await session.get(PluginSetting, "topology")
    return bool(((row.config if row else None) or {}).get("auto_discovery"))


async def load_view(session, user, view: str, every: bool = False) -> dict:
    """``every``: all devices, also those that aren't on the diagram (the map counts every device at a site)."""
    q = device_scope(select(Device).where(real_device(), monitored()), user)
    all_devices = list(await session.scalars(q))
    guests_of: dict[int, list[int]] = {}
    for d in all_devices:
        if d.hypervisor_id:
            guests_of.setdefault(d.hypervisor_id, []).append(d.id)
    saved = {n.key: n for n in await session.scalars(select(TopoNode).where(TopoNode.view == view))}
    auto = view != "main" or await auto_discovery(session)
    known = {d.id for d in all_devices}
    if view == "main":
        # a guest is in its host's view, unless an admin put it on the main diagram too
        placed = {k for k, n in saved.items() if not n.hidden}
        devices = [d for d in all_devices if logic.dev_key(d.id) in placed
                   or ((auto or every) and d.hypervisor_id not in known)]
    else:
        host = int(view.split(":")[1])
        devices = [d for d in all_devices if d.id == host or d.hypervisor_id == host]
        if not any(d.id == host for d in devices):
            raise HTTPException(404, "Device not found")
    ids = [d.id for d in devices]

    comps = list(await session.scalars(select(Component).where(
        Component.device_id.in_(ids), Component.kind.in_(("port", NBR_KIND, NETSTAT)), Component.deleted.is_(False))))
    ports: dict[int, list[dict]] = {}
    obs: dict[int, dict] = {}
    frag: dict[int, dict | None] = {}
    for c in comps:
        if c.kind == "port":
            ports.setdefault(c.device_id, []).append(_port(c))
        elif c.kind == NETSTAT:
            frag[c.device_id] = logic.fragments(c.values or {})
        else:
            obs[c.device_id] = c.attrs or {}
    rows = await session.execute(
        select(Service.device_id, Service.state, func.count()).where(
            Service.device_id.in_(ids), Service.state.in_((State.WARN, State.CRIT)), Service.acknowledged.is_(False))
        .group_by(Service.device_id, Service.state))
    alerts: dict[int, dict[str, int]] = {}
    for dev, st, n in rows:
        alerts.setdefault(dev, {"crit": 0, "warn": 0})["crit" if st == State.CRIT else "warn"] += n

    dicts = [{"id": d.id, "hostname": d.hostname, "sys_name": d.sys_name, "ip": d.ip,
              "ip_addresses": d.ip_addresses or []} for d in devices]
    if view == "main":
        built = logic.build(dicts, ports, obs) if auto else {"links": [], "networks": [], "hubs": []}
        for d in devices:  # guests put on the main diagram hang off their host
            if d.hypervisor_id in ids:
                built["links"] += logic.guest_links(d.hypervisor_id, [d.id])
    else:
        built = {"links": logic.guest_links(host, [i for i in ids if i != host]), "networks": [], "hubs": []}

    extra = list(await session.scalars(select(TopoLink).where(TopoLink.view == view)))
    hidden_links = {x.key for x in extra if x.hidden} if auto else set()
    hidden_nodes = {k for k, n in saved.items() if n.hidden}
    skip_nodes = set() if every else hidden_nodes
    meta = {m.key: m for m in await session.scalars(select(TopoMeta))}

    def extras(key: str, main_app: dict | None = None) -> dict:
        m = meta.get(key)
        return {"apps": ([main_app] if main_app else []) + ((m.apps if m else None) or []),
                "ifaces": (m.ifaces if m else None) or []}

    nodes = []
    for d in devices:
        key = logic.dev_key(d.id)
        if key in skip_nodes:
            continue
        s = saved.get(key)
        info = {"device_type": d.device_type, "virtualization": d.virtualization, "os": d.os, "vendor": d.vendor,
                "hardware": d.hardware, "sys_descr": d.sys_descr, "kernel": d.kernel, "guests": len(guests_of.get(d.id, []))}
        a = alerts.get(d.id, {})
        nodes.append({
            "key": key, "kind": "device", "device_id": d.id, "hostname": d.hostname, "ip": d.ip, "site_id": d.site_id,
            "label": (s.label if s else None), "type": (s.icon if s and s.icon else logic.node_type(info)),
            "auto_type": logic.node_type(info), "os": d.os, "vendor": d.vendor, "sys_descr": d.sys_descr,
            "device_type": d.device_type, "virtualization": d.virtualization, "app_logo": d.app_logo,
            "state": d.status, "reason": d.status_reason, "crit": a.get("crit", 0), "warn": a.get("warn", 0),
            "guests": info["guests"], "guest_id": d.guest_id, "frag": frag.get(d.id), "x": s.x if s else None, "y": s.y if s else None,
            **extras(key, {"name": d.app_name or "", "logo": d.app_logo, "main": True}
                     if d.app_name or d.app_logo else None)})
    for net in built["networks"]:
        if net["key"] in skip_nodes:
            continue
        s = saved.get(net["key"])
        nodes.append({"key": net["key"], "kind": "network", "label": (s.label if s else None) or net["cidr"],
                      "cidr": net["cidr"], "members": len(net["members"]), "type": "cloud",
                      "x": s.x if s else None, "y": s.y if s else None})
    names = {d.id: d.hostname for d in devices}
    site_of = {d.id: d.site_id for d in devices}
    port_names = {(dev, p["index"]): p["name"] for dev, ps in ports.items() for p in ps}
    for hub in built["hubs"]:
        if hub["key"] in skip_nodes:
            continue
        s = saved.get(hub["key"])
        nodes.append({"key": hub["key"], "kind": "hub", "type": (s.icon if s and s.icon else "switch"),
                      "label": (s.label if s else None) or "Unmanaged switch",
                      "behind": f"{names.get(hub['device'], '?')} {port_names.get((hub['device'], hub['port']), hub['port'])}",
                      "members": len(hub["members"]), "site_id": site_of.get(hub["device"]),
                      "x": s.x if s else None, "y": s.y if s else None, **extras(hub["key"])})
    for k, s in saved.items():
        if k.startswith("custom:") and not s.hidden:
            nodes.append({"key": k, "kind": "custom", "label": s.label or "Node", "type": s.icon or "other",
                          "x": s.x, "y": s.y, **extras(k)})
    present = {n["key"] for n in nodes}

    port_map = {f"{logic.dev_key(dev)}#{p['index']}": p for dev, ps in ports.items() for p in ps}
    rows = {x.key: x for x in extra if not x.hidden}

    def finish(link: dict) -> dict:
        row = rows.get(link["key"])
        style = {k: getattr(row, k) for k in ("media", "shape", "speed", "members")} if row else None
        ips = {f"{e}_ips": end_ips(port_map.get(f"{link[e]}#{link[f'{e}_port']}"), link[f"{e}_port"],
                                   extras(link[e])["ifaces"]) for e in ("a", "b")}
        return {**link, "label": row.label if row else None, **traffic(link, port_map, style), **ips}

    links, found = [], set()
    for x in built["links"]:
        if x["key"] in hidden_links or x["a"] not in present or x["b"] not in present:
            continue
        found.add(x["key"])
        links.append(finish({**x, "manual": False}))
    for x in rows.values():
        # rows with source "auto" only hold the look of a discovered link
        if x.source != "manual" or x.key in found or x.a not in present or x.b not in present:
            continue
        links.append(finish({"key": x.key, "a": x.a, "a_port": x.a_port, "b": x.b, "b_port": x.b_port,
                             "source": "manual", "layer": "physical", "manual": True, "id": x.id}))
    return {"view": view, "auto": auto, "nodes": nodes, "links": links,
            "hidden": {"links": len(hidden_links),
                       "nodes": sum(auto or k.startswith("dev:") for k in hidden_nodes)}}


@router.get("/view")
async def get_view(session: Session, user: StaffUser, view: str = Query("main")):
    return await load_view(session, user, check_view(view))


@router.get("/ports/{device_id}")
async def device_ports(device_id: int, session: Session, user: StaffUser):
    """The ports of a device, to pick the ends of a link."""
    if not await session.scalar(device_scope(select(Device.id).where(Device.id == device_id), user)):
        raise HTTPException(404, "Device not found")
    comps = await session.scalars(select(Component).where(
        Component.device_id == device_id, Component.kind == "port", Component.deleted.is_(False)).order_by(Component.name))
    ports = [(c, _port(c)) for c in comps]
    return [{"index": p["index"], "name": p["name"], "alias": c.descr, "ipv4": p["ipv4"], "speed": p["speed"],
             "up": None if p["oper"] is None else p["oper"] == 1, "duplex": p["duplex"],
             "virtual": logic.is_virtual_port(p)} for c, p in ports]


@router.get("/devices")
async def devices_to_add(session: Session, user=require(Role.ADMIN)):
    """Devices that can be put on the main diagram: those that aren't on it now."""
    v = await load_view(session, user, "main")
    on = {n.get("device_id") for n in v["nodes"]}
    devices = list(await session.scalars(device_scope(select(Device).where(real_device(), monitored()), user)
                                         .order_by(Device.hostname)))
    names = {d.id: d.hostname for d in devices}
    return [{"id": d.id, "hostname": d.hostname, "ip": d.ip, "state": d.status, "host": names.get(d.hypervisor_id)}
            for d in devices if d.id not in on]


class DevicesIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    x: float = 0
    y: float = 0


@router.post("/devices")
async def add_devices(body: DevicesIn, session: Session, user=require(Role.ADMIN)):
    """Put devices on the main diagram, side by side from (x, y)."""
    ids = list(await session.scalars(device_scope(
        select(Device.id).where(Device.id.in_(body.ids), real_device(), monitored()), user)))
    saved = {n.key: n for n in await session.scalars(select(TopoNode).where(TopoNode.view == "main"))}
    for i, dev in enumerate(sorted(ids, key=body.ids.index)):
        key = logic.dev_key(dev)
        n = saved.get(key) or TopoNode(view="main", key=key)
        n.hidden, n.updated_by = False, user.username
        n.x, n.y = body.x + (i % ADD_COLS) * ADD_STEP[0], body.y + (i // ADD_COLS) * ADD_STEP[1]
        session.add(n)
    await session.commit()
    return {"added": len(ids)}


class SwitchIn(BaseModel):
    on: bool


async def _save_setting(session, key: str, value) -> dict:
    from netsync.plugins import settings as plugin_settings

    row = await session.get(PluginSetting, "topology")
    if row is None:
        row = PluginSetting(name="topology", enabled=True, config={})
        session.add(row)
    row.config = {**(row.config or {}), key: value}
    await session.commit()
    plugin_settings.invalidate("topology")
    return row.config


@router.put("/discovery")
async def set_discovery(body: SwitchIn, session: Session, user=require(Role.ADMIN)):
    """Turn the discovery of devices and links on the main diagram on or off."""
    from netsync.plugins.builtin.topology import _rediscover

    return {"on": body.on, "note": await _rediscover(session, await _save_setting(session, "auto_discovery", body.on))}


@router.put("/weather")
async def set_weather(body: SwitchIn, session: Session, user=require(Role.ADMIN)):
    """Turn the weather on the map on or off."""
    await _save_setting(session, "weather", body.on)
    return {"on": body.on}


@router.get("/weather")
async def get_weather(session: Session, user: StaffUser):
    """Forecast, warnings, fires and disasters around the sites that have a position."""
    from netsync.plugins.builtin.topology import weather

    row = await session.get(PluginSetting, "topology")
    config = (row.config if row else None) or {}
    if not config.get("weather"):
        return {"on": False}
    sites = [{"id": s.id, "lat": s.lat, "lon": s.lon}
             for s in await session.scalars(select(Site).where(Site.lat.is_not(None), Site.lon.is_not(None)))]
    power: dict[int, tuple[int, int]] = {}
    for site_id, status in await session.execute(
            select(Device.site_id, Device.status).where(Device.site_id.is_not(None), real_device(), monitored())):
        total, dark = power.get(site_id, (0, 0))
        power[site_id] = (total + 1, dark + (status == State.CRIT))
    await session.commit()  # don't hold a database connection while the weather services answer
    return {"on": True, **await weather.collect(sites, power, config.get("weather_contact"))}


class AppItem(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    logo: str | None = Field(None, max_length=600, pattern=r"^(di:[a-z0-9._-]+|https://[^\s\"'<>`\\]+)$")


class IfaceItem(BaseModel):
    port: str | None = Field(None, max_length=128)  # index of a discovered port
    name: str = Field(min_length=1, max_length=64)
    vlan: int | None = Field(None, ge=1, le=4094)
    ip: str | None = Field(None, max_length=64)
    note: str | None = Field(None, max_length=120)

    @field_validator("ip")
    @classmethod
    def _ip(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        if not v:
            return None
        try:
            i = ipaddress.ip_interface(v)
        except ValueError as e:
            raise ValueError("not an IP address (use 10.0.0.1/24)") from e
        return str(i) if "/" in v else str(i.ip)


class MetaIn(BaseModel):
    key: str
    apps: list[AppItem] | None = Field(None, max_length=20)
    ifaces: list[IfaceItem] | None = Field(None, max_length=200)


@router.put("/meta")
async def save_meta(body: MetaIn, session: Session, user=require(Role.ADMIN)):
    """The apps and interface addresses an admin wrote on a node (a list left out stays as it is)."""
    key = check_key(body.key)
    m = await session.get(TopoMeta, key)
    if m is None:
        m = TopoMeta(key=key, apps=[], ifaces=[])
        session.add(m)
    if body.apps is not None:
        m.apps = [a.model_dump() for a in body.apps]
    if body.ifaces is not None:
        m.ifaces = [i.model_dump() for i in body.ifaces]
    await session.commit()
    return {"apps": m.apps, "ifaces": m.ifaces}


class Position(BaseModel):
    key: str = Field(max_length=64)
    x: float
    y: float


class LayoutIn(BaseModel):
    view: str = "main"
    positions: list[Position] = Field(max_length=2000)


@router.put("/layout")
async def save_layout(body: LayoutIn, session: Session, user=require(Role.ADMIN)):
    view = check_view(body.view)
    saved = {n.key: n for n in await session.scalars(select(TopoNode).where(TopoNode.view == view))}
    for p in body.positions:
        key = check_key(p.key)
        n = saved.get(key) or TopoNode(view=view, key=key)
        n.x, n.y, n.updated_by = round(p.x, 1), round(p.y, 1), user.username
        session.add(n)
    await session.commit()
    return {"saved": len(body.positions)}


@router.delete("/layout")
async def reset_layout(session: Session, user=require(Role.ADMIN), view: str = Query("main")):
    """Forget the saved positions of a view, so it is laid out automatically again."""
    view = check_view(view)
    for n in await session.scalars(select(TopoNode).where(TopoNode.view == view)):
        n.x = n.y = None
    await session.commit()
    return {"ok": True}


class LinkStyle(BaseModel):
    """How the cable is drawn; empty = worked out from the ports."""

    label: str | None = Field(None, max_length=64)
    media: Literal["copper", "fiber", "dac", "wireless"] | None = None
    shape: Literal["straight", "curved", "step"] | None = None
    speed: int | None = Field(None, ge=1_000_000, le=10_000_000_000_000)  # bit/s of one cable
    members: int | None = Field(None, ge=1, le=16)  # cables in the bond


class LinkIn(LinkStyle):
    view: str = "main"
    a: str
    a_port: str | None = Field(None, max_length=128)
    b: str
    b_port: str | None = Field(None, max_length=128)


@router.post("/links")
async def add_link(body: LinkIn, session: Session, user=require(Role.ADMIN)):
    view, a, b = check_view(body.view), check_key(body.a), check_key(body.b)
    if a == b:
        raise HTTPException(422, "a link needs two different nodes")
    key = logic.link_key(a, body.a_port, b, body.b_port)
    row = await session.scalar(select(TopoLink).where(TopoLink.view == view, TopoLink.key == key))
    if row is not None and not row.hidden and row.source == "manual":
        raise HTTPException(409, "That link exists already. For another cable pick other ports, or raise its number of cables.")
    if row is None:  # else a discovered link deleted before: show it again
        row = TopoLink(view=view, key=key, a=a, a_port=body.a_port or None, b=b, b_port=body.b_port or None,
                       created_by=user.username)
        session.add(row)
    row.hidden, row.source = False, "manual"
    _style(row, body)
    await session.commit()
    return {"key": key}


def _style(row: TopoLink, body: LinkStyle) -> None:
    row.label = (body.label or "").strip() or None
    row.media, row.shape, row.speed, row.members = body.media, body.shape, body.speed, body.members


def _link_ends(key: str) -> tuple[str, str | None, str, str | None]:
    ends = [p.split("#", 1) for p in key.split("|")]
    if len(ends) != 2 or any(len(e) != 2 for e in ends) or len(key) > 160:
        raise HTTPException(422, "unknown link")
    return check_key(ends[0][0]), ends[0][1] or None, check_key(ends[1][0]), ends[1][1] or None


class LinkPatch(LinkStyle):
    view: str = "main"
    key: str
    a_port: str | None = Field(None, max_length=128)  # only for a link drawn by hand, and only when sent
    b_port: str | None = Field(None, max_length=128)


@router.patch("/links")
async def edit_link(body: LinkPatch, session: Session, user=require(Role.ADMIN)):
    """Change how a link is drawn, and the ports of a link drawn by hand."""
    view = check_view(body.view)
    row = await session.scalar(select(TopoLink).where(TopoLink.view == view, TopoLink.key == body.key))
    if row is None:  # a discovered link: keep only its look
        a, ap, b, bp = _link_ends(body.key)
        row = TopoLink(view=view, key=body.key, a=a, a_port=ap, b=b, b_port=bp, source="auto", created_by=user.username)
        session.add(row)
    _style(row, body)
    if row.source == "manual" and {"a_port", "b_port"} & body.model_fields_set:
        ap = (body.a_port or None) if "a_port" in body.model_fields_set else row.a_port
        bp = (body.b_port or None) if "b_port" in body.model_fields_set else row.b_port
        key = logic.link_key(row.a, ap, row.b, bp)
        if key != row.key:
            if await session.scalar(select(TopoLink.id).where(TopoLink.view == view, TopoLink.key == key)):
                raise HTTPException(409, "There is already a link between those ports")
            row.key, row.a_port, row.b_port = key, ap, bp
    await session.commit()
    return {"key": row.key}


@router.delete("/links")
async def delete_link(session: Session, user=require(Role.ADMIN), view: str = Query("main"), key: str = Query(...)):
    view = check_view(view)
    row = await session.scalar(select(TopoLink).where(TopoLink.view == view, TopoLink.key == key))
    discovered = view != "geo" and any(
        x["key"] == key and not x["manual"] for x in (await load_view(session, user, view))["links"])
    if discovered:  # hidden, or the next discovery would bring it back
        if row is None:
            a, ap, b, bp = _link_ends(key)
            row = TopoLink(view=view, key=key, a=a, a_port=ap, b=b, b_port=bp, source="auto", created_by=user.username)
            session.add(row)
        row.hidden = True
    elif row is not None and not row.hidden:
        await session.delete(row)
    elif row is None:
        raise HTTPException(404, "Link not found")
    await session.commit()
    return {"ok": True}


class NodeIn(BaseModel):
    view: str = "main"
    label: str = Field(min_length=1, max_length=64)
    icon: Literal[ICONS] = "cloud"  # type: ignore[valid-type]
    x: float = 0
    y: float = 0


@router.post("/nodes")
async def add_node(body: NodeIn, session: Session, user=require(Role.ADMIN)):
    view = check_view(body.view)
    n = TopoNode(view=view, key="custom:0", label=body.label.strip(), icon=body.icon, x=body.x, y=body.y,
                 updated_by=user.username)
    session.add(n)
    await session.flush()
    n.key = f"custom:{n.id}"
    await session.commit()
    return {"key": n.key}


class NodePatch(BaseModel):
    view: str = "main"
    key: str
    label: str | None = Field(None, max_length=64)
    icon: Literal[ICONS] | None = None  # type: ignore[valid-type]


@router.patch("/nodes")
async def edit_node(body: NodePatch, session: Session, user=require(Role.ADMIN)):
    view, key = check_view(body.view), check_key(body.key)
    n = await session.scalar(select(TopoNode).where(TopoNode.view == view, TopoNode.key == key))
    if n is None:
        if key.startswith("custom:"):
            raise HTTPException(404, "Node not found")
        n = TopoNode(view=view, key=key)
        session.add(n)
    n.label = (body.label or "").strip() or None if body.label is not None else n.label
    n.icon = body.icon if body.icon is not None else n.icon
    n.updated_by = user.username
    await session.commit()
    return {"ok": True}


@router.delete("/nodes")
async def delete_node(session: Session, user=require(Role.ADMIN), view: str = Query("main"), key: str = Query(...)):
    view, key = check_view(view), check_key(key)
    n = await session.scalar(select(TopoNode).where(TopoNode.view == view, TopoNode.key == key))
    if key.startswith("custom:"):
        if n is not None:
            await session.delete(n)
        await session.execute(delete(TopoLink).where(TopoLink.view == view, (TopoLink.a == key) | (TopoLink.b == key)))
        await session.execute(delete(TopoMeta).where(TopoMeta.key == key))
    else:
        n = n or TopoNode(view=view, key=key)
        n.hidden, n.updated_by = True, user.username
        session.add(n)
    await session.commit()
    return {"ok": True}


@router.post("/restore")
async def restore(session: Session, user=require(Role.ADMIN), view: str = Query("main")):
    """Show every automatic link and node an admin deleted in this view again."""
    view = check_view(view)
    if view != "main" or await auto_discovery(session):  # links are only hidden while they are discovered
        for x in await session.scalars(select(TopoLink).where(TopoLink.view == view, TopoLink.hidden.is_(True))):
            x.hidden = False
    for n in await session.scalars(select(TopoNode).where(TopoNode.view == view, TopoNode.hidden.is_(True))):
        n.hidden = False
    await session.commit()
    return {"ok": True}


# --------------------------------------------------------------------------- map of sites (POPs, data centers)

RANK = {State.OK: 0, State.UNKNOWN: 1, State.WARN: 2, State.CRIT: 3}  # which device state a site shows


def site_links(nodes: list[dict], links: list[dict]) -> list[dict]:
    """Pure: device links whose ends are at two different sites, added up per pair of sites. ``tx`` goes from the
    site with the lower id to the other one."""
    site_of = {n["key"]: n.get("site_id") for n in nodes}
    name = {n["key"]: n.get("label") or n.get("hostname") or n["key"] for n in nodes}
    out: dict[tuple[int, int], dict] = {}
    for x in links:
        sa, sb = site_of.get(x["a"]), site_of.get(x["b"])
        if not sa or not sb or sa == sb:
            continue
        flip = sa > sb
        a, b = (sb, sa) if flip else (sa, sb)
        tx, rx = (x.get("rx_bps"), x.get("tx_bps")) if flip else (x.get("tx_bps"), x.get("rx_bps"))
        agg = out.setdefault((a, b), {"key": f"site:{a}|site:{b}", "a": a, "b": b, "count": 0, "physical": 0,
                                      "tx_bps": None, "rx_bps": None, "util": None, "up": None, "manual": False,
                                      "members": []})
        agg["count"] += 1
        agg["physical"] += x.get("layer") == "physical"
        if tx is not None:
            agg["tx_bps"] = (agg["tx_bps"] or 0) + tx
        if rx is not None:
            agg["rx_bps"] = (agg["rx_bps"] or 0) + rx
        if x.get("util") is not None:
            agg["util"] = max(agg["util"] or 0, x["util"])
        if x.get("up") is not None:
            agg["up"] = (agg["up"] is not False) and x["up"]
        ends = [(name.get(x["a"]), x.get("a_port_name")), (name.get(x["b"]), x.get("b_port_name"))]
        if flip:
            ends.reverse()
        agg["members"].append({"a": ends[0][0], "a_port": ends[0][1], "b": ends[1][0], "b_port": ends[1][1],
                               "source": x.get("source"), "layer": x.get("layer")})
    return list(out.values())


@router.get("/geo")
async def geo(session: Session, user: StaffUser):
    """Sites with a position, how their devices are doing, and the links between sites with their traffic."""
    v = await load_view(session, user, "main", every=True)
    sites = {s.id: s for s in await session.scalars(select(Site))}
    agg: dict[int, dict] = {}
    no_site = 0
    for n in v["nodes"]:
        if n["kind"] != "device":
            continue
        if not n.get("site_id"):
            no_site += 1
            continue
        a = agg.setdefault(n["site_id"], {"devices": 0, "crit": 0, "warn": 0, "down": 0, "state": State.OK, "hosts": []})
        a["devices"] += 1
        a["crit"] += n.get("crit") or 0
        a["warn"] += n.get("warn") or 0
        a["down"] += n.get("state") == State.CRIT
        if RANK.get(n.get("state"), 1) > RANK.get(a["state"], 0):
            a["state"] = n["state"]
        a["hosts"].append({"id": n["device_id"], "hostname": n["hostname"], "state": n.get("state"),
                           "type": n.get("type"), "crit": n.get("crit") or 0, "warn": n.get("warn") or 0})
    placed = {i for i, s in sites.items() if s.lat is not None and s.lon is not None}
    out_sites = []
    for i in sorted(placed, key=lambda i: sites[i].name.lower()):
        s, a = sites[i], agg.get(i) or {"devices": 0, "crit": 0, "warn": 0, "down": 0, "state": None, "hosts": []}
        out_sites.append({"id": i, "key": f"site:{i}", "name": s.name, "kind": s.kind, "lat": s.lat, "lon": s.lon,
                          "address": s.address, **a, "hosts": sorted(a["hosts"], key=lambda h: (-RANK.get(h["state"], 1), h["hostname"]))})
    links = [x for x in site_links(v["nodes"], v["links"]) if x["a"] in placed and x["b"] in placed]
    for x in await session.scalars(select(TopoLink).where(TopoLink.view == "geo", TopoLink.hidden.is_(False))):
        try:
            a, b = int(x.a.split(":")[1]), int(x.b.split(":")[1])
        except (IndexError, ValueError):
            continue
        if a in placed and b in placed:
            links.append({"key": x.key, "a": a, "b": b, "count": 0, "physical": 0, "tx_bps": None, "rx_bps": None,
                          "util": None, "up": None, "manual": True, "label": x.label, "members": []})
    return {"sites": out_sites, "links": links, "unplaced_sites": len(sites) - len(placed), "devices_without_site": no_site}
