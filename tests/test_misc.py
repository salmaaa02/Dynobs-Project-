import json
import time
import urllib.request

import pytest
from conftest import vm

from dynobs.cli import main
from dynobs.config import load_config
from dynobs.metrics import Metrics
from dynobs.model import Target
from dynobs.onboarding import Onboarder, Rule, StaticProber
from dynobs.reconcile import diff
from dynobs.report import analyse, percentile
from dynobs.server import make_server


def test_target_sd_roundtrip():
    t = Target("r1", "node", "10.0.0.1:9100", "/m", {"a": "b"})
    assert Target.from_sd(t.to_sd()) == [t]


def test_diff_is_pure_and_complete():
    a = Target("a", "node", "1:1")
    b = Target("b", "node", "2:2")
    b2 = Target("b", "node", "9:9")
    c = Target("c", "node", "3:3")
    plan = diff({a.key: a, b2.key: b2}, {b.key: b, c.key: c})
    assert plan.missing == [a] and plan.obsolete == [c] and plan.drifted == [(b, b2)]
    assert diff({a.key: a}, {a.key: a}).empty


def test_custom_rule_multiple_exporters():
    rules = [
        Rule("node", "node", 9100),
        Rule("app", "app", 8080, path="/actuator/prometheus", kinds=("vm",)),
    ]
    r = vm(1, address="h")
    out = Onboarder(rules, StaticProber({"h": {9100, 8080}})).onboard(r)
    assert {t.job for t in out.targets} == {"node", "app"}
    assert any(t.path == "/actuator/prometheus" for t in out.targets)
    assert out.resource.capabilities == {"node", "app"}


def test_windows_vm_gets_windows_exporter():
    out = Onboarder(prober=StaticProber({"w": {9182}})).onboard(vm(1, address="w", os="windows"))
    assert [t.address for t in out.targets] == ["w:9182"]


def test_metrics_render_escaping_and_replace():
    m = Metrics()
    m.set("x", 1, a='q"uote')
    m.replace("y", [({"s": "a"}, 1)])
    m.replace("y", [({"s": "b"}, 2)])
    text = m.render()
    assert 'x{a="q\\"uote"} 1.0' in text and 'y{s="a"}' not in text and 'y{s="b"} 2.0' in text


def test_demo_and_proxmox_configs_load(monkeypatch):
    assert load_config("config/dynobs.demo.toml").connectors[0]["type"] == "mock"
    monkeypatch.setenv("PVE_TOKEN_SECRET", "x")
    from dynobs.connectors import build_connector

    cfg = load_config("config/dynobs.proxmox.example.toml")
    assert build_connector(cfg.connectors[0]).name == "proxmox"


def test_config_validation(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[onboarding]\nprobe = "magic"\n[[connectors]]\ntype="mock"\ninventory="x"\n')
    with pytest.raises(ValueError):
        load_config(p)
    p.write_text("[engine]\ninterval_seconds = 5\n")
    with pytest.raises(ValueError):
        load_config(p)


def test_proxmox_connector_requires_secret(monkeypatch):
    from dynobs.connectors import build_connector

    monkeypatch.delenv("PVE_TOKEN_SECRET", raising=False)
    with pytest.raises(ValueError, match="PVE_TOKEN_SECRET"):
        build_connector(
            {"type": "proxmox", "url": "u", "token_id": "t", "token_secret_env": "PVE_TOKEN_SECRET"}
        )


def test_cli_end_to_end_with_sim_and_report(tmp_path, capsys):
    inv, sd, ev = tmp_path / "inv.json", tmp_path / "t" / "sd.json", tmp_path / "ev.jsonl"
    cfg = tmp_path / "c.toml"
    cfg.write_text(
        f'[engine]\nevents_file="{ev.as_posix()}"\n[output]\nfile_sd="{sd.as_posix()}"\n[onboarding]\nprobe="assume"\n'
        f'[[connectors]]\ntype="mock"\ninventory="{inv.as_posix()}"\n'
    )
    sim = ["sim", "--inventory", str(inv)]
    assert main([*sim, "add", "--name", "a", "--address", "h1"]) == 0
    assert main(["once", "-c", str(cfg)]) == 0  # first cycle: initial inventory
    assert main([*sim, "add", "--name", "b", "--address", "h2"]) == 0
    assert main(["once", "-c", str(cfg)]) == 0
    assert {g["labels"]["resource"] for g in json.loads(sd.read_text())} == {"a", "b"}
    assert main([*sim, "remove", "--name", "a"]) == 0
    assert main(["once", "-c", str(cfg)]) == 0
    assert {g["labels"]["resource"] for g in json.loads(sd.read_text())} == {"b"}
    assert main([*sim, "remove", "--name", "ghost"]) == 1
    capsys.readouterr()
    # each `once` is a fresh process-like engine, so only the first sees an "initial" inventory
    assert main(["report", "--events", str(ev)]) == 0
    assert "discovery latency" in capsys.readouterr().out


def test_report_latency_math(tmp_path):
    ev = tmp_path / "e.jsonl"
    rows = [
        {
            "ts": 110.0,
            "event": "resource_discovered",
            "resource_id": "r",
            "initial": False,
            "created_at": "100.0",
        },
        {"ts": 112.0, "event": "target_added", "resource_id": "r"},
        {"ts": 125.0, "event": "target_up", "resource_id": "r"},
    ]
    ev.write_text("\n".join(json.dumps(r) for r in rows))
    s = analyse(ev)
    assert s["discovery"] == [10.0] and s["onboarding"] == [2.0] and s["end_to_end"] == [25.0]
    assert percentile([1, 2, 3, 4, 5], 50) == 3


def test_http_endpoints(make_engine):
    e = make_engine([vm(1)])
    e.cycle()
    server = make_server(e, "127.0.0.1", 0, interval=10)
    import threading

    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert (
            "dynobs_targets_desired 1.0"
            in urllib.request.urlopen(f"{base}/metrics").read().decode()
        )
        targets = json.load(urllib.request.urlopen(f"{base}/targets"))  # Prometheus http_sd format
        assert targets[0]["targets"] == ["10.0.0.1:9100"]
        assert urllib.request.urlopen(f"{base}/healthz").status == 200
        assert json.load(urllib.request.urlopen(f"{base}/status"))["targets_desired"] == 1
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"{base}/nope")
        e.last_result.ts = time.time() - 3600
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"{base}/healthz")
        assert exc.value.code == 503
    finally:
        server.shutdown()
