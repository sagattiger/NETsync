"""Database models.

Inventory/state live in regular tables; metrics, syslog and state history are
TimescaleDB hypertables (see db.HYPERTABLES).
"""

from datetime import date, datetime
from enum import IntEnum, StrEnum

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class State(IntEnum):
    """CheckMK style service states."""

    OK = 0
    WARN = 1
    CRIT = 2
    UNKNOWN = 3


class Role(StrEnum):
    ADMIN = "admin"  # everything, incl. users and settings
    OPERATOR = "operator"  # manage devices, ack, downtimes in their groups
    VIEWER = "viewer"  # read only, limited to their groups


def utcnow_col(**kw):
    return mapped_column(DateTime(timezone=True), server_default=func.now(), **kw)


# --------------------------------------------------------------------------- cluster

class Node(Base):
    """A polling node. The central panel talks to many nodes in cluster mode."""

    __tablename__ = "nodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str | None] = mapped_column(String(255))
    is_local: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[str | None] = mapped_column(String(32))


# --------------------------------------------------------------------------- users

user_groups = Table(
    "user_groups",
    Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("device_groups.id", ondelete="CASCADE"), primary_key=True),
)

# IP books assigned to device groups: staff outside those groups don't see them (no groups = all staff)
ipbook_book_groups = Table(
    "ipbook_book_groups",
    Base.metadata,
    Column("book_id", ForeignKey("ipbook_books.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("device_groups.id", ondelete="CASCADE"), primary_key=True),
)

device_group_members = Table(
    "device_group_members",
    Base.metadata,
    Column("device_id", ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("device_groups.id", ondelete="CASCADE"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default=Role.VIEWER)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = utcnow_col()

    # Profile
    full_name: Mapped[str | None] = mapped_column(String(128))
    phone: Mapped[str | None] = mapped_column(String(64))
    job_title: Mapped[str | None] = mapped_column(String(128))
    timezone: Mapped[str | None] = mapped_column(String(64))
    # UI settings: theme, default_range, time_format, refresh_interval...
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    avatar: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    avatar_mime: Mapped[str | None] = mapped_column(String(32))
    avatar_version: Mapped[int] = mapped_column(Integer, default=0)
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A customer is a viewer kept out of internal modules (netsync/access.py)
    customer: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Home page assigned by an admin (wins over the group's and the user's own)
    home_dashboard_id: Mapped[int | None] = mapped_column(
        ForeignKey("dashboards.id", ondelete="SET NULL", use_alter=True, name="fk_users_home_dashboard"))
    # Two-factor login (netsync/totp.py): the secret (encrypted), on/off, the last time step used (no replays)
    # and the SHA-256 hashes of the unused recovery codes
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)
    totp_recovery: Mapped[list | None] = mapped_column(JSON)

    groups: Mapped[list["DeviceGroup"]] = relationship(secondary=user_groups, lazy="selectin")


class DeviceGroup(Base):
    __tablename__ = "device_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    # what members get in the SSH terminal on the group's devices: none | read | write | full
    terminal_access: Mapped[str] = mapped_column(String(8), default="none", server_default="none")
    # Home page assigned by an admin to every member of the group
    home_dashboard_id: Mapped[int | None] = mapped_column(
        ForeignKey("dashboards.id", ondelete="SET NULL", use_alter=True, name="fk_device_groups_home_dashboard"))
    # Monthly availability report (netsync/reports.py): emailed to the members with an email plus report_to
    report_monthly: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    report_to: Mapped[str | None] = mapped_column(Text)  # extra addresses, comma separated


# --------------------------------------------------------------------------- inventory

class Site(Base):
    """A place devices live: a site (office, branch) or a data center, with its position on the map."""

    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    kind: Mapped[str] = mapped_column(String(16), default="site")  # site | datacenter
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    address: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = utcnow_col()


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int | None] = mapped_column(ForeignKey("nodes.id"))
    hostname: Mapped[str] = mapped_column(String(255), unique=True)
    ip: Mapped[str | None] = mapped_column(String(64))

    snmp_version: Mapped[str] = mapped_column(String(4), default="2c")  # 1, 2c, 3
    snmp_port: Mapped[int] = mapped_column(Integer, default=161)
    snmp_community: Mapped[str | None] = mapped_column(String(255))
    snmp_v3: Mapped[dict | None] = mapped_column(JSON)  # user, auth_proto, auth_key, priv_proto, priv_key

    sys_name: Mapped[str | None] = mapped_column(String(255))
    sys_descr: Mapped[str | None] = mapped_column(Text)
    sys_object_id: Mapped[str | None] = mapped_column(String(255))
    sys_location: Mapped[str | None] = mapped_column(String(255))
    sys_contact: Mapped[str | None] = mapped_column(String(255))
    uptime: Mapped[int | None] = mapped_column(BigInteger)

    vendor: Mapped[str | None] = mapped_column(String(64))
    os: Mapped[str | None] = mapped_column(String(64))
    hardware: Mapped[str | None] = mapped_column(String(255))
    version: Mapped[str | None] = mapped_column(String(128))
    serial: Mapped[str | None] = mapped_column(String(128))
    device_type: Mapped[str | None] = mapped_column(String(32))  # router, switch, firewall, server, ...
    # Every IPv4 address the device owns (IP-MIB) plus the resolved polling address.
    # Used to match syslog/traps that arrive from an interface other than the polled one.
    ip_addresses: Mapped[list] = mapped_column(JSON, default=list)
    virtualization: Mapped[str | None] = mapped_column(String(16))  # lxc, vm, or None
    # the main application on the device (set by hand): a Dashboard Icons logo ("di:observium") or https URL, and a name
    app_logo: Mapped[str | None] = mapped_column(String(600))
    app_name: Mapped[str | None] = mapped_column(String(64))
    app_url: Mapped[str | None] = mapped_column(String(512))  # where the application is opened (http/https)
    app_port: Mapped[int | None] = mapped_column(Integer)  # the port it listens on
    # SNMP location / contact typed in NETsync: shown instead of what the agent reports (discovery keeps them)
    location_manual: Mapped[str | None] = mapped_column(String(255))
    contact_manual: Mapped[str | None] = mapped_column(String(255))
    # the Proxmox host running this LXC container / VM (plugins/builtin/proxmox.py), its VMID/CTID, and how it was set
    hypervisor_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    guest_id: Mapped[int | None] = mapped_column(Integer)
    hypervisor_source: Mapped[str | None] = mapped_column(String(8))  # "auto" | "manual"
    kernel: Mapped[str | None] = mapped_column(String(64))
    # position on the world map: the site's, or the device's own when it has no site
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", ondelete="SET NULL"))
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)

    status: Mapped[int] = mapped_column(SmallInteger, default=State.UNKNOWN)
    status_reason: Mapped[str | None] = mapped_column(Text)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)  # "ignored": not polled, not a problem anywhere
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_polled: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_discovered: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    poll_duration: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = utcnow_col()

    groups: Mapped[list[DeviceGroup]] = relationship(secondary=device_group_members, lazy="selectin")
    components: Mapped[list["Component"]] = relationship(
        back_populates="device", cascade="all, delete-orphan", lazy="raise", passive_deletes=True
    )


