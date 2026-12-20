from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class GroupOut(ORM):
    id: int
    name: str
    description: str | None = None
    terminal_access: str = "none"
    home_dashboard_id: int | None = None
    report_monthly: bool = False
    report_to: str | None = None


class DeviceIn(BaseModel):
    hostname: str
    ip: str | None = None
    snmp_version: str = Field("2c", pattern="^(1|2c|3)$")
    snmp_port: int = 161
    snmp_community: str | None = "public"
    snmp_v3: dict[str, Any] | None = None
    device_type: str | None = None
    node_id: int | None = None
    group_ids: list[int] = []


class DeviceUpdate(BaseModel):
    ip: str | None = None
    snmp_version: str | None = Field(None, pattern="^(1|2c|3)$")
    snmp_port: int | None = None
    snmp_community: str | None = None
    snmp_v3: dict[str, Any] | None = None
    device_type: str | None = None
    node_id: int | None = None
    disabled: bool | None = None
    group_ids: list[int] | None = None
    site_id: int | None = None
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    # main application: "di:<slug>" (Dashboard Icons) or an https:// image URL; "" or null clears it
    app_logo: str | None = Field(None, max_length=600)
    app_name: str | None = Field(None, max_length=64)
    app_url: str | None = Field(None, max_length=512)  # http:// or https://; "" clears
    app_port: int | None = Field(None, ge=1, le=65535)
    # SNMP location / contact kept in NETsync (shown instead of the agent's); "" clears and SNMP's comes back
    location: str | None = Field(None, max_length=255)
    contact: str | None = Field(None, max_length=255)
    # Proxmox host: hypervisor_auto=true goes back to automatic detection; hypervisor_id (or null) sets it by hand
    hypervisor_id: int | None = None
    hypervisor_auto: bool | None = None

    @field_validator("app_url")
    @classmethod
    def _app_url(cls, v: str | None) -> str | None:
        if not v or not v.strip():
            return None
        from urllib.parse import urlsplit

        v = v.strip()
        u = urlsplit(v)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password \
                or any(c.isspace() or c in "\"'<>`" for c in v):
            raise ValueError("the application URL must be an http:// or https:// address")
        return v

    @field_validator("location", "contact")
    @classmethod
    def _text(cls, v: str | None) -> str | None:
        return " ".join(v.split()) or None if v else None

    @field_validator("app_logo")
    @classmethod
    def _app_logo(cls, v: str | None) -> str | None:
        from netsync.api.dashboards import validate_logo

        return validate_logo(v) if v and v.strip() else None

    @field_validator("app_name")
    @classmethod
    def _app_name(cls, v: str | None) -> str | None:
        return " ".join(v.split()) or None if v else None


class DeviceOut(ORM):
    """SNMP credentials are write-only and never returned."""

    id: int
    hostname: str
    ip: str | None
    node_id: int | None
    snmp_version: str
    snmp_port: int
    sys_name: str | None
    sys_descr: str | None
    sys_object_id: str | None
    sys_location: str | None
    sys_contact: str | None
    uptime: int | None
    vendor: str | None
    os: str | None
    hardware: str | None
    version: str | None
    serial: str | None
    device_type: str | None
    virtualization: str | None = None
    kernel: str | None = None
    app_logo: str | None = None
    app_name: str | None = None
    app_url: str | None = None
    app_port: int | None = None
    location_manual: str | None = None
    contact_manual: str | None = None
    hypervisor_id: int | None = None
    guest_id: int | None = None
    hypervisor_source: str | None = None
    site_id: int | None = None
    lat: float | None = None
    lon: float | None = None
    ip_addresses: list[str] = []
    status: int
    status_reason: str | None
    disabled: bool
    last_polled: datetime | None
    last_discovered: datetime | None
    poll_duration: float | None
    groups: list[GroupOut] = []

    @model_validator(mode="after")
    def ignored_has_no_state(self):
        """An ignored device isn't checked: its last state would show it as down forever."""
        if self.disabled:
            self.status, self.status_reason = 3, "Ignored: not monitored"
        return self


class DeviceSummary(DeviceOut):
    services_ok: int = 0
    services_warn: int = 0
    services_crit: int = 0
    services_unknown: int = 0
    ports: int = 0


