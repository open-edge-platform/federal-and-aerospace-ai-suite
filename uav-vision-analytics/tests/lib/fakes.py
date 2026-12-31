# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""Small in-process HTTP servers that stand in for DLSPS, mediamtx and VSS in ground-station tests."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class FakeServer:
    """Routes are (method, regex, handler); handler(path, query, body) -> (status, json-able or bytes[, content type])."""

    def __init__(self):
        self.routes = []
        self.requests = []
        self._server = None

    def add(self, method: str, pattern: str, handler, first: bool = False):
        """Register a route; `first=True` overrides an earlier route for the same path (the first match wins)."""
        value = handler
        route = (method.upper(), re.compile(pattern + r"$"), handler if callable(handler) else (lambda *a, v=value: v))
        self.routes.insert(0, route) if first else self.routes.append(route)
        return self

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _serve(self):
                parsed = urlparse(self.path)
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = raw
                query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                outer.requests.append((self.command, parsed.path, query, body))
                for method, regex, handler in outer.routes:
                    if method == self.command and regex.match(parsed.path):
                        status, payload, *extra = handler(parsed.path, query, body)
                        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                        self.send_response(status)
                        self.send_header(
                            "content-type", extra[0] if extra else "application/octet-stream" if isinstance(payload, bytes) else "application/json"
                        )
                        self.send_header("content-length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                self.send_response(404)
                self.send_header("content-length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = _serve

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=lambda: self._server.serve_forever(poll_interval=0.02), daemon=True).start()
        return self

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()


def instance(
    pipeline: str,
    path: str,
    *,
    state="RUNNING",
    start_time=1.0,
    parameters=None,
    frame_extra=None,
    frame_as_list=False,
    instance_id=None,
    name="user_defined_pipelines",
) -> dict:
    """One DLSPS instance as GET /pipelines/status plus GET /pipelines/<id> describe it."""
    frame = {"type": "rtsp", "path": path, "encoding": "h264", **(frame_extra or {})}
    return {
        "id": instance_id or f"{abs(hash((pipeline, path))) % 10**12:012d}",
        "state": state,
        "start_time": start_time,
        "avg_fps": 12.5,
        "request": {
            "pipeline": {"name": name, "version": pipeline},
            "destination": {"frame": [frame] if frame_as_list else frame},
            "parameters": parameters or {},
        },
    }


class FakeDlsps(FakeServer):
    def __init__(self, instances=None):
        super().__init__()
        self.instances = list(instances or [])
        self.add("GET", r"/pipelines/status", lambda *_: (200, [{k: v for k, v in i.items() if k != "request"} for i in self.instances]))
        self.add("GET", r"/pipelines/(?P<id>[^/]+)", self._detail)

    def _detail(self, path, _query, _body):
        wanted = path.rsplit("/", 1)[1]
        for inst in self.instances:
            if inst["id"] == wanted:
                return 200, {"request": inst["request"], "state": inst["state"]}
        return 404, {}