class Component(Base):
    """Anything discovered on a device: port, sensor, storage, processor, mempool..."""

    __tablename__ = "components"
    __table_args__ = (UniqueConstraint("device_id", "kind", "index"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    module: Mapped[str] = mapped_column(String(64))  # plugin module that owns it
    kind: Mapped[str] = mapped_column(String(32))  # port, sensor, storage, processor, mempool
    index: Mapped[str] = mapped_column(String(128))  # SNMP index or other stable key
    name: Mapped[str] = mapped_column(String(255))
    descr: Mapped[str | None] = mapped_column(Text)
    attrs: Mapped[dict] = mapped_column(JSON, default=dict)  # speed, mac, sensor class, units...
    values: Mapped[dict] = mapped_column(JSON, default=dict)  # last polled values for quick display
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    last_seen: Mapped[datetime] = utcnow_col()

    device: Mapped[Device] = relationship(back_populates="components")


class Service(Base):
    """A checked item with a state, e.g. 'Interface Gi0/1' or 'CPU utilization'."""

    __tablename__ = "services"
    __table_args__ = (UniqueConstraint("device_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    component_id: Mapped[int | None] = mapped_column(ForeignKey("components.id", ondelete="CASCADE"))
    check: Mapped[str] = mapped_column(String(64))  # e.g. if_status, cpu_util, storage_used
    name: Mapped[str] = mapped_column(String(255))
    state: Mapped[int] = mapped_column(SmallInteger, default=State.UNKNOWN)
    output: Mapped[str | None] = mapped_column(Text)
    perf: Mapped[dict] = mapped_column(JSON, default=dict)
    last_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_change: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    ack_comment: Mapped[str | None] = mapped_column(Text)
    ack_by: Mapped[str | None] = mapped_column(String(64))
    # a new state seen fewer times in a row than needed to count (Settings -> Alerting): not shown, not alerted yet
    pending_state: Mapped[int | None] = mapped_column(SmallInteger)
    pending_count: Mapped[int] = mapped_column(SmallInteger, default=0)


# --------------------------------------------------------------------------- time series

class Metric(Base):
    __tablename__ = "metrics"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    device_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    component_id: Mapped[int] = mapped_column(Integer, primary_key=True, default=0)
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[float] = mapped_column(Float)


class SyslogMessage(Base):
    __tablename__ = "syslog_messages"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[int | None] = mapped_column(Integer, index=True)
    source_ip: Mapped[str] = mapped_column(String(64))
    facility: Mapped[int] = mapped_column(SmallInteger)
    severity: Mapped[int] = mapped_column(SmallInteger)
    hostname: Mapped[str | None] = mapped_column(String(255))
    program: Mapped[str | None] = mapped_column(String(128))
    message: Mapped[str] = mapped_column(Text)


class StateChange(Base):
    __tablename__ = "state_changes"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    service_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_id: Mapped[int] = mapped_column(Integer, index=True)
    old_state: Mapped[int] = mapped_column(SmallInteger)
    new_state: Mapped[int] = mapped_column(SmallInteger)
    output: Mapped[str | None] = mapped_column(Text)


class DeviceNote(Base):
    """Free-form markdown notes for a device (one document per device)."""

    __tablename__ = "device_notes"

    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True)
    content: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = utcnow_col()
    updated_by: Mapped[str | None] = mapped_column(String(64))


class EventComment(Base):
    """A comment on a state change event. Pinned comments keep the event on top
    (e.g. "known issue, fix scheduled for October 31st").

    Events live in the state_changes hypertable and are identified by
    (service_id, event_time)."""

    __tablename__ = "event_comments"
    __table_args__ = (Index("ix_event_comments_event", "device_id", "service_id", "event_time"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    service_id: Mapped[int] = mapped_column(Integer)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    body: Mapped[str] = mapped_column(Text)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    author: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = utcnow_col()
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai: Mapped[bool] = mapped_column(Boolean, default=False)  # written by the AI assistant


class AIJob(Base):
    """An AI analysis of an event (state change) or a syslog message.

    Created automatically (WARN/CRIT events, severe syslog) or by "Ask AI"; processed by the
    worker. Event results are also posted as an AI comment on the event."""

    __tablename__ = "ai_jobs"
    __table_args__ = (
        Index("ix_ai_jobs_event", "service_id", "event_time"),
        Index("ix_ai_jobs_syslog", "syslog_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # event | syslog | reply (an @mention in an event thread)
    comment_id: Mapped[int | None] = mapped_column(Integer)  # reply: the comment that mentioned the AI
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    service_id: Mapped[int | None] = mapped_column(Integer)
    event_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    syslog_id: Mapped[int | None] = mapped_column(BigInteger)
    syslog_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | running | done | error
    auto: Mapped[bool] = mapped_column(Boolean, default=False)
    model: Mapped[str | None] = mapped_column(String(128))
    result: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    duration: Mapped[float | None] = mapped_column(Float)
    requested_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = utcnow_col(index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiToken(Base):
    """Long-lived, read-only token for the public dashboards API (never accepted by the normal API).

    Only a SHA-256 hash is stored; the full token is shown once when it is created."""

    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(8))
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = utcnow_col()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    kind: Mapped[str] = mapped_column(String(16), default="public")  # public | mcp
    scopes: Mapped[dict] = mapped_column(JSON, default=dict)  # mcp: {"tools": [patterns], "write": bool}


class Probe(Base):
    """An active check of any IP/FQDN (not an SNMP device): ICMP today, tcp/http later.

    Each probe owns a lightweight "virtual device" (device_type="probe", never SNMP polled) so its
    metrics, Ping checks, thresholds, problems, alerts, group scoping and dashboards reuse the
    regular device machinery unchanged. Deleting the probe deletes that device."""

    __tablename__ = "probes"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), unique=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    target: Mapped[str] = mapped_column(String(2048))  # host, IP, URL or DNS name depending on kind
    kind: Mapped[str] = mapped_column(String(8), default="icmp")  # see netsync/probing/checkers
    interval_s: Mapped[int] = mapped_column(Integer, default=60)
    count: Mapped[int] = mapped_column(Integer, default=5)  # icmp: pings per round
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = utcnow_col()
    last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)

    port: Mapped[int | None] = mapped_column(Integer)
    config: Mapped[dict] = mapped_column(JSON, default=dict)  # kind specific, never secret
    secrets_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted JSON (netsync/probing/secrets.py)
    timeout_s: Mapped[int] = mapped_column(Integer, default=10)
    retries: Mapped[int] = mapped_column(Integer, default=1)  # consecutive failures before DOWN
    retry_interval_s: Mapped[int | None] = mapped_column(Integer)  # while failing; None = interval_s
    upside_down: Mapped[bool] = mapped_column(Boolean, default=False)
    resend_every: Mapped[int] = mapped_column(Integer, default=0)  # re-notify every N checks while down
    tags: Mapped[list] = mapped_column(JSON, default=list)
    description: Mapped[str | None] = mapped_column(Text)
    # runtime state
    next_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    last_state: Mapped[int | None] = mapped_column(SmallInteger)
    last_message: Mapped[str | None] = mapped_column(String(200))
    last_response_ms: Mapped[float | None] = mapped_column(Float)
    cert: Mapped[dict | None] = mapped_column(JSON)  # latest certificate info (https/tls)
    push_token_hash: Mapped[str | None] = mapped_column(String(64))
    last_push_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProbeBeat(Base):
    """One row per probe run (hypertable): drives the heartbeat bar and uptime %.

    state: OK/WARN = up, CRIT = down, UNKNOWN = pending (failing, retries not exhausted yet).
    Runs during a downtime have maintenance=True and are left out of uptime."""

    __tablename__ = "probe_beats"

    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    probe_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[int] = mapped_column(SmallInteger)
    response_ms: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str | None] = mapped_column(String(200))
    maintenance: Mapped[bool] = mapped_column(Boolean, default=False)


class Dashboard(Base):
    """A user-built page of widgets (graphs, device status, problem lists).

    ``widgets`` is a list of {id, type, title, size, device_id, component_id, preset, ...};
    widget data is always fetched through the regular device-scoped endpoints."""

    __tablename__ = "dashboards"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    owner: Mapped[str] = mapped_column(String(64))
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    # Public: readable through /api/public with an API token (e.g. a status page). Admins only.
    public: Mapped[bool] = mapped_column(Boolean, default=False)
    public_name: Mapped[str | None] = mapped_column(String(128))
    widgets: Mapped[list] = mapped_column(JSON, default=list)
    home: Mapped[bool] = mapped_column(Boolean, default=False)  # the owner's Home page (not listed with dashboards)
    created_at: Mapped[datetime] = utcnow_col()
    updated_at: Mapped[datetime] = utcnow_col()


class DashboardShare(Base):
    """A dashboard shared with one user or one device group (exactly one of the two is set)."""

    __tablename__ = "dashboard_shares"
    __table_args__ = (UniqueConstraint("dashboard_id", "user_id", "group_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    dashboard_id: Mapped[int] = mapped_column(ForeignKey("dashboards.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    group_id: Mapped[int | None] = mapped_column(ForeignKey("device_groups.id", ondelete="CASCADE"))


# --------------------------------------------------------------------------- rules / alerting

class ThresholdRule(Base):
    """CheckMK style rule: the most specific matching rule (lowest priority) wins."""

    __tablename__ = "threshold_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    check: Mapped[str] = mapped_column(String(64))  # which check this applies to
    device_group_id: Mapped[int | None] = mapped_column(ForeignKey("device_groups.id", ondelete="CASCADE"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    item_regex: Mapped[str | None] = mapped_column(String(255))  # match service/component name
    warn: Mapped[float | None] = mapped_column(Float)
    crit: Mapped[float | None] = mapped_column(Float)
    direction: Mapped[str] = mapped_column(String(8), default="above")  # above | below
    params: Mapped[dict] = mapped_column(JSON, default=dict)  # check specific options
    confirm_checks: Mapped[int | None] = mapped_column(SmallInteger)  # checks in a row before a change counts; None = setting
    priority: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Downtime(Base):
    __tablename__ = "downtimes"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    service_id: Mapped[int | None] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"))
    start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    comment: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(String(64))
    # downtimes scheduled together (one maintenance over several devices) share a batch id
    batch: Mapped[str | None] = mapped_column(String(32), index=True)
    notify: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # customers were told


class NotificationRule(Base):
    __tablename__ = "notification_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    channel: Mapped[str] = mapped_column(String(32))  # plugin channel name: email, telegram, webhook
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    min_state: Mapped[int] = mapped_column(SmallInteger, default=State.CRIT)
    notify_recovery: Mapped[bool] = mapped_column(Boolean, default=True)
    device_group_id: Mapped[int | None] = mapped_column(ForeignKey("device_groups.id", ondelete="CASCADE"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    problem_types: Mapped[list | None] = mapped_column(JSON)  # notify_rules.PROBLEM_TYPES keys; empty = all
    # how often this rule sent (tests not counted)
    sent_alert: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sent_recovery: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sent_failed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(300))


class PluginSetting(Base):
    """Per-plugin configuration stored in the DB, editable from the UI."""

    __tablename__ = "plugin_settings"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)


class ToolPolicy(Base):
    """Admin override for one tool of the tool hub: mode auto | approve | off (missing row = the tool's default)."""

    __tablename__ = "tool_policies"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    mode: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = utcnow_col()


class ToolCall(Base):
    """Audit log of every tool call through the hub; pending rows are approval requests."""

    __tablename__ = "tool_calls"
    __table_args__ = (Index("ix_tool_calls_status_time", "status", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = utcnow_col()
    tool: Mapped[str] = mapped_column(String(128), index=True)
    risk: Mapped[str] = mapped_column(String(8))  # read | write
    origin: Mapped[str] = mapped_column(String(16))  # mcp | chat | ui | plugin
    actor: Mapped[str] = mapped_column(String(128))  # "user:alice", "token:Claude desktop", "plugin:ssh"
    arguments: Mapped[dict] = mapped_column(JSON, default=dict)  # secrets redacted
    status: Mapped[str] = mapped_column(String(16))  # pending | rejected | running | done | error
    result: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    decided_by: Mapped[str | None] = mapped_column(String(64))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(Text)  # why the caller wants it (write tools)


class RemotePlugin(Base):
    """A plugin running in its own container, reached over HTTP (see docs/PLUGIN-PROTOCOL.md)."""

    __tablename__ = "remote_plugins"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(String(512))
    secret_enc: Mapped[str] = mapped_column(Text)  # shared secret, encrypted (both directions)
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict)  # last manifest fetched from the plugin
    granted: Mapped[list] = mapped_column(JSON, default=list)  # permissions the admin approved
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | online | offline | error
    status_detail: Mapped[str | None] = mapped_column(Text)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = utcnow_col()
    created_by: Mapped[str | None] = mapped_column(String(64))
    store: Mapped[dict | None] = mapped_column(JSON)  # installed from the plugin store: catalog entry, job id


class ChatConversation(Base):
    """A conversation with the AI coworker (sidebar chat), private to its user."""

    __tablename__ = "chat_conversations"
    __table_args__ = (Index("ix_chat_conversations_user", "user_id", "updated_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(120), default="New chat")
    created_at: Mapped[datetime] = utcnow_col()
    updated_at: Mapped[datetime] = utcnow_col()


class ChatMessage(Base):
    """One message of a conversation: the user's question, a tool the AI used, or the AI's answer."""

    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_messages_conversation", "conversation_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("chat_conversations.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16))  # user | assistant | tool
    content: Mapped[str] = mapped_column(Text, default="")
    tool: Mapped[str | None] = mapped_column(String(128))  # role=tool: tool name
    arguments: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)  # {"status", "call_id", "result"|"error"} (trimmed)
    page: Mapped[dict | None] = mapped_column(JSON)  # role=user: the page the user was on
    model: Mapped[str | None] = mapped_column(String(128))
    duration: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = utcnow_col()


class AIMemory(Base):
    """A fact the AI chat keeps between conversations, shared by everyone who may use the chat."""

    __tablename__ = "ai_memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str] = mapped_column(String(300))
    always: Mapped[bool] = mapped_column(Boolean, default=False)  # sent with every question, not only related ones
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))  # what it is about
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = utcnow_col()


class TerminalSession(Base):
    """Audit of SSH terminal sessions: who opened which device, with which rights, how it ended."""

    __tablename__ = "terminal_sessions"
    __table_args__ = (Index("ix_terminal_sessions_time", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = utcnow_col()
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    username: Mapped[str] = mapped_column(String(64))
    account: Mapped[str] = mapped_column(String(32))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    hostname: Mapped[str] = mapped_column(String(255))
    level: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="issued")  # issued | connected | ended | failed
    via: Mapped[str] = mapped_column(String(8), default="web", server_default="web")  # web | ssh (desktop client)
    reason: Mapped[str | None] = mapped_column(Text)
    client_ip: Mapped[str | None] = mapped_column(String(64))
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bytes_in: Mapped[int | None] = mapped_column(BigInteger)
    bytes_out: Mapped[int | None] = mapped_column(BigInteger)


VIRTUAL_DEVICE_TYPES = ("probe", "crowdsec", "ipbook", "proxy", "site", "security")  # devices that are never SNMP polled, pinged or listed as devices


def real_device():
    """SQL condition: a real (SNMP) device, not a probe's or a CrowdSec source's virtual device."""
    from sqlalchemy import or_

    return or_(Device.device_type.is_(None), Device.device_type.notin_(VIRTUAL_DEVICE_TYPES))


def monitored():
    """SQL condition: not ignored. An ignored device keeps its last state, which must not count as a problem."""
    return Device.disabled.is_(False)


def ignored_services():
    """Subquery of the service ids of ignored devices, for queries that don't join devices."""
    return select(Service.id).join(Device, Device.id == Service.device_id).where(Device.disabled.is_(True))


class CrowdSecSource(Base):
    """A CrowdSec Local API read with a bouncer key (plugin netsync/plugins/builtin/crowdsec).

    Like a probe it owns a virtual device (device_type="crowdsec") so its metrics, the "LAPI" and "New bans" services,
    rules, problems, alerts, downtimes and housekeeping reuse the device machinery. Deleting it deletes that device."""

    __tablename__ = "crowdsec_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), unique=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(String(512))  # LAPI base URL, e.g. http://crowdsec:8080 (internal, never public)
    key_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted bouncer key; never returned by the API
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = utcnow_col()
    last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ok: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(200))  # generic, key scrubbed
    last_ms: Mapped[float | None] = mapped_column(Float)
    # tracking (max_id, since, new_total) and the latest totals: aggregates and masked recent bans only
    state: Mapped[dict] = mapped_column(JSON, default=dict)


class ProxySource(Base):
    """A reverse proxy (Zoraxy or Traefik) read through its API (plugin netsync/plugins/builtin/proxies).

    Like a CrowdSec source it owns a virtual device (device_type="proxy"). Deleting it deletes that device."""

    __tablename__ = "proxy_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), unique=True)
    # the monitored server it runs on, to show its TCP retransmissions next to the proxy's numbers
    host_device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(16))  # zoraxy | traefik
    name: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(String(512))  # admin page / API address (internal, admins only)
    metrics_url: Mapped[str | None] = mapped_column(String(512))  # Traefik's Prometheus page when not <url>/metrics
    verify_tls: Mapped[bool] = mapped_column(Boolean, default=True)
    secrets_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted username and password, never returned
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    position: Mapped[int] = mapped_column(Integer, default=0)  # order on the Proxies page, chosen by admins
    created_at: Mapped[datetime] = utcnow_col()
    last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ok: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(200))
    last_ms: Mapped[float | None] = mapped_column(Float)
    # the previous counters, the latest numbers and attacks, with the busiest visitor addresses (Zoraxy); never URLs
    state: Mapped[dict] = mapped_column(JSON, default=dict)


class BackupGuest(Base):
    """The backup status of one Proxmox guest, from the last read of the cluster API (plugin backups).

    Rewritten on every read; a guest gone from the cluster is removed. The "Backup" service with the alert lives on
    the guest's own device, or on its Proxmox host's device when NETsync does not monitor the guest."""

    __tablename__ = "backup_guests"

    vmid: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(8))  # qemu | lxc
    node: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str | None] = mapped_column(String(16))  # running | stopped ...
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))  # the guest
    host_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))  # its Proxmox host
    jobs: Mapped[list] = mapped_column(JSON, default=list)  # [{id, storage, schedule, comment, next_run}]
    locations: Mapped[list] = mapped_column(JSON, default=list)  # [{storage, count, newest, size, verify}]
    state: Mapped[int | None] = mapped_column(SmallInteger)
    output: Mapped[str] = mapped_column(Text, default="")
    watched: Mapped[bool] = mapped_column(Boolean, default=True)
    reason: Mapped[str | None] = mapped_column(String(16))  # why not watched: skip | vmid | stopped
    age_h: Mapped[float | None] = mapped_column(Float)
    updated: Mapped[datetime] = utcnow_col()


class BlockRouter(Base):
    """A MikroTik router where the addresses of an attack are blocked (plugin proxies, blocker.py)."""

    __tablename__ = "block_routers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(String(512))  # web address of the router (internal, admins only)
    verify_tls: Mapped[bool] = mapped_column(Boolean, default=True)
    secrets_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted username and password, never returned
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = utcnow_col()
    last_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(200))
    info: Mapped[dict] = mapped_column(JSON, default=dict)  # version, whether the drop rule is there


