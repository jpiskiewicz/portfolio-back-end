"""Tests for the Permettere proxy client (mock upstream HTTP server)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from werkzeug.exceptions import BadGateway, NotFound, ServiceUnavailable

import permettere


class _Upstream:
    def __init__(self):
        self.token = "test-token"
        self.runs = {
            "abc123": {
                "id": "abc123",
                "sha": "deadbeefcafebabe",
                "title": "feat: example",
                "actor": "jpiskiewicz",
                "status": "in_progress",
                "created_at": "2026-12-10T10:00:00Z",
            },
            "past1": {
                "id": "past1",
                "sha": "feedface",
                # Alias still emitted by Permettere cursor/runs-read-api-c4c4.
                "commit_title": "fix: alias title field",
                "actor": "jpiskiewicz",
                "status": "success",
                "created_at": "2026-12-01T10:00:00Z",
                "finished_at": "2026-12-01T10:05:00Z",
            },
        }
        self.log_chunks = [
            b'event: log\ndata: {"line":"hello"}\n\n',
            b'event: log\ndata: {"line":"world"}\n\n',
            b'event: done\ndata: {"status":"success"}\n\n',
        ]
        self.seen_auth: list[str] = []
        self._httpd: ThreadingHTTPServer | None = None
        self.base = ""

    def start(self):
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                parent.seen_auth.append(self.headers.get("Authorization", ""))
                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)
                auth = self.headers.get("Authorization", "")
                if auth != f"Bearer {parent.token}":
                    self.send_response(401)
                    self.end_headers()
                    return

                if path == "/api/runs":
                    state = (qs.get("state") or [""])[0]
                    if state == "current":
                        items = [parent.runs["abc123"]]
                    elif state == "past":
                        items = [parent.runs["past1"]]
                    else:
                        self.send_response(400)
                        self.end_headers()
                        return
                    raw = json.dumps({"runs": items}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                if path.startswith("/api/runs/") and path.endswith("/log"):
                    run_id = path[len("/api/runs/") : -len("/log")]
                    if run_id not in parent.runs:
                        self.send_response(404)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    for chunk in parent.log_chunks:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    return

                if path.startswith("/api/runs/"):
                    run_id = path[len("/api/runs/") :]
                    run = parent.runs.get(run_id)
                    if not run:
                        self.send_response(404)
                        self.end_headers()
                        return
                    raw = json.dumps(run).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                self.send_response(404)
                self.end_headers()

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._httpd.server_address
        self.base = f"http://{host}:{port}"
        thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        thread.start()

    def stop(self):
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()


@pytest.fixture
def upstream(monkeypatch):
    server = _Upstream()
    server.start()
    monkeypatch.setenv("PERMETTERE_BASE_URL", server.base)
    monkeypatch.setenv("PERMETTERE_API_TOKEN", server.token)
    yield server
    server.stop()


def test_is_safe_run_id():
    assert permettere.is_safe_run_id("abc123")
    assert permettere.is_safe_run_id("run-live-001")
    assert not permettere.is_safe_run_id("../etc/passwd")
    assert not permettere.is_safe_run_id("a/b")
    assert not permettere.is_safe_run_id("")


def test_not_configured(monkeypatch):
    monkeypatch.delenv("PERMETTERE_BASE_URL", raising=False)
    monkeypatch.delenv("PERMETTERE_API_TOKEN", raising=False)
    assert not permettere.is_configured()
    with pytest.raises(ServiceUnavailable):
        permettere.list_runs("current")


def test_list_and_get_normalize_title(upstream):
    current = permettere.list_runs("current")
    assert len(current) == 1
    assert current[0]["id"] == "abc123"
    assert current[0]["title"] == "feat: example"
    assert "commit_title" not in current[0]
    assert upstream.seen_auth[-1] == "Bearer test-token"

    past = permettere.list_runs("past")
    assert past[0]["title"] == "fix: alias title field"

    detail = permettere.get_run("abc123")
    assert detail["sha"] == "deadbeefcafebabe"
    assert detail["status"] == "in_progress"


def test_get_unknown_and_unsafe(upstream):
    with pytest.raises(NotFound):
        permettere.get_run("missing")
    with pytest.raises(NotFound):
        permettere.get_run("../x")


def test_list_invalid_state(upstream):
    with pytest.raises(ValueError):
        permettere.list_runs("all")


def test_stream_log_passthrough(upstream):
    resp = permettere.stream_log("abc123")
    assert resp.status_code == 200
    assert "text/event-stream" in resp.content_type
    assert resp.headers["X-Accel-Buffering"] == "no"
    body = b"".join(resp.response)
    assert b'event: log' in body
    assert b'"line":"hello"' in body
    assert b'event: done' in body
    assert b'"status":"success"' in body


def test_bad_gateway_on_down(monkeypatch):
    monkeypatch.setenv("PERMETTERE_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("PERMETTERE_API_TOKEN", "x")
    monkeypatch.setenv("PERMETTERE_TIMEOUT_SECONDS", "0.2")
    with pytest.raises(BadGateway):
        permettere.list_runs("current")
