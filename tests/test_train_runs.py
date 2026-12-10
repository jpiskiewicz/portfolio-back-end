from datetime import date
from pathlib import Path

from freezegun import freeze_time

from train_runs import (
    TrainRunsCache,
    is_recent,
    is_safe_run_id,
    parse_eval_scores,
    parse_run_date,
)


FULL_LINE = (
    "Epoch 1/20, Train Loss: 0.446034, Epoch Validation Dice: 0.241482, "
    "Learning rate: 0.000100, Training BCE: 0.202431, Training soft Dice: 0.310363, "
    "Training hard Dice: 0.383868, Validation BCE: 0.226901, Validation hard Dice: 0.408391, "
    "Validation precision: 0.603464, Validation recall: 0.636072"
)

LEGACY_LINE = "Epoch 1/50, Train Loss: 0.999906, Epoch Validation Dice: 0.323036"


def test_parse_eval_scores_full_format():
    metrics = parse_eval_scores(FULL_LINE + "\n")
    assert set(metrics) == {
        "train_loss",
        "val_soft_dice",
        "learning_rate",
        "train_bce",
        "train_soft_dice",
        "train_hard_dice",
        "val_bce",
        "val_hard_dice",
        "val_precision",
        "val_recall",
    }
    assert metrics["train_loss"] == [{"epoch": 1, "value": 0.446034}]
    assert metrics["val_recall"] == [{"epoch": 1, "value": 0.636072}]


def test_parse_eval_scores_legacy_format():
    metrics = parse_eval_scores(LEGACY_LINE + "\n")
    assert set(metrics) == {"train_loss", "val_soft_dice"}
    assert metrics["train_loss"][0]["epoch"] == 1
    assert metrics["val_soft_dice"][0]["value"] == 0.323036


def test_is_safe_run_id():
    assert is_safe_run_id("07-12-2026-20-bce-and-dice-metrics")
    assert not is_safe_run_id("../etc/passwd")
    assert not is_safe_run_id("07-12-2026-foo/bar")
    assert not is_safe_run_id("..")
    assert not is_safe_run_id("no-date-prefix")


def test_parse_run_date_and_recent():
    assert parse_run_date("07-12-2026-20-bce-and-dice-metrics") == date(2026, 12, 7)
    assert is_recent("07-12-2026-run", today=date(2026, 12, 7), max_days=7)
    assert is_recent("01-12-2026-run", today=date(2026, 12, 7), max_days=7)
    assert not is_recent("29-11-2026-run", today=date(2026, 12, 7), max_days=7)


def _write_run(root: Path, run_id: str, text: str) -> None:
    d = root / run_id
    d.mkdir(parents=True)
    (d / "eval_scores.txt").write_text(text, encoding="utf-8")


@freeze_time("2026-12-07")
def test_cache_lists_all_caches_recent_only(tmp_path: Path):
    _write_run(tmp_path, "07-12-2026-recent", FULL_LINE + "\n")
    _write_run(tmp_path, "22-11-2026-old", LEGACY_LINE + "\n")

    cache = TrainRunsCache(root=tmp_path, max_days=7, refresh_interval=0, autostart=False)
    listed = {item["id"]: item for item in cache.list_runs()}
    assert listed["07-12-2026-recent"]["cached"] is True
    assert listed["07-12-2026-recent"]["epochs"] == 1
    assert listed["22-11-2026-old"]["cached"] is False
    assert listed["22-11-2026-old"]["epochs"] == 0

    recent = cache.get_run("07-12-2026-recent")
    assert recent is not None
    assert "train_bce" in recent["metrics"]

    old = cache.get_run("22-11-2026-old")
    assert old is not None
    assert set(old["metrics"]) == {"train_loss", "val_soft_dice"}
    assert old["epochs"] == 1


@freeze_time("2026-12-07")
def test_get_run_rejects_unsafe_ids(tmp_path: Path):
    cache = TrainRunsCache(root=tmp_path, max_days=7, refresh_interval=0, autostart=False)
    assert cache.get_run("../secrets") is None
    assert cache.get_run("not-a-valid-id") is None