class ComponentOut(ORM):
    id: int
    kind: str
    index: str
    module: str
    name: str
    descr: str | None
    attrs: dict[str, Any]
    values: dict[str, Any]
    enabled: bool


class ServiceOut(ORM):
    id: int
    device_id: int
    component_id: int | None
    check: str
    name: str
    state: int
    output: str | None
    perf: dict[str, Any]
    last_check: datetime | None
    last_change: datetime | None
    acknowledged: bool
    ack_comment: str | None
    ack_by: str | None


class ProblemOut(ServiceOut):
    hostname: str = ""
    resolved: bool = False
    problem_state: int = 0  # state of the latest problem event (what a resolved row was)
    problem_since: datetime | None = None
    resolved_at: datetime | None = None
    duration: float | None = None  # seconds the problem has been / was active
    event: dict[str, Any] | None = None  # latest problem event with the episode comment thread
    ai_status: str | None = None  # pending / running AI analysis


class AckIn(BaseModel):
    comment: str = ""


class DowntimeIn(BaseModel):
    device_id: int
    service_id: int | None = None
    start: datetime
    end: datetime
    comment: str | None = None


class DowntimeOut(ORM):
    id: int
    device_id: int
    service_id: int | None
    start: datetime
    end: datetime
    comment: str | None
    author: str | None


class RuleIn(BaseModel):
    name: str
    check: str
    device_group_id: int | None = None
    device_id: int | None = None
    item_regex: str | None = None
    warn: float | None = None
    crit: float | None = None
    direction: str = Field("above", pattern="^(above|below)$")
    params: dict[str, Any] = {}
    confirm_checks: int | None = Field(None, ge=1, le=10)  # None = Settings -> Alerting
    priority: int = 100
    enabled: bool = True


class RuleOut(RuleIn, ORM):
    id: int


class NotificationRuleIn(BaseModel):
    name: str
    channel: str
    config: dict[str, Any] = {}
    min_state: int = 2
    notify_recovery: bool = True
    device_group_id: int | None = None
    enabled: bool = True
    problem_types: list[str] | None = None  # empty = every problem type


class NotificationRuleOut(NotificationRuleIn, ORM):
    id: int
    secrets_set: list[str] = []  # secret fields that have a saved value (values are never sent back)
    sent_alert: int = 0
    sent_recovery: int = 0
    sent_failed: int = 0
    last_sent_at: datetime | None = None
    last_error: str | None = None


class UserIn(BaseModel):
    username: str
    password: str = Field(min_length=8)
    email: str | None = None
    role: str = Field("viewer", pattern="^(admin|operator|viewer)$")
    group_ids: list[int] = []
    customer: bool = False
    home_dashboard_id: int | None = None


class UserUpdate(BaseModel):
    password: str | None = Field(None, min_length=8)
    email: str | None = None
    role: str | None = Field(None, pattern="^(admin|operator|viewer)$")
    is_active: bool | None = None
    group_ids: list[int] | None = None
    customer: bool | None = None
    home_dashboard_id: int | None = None
    reset_2fa: bool | None = None  # admin turns off a user's two-factor login (lost phone)


class UserOut(ORM):
    id: int
    username: str
    email: str | None
    role: str
    is_active: bool
    customer: bool = False
    home_dashboard_id: int | None = None
    totp_enabled: bool = False
    groups: list[GroupOut] = []


class GroupIn(BaseModel):
    name: str
    description: str | None = None
    terminal_access: str = Field("none", pattern="^(none|read|write|full)$")


class GroupUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=64)
    description: str | None = None
    terminal_access: str | None = Field(None, pattern="^(none|read|write|full)$")
    home_dashboard_id: int | None = None  # sent as null: no assigned Home
    report_monthly: bool | None = None
    report_to: str | None = Field(None, max_length=2000)


class SyslogOut(ORM):
    id: int
    time: datetime
    device_id: int | None
    source_ip: str
    facility: int
    severity: int
    hostname: str | None
    program: str | None
    device_name: str | None = None  # its name in NETsync
    message: str
    ai: dict | None = None
