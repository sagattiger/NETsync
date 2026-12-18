"""Topology: SNMP neighbour tables -> links (no LLDP needed), and the live numbers of a link."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from netsync.plugins.builtin.topology import api, logic, neighbors

M = {  # port MACs
    "r1": b"\x00\x0c\x29\x00\x00\x01", "sw": b"\x00\x0c\x29\x00\x00\x02", "srv": b"\x00\x0c\x29\x00\x00\x03",
    "r2": b"\x00\x0c\x29\x00\x00\x04",
}


def mac(k):
    return ":".join(f"{b:02x}" for b in M[k])


def idx(k):
    return ".".join(str(b) for b in M[k])


# ------------------------------------------------------------------ parsers


def test_mikrotik_neighbours():
    rows = {"1": {"ip": "10.0.0.2", "mac": M["sw"], "name": b"sw-core", "platform": b"MikroTik", "if": 3},
            "2": {"ip": "0.0.0.0", "mac": b"", "name": b""}}
    out = neighbors.parse_mndp(rows)
    assert out[0] == {"if": "3", "ip": "10.0.0.2", "mac": mac("sw"), "name": "sw-core", "platform": "MikroTik",
                      "version": None}
    assert out[1]["ip"] == "0.0.0.0" and out[1]["mac"] is None


def test_lldp_with_management_address_and_local_port():
    rows = {"0.5.1": {"chassis": M["sw"], "port_id": b"ether7", "port_desc": b"uplink", "name": b"sw-core"}}
    man = {"0.5.1.1.4.10.0.0.2": 2}
    loc = {"5": {"port_id": b"Gi0/5"}}
    [n] = neighbors.parse_lldp(rows, man, loc)
    assert n == {"if": "5", "local": "Gi0/5", "name": "sw-core", "port_id": "ether7", "port_desc": "uplink",
                 "chassis": mac("sw"), "ip": "10.0.0.2"}
    ports = [SimpleNamespace(index="10105", name="Gi0/5", attrs={})]
    assert neighbors.local_port(ports, "5", "Gi0/5") == "10105"
    assert neighbors.local_port(ports, "10105", None) == "10105"


def test_cdp():
    [n] = neighbors.parse_cdp({"12.1": {"address": b"\x0a\x00\x00\x09", "name": b"r2.example.net", "port": b"Gi0/1"}})
    assert n["if"] == "12" and n["ip"] == "10.0.0.9" and n["port"] == "Gi0/1"


def test_arp_skips_invalid_and_uses_newer_table_when_needed():
    media = {"2.10.0.0.3": {"mac": M["srv"], "type": 3}, "2.10.0.0.7": {"mac": M["r2"], "type": 2}}
    assert neighbors.parse_arp(media, {}) == [{"if": "2", "ip": "10.0.0.3", "mac": mac("srv")}]
    phys = {"4.1.4.10.1.1.5": {"mac": M["r2"], "type": 3}}
    assert neighbors.parse_arp({}, phys) == [{"if": "4", "ip": "10.1.1.5", "mac": mac("r2")}]


def test_fdb_maps_bridge_ports_and_skips_own_macs():
    fdb = {idx("srv"): {"port": 1, "status": 3}, idx("sw"): {"port": 2, "status": 4}}
    qfdb = {f"10.{idx('r1')}": {"port": 2, "status": 3}, f"20.{idx('srv')}": {"port": 1, "status": 3}}
    assert neighbors.parse_fdb(fdb, qfdb, {"1": 101, "2": 102}) == {"101": [mac("srv")], "102": [mac("r1")]}


# ------------------------------------------------------------------ build

DEVICES = [
    {"id": 1, "hostname": "r1", "sys_name": "r1", "ip": "10.0.0.1", "ip_addresses": []},
    {"id": 2, "hostname": "sw-core.example.net", "sys_name": "sw-core", "ip": "10.0.0.2", "ip_addresses": []},
    {"id": 3, "hostname": "srv", "sys_name": None, "ip": "10.0.0.3", "ip_addresses": []},
    {"id": 4, "hostname": "r2", "sys_name": "r2", "ip": "10.9.9.2", "ip_addresses": []},
]
PORTS = {
    1: [{"index": "1", "name": "ether1", "mac": mac("r1"), "ipv4": ["10.0.0.1/24"]},
        {"index": "2", "name": "ether2", "mac": "00:0c:29:00:01:01", "ipv4": ["100.64.0.1/30"]}],
    2: [{"index": "7", "name": "ether7", "mac": mac("sw"), "ipv4": ["10.0.0.2/24"]},
        {"index": "8", "name": "ether8", "mac": "00:0c:29:00:02:08", "ipv4": []}],
    3: [{"index": "2", "name": "eth0", "mac": mac("srv"), "ipv4": ["10.0.0.3/24"]}],
    4: [{"index": "1", "name": "ether1", "mac": mac("r2"), "ipv4": ["100.64.0.2/30"]}],
}


def by_pair(links):
    return {(x["a"], x["b"]): x for x in links}


def test_mikrotik_neighbour_gives_a_physical_link_with_both_ports():
    obs = {1: {"mndp": [{"if": "1", "ip": "10.0.0.2", "mac": mac("sw"), "name": "sw-core"}]},
           2: {"mndp": [{"if": "7", "ip": "10.0.0.1", "mac": mac("r1"), "name": "r1"}]}}
    links = by_pair(logic.build(DEVICES, PORTS, obs)["links"])
    x = links[("dev:1", "dev:2")]
    assert (x["a_port"], x["b_port"], x["source"], x["layer"]) == ("1", "7", "mndp", "physical")


def test_point_to_point_subnet_is_a_logical_link():
    links = by_pair(logic.build(DEVICES, PORTS, {})["links"])
    x = links[("dev:1", "dev:4")]
    assert (x["a_port"], x["b_port"], x["source"], x["layer"]) == ("2", "1", "subnet", "logical")


def test_shared_lan_becomes_a_network_node():
    built = logic.build(DEVICES, PORTS, {})
    assert built["networks"] == [{"key": "net:10.0.0.0/24", "cidr": "10.0.0.0/24", "members": [1, 2, 3]}]
    pairs = by_pair(built["links"])
    assert pairs[("dev:3", "net:10.0.0.0/24")]["a_port"] == "2"


def test_arp_adds_a_device_without_a_prefix_to_the_lan():
    devices = DEVICES + [{"id": 5, "hostname": "printer", "sys_name": None, "ip": "10.0.0.50", "ip_addresses": []}]
    ports = {**PORTS, 5: [{"index": "1", "name": "eth0", "mac": "00:0c:29:00:05:01", "ipv4": []}]}
    obs = {1: {"arp": [{"if": "1", "ip": "10.0.0.50", "mac": "00:0c:29:00:05:01"}]}}
    built = logic.build(devices, ports, obs)
    assert built["networks"][0]["members"] == [1, 2, 3, 5]
    assert by_pair(built["links"])[("dev:5", "net:10.0.0.0/24")]["source"] == "arp"


def test_fdb_hangs_a_device_off_the_closest_switch_port():
    # the server's MAC is learned on the switch's edge port 8 (1 MAC) and on the router's port 1 (3 MACs)
    obs = {2: {"fdb": {"8": [mac("srv")], "7": [mac("r1")]}},
           1: {"fdb": {"1": [mac("srv"), mac("sw"), "00:0c:29:00:09:09"]}}}
    links = by_pair(logic.build(DEVICES, PORTS, obs)["links"])
    x = links[("dev:2", "dev:3")]
    assert (x["a_port"], x["b_port"], x["source"]) == ("8", "2", "fdb")
    assert links[("dev:1", "dev:2")]["source"] == "fdb"  # the router on the switch's port 7, and back
    assert links[("dev:1", "dev:2")]["a_port"] == "1" and links[("dev:1", "dev:2")]["b_port"] == "7"


def test_no_logical_link_on_top_of_a_physical_one():
    obs = {1: {"mndp": [{"if": "2", "ip": "100.64.0.2", "mac": mac("r2"), "name": "r2"}]}}
    links = [x for x in logic.build(DEVICES, PORTS, obs)["links"] if {x["a"], x["b"]} == {"dev:1", "dev:4"}]
    assert len(links) == 1 and links[0]["source"] == "mndp"


def test_ambiguous_names_and_macs_are_not_guessed():
    ix = logic.Index([{"id": 1, "hostname": "a.x", "ip": None}, {"id": 2, "hostname": "a.y", "ip": None}],
                     {1: [{"index": "1", "mac": "00:00:5e:00:01:01"}], 2: [{"index": "1", "mac": "00:00:5e:00:01:01"}]})
    assert ix.by_name("a") is None and ix.by_mac("00:00:5e:00:01:01") is None
    assert ix.by_name("a.x") == 1


def test_link_key_is_the_same_both_ways():
    assert logic.link_key("dev:1", "2", "dev:3", None) == logic.link_key("dev:3", None, "dev:1", "2")


def test_guest_links():
    assert [(x["a"], x["b"], x["layer"]) for x in logic.guest_links(7, [8, 9])] == [
        ("dev:7", "dev:8", "virtual"), ("dev:7", "dev:9", "virtual")]


@pytest.mark.parametrize("info,expected", [
    ({"virtualization": "lxc"}, "lxc"),
    ({"guests": 3}, "proxmox"),
    ({"device_type": "server", "os": "proxmox"}, "proxmox"),
    ({"device_type": "network", "os": "routeros"}, "router"),
    ({"device_type": "switch"}, "switch"),
    ({"device_type": "network", "sys_descr": "Huawei MA5800 GPON OLT"}, "olt"),
    ({"device_type": "firewall"}, "firewall"),
    ({"device_type": "server", "os": "ubuntu"}, "server"),
    ({}, "other"),
])
def test_node_type(info, expected):
    assert logic.node_type(info) == expected


# ------------------------------------------------------------------ API helpers


def test_traffic_from_either_end():
    ports = {"dev:1#2": {"name": "ether2", "out_bps": 8e6, "in_bps": 2e6, "speed": 1e9, "oper": 1},
             "dev:4#1": {"name": "ether1", "out_bps": 1.9e6, "in_bps": 7.9e6, "speed": 1e8, "oper": 1}}
    t = api.traffic({"a": "dev:1", "a_port": "2", "b": "dev:4", "b_port": "1"}, ports)
    assert (t["tx_bps"], t["rx_bps"], t["speed"], t["util"], t["up"]) == (8e6, 2e6, 1e8, 8.0, True)
    t = api.traffic({"a": "dev:9", "a_port": None, "b": "dev:4", "b_port": "1"}, ports)
    assert (t["tx_bps"], t["rx_bps"], t["a_port_name"], t["b_port_name"]) == (7.9e6, 1.9e6, None, "ether1")
    ports["dev:4#1"]["oper"] = 2
    assert api.traffic({"a": "dev:1", "a_port": "2", "b": "dev:4", "b_port": "1"}, ports)["up"] is False


def test_views_and_keys_are_checked():
    assert api.check_view("host:12") == "host:12"
    assert api.check_key("net:10.0.0.0/24") == "net:10.0.0.0/24"
    for bad in ("other", "host:x"):
        with pytest.raises(HTTPException):
            api.check_view(bad)
    with pytest.raises(HTTPException):
        api.check_key("dev:1;drop")


def test_a_vlan_port_gives_way_to_the_physical_port():
    # MikroTik reports its LLDP neighbour on a VLAN interface; the MAC table knows the cable's port
    ports = {1: [{"index": "4", "name": "ether4", "mac": "00:0c:29:00:00:a4", "ipv4": []},
                 {"index": "20", "name": "vlan100-srv", "type": 135, "mac": "00:0c:29:00:00:a4", "ipv4": []}],
             2: [{"index": "1", "name": "ether1", "mac": "00:0c:29:00:00:b1", "ipv4": []}]}
    devices = [{"id": 1, "hostname": "rou001", "ip": None}, {"id": 2, "hostname": "rou002", "ip": None}]
    obs = {1: {"lldp": [{"if": "20", "name": "rou002", "port_id": "ether1", "chassis": None, "ip": None}],
               "fdb": {"4": ["00:0c:29:00:00:b1"]}}}
    [x] = logic.build(devices, ports, obs)["links"]
    assert (x["a_port"], x["b_port"], x["source"]) == ("4", "1", "lldp")


def test_bridge_sharing_a_mac_with_one_nic_resolves_to_the_nic():
    ix = logic.Index([{"id": 1, "hostname": "pve", "ip": None}],
                     {1: [{"index": "2", "name": "eno1", "mac": "00:0c:29:00:00:c1"},
                          {"index": "9", "name": "vmbr0", "mac": "00:0c:29:00:00:c1"}]})
    assert ix.by_mac("00:0c:29:00:00:c1") == (1, "2")


def test_devices_behind_one_port_get_an_unmanaged_switch():
    devices = [{"id": i, "hostname": f"d{i}", "ip": None} for i in (1, 2, 3, 4)]
    ports = {i: [{"index": "1", "name": "eth0", "mac": f"00:0c:29:00:00:0{i}", "ipv4": []}] for i in (1, 2, 3, 4)}
    obs = {1: {"fdb": {"4": ["00:0c:29:00:00:02", "00:0c:29:00:00:03"], "5": ["00:0c:29:00:00:04"]}}}
    built = logic.build(devices, ports, obs)
    assert built["hubs"] == [{"key": "hub:1.4", "device": 1, "port": "4", "members": [2, 3]}]
    pairs = {(x["a"], x["b"]) for x in built["links"]}
    assert pairs == {("dev:1", "hub:1.4"), ("dev:2", "hub:1.4"), ("dev:3", "hub:1.4"), ("dev:1", "dev:4")}
    assert api.check_key("hub:1.4") == "hub:1.4"


def test_lldp_port_id_mac_shared_by_a_bridge_is_not_guessed():
    # rou001 sends its bridge MAC as LLDP port ID: ether1, the bridge and a VLAN all have it; the MAC table says ether4
    m = "00:0c:29:00:00:a1"
    ports = {1: [{"index": "1", "name": "ether1", "mac": m}, {"index": "4", "name": "ether4", "mac": "00:0c:29:00:00:a4"},
                 {"index": "30", "name": "bridge", "type": 209, "mac": m}, {"index": "20", "name": "vlan100", "type": 135, "mac": m}],
             2: [{"index": "1", "name": "ether1", "mac": "00:0c:29:00:00:b1"}]}
    devices = [{"id": 1, "hostname": "rou001", "ip": None}, {"id": 2, "hostname": "rou002", "ip": None}]
    obs = {1: {"lldp": [{"if": "20", "name": "rou002", "port_id": "ether1", "chassis": None, "ip": None}],
               "fdb": {"4": ["00:0c:29:00:00:b1"]}},
           2: {"lldp": [{"if": "1", "name": "rou001", "port_id": m, "chassis": m, "ip": None}]}}
    [x] = logic.build(devices, ports, obs)["links"]
    assert (x["a_port"], x["b_port"]) == ("4", "1")


def test_site_links_add_up_device_links_between_two_sites():
    nodes = [{"key": "dev:1", "hostname": "r1", "site_id": 2}, {"key": "dev:2", "hostname": "r2", "site_id": 1},
             {"key": "dev:3", "hostname": "sw", "site_id": 2}, {"key": "net:10.0.0.0/24", "site_id": None}]
    links = [
        {"a": "dev:1", "b": "dev:2", "a_port_name": "ether1", "b_port_name": "ether2", "tx_bps": 10.0, "rx_bps": 4.0,
         "util": 20.0, "up": True, "layer": "physical", "source": "lldp"},
        {"a": "dev:3", "b": "dev:2", "a_port_name": "p1", "b_port_name": "p9", "tx_bps": 1.0, "rx_bps": None,
         "util": 50.0, "up": False, "layer": "logical", "source": "subnet"},
        {"a": "dev:1", "b": "dev:3", "tx_bps": 99.0, "rx_bps": 99.0, "layer": "physical"},  # same site: not a site link
        {"a": "dev:2", "b": "net:10.0.0.0/24", "tx_bps": 5.0, "rx_bps": 5.0, "layer": "logical"},  # no site
    ]
    [x] = api.site_links(nodes, links)
    # site 1 -> site 2: the traffic is flipped because the links go from site 2 to site 1
    assert (x["a"], x["b"], x["count"], x["physical"]) == (1, 2, 2, 1)
    assert (x["tx_bps"], x["rx_bps"], x["util"], x["up"]) == (4.0, 11.0, 50.0, False)
    assert x["members"][0] == {"a": "r2", "a_port": "ether2", "b": "r1", "b_port": "ether1", "source": "lldp",
                               "layer": "physical"}


def test_geo_view_and_site_keys_are_accepted():
    assert api.check_view("geo") == "geo" and api.check_key("site:3") == "site:3"


# ------------------------------------------------------------------ cables


def port(name, **kw):
    return {"index": "1", "name": name, "type": 6, "speed": 1_000_000_000, "oper": 1, **kw}


@pytest.mark.parametrize("name,kw,media", [
    ("ether1", {}, "copper"), ("sfp-sfpplus1", {}, "fiber"), ("TenGigabitEthernet1/1", {}, "fiber"),
    ("xe-0/0/1", {}, "fiber"), ("wlan1", {}, "wireless"), ("radio", {"type": 71}, "wireless"), ("vlan100", {}, None),
])
def test_cable_type_is_guessed_from_the_port(name, kw, media):
    assert logic.cable(port(name, **kw), None)["media"] == media


def test_a_single_link_is_one_cable_and_a_bond_shows_its_members():
    assert logic.cable(port("ether1"), port("ether2"))["members"] == 1
    c = logic.cable(port("bond0", speed=40_000_000_000, type=161, lag_members=["3", "4", "5", "6"]), None)
    assert (c["members"], c["cable_speed"]) == (4, 10_000_000_000)
    assert logic.cable(port("Port-channel1"), None)["members"] == 2  # members unknown: at least two


def test_admin_style_wins_over_the_guess():
    c = logic.cable(port("ether1"), None, {"media": "fiber", "speed": 100_000_000_000, "members": 3, "shape": "curved"})
    assert (c["media"], c["cable_speed"], c["members"], c["shape"]) == ("fiber", 100_000_000_000, 3, "curved")
    link = {"a": "dev:1", "a_port": "1", "b": "dev:2", "b_port": None}
    t = api.traffic(link, {"dev:1#1": port("ether1", in_bps=0, out_bps=50e6)}, {"speed": 100_000_000})
    assert (t["speed"], t["util"]) == (100_000_000, 50.0)


def test_half_duplex_errors_and_discards_are_reported_per_end():
    c = logic.cable(port("ether1", duplex="half", errors=1.5), port("ether2", discards=0.2, errors=0))
    assert c["issues"] == [{"kind": "half_duplex", "end": "a", "rate": None}, {"kind": "errors", "end": "a", "rate": 1.5},
                           {"kind": "discards", "end": "b", "rate": 0.2}]
    assert logic.cable(port("ether1", duplex="half", oper=2), None)["issues"] == []  # no cable plugged in


def test_fragmentation_of_a_device():
    assert logic.fragments({"ip_frag_oks_rate": 2, "ip_reasm_reqds_rate": 1, "ip_reasm_fails_rate": 0.5}) == {
        "fragmented": 2, "reassembled": 1, "failed": 0.5}
    assert logic.fragments({"ip_frag_oks_rate": 0}) is None


def test_addresses_at_a_link_end():
    ifaces = [{"port": "1", "name": "ether1", "vlan": 20, "ip": "10.0.20.1/24"}, {"port": "2", "name": "x", "ip": "10.9.9.9"},
              {"port": "1", "name": "ether1", "ip": "10.0.0.1/24"}]
    assert api.end_ips(port("ether1", ipv4=["10.0.0.1/24"]), "1", ifaces) == [
        {"ip": "10.0.0.1/24", "vlan": None}, {"ip": "10.0.20.1/24", "vlan": 20}]


def test_interface_address_is_checked():
    assert api.IfaceItem(name="e1", ip=" 10.0.0.1/24 ").ip == "10.0.0.1/24"
    assert api.IfaceItem(name="e1", ip="").ip is None
    for bad in ({"ip": "10.0.0.300"}, {"vlan": 5000}):
        with pytest.raises(ValueError):
            api.IfaceItem(name="e1", **bad)
    with pytest.raises(ValueError):
        api.AppItem(name="x", logo="javascript:alert(1)")


class FakeSnmp:
    def __init__(self, tables):
        self.tables = tables

    async def walk(self, oid):
        return self.tables.get(oid, {})


def test_duplex_and_bond_members_from_snmp():
    import asyncio

    from netsync.plugins.builtin import interfaces as i

    assert asyncio.run(i.port_duplex(FakeSnmp({i.DUPLEX: {"1": 3, "2": 2, "3": 1}}))) == {"1": "full", "2": "half"}
    lacp = FakeSnmp({i.LAG_ATTACHED: {"1": 10, "2": 10, "3": 0}})
    assert asyncio.run(i.lag_members(lacp, {"10"})) == {"10": ["1", "2"]}
    stack = FakeSnmp({i.IF_STACK: {"10.4": 1, "10.5": 1, "0.10": 1, "4.0": 1}})
    assert asyncio.run(i.lag_members(stack, {"10"})) == {"10": ["4", "5"]}


def test_discovery_is_off_by_default():
    from netsync.plugins.builtin.topology import plugin

    assert plugin.defaults["auto_discovery"] is False and plugin.defaults["weather"] is False
