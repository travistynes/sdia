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

PALETTE = [
    "#2563eb",
    "#dc2626",
    "#059669",
    "#d97706",
    "#7c3aed",
    "#db2777",
    "#0891b2",
    "#65a30d",
    "#ea580c",
    "#4f46e5",
]

DEFAULT_BASKETS = [
    {
        "name": "Mega-Cap Tech",
        "weighting": "equal",
        "tickers": ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META"],
    },
    {
        "name": "Mega-Cap Tech ex-AAPL",
        "weighting": "equal",
        "tickers": ["MSFT", "NVDA", "AMZN", "GOOGL", "META"],
    },
    {
        "name": "Defensive Core",
        "weighting": "equal",
        "tickers": ["JNJ", "PG", "KO", "PEP", "COST"],
    },
]


class BasketStoreError(RuntimeError):
    """Raised when the basket store is unreadable or an operation is invalid."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class BasketStore:
    def __init__(self, path: str | Path, seed_samples: bool = True) -> None:
        self.path = Path(path).expanduser().resolve()
        self.seed_samples = seed_samples
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # Internal file helpers
    # ------------------------------------------------------------------
    def _empty_state(self) -> dict[str, Any]:
        return {"format_version": 1, "baskets": []}

    def _seed_state(self) -> dict[str, Any]:
        state = self._empty_state()
        for index, seed in enumerate(DEFAULT_BASKETS):
            state["baskets"].append(
                {
                    "id": uuid.uuid4().hex,
                    "name": seed["name"],
                    "color": PALETTE[index % len(PALETTE)],
                    "weighting": seed["weighting"],
                    "rebalance": DEFAULT_REBALANCE,
                    "tickers": [
                        {"ticker": ticker, "weight": 1.0, "excluded": False}
                        for ticker in seed["tickers"]
                    ],
                    "created_at": _now(),
                    "updated_at": _now(),
                }
            )
        return state

    def _read_locked(self) -> dict[str, Any]:
        if not self.path.exists():
            state = self._seed_state() if self.seed_samples else self._empty_state()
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
    ) -> dict[str, Any]:
        with self._lock:
            state = self._read_locked()
            for basket in state["baskets"]:
                if basket["id"] == basket_id:
                    basket["name"] = name
                    basket["weighting"] = weighting
                    basket["rebalance"] = rebalance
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
                "tickers": [dict(ticker) for ticker in source["tickers"]],
                "created_at": _now(),
                "updated_at": _now(),
            }
            state["baskets"].append(basket)
            self._write_locked(state)
            return basket
