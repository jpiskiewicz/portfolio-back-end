#!/usr/bin/env python3
"""Local mock of the Permettere runs read API for end-to-end dashboard testing.

Matches the final contract documented for cursor/runs-read-api-c4c4:
  Authorization: Bearer <token>
  GET /api/runs?state=current|past  -> {"runs":[...]}
  GET /api/runs/{id}
  GET /api/runs/{id}/log  (SSE: log {"line"}, done {"status"})

  PERMETTERE_API_TOKEN=dev-token python scripts/mock_permettere.py
  # listens on :8091 by default
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

TOKEN = os.environ.get("PERMETTERE_API_TOKEN", "dev-token")
HOST = os.environ.get("MOCK_PERMETTERE_HOST", "127.0.0.1")
PORT = int(os.environ.get("MOCK_PERMETTERE_PORT", "8091"))


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


CURRENT = [
    {
        "id": "run-live-001",
        "sha": "a1b2c3d4e5f6789012345678901234567890abcd",
        "title": "feat: stream permettere logs into portfolio",
        "actor": "jpiskiewicz",
        "status": "in_progress",
        "created_at": _now(),
        "started_at": _now(),
        "updated_at": _now(),
        "owner": "jpiskiewicz",
        "repo": "tinygrad-u-net",
        "pr_number": 42,
    },
    {
        "id": "run-queued-002",
        "sha": "b2c3d4e5f6789012345678901234567890abcdef",
        "title": "test: cover dice metric edge cases",
        "actor": "jpiskiewicz",
        "status": "queued",
        "created_at": _now(),
        "updated_at": _now(),
        "owner": "jpiskiewicz",
        "repo": "tinygrad-u-net",
        "pr_number": 43,
    },
]

PAST = [
    {
        "id": "run-past-101",
        "sha": "c3d4e5f6789012345678901234567890abcdef01",
        "title": "fix: cancel queued checks on shutdown",
        "actor": "jpiskiewicz",
        "status": "success",
        "created_at": "2026-12-08T10:00:00Z",
        "started_at": "2026-12-08T10:00:01Z",
        "finished_at": "2026-12-08T10:04:12Z",
        "updated_at": "2026-12-08T10:04:12Z",
        "owner": "jpiskiewicz",
        "repo": "tinygrad-u-net",
        "pr_number": 40,
    },
    {
        "id": "run-past-102",
        "sha": "d4e5f6789012345678901234567890abcdef0123",
        "title": "chore: bump runner image",
        "actor": "jpiskiewicz",
        "status": "failure",
        "created_at": "2026-12-07T18:20:00Z",
        "started_at": "2026-12-07T18:20:02Z",
        "finished_at": "2026-12-07T18:21:44Z",
        "updated_at": "2026-12-07T18:21:44Z",
        "owner": "jpiskiewicz",
        "repo": "tinygrad-u-net",
        "pr_number": 39,
    },
]

LOGS = {
    "run-live-001": [
        "cloning jpiskiewicz/tinygrad-u-net@a1b2c3d…",
        "checking out PR #42",
        "running .githooks/pre-commit",
        "pytest tests/ -q",
        "....",
    ],
    "run-queued-002": ["waiting for runner slot…"],
    "run-past-101": [
        "cloning…",
        "running .githooks/pre-commit",
        "all checks passed",
    ],
    "run-past-102": [
        "cloning…",
        "running .githooks/pre-commit",
        "AssertionError: dice mismatch",
        "job failed",
    ],
}


def _all_runs():
    return {r["id"]: r for r in CURRENT + PAST}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print(f"[mock-permettere] {self.address_string()} - {fmt % args}")

    def _unauthorized(self):
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error":"unauthorized"}')

    def _check_auth(self) -> bool:
        auth = self.headers.get("Authorization", "")
        if auth != f"Bearer {TOKEN}":
            self._unauthorized()
            return False
        return True

    def _json(self, code: int, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._check_auth():
            return
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query)

        if path == "/healthz":
            self._json(200, {"ok": True})
            return

        if path == "/api/runs":
            state = (qs.get("state") or [""])[0]
            if state == "current":
                self._json(200, {"runs": CURRENT})
            elif state == "past":
                self._json(200, {"runs": PAST})
            else:
                self._json(400, {"error": "query state=current|past is required"})
            return

        if path.startswith("/api/runs/") and path.endswith("/log"):
            run_id = path[len("/api/runs/") : -len("/log")]
            self._stream_log(run_id)
            return

        if path.startswith("/api/runs/"):
            run_id = path[len("/api/runs/") :]
            run = _all_runs().get(run_id)
            if not run:
                self._json(404, {"error": "not found"})
                return
            self._json(200, run)
            return

        self._json(404, {"error": "not found"})

    def _stream_log(self, run_id: str):
        run = _all_runs().get(run_id)
        if not run:
            self._json(404, {"error": "not found"})
            return

        lines = list(LOGS.get(run_id, []))
        live = run["status"] in ("queued", "in_progress")

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        # Close after done so clients are not stuck on HTTP/1.1 keep-alive.
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        def write_event(event: str, data: dict):
            payload = json.dumps(data, separators=(",", ":"))
            chunk = f"event: {event}\ndata: {payload}\n\n".encode("utf-8")
            self.wfile.write(chunk)
            self.wfile.flush()

        for line in lines:
            write_event("log", {"line": line})
            if live:
                time.sleep(0.35)

        if live:
            for line in ("collecting coverage…", "ok 12 passed in 3.14s"):
                write_event("log", {"line": line})
                time.sleep(0.4)
            write_event("done", {"status": "success"})
        else:
            write_event("done", {"status": run["status"]})


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"mock Permettere listening on http://{HOST}:{PORT} (token={TOKEN!r})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
