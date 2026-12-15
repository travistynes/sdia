"""Persistence for user-created index baskets.

Baskets are stored separately from the read-only market database in a small
JSON file. Writes are atomic (temp file + ``os.replace``) and guarded by a
re-entrant lock for the single local-process use case.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.returns import DEFAULT_REBALANCE, REBALANCE_MODES
from app.strategies import DEFAULT_STRATEGY, STRATEGY_IDS

PALETTE = [
    "#5b9dff",
    "#ff6b6b",
    "#2dd4bf",
    "#fbbf24",
    "#a78bfa",
    "#f472b6",
    "#38bdf8",
    "#a3e635",
    "#fb923c",
    "#818cf8",
]

class BasketStoreError(RuntimeError):
    """Raised when the basket store is unreadable or an operation is invalid."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class BasketStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Internal file helpers
    # ------------------------------------------------------------------
    def _empty_state(self) -> dict[str, Any]:
        return {"format_version": 1, "baskets": [], "selected_basket_ids": []}

    def _read_locked(self) -> dict[str, Any]:
        if not self.path.exists():
            state = self._empty_state()
            self._write_locked(state)
            return state
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BasketStoreError(
                f"Could not read basket store at {self.path}: {exc}. "
                "Fix or remove the file and reload."
            ) from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("baskets"), list):
            raise BasketStoreError(
                f"Basket store at {self.path} has an unexpected format."
            )
        raw.setdefault("format_version", 1)
        for basket in raw["baskets"]:
            if not isinstance(basket, dict):
                continue
            if basket.get("rebalance") not in REBALANCE_MODES:
                basket["rebalance"] = DEFAULT_REBALANCE
            if basket.get("strategy") not in STRATEGY_IDS:
                basket["strategy"] = DEFAULT_STRATEGY
        known_ids = {
            basket["id"]
            for basket in raw["baskets"]
            if isinstance(basket, dict) and isinstance(basket.get("id"), str)
        }
        selected = raw.get("selected_basket_ids")
        if not isinstance(selected, list):
            selected = []
        cleaned: list[str] = []
        for basket_id in selected:
            if (
                isinstance(basket_id, str)
                and basket_id in known_ids
                and basket_id not in cleaned
            ):
                cleaned.append(basket_id)
        raw["selected_basket_ids"] = cleaned
        return raw

    def _write_locked(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.path.with_name(
            f".{self.path.name}.tmp-{os.getpid()}-{threading.get_ident()}"
        )
        try:
            temp_path.write_text(
                json.dumps(state, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            os.replace(temp_path, self.path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

    def _next_color(self, baskets: list[dict[str, Any]]) -> str:
        used = {basket.get("color") for basket in baskets}
        for color in PALETTE:
            if color not in used:
                return color
        return PALETTE[len(baskets) % len(PALETTE)]

    @staticmethod
    def _unique_name(base: str, baskets: list[dict[str, Any]]) -> str:
        existing = {basket["name"].casefold() for basket in baskets}
        if base.casefold() not in existing:
            return base
        for counter in range(2, 1000):
            suffix = f" ({counter})"
            candidate = base[: max(1, 80 - len(suffix))] + suffix
            if candidate.casefold() not in existing:
                return candidate
        raise BasketStoreError("Could not generate a unique basket name.")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._read_locked()["baskets"]

    def selected_ids(self) -> list[str]:
        """Return persisted selected basket IDs."""
        with self._lock:
            return list(self._read_locked().get("selected_basket_ids") or [])

    def set_selected_ids(self, basket_ids: list[str]) -> list[str]:
        """Persist the ordered basket selection, allowing an explicit empty list."""
        with self._lock:
            state = self._read_locked()
            known_ids = {basket["id"] for basket in state["baskets"]}
            selected: list[str] = []
            for basket_id in basket_ids:
                if (
                    isinstance(basket_id, str)
                    and basket_id in known_ids
                    and basket_id not in selected
                ):
                    selected.append(basket_id)
            state["selected_basket_ids"] = selected
            self._write_locked(state)
            return selected

    def get(self, basket_id: str) -> dict[str, Any] | None:
        with self._lock:
            for basket in self._read_locked()["baskets"]:
                if basket["id"] == basket_id:
                    return basket
            return None

    def create(
        self,
        name: str,
        weighting: str,
        tickers: list[dict[str, Any]],
        color: str | None = None,
        rebalance: str = DEFAULT_REBALANCE,
        strategy: str = DEFAULT_STRATEGY,
    ) -> dict[str, Any]:
        with self._lock:
            state = self._read_locked()
            baskets = state["baskets"]
            basket = {
                "id": uuid.uuid4().hex,
                "name": name,
                "color": color or self._next_color(baskets),
                "weighting": weighting,
                "rebalance": rebalance,
                "strategy": strategy,
                "tickers": tickers,
                "created_at": _now(),
                "updated_at": _now(),
            }
            baskets.append(basket)
            self._write_locked(state)
            return basket

    def update(
        self,
        basket_id: str,
        name: str,
        weighting: str,
        tickers: list[dict[str, Any]],
        color: str | None = None,
        rebalance: str = DEFAULT_REBALANCE,
        strategy: str = DEFAULT_STRATEGY,
    ) -> dict[str, Any]:
        with self._lock:
            state = self._read_locked()
            for basket in state["baskets"]:
                if basket["id"] == basket_id:
                    basket["name"] = name
                    basket["weighting"] = weighting
                    basket["rebalance"] = rebalance
                    basket["strategy"] = strategy
                    basket["tickers"] = tickers
                    if color:
                        basket["color"] = color
                    basket["updated_at"] = _now()
                    self._write_locked(state)
                    return basket
            raise BasketStoreError(f"Basket {basket_id!r} was not found.")

    def delete(self, basket_id: str) -> bool:
        with self._lock:
            state = self._read_locked()
            before = len(state["baskets"])
            state["baskets"] = [
                basket for basket in state["baskets"] if basket["id"] != basket_id
            ]
            if len(state["baskets"]) == before:
                return False
            self._write_locked(state)
            return True

    def update_strategy(self, basket_id: str, strategy: str) -> dict[str, Any]:
        """Change only the investment strategy, leaving constituents untouched."""
        with self._lock:
            state = self._read_locked()
            for basket in state["baskets"]:
                if basket["id"] == basket_id:
                    basket["strategy"] = strategy
                    basket["updated_at"] = _now()
                    self._write_locked(state)
                    return basket
            raise BasketStoreError(f"Basket {basket_id!r} was not found.")

    def duplicate(self, basket_id: str) -> dict[str, Any]:
        with self._lock:
            state = self._read_locked()
            source = next(
                (basket for basket in state["baskets"] if basket["id"] == basket_id),
                None,
            )
            if source is None:
                raise BasketStoreError(f"Basket {basket_id!r} was not found.")
            name = self._unique_name(
                f"{source['name']} (copy)"[:80], state["baskets"]
            )
            basket = {
                "id": uuid.uuid4().hex,
                "name": name,
                "color": self._next_color(state["baskets"]),
                "weighting": source["weighting"],
                "rebalance": source.get("rebalance", DEFAULT_REBALANCE),
                "strategy": source.get("strategy", DEFAULT_STRATEGY),
                "tickers": [dict(ticker) for ticker in source["tickers"]],
                "created_at": _now(),
                "updated_at": _now(),
            }
            state["baskets"].append(basket)
            self._write_locked(state)
            return basket


def seed_sample_baskets(
    store: BasketStore, tickers: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Create a few sample baskets from the sectors in the current database.

    Samples are intentionally derived from whatever data is available, so a new
    database with renamed sectors or a changed constituent list cannot leave the
    UI with pre-seeded baskets referencing missing tickers. Existing basket
    stores are never modified.
    """
    if store.path.exists() or not tickers:
        return []

    groups: dict[str, list[str]] = {}
    for row in tickers:
        ticker = str(row.get("ticker") or "").strip()
        if not ticker:
            continue
        sector = str(row.get("sector") or "Unclassified")
        groups.setdefault(sector, []).append(ticker)
    if not groups:
        return []

    ordered = sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
    samples: list[tuple[str, list[str]]] = []
    used: set[str] = set()

    sector, symbols = ordered[0]
    primary = sorted(symbols)[:5]
    if primary:
        samples.append((f"{sector} sample", primary))
        used.update(primary)
    if len(primary) >= 2:
        samples.append((f"{sector} ex-{primary[0]}", primary[1:]))

    for other_sector, other_symbols in ordered[1:]:
        extra = [ticker for ticker in sorted(other_symbols) if ticker not in used][:5]
        if extra:
            samples.append((f"{other_sector} sample", extra))
            used.update(extra)
            break

    if len(samples) < 3:
        remaining = [
            row["ticker"]
            for row in sorted(tickers, key=lambda item: str(item.get("ticker")))
            if row.get("ticker") and row["ticker"] not in used
        ]
        extra = [ticker for ticker in remaining if ticker not in used][:5]
        if extra:
            samples.append(("Broad sample", extra))

    created: list[dict[str, Any]] = []
    for index, (name, sample_tickers) in enumerate(samples[:3]):
        created.append(
            store.create(
                name=name[:80],
                weighting="equal",
                tickers=[
                    {"ticker": ticker, "weight": 1.0, "excluded": False}
                    for ticker in sample_tickers
                ],
                color=PALETTE[index % len(PALETTE)],
                rebalance=DEFAULT_REBALANCE,
                strategy=DEFAULT_STRATEGY,
            )
        )
    return created
