"""Backups plugin: job coverage, newest backup and copies, states, which guests alert, and the API read."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from netsync.models import State
from netsync.plugins.builtin.backups import _validate, logic, service

H = 3600
NOW = 1_800_000_000


def guest(vmid, node="pve1", status="running", **kw):
    return {"vmid": vmid, "name": f"ct{vmid}.example.net", "type": "lxc", "node": node, "status": status,
            "template": 0, **kw}


def job(vmid=None, node="pve1", storage="bk1", **kw):
    return {"id": f"backup-{vmid}", "enabled": 1, "node": node, "storage": storage, "schedule": "1:30",
            "vmid": vmid, **kw}


def file(vmid, storage, hours_ago, size=420_000_000, **kw):
    return {"vmid": vmid, "volid": f"{storage}:backup/vzdump-lxc-{vmid}-{hours_ago}.tar.zst",
            "ctime": NOW - hours_ago * H, "size": size, "content": "backup", **kw}


CFG = {"warn_hours": 26, "crit_hours": 50}


def one(guests, jobs, files, cfg=CFG):
    rows = logic.summarize(guests, jobs, files, cfg, NOW)
    assert len(rows) == 1
    return rows[0]


def test_parse_ids():
    assert logic.parse_ids("101,102 103") == {101, 102, 103}
    assert logic.parse_ids("900-902; 5") == {900, 901, 902, 5}
    assert logic.parse_ids(None) == set() and logic.parse_ids(7) == {7}
    assert logic.parse_ids("abc, 1-0") == set()


def test_job_covers_by_list_all_pool_and_node():
    g = guest(101)
    assert logic.covers(job("101,102"), g)
    assert not logic.covers(job("102"), g)
    assert not logic.covers(job("101", node="pve2"), g)  # job runs only on pve2
    assert logic.covers(job(None, node=None, all=1, exclude="5"), g)
    assert not logic.covers(job(None, node=None, all=1, exclude="100-101"), g)
    assert logic.covers(job(None, pool="infra"), {**g, "pool": "infra"})
    assert not logic.covers(job("101", enabled=0), g)


def test_recent_backup_is_ok_with_its_copy():
    r = one([guest(101)], [job("101")], [file(101, "bk1", 5), file(101, "bk1", 29), file(101, "copy1", 4)])
    # the copy is newer here, still one backup counted on the job's storage as well
    assert r["state"] == State.OK and r["watched"]
    assert r["output"].startswith("Newest backup 4 h ago on copy1")
    assert "3 kept" in r["output"]
    assert [x["storage"] for x in r["locations"]] == ["copy1", "bk1"]
    assert r["age_h"] == 4


def test_copy_named_when_job_storage_is_newest():
    r = one([guest(101)], [job("101")], [file(101, "bk1", 5), file(101, "copy1", 20)])
    assert r["state"] == State.OK
    assert "copy 20 h ago on copy1" in r["output"]


def test_late_backup_warns_then_crit():
    assert one([guest(101)], [job("101")], [file(101, "bk1", 30)])["state"] == State.WARN
    r = one([guest(101)], [job("101")], [file(101, "bk1", 72)])
    assert r["state"] == State.CRIT and "Backup late" in r["output"] and "3 days" in r["output"]


def test_no_job_and_no_backup_is_critical():
    r = one([guest(101)], [job("102")], [])
    assert r["state"] == State.CRIT and r["output"] == "No backup job and no backup" and r["age_h"] is None


def test_job_without_any_backup_yet():
    r = one([guest(101)], [job("101", storage="pbs1")], [])
    assert r["state"] == State.CRIT and "No backup yet (job on pbs1)" == r["output"]


def test_old_backups_but_no_job_warns():
    r = one([guest(101)], [], [file(101, "bk1", 3)])
    assert r["state"] == State.WARN and r["output"].startswith("Not in any backup job")


def test_job_on_other_node_does_not_count():
    r = one([guest(101, node="pve2")], [job("101", node="pve1")], [file(101, "bk1", 3)])
    assert r["state"] == State.WARN and r["jobs"] == []


def test_failed_verification_warns():
    r = one([guest(101)], [job("101", storage="pbs1")], [file(101, "pbs1", 1, verification={"state": "failed"})])
    assert r["state"] == State.WARN and "Verification" in r["output"]


def test_templates_left_out_and_unwatched_guests():
    cfg = {**CFG, "skip_vmids": "100", "alert_below_vmid": 3000}
    rows = logic.summarize([guest(100), guest(200, template=1), guest(3001), guest(102, status="stopped"),
                            guest(103)], [job("103")], [file(103, "bk1", 1)], cfg, NOW)
    by = {r["vmid"]: r for r in rows}
    assert 200 not in by
    assert by[100]["state"] is None and not by[100]["watched"] and by[100]["reason"] == "skip"
    assert by[3001]["state"] == State.CRIT and not by[3001]["watched"] and by[3001]["reason"] == "vmid"
    assert not by[102]["watched"] and by[102]["reason"] == "stopped"
    assert by[103]["watched"] and by[103]["state"] == State.OK
    by = {r["vmid"]: r for r in logic.summarize([guest(102, status="stopped")], [], [], {"alert_stopped": True}, NOW)}
    assert by[102]["watched"]


def test_human_size_and_age():
    assert logic.human_size(420_000_000) == "400.5 MB" and logic.human_size(12_176_247_923) == "11.3 GB"
    assert logic.human_age(30 * 60) == "30 min" and logic.human_age(5 * H) == "5 h"
    assert logic.human_age(72 * H) == "3 days"


def test_settings_validation():
    _validate({"url": "https://pve1.example.net:8006", "token_id": "netsync@pve!read", "warn_hours": 26,
               "crit_hours": 50, "skip_vmids": "100, 900-999"})
    with pytest.raises(ValueError):
        _validate({"token_id": "netsync"})
    with pytest.raises(ValueError):
        _validate({"warn_hours": 30, "crit_hours": 10})
    with pytest.raises(ValueError):
        _validate({"skip_vmids": "abc"})


def dev(id, hostname, hypervisor_id=None, guest_id=None):
    return SimpleNamespace(id=id, hostname=hostname, sys_name=None, hypervisor_id=hypervisor_id, guest_id=guest_id)


def test_match_devices_by_host_and_vmid_then_by_name():
    hosts = [dev(1, "pve1.example.net"), dev(2, "pve2")]
    devices = [dev(10, "ct101.example.net", 1, 101), dev(11, "web.example.net"), dev(12, "other")]
    rows = [{"vmid": 101, "name": "anything", "node": "pve1"}, {"vmid": 102, "name": "web.example.net", "node": "pve2"},
            {"vmid": 103, "name": "nobody", "node": "pve9"}]
    service.match_devices(rows, hosts, devices)
    assert (rows[0]["host_id"], rows[0]["device_id"]) == (1, 10)
    assert (rows[1]["host_id"], rows[1]["device_id"]) == (2, 11)
    assert (rows[2]["host_id"], rows[2]["device_id"]) == (None, None)
    assert service.service_name(rows[0]) == "Backup" and service.service_name(rows[2]) == "Backup nobody"


def api(routes, seen=None):
    def handler(request: httpx.Request):
        if seen is not None:
            seen.append(request)
        path = request.url.path.removeprefix("/api2/json")
        if path not in routes:
            return httpx.Response(404)
        v = routes[path]
        return v if isinstance(v, httpx.Response) else httpx.Response(200, json={"data": v})
    return httpx.MockTransport(handler)


CLUSTER = {
    "/cluster/resources": [guest(101), guest(201, node="pve2")],
    "/cluster/backup": [job("101")],
    "/nodes": [{"node": "pve1", "status": "online"}, {"node": "pve2", "status": "online"},
               {"node": "pve3", "status": "offline"}],
    "/nodes/pve1/storage": [{"storage": "bk1", "active": 1, "shared": 0}, {"storage": "nfs", "active": 1, "shared": 1},
                            {"storage": "off", "active": 0, "shared": 0}],
    "/nodes/pve2/storage": [{"storage": "nfs", "active": 1, "shared": 1}, {"storage": "broken", "active": 1}],
    "/nodes/pve1/storage/bk1/content": [file(101, "bk1", 2)],
    "/nodes/pve1/storage/nfs/content": [file(201, "nfs", 3)],
    "/nodes/pve2/storage/broken/content": httpx.Response(500),
}
CONN = {"url": "https://pve1.example.net:8006/", "token_id": "netsync@pve!read", "token_secret": "s3cr3t-uuid"}


def test_read_cluster_reads_each_shared_storage_once_and_skips_bad_ones():
    seen = []
    data = asyncio.run(service.read_cluster(CONN, transport=api(CLUSTER, seen)))
    assert len(data["files"]) == 2 and data["errors"] == ["broken: HTTP 500 on /nodes/pve2/storage/broken/content"]
    paths = [r.url.path for r in seen]
    assert paths.count("/api2/json/nodes/pve1/storage/nfs/content") == 1
    assert not any("pve2/storage/nfs" in p or "/off/" in p or "pve3" in p for p in paths)
    assert seen[0].headers["Authorization"] == "PVEAPIToken=netsync@pve!read=s3cr3t-uuid"


def test_read_cluster_errors_never_carry_the_token():
    with pytest.raises(service.ReadError, match="401"):
        asyncio.run(service.read_cluster(CONN, transport=api({"/cluster/resources": httpx.Response(401)})))
    with pytest.raises(service.ReadError, match="403 on /cluster/resources"):
        asyncio.run(service.read_cluster(CONN, transport=api({"/cluster/resources": httpx.Response(403)})))
    with pytest.raises(service.ReadError, match="not set up"):
        asyncio.run(service.read_cluster({"url": "https://x"}))
    assert service.scrub("bad s3cr3t-uuid here", "s3cr3t-uuid") == "bad *** here"
