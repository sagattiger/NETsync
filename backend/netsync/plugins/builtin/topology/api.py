"""REST endpoints of the topology plugin, mounted at /api/plugins/topology.

Staff (viewer and up) see the topology of the devices they may see; customer accounts are refused. Admins edit it:
positions, links and nodes they add, and automatic links or nodes they delete (kept hidden, so discovery doesn't bring
them back). Automatic links are built on every read from the last discovery (logic.build), never stored.
"""

from __future__ import annotations

import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from netsync.api.deps import Session, StaffUser, device_scope, require
from netsync.models import (
    Component,
    Device,
    Role,
    Service,
    Site,
    State,
    TopoLink,
    TopoNode,
    monitored,
    real_device,
)
from netsync.plugins.builtin.topology import logic
from netsync.plugins.builtin.topology.neighbors import KIND as NBR_KIND

router = APIRouter()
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
            "speed": a.get("speed") or 0, "oper": v.get("oper"), "in_bps": v.get("in_bps"), "out_bps": v.get("out_bps")}


def traffic(link: dict, ports: dict[str, dict]) -> dict:
    """Live numbers of a link, as seen from its "a" end: tx = a -> b, rx = b -> a (from whichever end is polled)."""
    pa = ports.get(f"{link['a']}#{link['a_port']}") if link["a_port"] else None
    pb = ports.get(f"{link['b']}#{link['b_port']}") if link["b_port"] else None
    tx = rx = None
    if pa and pa.get("out_bps") is not None:
        tx, rx = pa["out_bps"], pa.get("in_bps")
    elif pb and pb.get("in_bps") is not None:
        tx, rx = pb["in_bps"], pb.get("out_bps")
    speeds = [p["speed"] for p in (pa, pb) if p and p.get("speed")]
    speed = min(speeds) if speeds else None
    util = max(tx or 0, rx or 0) / speed * 100 if speed and (tx is not None or rx is not None) else None
    opers = [p.get("oper") for p in (pa, pb) if p and p.get("oper") is not None]
    return {"a_port_name": pa["name"] if pa else None, "b_port_name": pb["name"] if pb else None,
            "tx_bps": tx, "rx_bps": rx, "speed": speed, "util": round(util, 2) if util is not None else None,
            "up": None if not opers else all(o == 1 for o in opers)}


