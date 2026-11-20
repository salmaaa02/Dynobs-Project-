from dynobs.connectors.proxmox import ProxmoxConnector, first_ipv4, map_os, split_tags

API = {
    "/cluster/resources": [
        {"id": "node/pve1", "type": "node", "node": "pve1", "status": "online"},
        {
            "id": "qemu/100",
            "type": "qemu",
            "vmid": 100,
            "name": "web-1",
            "node": "pve1",
            "status": "running",
            "tags": "Web;prod",
        },
        {
            "id": "qemu/101",
            "type": "qemu",
            "vmid": 101,
            "name": "noagent",
            "node": "pve1",
            "status": "running",
        },
        {
            "id": "qemu/102",
            "type": "qemu",
            "vmid": 102,
            "name": "off",
            "node": "pve1",
            "status": "stopped",
        },
        {
            "id": "qemu/9000",
            "type": "qemu",
            "vmid": 9000,
            "name": "tmpl",
            "node": "pve1",
            "status": "stopped",
            "template": 1,
        },
        {
            "id": "lxc/200",
            "type": "lxc",
            "vmid": 200,
            "name": "ct",
            "node": "pve1",
            "status": "running",
        },
        {"id": "storage/local", "type": "storage", "storage": "local", "node": "pve1"},
    ],
    "/cluster/status": [{"type": "node", "name": "pve1", "ip": "192.168.1.10"}],
    "/nodes/pve1/qemu/100/config": {"ostype": "l26"},
    "/nodes/pve1/qemu/100/agent/network-get-interfaces": {
        "result": [
            {"name": "lo", "ip-addresses": [{"ip-address": "127.0.0.1"}]},
            {
                "name": "eth0",
                "ip-addresses": [{"ip-address": "fe80::1"}, {"ip-address": "192.168.1.50"}],
            },
        ]
    },
    "/nodes/pve1/qemu/101/config": {"ostype": "win10"},
    "/nodes/pve1/lxc/200/interfaces": [
        {"name": "lo", "inet": "127.0.0.1/8"},
        {"name": "eth0", "inet": "192.168.1.60/24"},
    ],
}


def fake_get(path):
    if path not in API:
        raise RuntimeError(f"500 {path}")  # e.g. guest agent not running
    return API[path]


def connector():
    return ProxmoxConnector("https://pve:8006", "u@pve!t", "secret", http_get=fake_get)


def test_discovers_guests_and_hosts_and_skips_templates_and_storage():
    by_id = {r.id: r for r in connector().list_resources()}
    assert set(by_id) == {
        "proxmox:node/pve1",
        "proxmox:qemu/100",
        "proxmox:qemu/101",
        "proxmox:qemu/102",
        "proxmox:lxc/200",
    }


def test_vm_with_agent_gets_ip_os_tags_and_capability():
    r = {x.id: x for x in connector().list_resources()}["proxmox:qemu/100"]
    assert (r.kind, r.state, r.address, r.os) == ("vm", "running", "192.168.1.50", "linux")
    assert r.tags == ("web", "prod") and "guest_agent" in r.capabilities and r.native_id == "100"


def test_vm_without_agent_has_no_address_but_os_from_config():
    r = {x.id: x for x in connector().list_resources()}["proxmox:qemu/101"]
    assert r.address is None and r.os == "windows" and "guest_agent" not in r.capabilities


def test_container_and_host():
    by_id = {r.id: r for r in connector().list_resources()}
    assert (
        by_id["proxmox:lxc/200"].address == "192.168.1.60"
        and by_id["proxmox:lxc/200"].kind == "container"
    )
    assert (
        by_id["proxmox:node/pve1"].address == "192.168.1.10"
        and by_id["proxmox:node/pve1"].kind == "host"
    )


def test_stopped_guest_costs_no_extra_api_calls():
    c = connector()
    c.list_resources()
    # resources + status = 2; each of the 3 running guests costs 2 calls (config + agent/interfaces);
    # the stopped VM and the template cost nothing.
    assert c.api_calls == 8


def test_inventory_api_failure_propagates():
    def down(path):
        raise ConnectionError("unreachable")

    import pytest

    with pytest.raises(ConnectionError):
        ProxmoxConnector("https://x", "u", "s", http_get=down).list_resources()


def test_helpers():
    assert map_os("lxc", None) == "linux" and map_os("qemu", "win11") == "windows"
    assert map_os("qemu", "l26") == "linux" and map_os("qemu", "other") == "unknown"
    assert first_ipv4(["127.0.0.1", "169.254.1.1", "fe80::1", "10.1.2.3/24"]) == "10.1.2.3"
    assert split_tags("a;B, c") == ("a", "b", "c") and split_tags(None) == ()


class Forbidden(Exception):
    code = 403


def test_permission_denied_on_agent_is_warned_once(caplog):
    def get(path):
        if "/agent/" in path:
            raise Forbidden("Permission check failed")
        return fake_get(path)

    c = ProxmoxConnector("https://pve:8006", "u@pve!t", "s", http_get=get)
    with caplog.at_level("WARNING", logger="dynobs.proxmox"):
        resources = c.list_resources()
        c.list_resources()  # second cycle must not repeat the warning
    msgs = [r.getMessage() for r in caplog.records if "permission denied" in r.getMessage()]
    assert len(msgs) == 1 and "VM.Monitor" in msgs[0]
    assert {r.id: r.address for r in resources}["proxmox:qemu/100"] is None
