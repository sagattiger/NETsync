import re
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, select

from netsync.access import assigned_home_id, dashboard_visible, is_admin, is_customer
from netsync.api.deps import CurrentUser, Session, require
from netsync.models import Dashboard, DashboardShare, Device, DeviceGroup, Role, User, device_group_members

FROM_GROUP_MAX = 24  # device widgets in a dashboard built from a group

router = APIRouter(prefix="/dashboards", tags=["dashboards"])

MAX_WIDGETS = 60


HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
LABEL_KEY = re.compile(r"^[A-Za-z0-9_. -]{1,32}$")
DI_LOGO = re.compile(r"^di:[a-z0-9]+(?:-[a-z0-9]+)*(?:\.(?:svg|png|webp))?$")
# Optional appearance fields: left out of the stored widget when unset, so old widgets serialize as before.
OPTIONAL = ("probe_id", "colors", "labels", "logo", "cols", "height", "h", "compact",
            # UI kit widgets (kpi, gauge, rings, donut, bars) and the graph style
            "style", "metric", "stat", "window", "caption", "min", "max", "warn", "crit", "items", "count",
            "limit", "probe_ids", "crowdsec_ids", "center", "zoom", "map_style", "hide_sites")
WIDGET_TYPES = ("graph", "device", "problems", "services", "uptime", "kpi", "gauge", "rings", "donut", "bars",
                "crowdsec", "ddos", "wan", "security")
SIZE_COLS = {"s": 4, "m": 6, "l": 12}


def validate_logo(v: str) -> str:
    """'di:<slug>' (Dashboard Icons, optionally .png/.webp) or an https:// image URL. Nothing else."""
    v = v.strip()
    if DI_LOGO.match(v) and len(v) <= 80:
        return v
    if len(v) > 512 or any(c.isspace() or c in "\"'<>\\`" for c in v):
        raise ValueError("logo must be di:<slug> or an https:// URL")
    u = urlparse(v)
    if u.scheme != "https" or not u.netloc or u.username or u.password:
        raise ValueError("logo must be di:<slug> or an https:// URL")
    return v


