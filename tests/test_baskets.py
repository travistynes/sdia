"""Tests for basket persistence."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.baskets import DEFAULT_BASKETS, PALETTE, BasketStore, BasketStoreError

TICKERS = [
    {"ticker": "AAA", "weight": 1.0, "excluded": False},
    {"ticker": "BBB", "weight": 2.0, "excluded": False},
]


def test_missing_file_is_seeded_with_sample_baskets(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path, seed_samples=True)

    baskets = store.list()

    assert len(baskets) == len(DEFAULT_BASKETS)
    assert [basket["name"] for basket in baskets] == [item["name"] for item in DEFAULT_BASKETS]
    assert len({basket["color"] for basket in baskets}) == len(baskets)
    assert all(basket["color"] in PALETTE for basket in baskets)
    assert all(basket["rebalance"] == "quarterly" for basket in baskets)
    assert path.exists()


def test_no_seed_creates_empty_store(tmp_path: Path):
    store = BasketStore(tmp_path / "baskets.json", seed_samples=False)
    assert store.list() == []


def test_create_update_delete_and_persistence(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path, seed_samples=False)

    created = store.create(
        name="My Basket", weighting="custom", tickers=TICKERS, color="#123456"
    )
    assert created["id"]
    assert created["name"] == "My Basket"
    assert created["color"] == "#123456"
    assert created["rebalance"] == "quarterly"
    assert created["tickers"] == TICKERS

    reloaded = BasketStore(path, seed_samples=False)
    assert len(reloaded.list()) == 1
    assert reloaded.get(created["id"])["name"] == "My Basket"

    updated = reloaded.update(
        created["id"],
        name="Renamed",
        weighting="equal",
        tickers=[{"ticker": "CCC", "weight": 1.0, "excluded": True}],
        rebalance="monthly",
    )
    assert updated["name"] == "Renamed"
    assert updated["weighting"] == "equal"
    assert updated["rebalance"] == "monthly"
    assert updated["created_at"] == created["created_at"]

    assert reloaded.delete(created["id"]) is True
    assert reloaded.delete(created["id"]) is False
    assert reloaded.list() == []


def test_duplicate_basket_gets_unique_name_and_new_color(tmp_path: Path):
    store = BasketStore(tmp_path / "baskets.json", seed_samples=False)
    first = store.create("Tech", "equal", TICKERS)

    copy = store.duplicate(first["id"])

    assert copy["id"] != first["id"]
    assert copy["name"] == "Tech (copy)"
    assert copy["tickers"] == TICKERS
    assert copy["rebalance"] == "quarterly"
    assert copy["color"] != first["color"]

    second_copy = store.duplicate(first["id"])
    assert second_copy["name"] == "Tech (copy) (2)"


def test_duplicate_missing_basket_raises(tmp_path: Path):
    store = BasketStore(tmp_path / "baskets.json", seed_samples=False)
    with pytest.raises(BasketStoreError, match="not found"):
        store.duplicate("does-not-exist")


def test_old_store_without_rebalance_is_migrated_in_memory(tmp_path: Path):
    path = tmp_path / "baskets.json"
    path.write_text(
        json.dumps(
            {
                "format_version": 1,
                "baskets": [
                    {
                        "id": "legacy",
                        "name": "Legacy basket",
                        "color": "#2563eb",
                        "weighting": "equal",
                        "tickers": TICKERS,
                        "created_at": "2020-01-01T00:00:00+00:00",
                        "updated_at": "2020-01-01T00:00:00+00:00",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    store = BasketStore(path, seed_samples=False)

    assert store.get("legacy")["rebalance"] == "quarterly"


def test_corrupt_store_raises_clear_error(tmp_path: Path):
    path = tmp_path / "baskets.json"
    path.write_text("this is not json", encoding="utf-8")
    store = BasketStore(path, seed_samples=False)

    with pytest.raises(BasketStoreError, match="Could not read basket store"):
        store.list()


def test_store_file_has_versioned_atomic_format(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path, seed_samples=False)
    store.create("One", "equal", TICKERS)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["format_version"] == 1
    assert len(payload["baskets"]) == 1
    assert not list(tmp_path.glob(".*tmp*"))