class IpBlock(Base):
    """An address blocked on routers: until expires_at, or until an admin unblocked it."""

    __tablename__ = "ip_blocks"

    id: Mapped[int] = mapped_column(primary_key=True)
    ip: Mapped[str] = mapped_column(String(64), index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("proxy_sources.id", ondelete="SET NULL"))
    routers: Mapped[list] = mapped_column(JSON, default=list)  # names
    rps: Mapped[float | None] = mapped_column(Float)  # requests per second when it was blocked
    created_by: Mapped[str | None] = mapped_column(String(64))  # None = automatic
    created_at: Mapped[datetime] = utcnow_col(index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    unblocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # filled in after a proxy read (proxies/mitigation.py): Zoraxy's GeoIP country and the reverse-DNS name
    country: Mapped[str | None] = mapped_column(String(2))
    ptr: Mapped[str | None] = mapped_column(String(255))
    looked_up: Mapped[bool] = mapped_column(Boolean, default=False)


class ConfigVersion(Base):
    """One version of a router's configuration (plugin configs): kept while nothing changes, a new row when it does."""

    __tablename__ = "config_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    router_id: Mapped[int | None] = mapped_column(ForeignKey("block_routers.id", ondelete="SET NULL"), index=True)
    router: Mapped[str] = mapped_column(String(64))  # its name, for when the router is removed from NETsync
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # last copy that was the same
    sha256: Mapped[str] = mapped_column(String(64))
    content_enc: Mapped[str] = mapped_column(Text)  # Fernet-encrypted text, secrets already left out
    lines: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[str] = mapped_column(String(32), default="")  # RouterOS version
    change: Mapped[dict] = mapped_column(JSON, default=dict)  # {added, removed, sections} against the version before


class DeviceGap(Base):
    """A period without measurements of a device (plugin health): it was off, or NETsync was."""

    __tablename__ = "device_gaps"
    __table_args__ = (UniqueConstraint("device_id", "back_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    gone_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # last measurement before
    back_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # first one after
    booted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # when the device itself had started


class SecHost(Base):
    """A machine and its open ports, from the last port scan (plugin security)."""

    __tablename__ = "sec_hosts"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)  # "d<device id>", or the address
    label: Mapped[str] = mapped_column(String(255))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    vmid: Mapped[int | None] = mapped_column(Integer)
    customer: Mapped[bool] = mapped_column(Boolean, default=False)
    ips: Mapped[list] = mapped_column(JSON, default=list)
    ports: Mapped[list] = mapped_column(JSON, default=list)
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(300))


class SecFinding(Base):
    """A weak or forbidden service, or a sign of abuse, on one machine (plugin security)."""

    __tablename__ = "sec_findings"

    id: Mapped[int] = mapped_column(primary_key=True)
    host_key: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(255))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(8))  # scan | traffic
    rule: Mapped[str] = mapped_column(String(32))
    key: Mapped[str] = mapped_column(String(400), unique=True)
    severity: Mapped[int] = mapped_column(SmallInteger)  # 0 notice, 1 warning, 2 critical
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)  # port, addresses, up to 5 examples
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    times: Mapped[int] = mapped_column(Integer, default=1)  # how often it came (back)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(500))


