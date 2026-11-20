"""Command line: run (daemon), once/plan (single cycle), sim (fake infra), report (evaluation)."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

from . import __version__
from .config import Config, load_config
from .connectors import build_connector
from .engine import Engine, EventLog
from .observer import PrometheusObserver
from .onboarding import AssumeProber, Onboarder, TcpProber
from .reconcile import FileSdSink
from .report import render as render_report
from .server import make_server

log = logging.getLogger("dynobs")


def build_engine(cfg: Config) -> Engine:
    prober = TcpProber(cfg.probe_timeout_seconds) if cfg.probe == "tcp" else AssumeProber()
    return Engine(
        connectors=[build_connector(c) for c in cfg.connectors],
        sink=FileSdSink(cfg.file_sd),
        onboarder=Onboarder(cfg.rules, prober, cfg.exclude_tags),
        iac_state_path=cfg.terraform_state,
        observer=PrometheusObserver(cfg.prometheus_url) if cfg.prometheus_url else None,
        events=EventLog(cfg.events_file),
        max_removal_ratio=cfg.max_removal_ratio,
    )


# -- run / once ------------------------------------------------------------------------
def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    engine = build_engine(cfg)
    host, _, port = cfg.listen.rpartition(":")
    server = make_server(engine, host or "0.0.0.0", int(port), cfg.interval_seconds)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("dynobs %s: interval=%ss, http on %s", __version__, cfg.interval_seconds, cfg.listen)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    while not stop.is_set():
        res = engine.cycle()
        log.info(
            "cycle ok=%s resources=%d targets=%d +%d -%d ~%d drift=%d coverage=%.0f%% (%.2fs)%s",
            res.ok,
            res.resources_total,
            res.targets_desired,
            res.missing,
            res.obsolete,
            res.drifted,
            res.drift_events,
            res.coverage * 100,
            res.timings.get("total", 0),
            f" ERROR: {res.error}" if res.error else "",
        )
        stop.wait(cfg.interval_seconds)
    server.shutdown()
    return 0


def cmd_once(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    res = build_engine(cfg).cycle(dry_run=args.dry_run, force=args.force)
    if args.json:
        print(json.dumps(res.to_dict(), indent=2))
        return 0 if res.ok else 1
    if not res.ok:
        print(f"ERROR: {res.error}", file=sys.stderr)
        return 1
    mode = (
        "DRY RUN (nothing written)" if args.dry_run else ("applied" if res.applied else "no change")
    )
    print(f"resources: {res.resources_total} {res.resources_by_state}")
    print(f"targets  : desired={res.targets_desired} actual={res.targets_actual}  [{mode}]")
    print(f"coverage : {res.coverage:.0%} of running resources have a target")
    if res.skipped_detail:
        print("not onboarded:")
        for rid, why in sorted(res.skipped_detail.items()):
            print(f"  {rid:<30} {why}")
    if res.iac:
        i = res.iac
        print(
            f"terraform: managed={i['managed']} manual={i['unmanaged']} "
            f"declared-but-missing={i['missing']}"
        )
    if res.plan_lines:
        print("plan:")
        for line in res.plan_lines:
            print(f"  {line}")
    for w in res.warnings:
        print(f"warning: {w}")
    if res.blocked:
        print(f"BLOCKED: {res.blocked}", file=sys.stderr)
        return 2
    return 0


# -- sim: manipulate the mock inventory ---------------------------------------------------
def _load_inv(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {"resources": []}


def _save_inv(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, path)


def cmd_sim(args: argparse.Namespace) -> int:
    path = Path(args.inventory)
    data = _load_inv(path)
    items = data["resources"]
    by_name = {i["name"]: i for i in items}
    if args.action == "list":
        for i in items:
            state = i.get("state", "running")
            print(f"{i.get('vmid', '-'):>5}  {i['name']:<14} {state:<8} {i.get('address')}")
        return 0
    if args.action == "add":
        next_id = max([int(i.get("vmid", 0)) for i in items] + [99]) + 1
        for n in range(args.count):
            name = args.name if args.count == 1 else f"{args.name}-{n + 1}"
            if name in by_name:
                print(f"{name} already exists", file=sys.stderr)
                return 1
            items.append(
                {
                    "vmid": next_id + n,
                    "name": name,
                    "kind": args.kind,
                    "state": "running",
                    "address": args.address,
                    "os": args.os,
                    "node": "pve1",
                    "tags": [t for t in args.tags.split(",") if t],
                    "labels": {"sim_created_at": f"{time.time():.3f}"},
                }
            )
    else:
        target = by_name.get(args.name)
        if target is None:
            print(f"no resource named {args.name!r}", file=sys.stderr)
            return 1
        if args.action == "remove":
            items.remove(target)
        elif args.action == "stop":
            target["state"] = "stopped"
        elif args.action == "start":
            target["state"] = "running"
        elif args.action == "set-ip":
            target["address"] = args.address
    _save_inv(path, data)
    print(f"ok: {args.action} {getattr(args, 'name', '')}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    print(render_report(args.events))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="dynobs", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="run the reconcile loop and HTTP endpoints")
    run.add_argument("-c", "--config", required=True)
    run.set_defaults(fn=cmd_run)

    once = sub.add_parser("once", help="run a single cycle (use --dry-run to only show the plan)")
    once.add_argument("-c", "--config", required=True)
    once.add_argument("--dry-run", action="store_true")
    once.add_argument("--force", action="store_true", help="bypass the removal guard")
    once.add_argument("--json", action="store_true")
    once.set_defaults(fn=cmd_once)

    sim = sub.add_parser("sim", help="create/stop/remove fake VMs in a mock inventory")
    sim.add_argument("--inventory", default=os.environ.get("DYNOBS_INVENTORY", "inventory.json"))
    sim.add_argument("action", choices=["add", "remove", "stop", "start", "set-ip", "list"])
    sim.add_argument("--name")
    sim.add_argument("--address")
    sim.add_argument("--os", default="linux")
    sim.add_argument("--kind", default="vm")
    sim.add_argument("--tags", default="")
    sim.add_argument("--count", type=int, default=1)
    sim.set_defaults(fn=cmd_sim)

    rep = sub.add_parser("report", help="latency statistics from an events JSONL file")
    rep.add_argument("--events", required=True)
    rep.set_defaults(fn=cmd_report)

    args = p.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if args.cmd == "sim" and args.action != "list" and not args.name:
        p.error("sim needs --name")
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