class RingItem(BaseModel):
    """One ring of a ``rings`` widget: a device/component metric or a probe metric, shown as 0-100 %."""
    label: str | None = Field(None, max_length=24)
    device_id: int | None = None
    component_id: int | None = None
    probe_id: int | None = None
    preset: str = Field(max_length=64)
    metric: str | None = Field(None, max_length=32)  # series key of the preset (default: the first)
    color: str | None = None

    @field_validator("color")
    @classmethod
    def _color(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        if not HEX.match(v):
            raise ValueError(f"invalid colour {v!r}: use #RGB or #RRGGBB")
        return v.upper()

    @field_validator("label")
    @classmethod
    def _label(cls, v: str | None) -> str | None:
        return " ".join(v.split()) or None if v else None


class Widget(BaseModel):
    id: str = Field(max_length=64)
    type: Literal["graph", "device", "problems", "services", "uptime", "kpi", "gauge", "rings", "donut", "bars",
                  "crowdsec",  # bans from the CrowdSec plugin's sources
                  "ddos",  # attacks mitigated and addresses blocked on MikroTik (proxies plugin)
                  "wan",  # internet links side by side (wan plugin); staff only, left out of public pages
                  "security",  # findings and open ports (security plugin); admins only, left out of public pages
                  # Home page widgets
                  "hero", "strip", "map", "dashboards", "glance", "pinned", "insights", "problem_counts"]
    title: str = Field("", max_length=128)
    size: Literal["s", "m", "l"] = "m"
    device_id: int | None = None
    component_id: int | None = None
    preset: str | None = Field(None, max_length=64)
    public_title: str | None = Field(None, max_length=128)  # shown on public pages instead of the internal title
    # --- optional, all default to today's look
    probe_id: int | None = None  # graph widgets of a probe preset point here instead of device_id/component_id
    colors: list[str] | None = Field(None, max_length=6)  # one per series, in order
    labels: dict[str, str] | None = None  # series key -> short label, e.g. {"in": "Rx"}
    logo: str | None = None  # "di:google" or https://...
    cols: Literal[3, 4, 6, 8, 12] | None = None  # width on a 12-column grid; missing -> from size
    height: Literal["compact", "normal", "tall", "xl"] | None = None
    h: int | None = Field(None, ge=100, le=1600)  # box height in pixels, dragged in edit mode; missing = fits its content
    # map: where it looks, how it looks
    center: list[float] | None = Field(None, min_length=2, max_length=2)  # [lon, lat]
    zoom: float | None = Field(None, ge=0.5, le=40)
    map_style: Literal["auto", "charts", "night", "light", "graphite", "emerald", "violet", "amber"] | None = None
    hide_sites: bool | None = None  # map: no site / data center markers
    compact: bool | None = None  # logo + title + current value + small chart only
    # --- UI kit widgets; unset = defaults
    style: Literal["area", "line", "spike", "range"] | None = None  # graph: glow area (default), line, spike, min-max
    metric: str | None = Field(None, max_length=32)  # kpi/gauge/bars: series key of the preset (default: the first)
    stat: Literal["last", "uptime"] | None = None  # kpi: last value (default) or probe uptime % over ``window``
    window: Literal["24h", "7d", "30d"] | None = None
    caption: str | None = Field(None, max_length=64)  # kpi: small text under the number
    min: float | None = None  # gauge scale (default 0..100)
    max: float | None = None
    warn: float | None = None  # gauge turns amber / red past these (below them when warn > crit)
    crit: float | None = None
    items: list[RingItem] | None = Field(None, max_length=4)  # rings: 1-4 percentages
    count: Literal["services", "problems"] | None = None  # donut: services by state (default) or open problems
    limit: int | None = Field(None, ge=1, le=10)  # bars: top N (default 5); crowdsec: reasons; ddos: addresses
    probe_ids: list[int] | None = Field(None, max_length=10)  # bars of probe metrics
    crowdsec_ids: list[int] | None = Field(None, max_length=10)  # crowdsec: these sources (default: all enabled)

    @model_validator(mode="after")
    def _ranges(self):
        lo = 0.0 if self.min is None else self.min
        hi = 100.0 if self.max is None else self.max
        if hi <= lo:
            raise ValueError("gauge max must be greater than min")
        if self.type == "rings" and not self.items:
            raise ValueError("a rings widget needs 1-4 items")
        return self

    @field_validator("colors")
    @classmethod
    def _colors(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        for c in v:
            if not isinstance(c, str) or not HEX.match(c):
                raise ValueError(f"invalid colour {c!r}: use #RGB or #RRGGBB")
        return [c.upper() for c in v] or None

    @field_validator("labels")
    @classmethod
    def _labels(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        if v is None:
            return None
        if len(v) > 12:
            raise ValueError("at most 12 labels")
        out = {}
        for k, label in v.items():
            if not LABEL_KEY.match(k):
                raise ValueError(f"invalid series key {k!r}")
            label = " ".join(str(label).split())
            if len(label) > 16:
                raise ValueError(f"label for {k!r} is longer than 16 characters")
            if label:
                out[k] = label
        return out or None

    @field_validator("logo")
    @classmethod
    def _logo(cls, v: str | None) -> str | None:
        return validate_logo(v) if v and v.strip() else None


def dump_widget(w: Widget) -> dict:
    """Stored form: the original keys always, the optional ones only when set."""
    d = w.model_dump()
    if d.get("items"):
        d["items"] = [{k: v for k, v in it.items() if v is not None} for it in d["items"]]
    for k in OPTIONAL:
        v = d.get(k)
        if v is None or v is False or (isinstance(v, (list, dict)) and not v):  # keep 0 (e.g. gauge min)
            d.pop(k, None)
    return d


class DashboardIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(None, max_length=2000)
    shared: bool = False
    # Omitted -> keep the current value (so editors that don't know these fields never unpublish).
    public: bool | None = None
    public_name: str | None = Field(None, max_length=128)
    widgets: list[Widget] = Field(default_factory=list, max_length=MAX_WIDGETS)
    # Shared with these users and groups too (admins only); omitted -> keep the current shares
    share_user_ids: list[int] | None = Field(None, max_length=500)
    share_group_ids: list[int] | None = Field(None, max_length=500)


async def shares_of(session, ids: list[int]) -> dict[int, tuple[set[int], set[int]]]:
    """{dashboard id: (user ids, group ids)} it is shared with."""
    out: dict[int, tuple[set[int], set[int]]] = {i: (set(), set()) for i in ids}
    if ids:
        for s in await session.scalars(select(DashboardShare).where(DashboardShare.dashboard_id.in_(ids))):
            if s.user_id:
                out[s.dashboard_id][0].add(s.user_id)
            if s.group_id:
                out[s.dashboard_id][1].add(s.group_id)
    return out


async def ensure_share(session, dashboard_id: int, user_id: int | None = None, group_id: int | None = None) -> None:
    """Share a dashboard with one user or group, once (an assigned Home must be readable by who gets it)."""
    by_user = DashboardShare.user_id.is_(None) if user_id is None else DashboardShare.user_id == user_id
    by_group = DashboardShare.group_id.is_(None) if group_id is None else DashboardShare.group_id == group_id
    q = select(DashboardShare.id).where(DashboardShare.dashboard_id == dashboard_id, by_user, by_group)
    if not await session.scalar(q):
        session.add(DashboardShare(dashboard_id=dashboard_id, user_id=user_id, group_id=group_id))
        await session.flush()


async def _set_shares(session, d: Dashboard, body: DashboardIn, user: User) -> None:
    """Admins set who else a dashboard is shared with; for everyone else the lists are ignored."""
    if not is_admin(user) or (body.share_user_ids is None and body.share_group_ids is None):
        return
    current_users, current_groups = (await shares_of(session, [d.id]))[d.id]
    users = set(body.share_user_ids) if body.share_user_ids is not None else current_users
    groups = set(body.share_group_ids) if body.share_group_ids is not None else current_groups
    users &= set(await session.scalars(select(User.id).where(User.id.in_(users)))) if users else set()
    groups &= set(await session.scalars(select(DeviceGroup.id).where(DeviceGroup.id.in_(groups)))) if groups else set()
    await session.execute(delete(DashboardShare).where(DashboardShare.dashboard_id == d.id))
    session.add_all([DashboardShare(dashboard_id=d.id, user_id=u) for u in sorted(users)] +
                    [DashboardShare(dashboard_id=d.id, group_id=g) for g in sorted(groups)])


def out(d: Dashboard, user: User, shares: tuple[set[int], set[int]] | None = None, assigned: bool = False) -> dict:
    users, groups = shares or (set(), set())
    return {
        "id": d.id, "name": d.name, "description": d.description, "owner": d.owner, "owner_id": d.owner_id,
        "shared": d.shared, "public": bool(d.public), "public_name": d.public_name, "widgets": d.widgets,
        "created_at": d.created_at, "updated_at": d.updated_at, "home": bool(d.home),
        "can_edit": d.owner_id == user.id or user.role == Role.ADMIN,
        # who else sees it: only admins are told (it names other users and groups)
        "share_user_ids": sorted(users) if is_admin(user) else [],
        "share_group_ids": sorted(groups) if is_admin(user) else [],
        "assigned": assigned,  # a Home page an admin set for this user (read-only for them)
    }


async def _get(session, user: User, dashboard_id: int, edit: bool = False) -> Dashboard:
    d = await session.get(Dashboard, dashboard_id)
    shares = (await shares_of(session, [dashboard_id]))[dashboard_id] if d else (set(), set())
    if not d or not dashboard_visible(d, *shares, user):
        raise HTTPException(404, "Dashboard not found")
    if edit and d.owner_id != user.id and user.role != Role.ADMIN:
        raise HTTPException(403, "Only the owner can change this dashboard")
    return d


def _apply_public(d: Dashboard, body: DashboardIn, user: User) -> None:
    """Only admins may publish/unpublish; public_name is kept when not sent."""
    fields = body.model_fields_set
    if "public" in fields and body.public is not None and bool(body.public) != bool(d.public):
        if user.role != Role.ADMIN:
            raise HTTPException(403, "Only admins can make a dashboard public")
        d.public = bool(body.public)
    if "public_name" in fields:
        name = (body.public_name or "").strip() or None
        if name != d.public_name and user.role != Role.ADMIN:
            raise HTTPException(403, "Only admins can change the public name")
        d.public_name = name


HOME_WIDGETS = [
    {"id": "hero", "type": "hero", "title": "", "size": "l", "cols": 12},
    {"id": "strip", "type": "strip", "title": "", "size": "l", "cols": 12},
    {"id": "pcounts", "type": "problem_counts", "title": "Problems", "size": "l", "cols": 12},
    {"id": "map", "type": "map", "title": "Network map", "size": "l", "cols": 12, "height": "tall"},
    {"id": "dash", "type": "dashboards", "title": "Dashboards", "size": "s", "cols": 4},
    {"id": "glance", "type": "glance", "title": "At a glance", "size": "m", "cols": 8},
    {"id": "pinned", "type": "pinned", "title": "Pinned events", "size": "l", "cols": 12},
    {"id": "problems", "type": "problems", "title": "Unhandled problems", "size": "l", "cols": 12},
    {"id": "insights", "type": "insights", "title": "AI insights", "size": "l", "cols": 12},
]
for _w in HOME_WIDGETS:
    _w.update(device_id=None, component_id=None, preset=None)


def home_widgets(user: User) -> list[dict]:
    """The default Home; customers don't get the AI insights (the AI assistant is not for them)."""
    return [dict(w) for w in HOME_WIDGETS if not (is_customer(user) and w["type"] == "insights")]


async def home_of(session, user: User) -> Dashboard:
    d = await session.scalar(select(Dashboard).where(Dashboard.owner_id == user.id, Dashboard.home.is_(True)).limit(1))
    if d is None:
        d = Dashboard(name="Home", owner_id=user.id, owner=user.username, shared=False, public=False, home=True,
                      widgets=home_widgets(user))
        session.add(d)
        await session.commit()
    return d


async def assigned_home(session, user: User) -> Dashboard | None:
    """The Home an admin assigned to the user or their group, if it still exists."""
    did = assigned_home_id(user)
    return await session.get(Dashboard, did) if did else None


@router.get("/home")
async def get_home(user: CurrentUser, session: Session):
    """The Home page: the one an admin assigned (user, then group), else the user's own, created with the default
    widgets the first time."""
    d = await assigned_home(session, user)
    if d is not None:
        return out(d, user, assigned=d.owner_id != user.id)
    return out(await home_of(session, user), user)


@router.post("/home/reset")
async def reset_home(user: CurrentUser, session: Session):
    if await assigned_home(session, user) is not None:
        raise HTTPException(403, "Your Home page is set by an admin")
    d = await home_of(session, user)
    d.widgets = home_widgets(user)
    d.updated_at = datetime.now(UTC)
    await session.commit()
    return out(d, user)


@router.get("")
async def list_dashboards(user: CurrentUser, session: Session):
    rows = list(await session.scalars(select(Dashboard).where(Dashboard.home.is_not(True)).order_by(Dashboard.name)))
    shares = await shares_of(session, [d.id for d in rows])
    return [out(d, user, shares[d.id]) for d in rows if dashboard_visible(d, *shares[d.id], user)]


@router.post("")
async def create_dashboard(body: DashboardIn, user: CurrentUser, session: Session):
    d = Dashboard(name=body.name.strip(), description=body.description, shared=body.shared, public=False,
                  widgets=[dump_widget(w) for w in body.widgets], owner_id=user.id, owner=user.username)
    _apply_public(d, body, user)
    session.add(d)
    await session.flush()
    await _set_shares(session, d, body, user)
    await session.commit()
    return out(d, user, (await shares_of(session, [d.id]))[d.id])


class FromGroupIn(BaseModel):
    home: bool = False  # also make it the group's Home page


@router.post("/from-group/{group_id}")
async def from_group(group_id: int, body: FromGroupIn, session: Session, user=require(Role.ADMIN)):
    """A starting dashboard for a group: its problems, then one device widget per device (the first 24 by name),
    shared with the group, optionally its Home page."""
    group = await session.get(DeviceGroup, group_id)
    if group is None:
        raise HTTPException(404, "Group not found")
    devices = list(await session.scalars(
        select(Device).join(device_group_members, device_group_members.c.device_id == Device.id)
        .where(device_group_members.c.group_id == group_id).order_by(Device.hostname)))
    widgets = [Widget(id="problems", type="problems", title="Problems", size="l", cols=12)]
    widgets += [Widget(id=f"d{dv.id}", type="device", title=dv.sys_name or dv.hostname, size="s", cols=4, device_id=dv.id)
                for dv in devices[:FROM_GROUP_MAX]]
    note = f"Built from the group {group.name}."
    if len(devices) > FROM_GROUP_MAX:
        note += f" Only the first {FROM_GROUP_MAX} of its {len(devices)} devices were added."
    d = Dashboard(name=group.name[:128], description=note, shared=False, public=False,
                  widgets=[dump_widget(w) for w in widgets], owner_id=user.id, owner=user.username)
    session.add(d)
    await session.flush()
    await ensure_share(session, d.id, group_id=group.id)
    if body.home:
        group.home_dashboard_id = d.id
    await session.commit()
    return out(d, user, (await shares_of(session, [d.id]))[d.id])


@router.get("/{dashboard_id}")
async def get_dashboard(dashboard_id: int, user: CurrentUser, session: Session):
    d = await _get(session, user, dashboard_id)
    return out(d, user, (await shares_of(session, [d.id]))[d.id])


@router.put("/{dashboard_id}")
async def update_dashboard(dashboard_id: int, body: DashboardIn, user: CurrentUser, session: Session):
    d = await _get(session, user, dashboard_id, edit=True)
    d.name, d.description, d.shared = body.name.strip(), body.description, body.shared
    d.widgets = [dump_widget(w) for w in body.widgets]
    _apply_public(d, body, user)
    await _set_shares(session, d, body, user)
    d.updated_at = datetime.now(UTC)
    await session.commit()
    return out(d, user, (await shares_of(session, [d.id]))[d.id])


@router.delete("/{dashboard_id}")
async def delete_dashboard(dashboard_id: int, user: CurrentUser, session: Session):
    d = await _get(session, user, dashboard_id, edit=True)
    await session.delete(d)
    await session.commit()
    return {"ok": True}
