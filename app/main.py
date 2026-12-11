"""Basket Lab FastAPI application."""

from __future__ import annotations

import math
import os
import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.baskets import PALETTE, BasketStore, BasketStoreError
from app.db import DatabaseError, StockDatabase
from app.returns import (
    DISCLAIMER,
    MODE_LABELS,
    BasketSpec,
    ComputationError,
    TickerSpec,
    compare_baskets,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = Path(__file__).resolve().parent / "static"
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

Weighting = Literal["equal", "custom"]
Rebalance = Literal["none", "monthly", "quarterly", "annual"]
DisplayMode = Literal["pct", "growth_10k", "base_100"]


# ----------------------------------------------------------------------
# Request models
# ----------------------------------------------------------------------
class TickerInput(BaseModel):
    ticker: str
    weight: float | None = None
    excluded: bool = False


class BasketPayload(BaseModel):
    name: str = ""
    weighting: Weighting = "equal"
    rebalance: Rebalance = "quarterly"
    color: str | None = None
    tickers: list[TickerInput] = Field(default_factory=list)

    model_config = {"extra": "ignore"}


class CompareBasket(BasketPayload):
    id: str | None = None


class CompareRequest(BaseModel):
    start: date
    end: date
    mode: DisplayMode = "pct"
    baskets: list[CompareBasket] = Field(default_factory=list)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _safe_color(color: str | None, fallback: str) -> str:
    if color and HEX_COLOR.match(color):
        return color.lower()
    return fallback


def _normalized_tickers(
    payload: BasketPayload, known_tickers: set[str] | None = None
) -> list[dict[str, Any]]:
    """Validate/deduplicate tickers and store a canonical representation."""
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    unknown: list[str] = []
    for item in payload.tickers:
        ticker = item.ticker.strip().upper()
        if not ticker:
            raise HTTPException(status_code=422, detail="Ticker symbols cannot be blank.")
        if ticker in seen:
            raise HTTPException(
                status_code=422, detail=f"Duplicate ticker in basket: {ticker}."
            )
        seen.add(ticker)
        weight = 1.0 if item.weight is None else float(item.weight)
        if not math.isfinite(weight):
            raise HTTPException(
                status_code=422, detail=f"Weight for {ticker} must be a finite number."
            )
        if weight < 0:
            raise HTTPException(
                status_code=422, detail=f"Weight for {ticker} cannot be negative."
            )
        if known_tickers is not None and ticker not in known_tickers:
            unknown.append(ticker)
        result.append(
            {"ticker": ticker, "weight": round(weight, 8), "excluded": bool(item.excluded)}
        )
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Unknown ticker(s) not found in stocks.sqlite: "
                f"{', '.join(sorted(unknown))}."
            ),
        )
    return result


def _validated_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="Basket name is required.")
    if len(cleaned) > 80:
        raise HTTPException(
            status_code=422, detail="Basket name must be 80 characters or fewer."
        )
    return cleaned


def _spec_from_payload(
    payload: CompareBasket, index: int, fallback_color: str
) -> BasketSpec:
    name = (payload.name or "").strip() or f"Basket {index + 1}"
    tickers = _normalized_tickers(payload)
    return BasketSpec(
        id=payload.id or f"preview-{index}",
        name=name[:80],
        color=_safe_color(payload.color, fallback_color),
        weighting=payload.weighting,
        rebalance=payload.rebalance,
        tickers=tuple(
            TickerSpec(
                ticker=item["ticker"],
                weight=item["weight"],
                excluded=item["excluded"],
            )
            for item in tickers
        ),
    )