async def load_view(session, user, view: str) -> dict:
    q = device_scope(select(Device).where(real_device(), monitored()), user)
    all_devices = list(await session.scalars(q))
    guests_of: dict[int, list[int]] = {}
    for d in all_devices:
        if d.hypervisor_id:
            guests_of.setdefault(d.hypervisor_id, []).append(d.id)
    if view == "main":
        devices = [d for d in all_devices if not d.hypervisor_id or d.hypervisor_id not in {x.id for x in all_devices}]
    else:
        host = int(view.split(":")[1])
        devices = [d for d in all_devices if d.id == host or d.hypervisor_id == host]
        if not any(d.id == host for d in devices):
            raise HTTPException(404, "Device not found")
    ids = [d.id for d in devices]

    comps = list(await session.scalars(select(Component).where(
        Component.device_id.in_(ids), Component.kind.in_(("port", NBR_KIND)), Component.deleted.is_(False))))
    ports: dict[int, list[dict]] = {}
    obs: dict[int, dict] = {}
    for c in comps:
        if c.kind == "port":
            ports.setdefault(c.device_id, []).append(_port(c))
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
        built = logic.build(dicts, ports, obs)
    else:
        built = {"links": logic.guest_links(host, [i for i in ids if i != host]), "networks": [], "hubs": []}

    saved = {n.key: n for n in await session.scalars(select(TopoNode).where(TopoNode.view == view))}
    extra = list(await session.scalars(select(TopoLink).where(TopoLink.view == view)))
    hidden_links = {x.key for x in extra if x.hidden}
    hidden_nodes = {k for k, n in saved.items() if n.hidden}

    nodes = []
    for d in devices:
        key = logic.dev_key(d.id)
        if key in hidden_nodes:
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
            "guests": info["guests"], "guest_id": d.guest_id, "x": s.x if s else None, "y": s.y if s else None})
    for net in built["networks"]:
        if net["key"] in hidden_nodes:
            continue
        s = saved.get(net["key"])
        nodes.append({"key": net["key"], "kind": "network", "label": (s.label if s else None) or net["cidr"],
                      "cidr": net["cidr"], "members": len(net["members"]), "type": "cloud",
                      "x": s.x if s else None, "y": s.y if s else None})
    names = {d.id: d.hostname for d in devices}
    site_of = {d.id: d.site_id for d in devices}
    port_names = {(dev, p["index"]): p["name"] for dev, ps in ports.items() for p in ps}
    for hub in built["hubs"]:
        if hub["key"] in hidden_nodes:
            continue
        s = saved.get(hub["key"])
        nodes.append({"key": hub["key"], "kind": "hub", "type": (s.icon if s and s.icon else "switch"),
                      "label": (s.label if s else None) or "Unmanaged switch",
                      "behind": f"{names.get(hub['device'], '?')} {port_names.get((hub['device'], hub['port']), hub['port'])}",
                      "members": len(hub["members"]), "site_id": site_of.get(hub["device"]),
                      "x": s.x if s else None, "y": s.y if s else None})
    for k, s in saved.items():
        if k.startswith("custom:") and not s.hidden:
            nodes.append({"key": k, "kind": "custom", "label": s.label or "Node", "type": s.icon or "other",
                          "x": s.x, "y": s.y})
    present = {n["key"] for n in nodes}

    port_map = {f"{logic.dev_key(dev)}#{p['index']}": p for dev, ps in ports.items() for p in ps}
    links = []
    for x in built["links"]:
        if x["key"] in hidden_links or x["a"] not in present or x["b"] not in present:
            continue
        links.append({**x, "manual": False, **traffic(x, port_map)})
    for x in extra:
        if x.hidden or x.a not in present or x.b not in present:
            continue
        link = {"key": x.key, "a": x.a, "a_port": x.a_port, "b": x.b, "b_port": x.b_port, "source": "manual",
                "layer": "physical", "label": x.label, "manual": True, "id": x.id}
        links.append({**link, **traffic(link, port_map)})
    return {"view": view, "nodes": nodes, "links": links,
            "hidden": {"links": len(hidden_links), "nodes": len(hidden_nodes)}}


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
    return [{"index": c.index, "name": c.name, "alias": c.descr} for c in comps]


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


class LinkIn(BaseModel):
    view: str = "main"
    a: str
    a_port: str | None = Field(None, max_length=128)
    b: str
    b_port: str | None = Field(None, max_length=128)
    label: str | None = Field(None, max_length=64)


@router.post("/links")
async def add_link(body: LinkIn, session: Session, user=require(Role.ADMIN)):
    view, a, b = check_view(body.view), check_key(body.a), check_key(body.b)
    if a == b:
        raise HTTPException(422, "a link needs two different nodes")
    key = logic.link_key(a, body.a_port, b, body.b_port)
    old = await session.scalar(select(TopoLink).where(TopoLink.view == view, TopoLink.key == key))
    if old is not None and old.hidden:  # an automatic link deleted before: just show it again
        await session.delete(old)
        await session.commit()
        return {"key": key, "restored": True}
    if old is not None:
        raise HTTPException(409, "that link exists already")
    session.add(TopoLink(view=view, key=key, a=a, a_port=body.a_port or None, b=b, b_port=body.b_port or None,
                         label=(body.label or "").strip() or None, created_by=user.username))
    await session.commit()
    return {"key": key}


@router.delete("/links")
async def delete_link(session: Session, user=require(Role.ADMIN), view: str = Query("main"), key: str = Query(...)):
    view = check_view(view)
    row = await session.scalar(select(TopoLink).where(TopoLink.view == view, TopoLink.key == key))
    if row is not None and not row.hidden:
        await session.delete(row)  # drawn by hand: gone
    elif row is None:
        parts = key.split("|")
        ends = [p.split("#") for p in parts]
        if len(ends) != 2 or any(len(e) != 2 for e in ends):
            raise HTTPException(422, "unknown link")
        session.add(TopoLink(view=view, key=key[:160], a=check_key(ends[0][0]), a_port=ends[0][1] or None,
                             b=check_key(ends[1][0]), b_port=ends[1][1] or None, source="auto", hidden=True,
                             created_by=user.username))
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
    await session.execute(delete(TopoLink).where(TopoLink.view == view, TopoLink.hidden.is_(True)))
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
    v = await load_view(session, user, "main")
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