class WanSpan(Base):
    """A period of a WAN link (plugin wan): "active" while it carried the internet traffic, "down" while it was out."""

    __tablename__ = "wan_spans"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))  # active | down
    interface: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(64))  # the link's name at that time
    note: Mapped[str] = mapped_column(String(200), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)  # empty = now
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # last reading that confirmed it


class MitigationDay(Base):
    """Attacks and blocks of one local day, kept for good (ip_blocks only keeps 90 days): the all-time totals of the
    DDoS protection widget (plugin proxies, mitigation.py)."""

    __tablename__ = "mitigation_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    attacks: Mapped[int] = mapped_column(Integer, default=0)  # attacks detected on a proxy
    mitigated: Mapped[int] = mapped_column(Integer, default=0)  # of those, attacks where addresses were blocked
    blocked: Mapped[int] = mapped_column(Integer, default=0)  # addresses blocked (automatically or by an admin)
    countries: Mapped[dict] = mapped_column(JSON, default=dict)  # country code -> blocked addresses


# ------------------------------------------------------------------------------- IP Book (plugins/builtin/ipbook)


class IpbNetwork(Base):
    """A network in IP Book: added by an admin or learned from discovered addresses."""

    __tablename__ = "ipbook_networks"

    id: Mapped[int] = mapped_column(primary_key=True)
    cidr: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(128), default="")
    description: Mapped[str | None] = mapped_column(Text)
    icon: Mapped[str | None] = mapped_column(String(32))
    vlan: Mapped[str | None] = mapped_column(String(32))
    gateway: Mapped[str | None] = mapped_column(String(64))
    dns: Mapped[str | None] = mapped_column(String(255))
    alert_when_down: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(8), default="manual")  # learned | manual
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)  # a learned network the admin removed
    created_at: Mapped[datetime] = utcnow_col()
    updated_at: Mapped[datetime] = utcnow_col()


