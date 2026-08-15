"""Self-check for _overlay_storage's ingest staleness branch.

Run: python backend/test_overlay_storage.py

Guards the bug this branch exists for: a dead collector's last payload kept
rendering as current data (one Synology node showed a believable 5.2% disk
figure for 15 days). Staleness must be flagged, and the numbers must survive --
annotate, don't suppress.
"""

from __future__ import annotations

import os
import time

os.environ.setdefault("MONITOR_DB", ":memory:")
os.environ.setdefault("MONITOR_INGEST_TOKEN", "test-only-not-a-real-token")

from main import INGEST_STALE_AFTER, _overlay_ingest_liveness, _overlay_storage  # noqa: E402


def ingest(received_at: float | None) -> dict:
    payload = {
        "storage_summary": {"total_bytes": 1000, "used_bytes": 52},
        "pools": [{"total_bytes": 1000, "used_bytes": 52}],
    }
    if received_at is not None:
        payload["_received_at"] = received_at
    return payload


def test_fresh_ingest_is_not_stale() -> None:
    item: dict = {}
    _overlay_storage(item, ingest(time.time() - 30))
    assert item["ingest_stale"] is False, item
    assert 25 <= item["ingest_age"] <= 35, item
    assert item["storage_source"] == "ingest"
    assert item["disk_pct"] == 5.2


def test_old_ingest_is_stale_but_keeps_its_numbers() -> None:
    item: dict = {}
    _overlay_storage(item, ingest(time.time() - 15 * 86400))
    assert item["ingest_stale"] is True, item
    assert item["ingest_age"] > 1_000_000, item
    # Annotate, don't suppress: the figure stays so the UI can mark it stale.
    assert item["disk_pct"] == 5.2, item
    assert item["storage_source"] == "ingest"


def test_missing_timestamp_is_unknown_never_fresh() -> None:
    item: dict = {}
    _overlay_storage(item, ingest(None))
    assert item["ingest_age"] is None, item
    assert item["ingest_stale"] is True, item


def test_boundary_just_inside_and_outside_the_window() -> None:
    fresh: dict = {}
    _overlay_storage(fresh, ingest(time.time() - (INGEST_STALE_AFTER - 30)))
    assert fresh["ingest_stale"] is False, fresh

    stale: dict = {}
    _overlay_storage(stale, ingest(time.time() - (INGEST_STALE_AFTER + 30)))
    assert stale["ingest_stale"] is True, stale


def test_summary_only_ingest_still_overlays_and_flags() -> None:
    """storage_summary with an EMPTY pools list still counts as ingest data.

    The frontend picks its "pools" code path off pools.length, so this shape
    falls through to its nezha branch -- where disk_* has nonetheless been
    overwritten from ingest. storage_source is the only signal that the figures
    are ingest-derived, so it must be set here or the UI cannot mark them.
    """
    item: dict = {"disk_pct": 22.7}
    _overlay_storage(
        item,
        {
            "_received_at": time.time() - 15 * 86400,
            "storage_summary": {"total_bytes": 1000, "used_bytes": 483},
            "pools": [],
        },
    )
    assert item["storage_source"] == "ingest", item
    assert item["disk_pct"] == 48.3, item
    assert item["ingest_stale"] is True, item


def test_no_ingest_sets_no_staleness_fields() -> None:
    item: dict = {"disk_pct": 22.7}
    _overlay_storage(item, None)
    assert "ingest_stale" not in item, item
    assert item["disk_pct"] == 22.7, "nezha figure must survive untouched"


def test_stale_ingest_with_no_usable_storage_still_flags_age() -> None:
    item: dict = {"disk_pct": 22.7, "disk_total": 100}
    _overlay_storage(item, {"_received_at": time.time() - 99999, "pools": []})
    assert item["ingest_stale"] is True, item
    # No storage numbers to overlay -> nezha's figures stay, no false source tag.
    assert item["disk_pct"] == 22.7, item
    assert "storage_source" not in item, item


def test_fresh_ingest_revives_offline_nezha_row() -> None:
    from main import _overlay_ingest_liveness

    item = {"online": False, "cpu": 5.0, "disk_pct": 8.0, "health": "offline"}
    extra = {
        "_received_at": time.time() - 30,
        "system": {"mem_total": 1000, "mem_available": 800, "load1": 0.5},
    }
    _overlay_storage(item, extra)
    _overlay_ingest_liveness(item, extra)
    assert item["online"] is True, item
    assert item["nezha_offline"] is True, item
    assert item["health"] == "ok", item
    assert item["mem_pct"] == 20.0, item


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS {name}")
    print("all checks passed")