# ----------------------------------------------------------------------
# App factory
# ----------------------------------------------------------------------
def create_app(
    db_path: str | Path | None = None,
    baskets_path: str | Path | None = None,
    seed_samples: bool = True,
) -> FastAPI:
    resolved_db = Path(
        db_path or os.environ.get("SDIA_DB_PATH") or (PROJECT_ROOT / "stocks.sqlite")
    )
    resolved_baskets = Path(
        baskets_path
        or os.environ.get("SDIA_BASKETS_PATH")
        or (PROJECT_ROOT / "app" / "data" / "baskets.json")
    )

    db = StockDatabase(resolved_db)
    store = BasketStore(resolved_baskets, seed_samples=seed_samples)

    app = FastAPI(
        title="Basket Lab",
        version="1.0.0",
        description=(
            "Custom index baskets from stocks.sqlite with adjusted-close "
            "cumulative return comparisons."
        ),
    )
    app.state.db = db
    app.state.store = store

    @app.middleware("http")
    async def _disable_frontend_caching(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Always revalidate the HTML/CSS/JS so UI updates are not served stale."""
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.exception_handler(DatabaseError)
    async def _database_error(_request, exc: DatabaseError):  # type: ignore[no-untyped-def]
        return JSONResponse(status_code=500, content={"detail": str(exc)})

    @app.exception_handler(BasketStoreError)
    async def _basket_store_error(_request, exc: BasketStoreError):  # type: ignore[no-untyped-def]
        return JSONResponse(status_code=500, content={"detail": str(exc)})

    # ------------------------------------------------------------------
    # Pages / static
    # ------------------------------------------------------------------
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")

    # ------------------------------------------------------------------
    # Metadata / health
    # ------------------------------------------------------------------
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return db.health()

    @app.get("/api/meta")
    def meta() -> dict[str, Any]:
        payload = db.meta()
        return {
            **payload,
            "database": db.path.name,
            "modes": [{"id": key, "label": label} for key, label in MODE_LABELS.items()],
            "weighting_modes": ["equal", "custom"],
            "disclaimer": DISCLAIMER,
        }

    # ------------------------------------------------------------------
    # Baskets
    # ------------------------------------------------------------------
    @app.get("/api/baskets")
    def list_baskets() -> dict[str, Any]:
        baskets = store.list()
        return {"baskets": baskets, "count": len(baskets)}

    @app.post("/api/baskets", status_code=201)
    def create_basket(payload: BasketPayload) -> dict[str, Any]:
        name = _validated_name(payload.name)
        known = set(db.ticker_lookup())
        tickers = _normalized_tickers(payload, known_tickers=known)
        color = _safe_color(payload.color, "") if payload.color else None
        return store.create(
            name=name,
            weighting=payload.weighting,
            tickers=tickers,
            color=color or None,
            rebalance=payload.rebalance,
        )

    @app.put("/api/baskets/{basket_id}")
    def update_basket(basket_id: str, payload: BasketPayload) -> dict[str, Any]:
        if store.get(basket_id) is None:
            raise HTTPException(status_code=404, detail="Basket not found.")
        name = _validated_name(payload.name)
        known = set(db.ticker_lookup())
        tickers = _normalized_tickers(payload, known_tickers=known)
        color = _safe_color(payload.color, "") if payload.color else None
        return store.update(
            basket_id=basket_id,
            name=name,
            weighting=payload.weighting,
            tickers=tickers,
            color=color or None,
            rebalance=payload.rebalance,
        )

    @app.delete("/api/baskets/{basket_id}", status_code=204)
    def delete_basket(basket_id: str) -> Response:
        if not store.delete(basket_id):
            raise HTTPException(status_code=404, detail="Basket not found.")
        return Response(status_code=204)

    @app.post("/api/baskets/{basket_id}/duplicate", status_code=201)
    def duplicate_basket(basket_id: str) -> dict[str, Any]:
        try:
            return store.duplicate(basket_id)
        except BasketStoreError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Comparison
    # ------------------------------------------------------------------
    @app.post("/api/compare")
    def compare(payload: CompareRequest) -> dict[str, Any]:
        if not payload.baskets:
            raise HTTPException(
                status_code=422, detail="Select at least one basket to compare."
            )
        if len(payload.baskets) > 10:
            raise HTTPException(
                status_code=422, detail="Compare at most 10 baskets at a time."
            )
        specs = [
            _spec_from_payload(basket, index, PALETTE[index % len(PALETTE)])
            for index, basket in enumerate(payload.baskets)
        ]
        names = {
            ticker: info["name"] for ticker, info in db.ticker_lookup().items()
        }
        try:
            return compare_baskets(
                prices=db.prices(),
                specs=specs,
                start=payload.start,
                end=payload.end,
                mode=payload.mode,
                names=names,
            )
        except ComputationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return app


app = create_app()