class IpbBook(Base):
    """A book: an IP book (one network, a row per address) or a service book (a list of services)."""

    __tablename__ = "ipbook_books"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))  # ip | service
    title: Mapped[str] = mapped_column(String(128))
    heading: Mapped[str | None] = mapped_column(String(255))  # banner over an IP book, e.g. "RANGE IP Example"
    description: Mapped[str | None] = mapped_column(Text)
    icon: Mapped[str | None] = mapped_column(String(32))
    cidr: Mapped[str | None] = mapped_column(String(64))  # IP books only
    vlan: Mapped[str | None] = mapped_column(String(32))
    gateway: Mapped[str | None] = mapped_column(String(64))
    dns: Mapped[str | None] = mapped_column(String(255))
    alert_when_down: Mapped[bool] = mapped_column(Boolean, default=False)
    scan: Mapped[bool] = mapped_column(Boolean, default=True)  # ping every address, not only the used ones
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = utcnow_col()


class IpbAddress(Base):
    """One address of an IP book that has something on it (the others are shown as available, not stored)."""

    __tablename__ = "ipbook_addresses"
    __table_args__ = (UniqueConstraint("book_id", "ip"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("ipbook_books.id", ondelete="CASCADE"), index=True)
    ip: Mapped[str] = mapped_column(String(64))
    values: Mapped[dict] = mapped_column(JSON, default=dict)
    learned: Mapped[dict] = mapped_column(JSON, default=dict)
    manual_keys: Mapped[list] = mapped_column(JSON, default=list)
    reserved: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_when_down: Mapped[bool | None] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(8), default="manual")  # learned | manual
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = utcnow_col()  # "Last Change"
    updated_by: Mapped[str | None] = mapped_column(String(64))


