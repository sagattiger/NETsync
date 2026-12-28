"""SNMPv2-MIB system group: identity, OS detection, uptime / reboot check."""

import asyncio
import ipaddress
import re
import socket
import time
from datetime import timedelta

from netsync.models import State
from netsync.plugins.base import CheckResult, DeviceContext, MetricSample, Module, PollResult
from netsync.snmp import linux
from netsync.snmp.client import SnmpError, SnmpTimeout, text
from netsync.snmp.profiles import detect

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"  # of the SNMP service on Linux: starts over when only the service restarts
HR_UPTIME = "1.3.6.1.2.1.25.1.1.0"  # HOST-RESOURCES hrSystemUptime: of the device itself
UPTIME_WRAP = 2**32 // 100  # both count hundredths in 32 bits and start over after 497 days
WRAP_MARGIN = 3600
REBOOT_WARN = 1200  # seconds a restart stays a warning
SYS_CONTACT = "1.3.6.1.2.1.1.4.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_LOCATION = "1.3.6.1.2.1.1.6.0"
ENT_SERIAL = "1.3.6.1.2.1.47.1.1.1.1.11.1"
ENT_MODEL = "1.3.6.1.2.1.47.1.1.1.1.13.1"


IP_AD_ENT_ADDR = "1.3.6.1.2.1.4.20.1.1"  # IP-MIB ipAddrTable
IP_AD_ENT_IF_INDEX = "1.3.6.1.2.1.4.20.1.2"
IF_PHYS_ADDRESS = "1.3.6.1.2.1.2.2.1.6"


def mac_hex(value) -> str:
    return value.hex() if isinstance(value, (bytes, bytearray)) else str(value or "")


async def addressed_macs(snmp) -> list[str]:
    """MACs of the interfaces that hold an IPv4 address (loopback has none and drops out)."""
    try:
        if_of_ip = await snmp.walk(IP_AD_ENT_IF_INDEX)
        macs = await snmp.walk(IF_PHYS_ADDRESS)
    except Exception:
        return []
    return [mac_hex(macs.get(str(i))) for ip, i in if_of_ip.items() if not str(ip).startswith("127.")]


async def device_addresses(ctx: DeviceContext) -> list[str]:
    """All IPv4 addresses of the device: its IP-MIB address table plus the address we poll.

    Syslog and traps are sent from whichever interface faces the receiver, which is often
    not the address the device is monitored on."""
    addrs: set[str] = set()
    try:
        for value in (await ctx.snmp.walk(IP_AD_ENT_ADDR)).values():
            if isinstance(value, str):
                addrs.add(value)
    except Exception:
        pass
    host = ctx.snmp.host
    try:
        ipaddress.ip_address(host)
        addrs.add(host)
    except ValueError:
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, None, family=socket.AF_INET)
            addrs.update(i[4][0] for i in infos)
        except OSError:
            pass
    return sorted(a for a in addrs if not a.startswith(("127.", "0.")))


KERNEL = re.compile(r"^Linux \S+ (\S+)")


async def refine_linux(ctx: DeviceContext) -> None:
    """Distribution, Proxmox host vs LXC container, and VM detection from installed packages.

    The kernel in sysDescr is not enough: LXC containers report the Proxmox host's kernel."""
    d = ctx.device
    if m := KERNEL.match(d.sys_descr or ""):
        d.kernel = m.group(1)
    try:
        packages = [text(v) for v in (await ctx.snmp.walk(linux.HR_SW_INSTALLED_NAME)).values()]
        cpus = [text(v) for v in (await ctx.snmp.walk(linux.HR_DEVICE_DESCR)).values()]
    except Exception:
        return
    info = linux.detect(packages, d.sys_descr or "", cpus, await addressed_macs(ctx.snmp))
    if info is None:
        return
    d.os, d.vendor, d.version, d.virtualization = info.os, info.vendor, info.version, info.virtualization
    d.device_type = "container" if info.virtualization == "lxc" else "server"
    if info.hardware:
        d.hardware = info.hardware


