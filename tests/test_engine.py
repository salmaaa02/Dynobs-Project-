import json

from conftest import read_events, vm


def targets_in(engine):
    return {g["labels"]["dynobs_resource_id"] for g in json.loads(engine.sd_path.read_text())}


def test_first_cycle_adds_all_running_with_exporter(make_engine):
    e = make_engine([vm(1), vm(2)])
    r = e.cycle()
    assert r.ok and r.applied
    assert (r.missing, r.obsolete, r.drifted) == (2, 0, 0)
    assert targets_in(e) == {"fake:vm/1", "fake:vm/2"}


def test_idempotent(make_engine):
    e = make_engine([vm(1), vm(2)])
    e.cycle()
    r = e.cycle()
    assert not r.applied and (r.missing, r.obsolete, r.drifted) == (0, 0, 0)


def test_new_resource_is_onboarded_and_deleted_one_is_removed(make_engine):
    e = make_engine([vm(1), vm(2)])
    e.cycle()
    e.conn.resources = [vm(1), vm(3)]
    e.onboarder.prober.open["10.0.0.3"] = {9100}  # the new VM's exporter is reachable
    r = e.cycle()
    assert (r.missing, r.obsolete) == (1, 1)
    assert targets_in(e) == {"fake:vm/1", "fake:vm/3"}
    assert r.drift_events == 0  # inventory change is not drift


def test_stopped_vm_is_skipped_then_onboarded_on_start(make_engine):
    e = make_engine([vm(1, state="stopped")])
    r = e.cycle()
    assert r.targets_desired == 0 and r.skipped == {"state": 1}
    e.conn.resources = [vm(1, state="running")]
    r = e.cycle()
    assert r.targets_desired == 1


def test_changed_ip_is_detected_as_update(make_engine):
    e = make_engine([vm(1)])
    e.cycle()
    e.conn.resources = [vm(1, address="10.0.9.9")]
    e.onboarder.prober.open["10.0.9.9"] = {9100}
    r = e.cycle()
    assert (r.missing, r.obsolete, r.drifted) == (0, 0, 1)
    assert "10.0.9.9:9100" in e.sd_path.read_text()


def test_missing_exporter_is_reported_not_silently_dropped(make_engine):
    e = make_engine([vm(1), vm(2)], open_ports={"10.0.0.1": {9100}})
    r = e.cycle()
    assert r.targets_desired == 1
    assert r.skipped_detail["fake:vm/2"] == "probe-failed:9100"
    assert r.coverage == 0.5


def test_nomonitor_tag_excludes(make_engine):
    e = make_engine([vm(1, tags=["nomonitor"])])
    assert e.cycle().skipped == {"excluded-tag": 1}


def test_drift_deleted_file_is_restored_and_counted(make_engine):
    e = make_engine([vm(1), vm(2)])
    e.cycle()
    e.sd_path.write_text("[]")  # someone wipes the live config
    r = e.cycle()
    assert r.missing == 2 and r.drift_events == 2
    assert targets_in(e) == {"fake:vm/1", "fake:vm/2"}
    kinds = [x["kind"] for x in read_events(e.events_path) if x["event"] == "drift_corrected"]
    assert kinds == ["missing", "missing"]


def test_drift_foreign_target_is_removed(make_engine):
    e = make_engine([vm(1)])
    e.cycle()
    groups = json.loads(e.sd_path.read_text())
    groups.append({"targets": ["evil:9100"], "labels": {"job": "node"}})
    e.sd_path.write_text(json.dumps(groups))
    r = e.cycle()
    assert r.obsolete == 1 and r.drift_events == 1
    assert "evil" not in e.sd_path.read_text()


def test_drift_label_tampering_is_corrected(make_engine):
    e = make_engine([vm(1)])
    e.cycle()
    groups = json.loads(e.sd_path.read_text())
    groups[0]["labels"]["os"] = "windows"
    e.sd_path.write_text(json.dumps(groups))
    r = e.cycle()
    assert r.drifted == 1 and r.drift_events == 1
    assert json.loads(e.sd_path.read_text())[0]["labels"]["os"] == "linux"


def test_corrupt_file_is_rebuilt_with_warning(make_engine):
    e = make_engine([vm(1)])
    e.cycle()
    e.sd_path.write_text("{not json")
    r = e.cycle()
    assert r.applied and r.warnings and targets_in(e) == {"fake:vm/1"}


def test_discovery_failure_fails_static(make_engine):
    e = make_engine([vm(1), vm(2)])
    e.cycle()
    before = e.sd_path.read_text()
    e.conn.fail = True
    r = e.cycle()
    assert not r.ok and "api down" in r.error
    assert e.sd_path.read_text() == before  # an API outage must not delete targets
    assert len(e.snapshot_sd()) == 2


def test_removal_guard_blocks_mass_delete_unless_forced(make_engine):
    e = make_engine([vm(i) for i in range(1, 7)])
    e.cycle()
    e.conn.resources = [vm(1)]  # 5 of 6 vanish at once
    r = e.cycle()
    assert r.blocked and not r.applied and len(targets_in(e)) == 6
    r = e.cycle(force=True)
    assert r.applied and targets_in(e) == {"fake:vm/1"}


def test_dry_run_writes_nothing(make_engine):
    e = make_engine([vm(1)])
    r = e.cycle(dry_run=True)
    assert r.missing == 1 and not r.applied and not e.sd_path.exists()
    assert not e.events_path.exists()


def test_events_for_resource_lifecycle(make_engine):
    e = make_engine([vm(1)])
    e.cycle()
    e.conn.resources = []
    e.cycle()
    names = [x["event"] for x in read_events(e.events_path)]
    assert names == ["resource_discovered", "target_added", "resource_removed", "target_removed"]
    assert read_events(e.events_path)[0]["initial"] is True


def test_metrics_are_exported(make_engine):
    e = make_engine([vm(1), vm(2)])
    e.cycle()
    text = e.metrics.render()
    assert "dynobs_targets_desired 2.0" in text
    assert 'dynobs_resources{state="running"} 2.0' in text
    assert 'dynobs_cycles_total{result="ok"} 1.0' in text
    assert "dynobs_coverage_ratio 1.0" in text


def test_observer_reports_up_and_emits_event(make_engine):
    from dynobs.observer import PrometheusObserver

    payload = {
        "data": {
            "activeTargets": [
                {"labels": {"dynobs_resource_id": "fake:vm/1", "job": "node"}, "health": "up"},
                {"labels": {"dynobs_resource_id": "fake:vm/2", "job": "node"}, "health": "down"},
            ]
        }
    }
    e = make_engine(
        [vm(1), vm(2), vm(3)], observer=PrometheusObserver("http://x", fetch=lambda _: payload)
    )
    r = e.cycle()
    assert r.observed == {"up": 1, "down": 1, "unknown": 1}
    ups = [x for x in read_events(e.events_path) if x["event"] == "target_up"]
    assert [u["resource_id"] for u in ups] == ["fake:vm/1"]
    e.cycle()
    assert len([x for x in read_events(e.events_path) if x["event"] == "target_up"]) == 1


def test_observer_unreachable_is_unknown_not_down(make_engine):
    from dynobs.observer import PrometheusObserver

    def boom(_):
        raise OSError("refused")

    e = make_engine([vm(1)], observer=PrometheusObserver("http://x", fetch=boom))
    r = e.cycle()
    assert r.ok and "error" in r.observed