class IpbColumn(Base):
    """A column of a book kind (service or ip): built-in (seeded, can't be deleted) or added by an admin."""

    __tablename__ = "ipbook_columns"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(16))
    icon: Mapped[str | None] = mapped_column(String(32))
    options: Mapped[list | None] = mapped_column(JSON)
    position: Mapped[int] = mapped_column(Integer, default=0)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    kind: Mapped[str] = mapped_column(String(8), default="service", server_default="service")  # service | ip


class IpbRow(Base):
    """One service/host in IP Book. Secret column values live only in secrets_enc (Fernet), never in values."""

    __tablename__ = "ipbook_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int | None] = mapped_column(ForeignKey("ipbook_books.id", ondelete="CASCADE"), index=True)
    values: Mapped[dict] = mapped_column(JSON, default=dict)
    secrets_enc: Mapped[str | None] = mapped_column(Text)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_when_down: Mapped[bool | None] = mapped_column(Boolean)  # None = as its networks say
    source: Mapped[str] = mapped_column(String(8), default="manual")  # learned | manual | imported
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"), index=True)
    runs_on_id: Mapped[int | None] = mapped_column(ForeignKey("ipbook_rows.id", ondelete="SET NULL"))
    learned: Mapped[dict] = mapped_column(JSON, default=dict)
    manual_keys: Mapped[list] = mapped_column(JSON, default=list)
    conflicts: Mapped[dict] = mapped_column(JSON, default=dict)
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = utcnow_col()
    updated_at: Mapped[datetime] = utcnow_col()
    updated_by: Mapped[str | None] = mapped_column(String(64))