def fmt_uptime(seconds: int) -> str:
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    return f"{d}d {h}h {m}m"


class SystemModule(Module):
    name = "system"
    order = 0

    async def discover(self, ctx: DeviceContext):
        d = ctx.device
        r = await ctx.snmp.get(SYS_DESCR, SYS_OBJECT_ID, SYS_CONTACT, SYS_NAME, SYS_LOCATION)
        d.sys_descr = text(r.get(SYS_DESCR))
        d.sys_object_id = r.get(SYS_OBJECT_ID)
        d.sys_contact = getattr(d, "contact_manual", None) or text(r.get(SYS_CONTACT))  # typed in NETsync wins
        d.sys_name = text(r.get(SYS_NAME))
        d.sys_location = getattr(d, "location_manual", None) or text(r.get(SYS_LOCATION))

        profile, version = detect(d.sys_object_id or "", d.sys_descr or "")
        if profile:
            d.os, d.vendor, d.device_type = profile.os, profile.vendor, profile.device_type
            d.version = version
        else:
            d.os, d.vendor, d.device_type = "generic", None, d.device_type or "network"

        try:
            ent = await ctx.snmp.get(ENT_SERIAL, ENT_MODEL)
            d.serial = text(ent.get(ENT_SERIAL)) or d.serial
            d.hardware = text(ent.get(ENT_MODEL)) or d.hardware
        except Exception:
            pass

        if profile:
            if profile.hardware_regex and (m := re.search(profile.hardware_regex, d.sys_descr or "")):
                d.hardware = m.group(1).strip()
            vendor_oids = {k: o for k, o in (("version", profile.version_oid), ("serial", profile.serial_oid),
                                             ("hardware", profile.hardware_oid)) if o}
            if vendor_oids:
                try:
                    r = await ctx.snmp.get(*vendor_oids.values())
                    for field, oid in vendor_oids.items():
                        if value := text(r.get(oid)):
                            setattr(d, field, value)
                except Exception:
                    pass

        if d.os in ("linux", "proxmox", "generic") or (d.sys_descr or "").startswith("Linux"):
            await refine_linux(ctx)

        d.ip_addresses = await device_addresses(ctx)
        return []

    async def poll(self, ctx: DeviceContext):
        # Raises SnmpTimeout when the device is unreachable -> poller marks it down.
        started = time.monotonic()
        try:
            r = await ctx.snmp.get(SYS_UPTIME, HR_UPTIME)
        except SnmpTimeout:
            raise
        except SnmpError:  # SNMP v1 refuses the whole request when one value is missing
            r = await ctx.snmp.get(SYS_UPTIME)
        response_ms = (time.monotonic() - started) * 1000
        ticks = r.get(HR_UPTIME) or r.get(SYS_UPTIME) or 0
        uptime = int(ticks) // 100
        previous = ctx.device.uptime
        ctx.device.uptime = uptime

        # Stays a warning for a few polls: one alone never lasts long enough for an alert. A guest that came back with
        # its host is not news, and where the health script runs, "Last restart" tells the cause.
        created = getattr(ctx.device, "created_at", None)
        known = created is not None and created < ctx.now - timedelta(seconds=uptime)
        rebooted = (previous is not None and uptime < previous < UPTIME_WRAP - WRAP_MARGIN) or (
            known and previous is not None and uptime < REBOOT_WARN and previous < UPTIME_WRAP - WRAP_MARGIN)
        quiet = getattr(ctx, "restarted_with_host", False) or bool(ctx.components("health"))
        return PollResult(
            metrics=[MetricSample("uptime", uptime), MetricSample("snmp_response_ms", response_ms)],
            checks=[
                CheckResult(
                    check="uptime",
                    name="Uptime",
                    state=State.WARN if rebooted and not quiet else State.OK,
                    output=("Device rebooted, " if rebooted else "") + f"up {fmt_uptime(uptime)}",
                    value=uptime,
                    unit="s",
                )
            ],
        )
