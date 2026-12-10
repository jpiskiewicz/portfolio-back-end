"""Proxy client for the Permettere runs read API.

Upstream contract (bearer-token protected):
  GET /api/runs?state=current|past
  GET /api/runs/{id}
  GET /api/runs/{id}/log  (text/event-stream)

Run JSON fields used by the dashboard:
  id, sha, title (commit_title accepted as alias), actor, status,
  created_at / started_at / finished_at / updated_at

List responses are wrapped as {"runs": [...]}.
"""

from __future__ import annotations

import os
import re
from typing import Any, Iterator

import requests
from flask import Response, jsonify, stream_with_context
from werkzeug.exceptions import BadGateway, NotFound, ServiceUnavailable

RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
VALID_STATES = frozenset({"current", "past"})
VALID_STATUSES = frozenset(
    {"queued", "in_progress", "success", "failure", "cancelled"}
)


def base_url() -> str:
    return (os.environ.get("PERMETTERE_BASE_URL") or "").rstrip("/")


def api_token() -> str:
    return os.environ.get("PERMETTERE_API_TOKEN") or ""


def request_timeout() -> float:
    return float(os.environ.get("PERMETTERE_TIMEOUT_SECONDS", "30"))


def is_configured() -> bool:
    return bool(base_url() and api_token())


def is_safe_run_id(run_id: str) -> bool:
    if not run_id or run_id in (".", "..") or "/" in run_id or "\\" in run_id:
        return False
    return bool(RUN_ID_RE.fullmatch(run_id))


def _auth_headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_token()}",
        "Accept": "application/json",
    }


def _upstream(path: str) -> str:
    root = base_url()
    if not root:
        raise ServiceUnavailable("permettere not configured")
    if not path.startswith("/"):
        path = "/" + path
    return root + path


def _normalize_run(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    run_id = raw.get("id")
    if not isinstance(run_id, str) or not run_id:
        return None
    # Final contract uses `title`; current Permettere branch still emits commit_title.
    title = raw.get("title")
    if title is None:
        title = raw.get("commit_title")
    status = raw.get("status") or ""
    return {
        "id": run_id,
        "sha": raw.get("sha") or "",
        "title": title or "",
        "actor": raw.get("actor") or "",
        "status": status if status in VALID_STATUSES else status,
        "created_at": raw.get("created_at"),
        "started_at": raw.get("started_at"),
        "finished_at": raw.get("finished_at"),
        "updated_at": raw.get("updated_at"),
        "owner": raw.get("owner"),
        "repo": raw.get("repo"),
        "pr_number": raw.get("pr_number"),
        "check_run_id": raw.get("check_run_id"),
    }


def list_runs(state: str) -> list[dict[str, Any]]:
    if state not in VALID_STATES:
        raise ValueError("state must be current or past")
    if not is_configured():
        raise ServiceUnavailable("permettere not configured")
    url = _upstream("/api/runs")
    try:
        resp = requests.get(
            url,
            params={"state": state},
            headers=_auth_headers(),
            timeout=request_timeout(),
        )
    except requests.RequestException as exc:
        raise BadGateway(f"permettere unreachable: {exc}") from exc
    if resp.status_code == 404:
        raise NotFound("not found")
    if resp.status_code >= 400:
        raise BadGateway(f"permettere error: {resp.status_code}")
    try:
        payload = resp.json()
    except ValueError as exc:
        raise BadGateway("permettere returned invalid JSON") from exc
    if isinstance(payload, dict) and "runs" in payload:
        items = payload["runs"]
    else:
        items = payload
    if not isinstance(items, list):
        raise BadGateway("permettere returned unexpected list payload")
    out: list[dict[str, Any]] = []
    for item in items:
        normalized = _normalize_run(item)
        if normalized is not None:
            out.append(normalized)
    return out


def get_run(run_id: str) -> dict[str, Any]:
    if not is_safe_run_id(run_id):
        raise NotFound("not found")
    if not is_configured():
        raise ServiceUnavailable("permettere not configured")
    url = _upstream(f"/api/runs/{run_id}")
    try:
        resp = requests.get(
            url,
            headers=_auth_headers(),
            timeout=request_timeout(),
        )
    except requests.RequestException as exc:
        raise BadGateway(f"permettere unreachable: {exc}") from exc
    if resp.status_code == 404:
        raise NotFound("not found")
    if resp.status_code >= 400:
        raise BadGateway(f"permettere error: {resp.status_code}")
    try:
        payload = resp.json()
    except ValueError as exc:
        raise BadGateway("permettere returned invalid JSON") from exc
    normalized = _normalize_run(payload)
    if normalized is None:
        raise BadGateway("permettere returned unexpected run payload")
    return normalized


def stream_log(run_id: str) -> Response:
    """Proxy the upstream SSE log stream without buffering the body."""
    if not is_safe_run_id(run_id):
        raise NotFound("not found")
    if not is_configured():
        raise ServiceUnavailable("permettere not configured")
    url = _upstream(f"/api/runs/{run_id}/log")
    headers = {
        "Authorization": f"Bearer {api_token()}",
        "Accept": "text/event-stream",
    }

    try:
        upstream = requests.get(
            url,
            headers=headers,
            stream=True,
            timeout=(request_timeout(), None),
        )
    except requests.RequestException as exc:
        raise BadGateway(f"permettere unreachable: {exc}") from exc

    if upstream.status_code == 404:
        upstream.close()
        raise NotFound("not found")
    if upstream.status_code >= 400:
        upstream.close()
        raise BadGateway(f"permettere error: {upstream.status_code}")

    def generate() -> Iterator[bytes]:
        try:
            for chunk in upstream.iter_content(chunk_size=1024):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    # stream_with_context needs an active request; fall back for unit tests.
    try:
        from flask import has_request_context

        body: Iterator[bytes] = (
            stream_with_context(generate()) if has_request_context() else generate()
        )
    except Exception:
        body = generate()

    content_type = upstream.headers.get("Content-Type", "text/event-stream")
    resp = Response(
        body,
        status=upstream.status_code,
        content_type=content_type,
    )
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Accel-Buffering"] = "no"
    resp.headers["Connection"] = "keep-alive"
    return resp


def list_runs_response(state: str):
    try:
        return jsonify(list_runs(state))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