class IpbReveal(Base):
    """Audit: an admin revealed or copied one secret of one row."""

    __tablename__ = "ipbook_reveals"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64))
    row_id: Mapped[int] = mapped_column(Integer, index=True)
    column: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(8))  # reveal | copy
    time: Mapped[datetime] = utcnow_col()


# --------------------------------------------------------------------------- topology (plugins/builtin/topology)

class TopoNode(Base):
    """A node's place on a topology view, a device an admin hid, or a node an admin drew (key "custom:<n>").

    ``view`` is "main" or "host:<device id>" (a Proxmox host's guests). ``key`` is "dev:<id>", "net:<cidr>" or
    "custom:<n>"."""

    __tablename__ = "topo_nodes"
    __table_args__ = (UniqueConstraint("view", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    view: Mapped[str] = mapped_column(String(32), default="main")
    key: Mapped[str] = mapped_column(String(64))
    x: Mapped[float | None] = mapped_column(Float)
    y: Mapped[float | None] = mapped_column(Float)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    label: Mapped[str | None] = mapped_column(String(64))
    icon: Mapped[str | None] = mapped_column(String(16))  # override of the automatic icon
    updated_by: Mapped[str | None] = mapped_column(String(64))


class TopoLink(Base):
    """A link an admin drew (source "manual"), or an automatic one an admin deleted (hidden, so it stays deleted)."""

    __tablename__ = "topo_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    view: Mapped[str] = mapped_column(String(32), default="main")
    key: Mapped[str] = mapped_column(String(160), index=True)
    a: Mapped[str] = mapped_column(String(64))
    a_port: Mapped[str | None] = mapped_column(String(128))
    b: Mapped[str] = mapped_column(String(64))
    b_port: Mapped[str | None] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(16), default="manual")
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    label: Mapped[str | None] = mapped_column(String(64))
    # how the cable looks; empty = worked out from the ports. A row with source "auto" that isn't hidden only holds these
    media: Mapped[str | None] = mapped_column(String(12))  # copper | fiber | dac | wireless
    shape: Mapped[str | None] = mapped_column(String(12))  # straight | curved | step
    speed: Mapped[int | None] = mapped_column(BigInteger)  # bit/s of one cable
    members: Mapped[int | None] = mapped_column(Integer)  # cables in the bond
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = utcnow_col()


class TopoMeta(Base):
    """What admins wrote on a topology node, the same in every view: apps it runs, and interface addresses."""

    __tablename__ = "topo_meta"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)  # the node's key, e.g. "dev:12"
    apps: Mapped[list] = mapped_column(JSON, default=list)  # [{name, logo}]
    ifaces: Mapped[list] = mapped_column(JSON, default=list)  # [{port, name, vlan, ip, note}]
