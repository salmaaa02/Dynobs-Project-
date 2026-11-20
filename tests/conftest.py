import json

import pytest

from dynobs.connectors.base import Connector
from dynobs.engine import Engine, EventLog
from dynobs.model import Resource
from dynobs.onboarding import Onboarder, StaticProber
from dynobs.reconcile import FileSdSink


class FakeConnector(Connector):
    name = "fake"

    def __init__(self, resources=None):
        self.resources = list(resources or [])
        self.fail = False

    def list_resources(self):
        self.api_calls += 1
        if self.fail:
            raise ConnectionError("api down")
        return list(self.resources)


def vm(vmid, name=None, address=None, state="running", os="linux", tags=()):
    return Resource(
        id=f"fake:vm/{vmid}",
        source="fake",
        kind="vm",
        name=name or f"vm-{vmid}",
        state=state,
        native_id=str(vmid),
        address=address or f"10.0.0.{vmid}",
        os=os,
        tags=tuple(tags),
    )


@pytest.fixture
def make_engine(tmp_path):
    def _make(resources=(), open_ports=None, **kwargs):
        conn = FakeConnector(resources)
        ports = (
            open_ports if open_ports is not None else {r.address: {9100, 9182} for r in resources}
        )
        engine = Engine(
            [conn],
            FileSdSink(tmp_path / "targets" / "dynobs.json"),
            Onboarder(prober=StaticProber(ports)),
            events=EventLog(str(tmp_path / "events.jsonl")),
            **kwargs,
        )
        engine.conn = conn
        engine.sd_path = tmp_path / "targets" / "dynobs.json"
        engine.events_path = tmp_path / "events.jsonl"
        return engine

    return _make


def read_events(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
