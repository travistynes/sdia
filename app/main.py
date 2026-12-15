"""Basket Lab FastAPI application."""

from __future__ import annotations

import math
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.baskets import PALETTE, BasketStore, BasketStoreError, seed_sample_baskets
from app.db import DatabaseError, StockDatabase
from app.ingest import IngestionManager, IngestBusy
from app.returns import (
    DISCLAIMER,
    MODE_LABELS,
    BasketSpec,
    ComputationError,
    TickerSpec,
    compare_baskets,
    compute_basket,
)
from app.strategies import (
    DEFAULT_STRATEGY,
    StrategyError,
    get_strategy,
    strategy_catalog,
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
    strategy: str = DEFAULT_STRATEGY
    color: str | None = None
    tickers: list[TickerInput] = Field(default_factory=list)

    model_config = {"extra": "ignore"}


class CompareBasket(BasketPayload):
    id: str | None = None


class BasketSelectionPayload(BaseModel):
    basket_ids: list[str] = Field(default_factory=list)

    model_config = {"extra": "ignore"}


class StrategyUpdate(BaseModel):
    strategy: str

    model_config = {"extra": "ignore"}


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


def _validated_strategy(strategy_id: str | None) -> str:
    try:
        return get_strategy(strategy_id).id
    except StrategyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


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
        strategy=_validated_strategy(payload.strategy),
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
    ingestion_builder=None,
) -> FastAPI:
    resolved_db = Path(
        db_path or os.environ.get("SDIA_DB_PATH") or (PROJECT_ROOT / "stocks.sqlite")
    ).expanduser()
    resolved_baskets = Path(
        baskets_path
        or os.environ.get("SDIA_BASKETS_PATH")
        or (PROJECT_ROOT / "app" / "data" / "baskets.json")
    )
    store = BasketStore(resolved_baskets)

    def load_database() -> tuple[StockDatabase | None, str | None]:
        if not resolved_db.is_file():
            return None, None
        try:
            candidate = StockDatabase(resolved_db)
            candidate.meta()
            return candidate, None
        except Exception as exc:  # missing schema, unreadable file, ...
            return None, str(exc)

    initial_db, initial_db_error = load_database()

    app = FastAPI(
        title="Basket Lab",
        version="1.0.0",
        description=(
            "Custom index baskets from stocks.sqlite with adjusted-close "
            "cumulative return comparisons and pluggable investment strategies."
        ),
    )
    app.state.db = initial_db
    app.state.db_error = initial_db_error
    app.state.store = store

    def reload_database() -> StockDatabase:
        database, error = load_database()
        if database is None:
            raise DatabaseError(
                error or "The database was built but could not be loaded."
            )
        app.state.db = database
        app.state.db_error = None
        return database

    manager = IngestionManager(
        resolved_db,
        builder=ingestion_builder,
        reload_callback=reload_database,
    )
    app.state.ingestion = manager

    def get_db() -> StockDatabase:
        database = app.state.db
        if database is None:
            raise HTTPException(
                status_code=503,
                detail=(
                    "stocks.sqlite is not available. Use the Build database "
                    "button to create it."
                ),
            )
        return database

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
        database = app.state.db
        if database is None:
            return {
                "status": "unavailable",
                "database": resolved_db.name,
                "error": app.state.db_error,
            }
        return database.health()

    @app.get("/api/db/status")
    def db_status() -> dict[str, Any]:
        database = app.state.db
        payload: dict[str, Any] = {
            "available": database is not None,
            "database": resolved_db.name,
            "path": str(resolved_db),
            "error": app.state.db_error,
            "ingest": manager.status(),
        }
        if database is not None:
            try:
                meta = database.meta()
                payload.update(
                    {
                        "date_min": meta["date_min"],
                        "date_max": meta["date_max"],
                        "ticker_count": meta["ticker_count"],
                        "price_rows": meta["price_rows"],
                    }
                )
            except DatabaseError as exc:
                payload["available"] = False
                payload["error"] = str(exc)
        if resolved_db.is_file():
            payload["file_updated_at"] = datetime.fromtimestamp(
                resolved_db.stat().st_mtime, tz=timezone.utc
            ).isoformat(timespec="seconds")
        return payload

    @app.get("/api/meta")
    def meta() -> dict[str, Any]:
        database = get_db()
        payload = database.meta()
        return {
            **payload,
            "database": database.path.name,
            "modes": [{"id": key, "label": label} for key, label in MODE_LABELS.items()],
            "weighting_modes": ["equal", "custom"],
            "strategies": strategy_catalog(),
            "default_strategy": DEFAULT_STRATEGY,
            "disclaimer": DISCLAIMER,
        }

    # ------------------------------------------------------------------
    # Database ingestion
    # ------------------------------------------------------------------
    @app.post("/api/ingest", status_code=202)
    def start_ingest() -> dict[str, Any]:
        mode = "incremental" if app.state.db is not None else "full"
        try:
            return manager.start(mode)
        except IngestBusy as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/ingest/status")
    def ingest_status() -> dict[str, Any]:
        return manager.status()

    # ------------------------------------------------------------------
    # Baskets
    # ------------------------------------------------------------------
    @app.get("/api/baskets")
    def list_baskets() -> dict[str, Any]:
        database = app.state.db
        if database is None and not store.path.exists():
            # Do not create an empty basket file before the database exists;
            # that would prevent data-aware sample seeding after a build.
            return {"baskets": [], "count": 0, "selected_basket_ids": []}
        if seed_samples and database is not None:
            seed_sample_baskets(store, database.meta()["tickers"])
        baskets = store.list()
        return {
            "baskets": baskets,
            "count": len(baskets),
            "selected_basket_ids": store.selected_ids(),
        }

    @app.put("/api/basket-selection")
    def update_basket_selection(payload: BasketSelectionPayload) -> dict[str, Any]:
        selected = store.set_selected_ids(payload.basket_ids)
        return {"selected_basket_ids": selected}

    @app.post("/api/baskets", status_code=201)
    def create_basket(payload: BasketPayload) -> dict[str, Any]:
        database = get_db()
        name = _validated_name(payload.name)
        known = set(database.ticker_lookup())
        tickers = _normalized_tickers(payload, known_tickers=known)
        color = _safe_color(payload.color, "") if payload.color else None
        strategy = _validated_strategy(payload.strategy)
        return store.create(
            name=name,
            weighting=payload.weighting,
            tickers=tickers,
            color=color or None,
            rebalance=payload.rebalance,
            strategy=strategy,
        )

    @app.put("/api/baskets/{basket_id}")
    def update_basket(basket_id: str, payload: BasketPayload) -> dict[str, Any]:
        if store.get(basket_id) is None:
            raise HTTPException(status_code=404, detail="Basket not found.")
        database = get_db()
        name = _validated_name(payload.name)
        known = set(database.ticker_lookup())
        tickers = _normalized_tickers(payload, known_tickers=known)
        color = _safe_color(payload.color, "") if payload.color else None
        strategy = _validated_strategy(payload.strategy)
        return store.update(
            basket_id=basket_id,
            name=name,
            weighting=payload.weighting,
            tickers=tickers,
            color=color or None,
            rebalance=payload.rebalance,
            strategy=strategy,
        )

    @app.patch("/api/baskets/{basket_id}/strategy")
    def update_basket_strategy(
        basket_id: str, payload: StrategyUpdate
    ) -> dict[str, Any]:
        if store.get(basket_id) is None:
            raise HTTPException(status_code=404, detail="Basket not found.")
        strategy = _validated_strategy(payload.strategy)
        return store.update_strategy(basket_id, strategy)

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
        database = get_db()
        names = {
            ticker: info["name"] for ticker, info in database.ticker_lookup().items()
        }
        try:
            return compare_baskets(
                prices=database.prices(),
                price_prices=database.close_prices(),
                specs=specs,
                start=payload.start,
                end=payload.end,
                mode=payload.mode,
                names=names,
            )
        except ComputationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/constituent-series")
    def constituent_series(ticker: str, start: date, end: date) -> dict[str, Any]:
        database = get_db()
        symbol = ticker.strip().upper()
        if not symbol:
            raise HTTPException(status_code=422, detail="Ticker cannot be blank.")
        info = database.ticker_lookup().get(symbol, {})
        name = info.get("name", symbol)
        spec = BasketSpec(
            id=f"constituent-{symbol}",
            name=name,
            color=PALETTE[0],
            weighting="equal",
            tickers=(TickerSpec(symbol),),
            rebalance="quarterly",
            strategy=DEFAULT_STRATEGY,
        )
        try:
            result = compute_basket(
                database.prices(),
                spec,
                start,
                end,
                names={symbol: name},
            )
        except ComputationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "ticker": symbol,
            "name": name,
            "dates": [day.isoformat() for day in result.dates],
            "index_values": [round(float(value), 6) for value in result.index_values],
            "return_pct": result.metrics["total_return_pct"],
        }

    return app


app = create_app()
