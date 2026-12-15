"""Tests for basket persistence and data-aware sample seeding."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.baskets import PALETTE, BasketStore, BasketStoreError, seed_sample_baskets

TICKERS = [
    {"ticker": "AAA", "weight": 1.0, "excluded": False},
    {"ticker": "BBB", "weight": 2.0, "excluded": False},
]

SAMPLE_ROWS = [
    {"ticker": ticker, "sector": sector}
    for ticker, sector in [
        ("AAA", "Zeta"),
        ("BBB", "Zeta"),
        ("CCC", "Zeta"),
        ("DDD", "Zeta"),
        ("EEE", "Omega"),
        ("FFF", "Omega"),
    ]
]


def test_sample_baskets_are_built_from_supplied_data(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path)

    created = seed_sample_baskets(store, SAMPLE_ROWS)

    assert 1 <= len(created) <= 3
    assert path.exists()
    assert len({basket["color"] for basket in created}) == len(created)
    assert all(basket["color"] in PALETTE for basket in created)
    assert all(basket["rebalance"] == "quarterly" for basket in created)
    assert all(
        ticker["ticker"] in {row["ticker"] for row in SAMPLE_ROWS}
        for basket in created
        for ticker in basket["tickers"]
    )
    # Names are derived from the supplied sector values, not a hardcoded list.
    assert all(
        any(row["sector"] in basket["name"] for row in SAMPLE_ROWS)
        or basket["name"] == "Broad sample"
        for basket in created
    )

    # A second call must not add more samples once the store exists.
    assert seed_sample_baskets(store, SAMPLE_ROWS) == []
    assert len(store.list()) == len(created)


def test_sample_seeding_handles_empty_or_existing_store(tmp_path: Path):
    store = BasketStore(tmp_path / "empty.json")
    assert seed_sample_baskets(store, []) == []
    assert store.list() == []

    store.create("Existing", "equal", TICKERS)
    assert seed_sample_baskets(store, SAMPLE_ROWS) == []
    assert [basket["name"] for basket in store.list()] == ["Existing"]


def test_missing_file_creates_empty_store(tmp_path: Path):
    store = BasketStore(tmp_path / "baskets.json")
    assert store.list() == []


def test_create_update_delete_and_persistence(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path)

    created = store.create(
        name="My Basket", weighting="custom", tickers=TICKERS, color="#123456"
    )
    assert created["id"]
    assert created["name"] == "My Basket"
    assert created["color"] == "#123456"
    assert created["rebalance"] == "quarterly"
    assert created["strategy"] == "buy_and_hold"
    assert created["tickers"] == TICKERS

    reloaded = BasketStore(path)
    assert len(reloaded.list()) == 1
    assert reloaded.get(created["id"])["name"] == "My Basket"

    updated = reloaded.update(
        created["id"],
        name="Renamed",
        weighting="equal",
        tickers=[{"ticker": "CCC", "weight": 1.0, "excluded": True}],
        rebalance="monthly",
        strategy="buy_and_hold",
    )
    assert updated["name"] == "Renamed"
    assert updated["weighting"] == "equal"
    assert updated["rebalance"] == "monthly"
    assert updated["strategy"] == "buy_and_hold"
    assert updated["created_at"] == created["created_at"]

    assert reloaded.delete(created["id"]) is True
    assert reloaded.delete(created["id"]) is False
    assert reloaded.list() == []


def test_duplicate_basket_gets_unique_name_and_new_color(tmp_path: Path):
    store = BasketStore(tmp_path / "baskets.json")
    first = store.create("Tech", "equal", TICKERS)

    copy = store.duplicate(first["id"])

    assert copy["id"] != first["id"]
    assert copy["name"] == "Tech (copy)"
    assert copy["tickers"] == TICKERS
    assert copy["rebalance"] == "quarterly"
    assert copy["strategy"] == "buy_and_hold"
    assert copy["color"] != first["color"]

    second_copy = store.duplicate(first["id"])
    assert second_copy["name"] == "Tech (copy) (2)"


def test_strategy_selection_persists_and_is_copied(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path)
    basket = store.create(
        "Momentum basket",
        "equal",
        TICKERS,
        strategy="buy_and_hold",
    )

    assert BasketStore(path).get(basket["id"])["strategy"] == "buy_and_hold"
    assert store.duplicate(basket["id"])["strategy"] == "buy_and_hold"


def test_update_strategy_leaves_the_rest_of_the_basket_unchanged(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path)
    basket = store.create("Momentum basket", "custom", TICKERS, color="#123456")

    updated = store.update_strategy(basket["id"], "buy_and_hold")

    assert updated["strategy"] == "buy_and_hold"
    assert updated["name"] == basket["name"]
    assert updated["weighting"] == basket["weighting"]
    assert updated["tickers"] == basket["tickers"]
    assert updated["color"] == basket["color"]
    assert BasketStore(path).get(basket["id"])["strategy"] == "buy_and_hold"

    with pytest.raises(BasketStoreError, match="not found"):
        store.update_strategy("does-not-exist", "buy_and_hold")


def test_duplicate_missing_basket_raises(tmp_path: Path):
    store = BasketStore(tmp_path / "baskets.json")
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
    store = BasketStore(path)

    assert store.get("legacy")["rebalance"] == "quarterly"
    assert store.get("legacy")["strategy"] == "buy_and_hold"
    assert store.selected_ids() == []


def test_corrupt_store_raises_clear_error(tmp_path: Path):
    path = tmp_path / "baskets.json"
    path.write_text("this is not json", encoding="utf-8")
    store = BasketStore(path)

    with pytest.raises(BasketStoreError, match="Could not read basket store"):
        store.list()


def test_removed_daily_momentum_strategy_normalizes_to_buy_and_hold(tmp_path: Path):
    path = tmp_path / "baskets.json"
    path.write_text(
        json.dumps(
            {
                "format_version": 1,
                "baskets": [
                    {
                        "id": "legacy-momentum",
                        "name": "Legacy momentum",
                        "color": "#2563eb",
                        "weighting": "equal",
                        "rebalance": "quarterly",
                        "strategy": "daily_momentum",
                        "tickers": TICKERS,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    stored = BasketStore(path).get("legacy-momentum")
    assert stored["strategy"] == "buy_and_hold"


def test_basket_selection_persists_and_can_be_empty(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path)
    first = store.create("One", "equal", TICKERS)
    second = store.create("Two", "equal", TICKERS)
    third = store.create("Three", "equal", TICKERS)

    assert store.selected_ids() == []
    selected = store.set_selected_ids(
        [third["id"], first["id"], "missing", second["id"], first["id"]]
    )
    assert selected == [third["id"], first["id"], second["id"]]
    assert BasketStore(path).selected_ids() == selected

    assert store.set_selected_ids([]) == []
    assert BasketStore(path).selected_ids() == []


def test_store_file_has_versioned_atomic_format(tmp_path: Path):
    path = tmp_path / "baskets.json"
    store = BasketStore(path)
    store.create("One", "equal", TICKERS)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["format_version"] == 1
    assert len(payload["baskets"]) == 1
    assert not list(tmp_path.glob(".*tmp*"))
