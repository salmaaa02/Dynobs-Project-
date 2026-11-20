"""HTTP endpoints: /metrics (self-observability), /targets (Prometheus http_sd),
/healthz (liveness for container healthchecks), /status (last cycle as JSON)."""

from __future__ import annotations

import json
import logging
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .engine import Engine

log = logging.getLogger("dynobs.server")


def make_server(engine: Engine, host: str, port: int, interval: float) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: str, ctype: str) -> None:
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            path = self.path.split("?")[0]
            if path == "/metrics":
                self._send(200, engine.metrics.render(), "text/plain; version=0.0.4")
            elif path == "/targets":
                self._send(200, json.dumps(engine.snapshot_sd()), "application/json")
            elif path == "/status":
                last = engine.last_result
                self._send(200, json.dumps(last.to_dict() if last else {}), "application/json")
            elif path == "/healthz":
                last = engine.last_result
                fresh = last is not None and (time.time() - last.ts) < max(3 * interval, 30)
                self._send(
                    200 if fresh else 503, "ok\n" if fresh else "no recent cycle\n", "text/plain"
                )
            else:
                self._send(404, "not found\n", "text/plain")

        def log_message(self, fmt: str, *args) -> None:
            log.debug("%s - %s", self.address_string(), fmt % args)

    return ThreadingHTTPServer((host, port), Handler)
