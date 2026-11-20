import json
from dataclasses import replace

from conftest import vm

from dynobs import iac

STATE_V4 = {
    "version": 4,
    "resources": [
        {
            "mode": "managed",
            "type": "proxmox_virtual_environment_vm",
            "name": "web",
            "instances": [
                {
                    "index_key": 0,
                    "attributes": {"vm_id": 201, "name": "tf-web-1", "node_name": "pve1"},
                },
                {
                    "index_key": 1,
                    "attributes": {"vm_id": 202, "name": "tf-web-2", "node_name": "pve1"},
                },
            ],
        },
        {
            "mode": "managed",
            "type": "proxmox_lxc",
            "name": "cache",
            "instances": [
                {"attributes": {"vmid": 300, "hostname": "cache", "target_node": "pve2"}}
            ],
        },
        {
            "mode": "managed",
            "type": "aws_instance",
            "name": "other",
            "instances": [{"attributes": {}}],
        },
        {
            "mode": "data",
            "type": "proxmox_vm_qemu",
            "name": "ignored",
            "instances": [{"attributes": {"vmid": 1}}],
        },
    ],
}


def write(tmp_path, data):
    p = tmp_path / "terraform.tfstate"
    p.write_text(json.dumps(data))
    return p


def test_parses_state_v4(tmp_path):
    items = iac.load_state(write(tmp_path, STATE_V4))
    assert [(i.address, i.vmid, i.kind) for i in items] == [
        ("proxmox_virtual_environment_vm.web[0]", "201", "vm"),
        ("proxmox_virtual_environment_vm.web[1]", "202", "vm"),
        ("proxmox_lxc.cache", "300", "container"),
    ]


def test_parses_show_json_with_child_modules(tmp_path):
    data = {
        "values": {
            "root_module": {
                "resources": [
                    {
                        "address": "proxmox_vm_qemu.a",
                        "mode": "managed",
                        "type": "proxmox_vm_qemu",
                        "values": {"vmid": 10, "name": "a", "target_node": "pve1"},
                    }
                ],
                "child_modules": [
                    {
                        "resources": [
                            {
                                "address": "module.m.proxmox_vm_qemu.b",
                                "mode": "managed",
                                "type": "proxmox_vm_qemu",
                                "values": {"vmid": 11, "name": "b"},
                            }
                        ]
                    }
                ],
            }
        }
    }
    assert [i.address for i in iac.load_state(write(tmp_path, data))] == [
        "proxmox_vm_qemu.a",
        "module.m.proxmox_vm_qemu.b",
    ]


def test_annotate_classifies_managed_manual_and_missing(tmp_path):
    declared = iac.load_state(write(tmp_path, STATE_V4))
    discovered = [vm(201), vm(202), vm(999, name="hand-made")]
    out, report = iac.annotate(discovered, declared)
    assert {r.native_id: r.provisioner for r in out} == {
        "201": "terraform",
        "202": "terraform",
        "999": "manual",
    }
    assert report.unmanaged == ["fake:vm/999"]
    assert [m.address for m in report.missing] == ["proxmox_lxc.cache"]  # declared, not found


def test_hosts_are_not_classified(tmp_path):
    host = replace(vm(1), kind="host")
    out, report = iac.annotate([host], [])
    assert out[0].provisioner == "unknown" and not report.unmanaged


def test_engine_labels_targets_with_provisioner(make_engine, tmp_path):
    state = write(tmp_path, STATE_V4)
    e = make_engine([vm(201), vm(999)], iac_state_path=str(state))
    r = e.cycle()
    labels = {
        g["labels"]["dynobs_resource_id"]: g["labels"]["provisioner"]
        for g in json.loads(e.sd_path.read_text())
    }
    assert labels == {"fake:vm/201": "terraform", "fake:vm/999": "manual"}
    assert r.iac["managed"] == 1 and r.iac["unmanaged"] == 1 and r.iac["missing"] == 2


def test_missing_or_broken_state_is_not_fatal(make_engine, tmp_path):
    e = make_engine([vm(1)], iac_state_path=str(tmp_path / "nope.tfstate"))
    r = e.cycle()
    assert r.ok and r.targets_desired == 1 and any("terraform" in w for w in r.warnings)
    bad = tmp_path / "bad.tfstate"
    bad.write_text("{{{")
    e2 = make_engine([vm(1)], iac_state_path=str(bad))
    assert e2.cycle().ok
