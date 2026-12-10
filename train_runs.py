"""Training-run metrics loader with periodic in-memory cache for recent runs."""

from __future__ import annotations

import os
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

RUN_ID_RE = re.compile(r"^[0-9]{2}-[0-9]{2}-[0-9]{4}-[A-Za-z0-9._-]+$")
EPOCH_RE = re.compile(r"^Epoch\s+(\d+)\s*/\s*(\d+)\s*,?\s*(.*)$")
FIELD_RE = re.compile(r"([^,]+?):\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)")

# Stable keys used in the API / frontend.
METRIC_ALIASES = {
    "Train Loss": "train_loss",
    "Epoch Validation Dice": "val_soft_dice",
    "Learning rate": "learning_rate",
    "Training BCE": "train_bce",
    "Training soft Dice": "train_soft_dice",
    "Training hard Dice": "train_hard_dice",
    "Validation BCE": "val_bce",
    "Validation hard Dice": "val_hard_dice",
    "Validation precision": "val_precision",
    "Validation recall": "val_recall",
}

METRIC_LABELS = {
    "train_loss": "Train Loss",
    "val_soft_dice": "Epoch Validation Dice",
    "learning_rate": "Learning rate",
    "train_bce": "Training BCE",
    "train_soft_dice": "Training soft Dice",
    "train_hard_dice": "Training hard Dice",
    "val_bce": "Validation BCE",
    "val_hard_dice": "Validation hard Dice",
    "val_precision": "Validation precision",
    "val_recall": "Validation recall",
}


def runs_root() -> Path:
    return Path(os.environ.get("TRAIN_RUNS_ROOT", "/app/runs"))


def max_age_days() -> int:
    return int(os.environ.get("TRAIN_RUNS_MAX_AGE_DAYS", "7"))


def refresh_seconds() -> float:
    return float(os.environ.get("TRAIN_RUNS_REFRESH_SECONDS", "60"))


def is_safe_run_id(run_id: str) -> bool:
    if not run_id or run_id in (".", "..") or "/" in run_id or "\\" in run_id:
        return False
    return bool(RUN_ID_RE.fullmatch(run_id))


def parse_run_date(run_id: str) -> date | None:
    try:
        return datetime.strptime(run_id[:10], "%d-%m-%Y").date()
    except ValueError:
        return None


def display_name(run_id: str) -> str:
    if len(run_id) > 11 and run_id[10] == "-":
        return run_id[11:]
    return run_id


def is_recent(run_id: str, *, today: date | None = None, max_days: int | None = None) -> bool:
    started = parse_run_date(run_id)
    if started is None:
        return False
    ref = today or date.today()
    limit = max_days if max_days is not None else max_age_days()
    return (ref - started) <= timedelta(days=limit)


def parse_eval_scores(text: str) -> dict[str, list[dict[str, float | int]]]:
    metrics: dict[str, list[dict[str, float | int]]] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = EPOCH_RE.match(line)
        if not match:
            continue
        epoch = int(match.group(1))
        rest = match.group(3)
        for label, value_s in FIELD_RE.findall(rest):
            key = METRIC_ALIASES.get(label.strip())
            if not key:
                continue
            metrics.setdefault(key, []).append({"epoch": epoch, "value": float(value_s)})
    return metrics


def load_run_from_dir(run_dir: Path) -> dict[str, Any] | None:
    run_id = run_dir.name
    if not is_safe_run_id(run_id):
        return None
    scores_path = run_dir / "eval_scores.txt"
    if not scores_path.is_file():
        return None
    try:
        text = scores_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    metrics = parse_eval_scores(text)
    epochs = 0
    for series in metrics.values():
        if series:
            epochs = max(epochs, max(int(p["epoch"]) for p in series))
    started = parse_run_date(run_id)
    return {
        "id": run_id,
        "name": display_name(run_id),
        "started_at": started.isoformat() if started else None,
        "epochs": epochs,
        "metrics": metrics,
    }


def _summary(run: dict[str, Any], *, cached: bool) -> dict[str, Any]:
    return {
        "id": run["id"],
        "name": run["name"],
        "started_at": run["started_at"],
        "epochs": run["epochs"],
        "cached": cached,
    }


class TrainRunsCache:
    def __init__(
        self,
        root: Path | None = None,
        *,
        max_days: int | None = None,
        refresh_interval: float | None = None,
        autostart: bool = True,
    ):
        self.root = root if root is not None else runs_root()
        self.max_days = max_days if max_days is not None else max_age_days()
        self.refresh_interval = (
            refresh_interval if refresh_interval is not None else refresh_seconds()
        )
        self._lock = threading.RLock()
        self._summaries: list[dict[str, Any]] = []
        self._details: dict[str, dict[str, Any]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.refresh()
        if autostart and self.refresh_interval > 0:
            self.start()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="train-runs-cache", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)

    def _loop(self) -> None:
        while not self._stop.wait(self.refresh_interval):
            try:
                self.refresh()
            except Exception:
                # Keep the daemon alive; next tick retries.
                continue

    def refresh(self) -> None:
        root = self.root
        summaries: list[dict[str, Any]] = []
        details: dict[str, dict[str, Any]] = {}
        today = date.today()

        if root.is_dir():
            for entry in root.iterdir():
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                if not is_safe_run_id(entry.name):
                    continue
                started = parse_run_date(entry.name)
                recent = is_recent(entry.name, today=today, max_days=self.max_days)
                if recent:
                    run = load_run_from_dir(entry)
                    if run is None:
                        continue
                    details[run["id"]] = run
                    summaries.append(_summary(run, cached=True))
                else:
                    # Lightweight list entry without reading scores off the HDD.
                    summaries.append(
                        {
                            "id": entry.name,
                            "name": display_name(entry.name),
                            "started_at": started.isoformat() if started else None,
                            "epochs": 0,
                            "cached": False,
                        }
                    )

        summaries.sort(
            key=lambda item: (item.get("started_at") or "", item["id"]),
            reverse=True,
        )

        with self._lock:
            self._summaries = summaries
            self._details = details

    def list_runs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._summaries]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        if not is_safe_run_id(run_id):
            return None
        with self._lock:
            cached = self._details.get(run_id)
            if cached is not None:
                return {
                    "id": cached["id"],
                    "name": cached["name"],
                    "started_at": cached["started_at"],
                    "epochs": cached["epochs"],
                    "metrics": {
                        key: [dict(point) for point in series]
                        for key, series in cached["metrics"].items()
                    },
                }

        run_dir = (self.root / run_id).resolve()
        try:
            run_dir.relative_to(self.root.resolve())
        except ValueError:
            return None
        if not run_dir.is_dir():
            return None
        return load_run_from_dir(run_dir)
