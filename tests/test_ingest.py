"""Ingestion tests using injected fake market data (no network access)."""

from __future__ import annotations

import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from app.db import StockDatabase
from app.ingest import IngestionManager
from ingestion.build_db import build_database, get_last_trade_date


def _business_dates(start: str, end: str) -> list[date]:
    days = pd.bdate_range(start, end).date.tolist()
    return days


def _constituents(tickers: list[str]) -> pd.DataFrame:
    rows = [
        {
            "ticker": ticker,
            "yahoo_ticker": ticker,
            "company_name": f"{ticker} Corp",
            "gics_sector": "Information Technology",
            "gics_sub_industry": "Software",
            "date_added": "2020-01-01",
        }
        for ticker in tickers
    ]
    return pd.DataFrame(rows)


def _fake_downloader(calls: list[dict] | None = None):
    dates = _business_dates("2014-01-02", "2025-01-10")

    def downloader(*, tickers, start, end, **kwargs):
        if calls is not None:
            calls.append({"tickers": list(tickers), "start": start, "end": end})
        start_date = date.fromisoformat(start)
        end_date = date.fromisoformat(end)
        frames = {}
        for index, ticker in enumerate(tickers):
            selected = [d for d in dates if start_date <= d < end_date]
            if not selected:
                frames[ticker] = pd.DataFrame()
                continue
            base = 50.0 + index * 25.0
            anchor = date(2014, 1, 2)
            rows = []
            for day in selected:
                # Stable per-date prices so a re-fetch of the same date returns
                # identical values; only the requested date range changes.
                offset = (day - anchor).days
                price = base + offset * 0.01
                rows.append(
                    {
                        "Date": pd.Timestamp(day),
                        "Open": price,
                        "High": price + 1,
                        "Low": price - 1,
                        "Close": price,
                        "Adj Close": price,
                        "Volume": 1000 + offset,
                    }
                )
            frame = pd.DataFrame(rows).set_index("Date")
            frames[ticker] = frame
        if len(tickers) == 1:
            return frames[tickers[0]]
        return pd.concat(frames, axis=1)

    return downloader


def test_full_build_writes_database_and_reports_progress(tmp_path: Path):
    db_path = tmp_path / "stocks.sqlite"
    progress: list[tuple[str, int, int, str]] = []
    logs: list[str] = []

    summary = build_database(
        db_path=db_path,
        mode="full",
        start="2024-01-01",
        end="2024-01-06",
        constituents_fetcher=lambda: _constituents(["AAA", "BBB"]),
        downloader=_fake_downloader(),
        progress=lambda *args: progress.append(args),
        logger=logs.append,
        batch_pause=0,
        retry_pause=0,
    )

    assert db_path.is_file()
    database = StockDatabase(db_path)
    meta = database.meta()
    assert meta["ticker_count"] == 2
    assert meta["date_min"] == "2024-01-01"
    assert meta["date_max"] == "2024-01-05"
    assert summary["mode"] == "full"
    assert summary["start"] == "2024-01-01"
    assert summary["end_exclusive"] == "2024-01-06"
    assert summary["tickers_succeeded"] == 2
    assert summary["tickers_failed"] == []
    assert summary["rows_written"] > 0
    assert summary["net_new_rows"] == summary["price_rows"]
    assert summary["price_rows_before"] == 0
    assert {item[0] for item in progress} >= {"constituents", "prices", "finalizing"}
    assert progress[-1][0] == "finalizing"
    assert progress[-1][1] == progress[-1][2] == 1
    assert get_last_trade_date(db_path) == date(2024, 1, 5)
    assert any("Finished" in line for line in logs)


def test_incremental_update_appends_new_dates(tmp_path: Path):
    db_path = tmp_path / "stocks.sqlite"
    common = dict(
        constituents_fetcher=lambda: _constituents(["AAA", "BBB"]),
        downloader=_fake_downloader(),
        batch_pause=0,
        retry_pause=0,
    )
    build_database(db_path=db_path, mode="full", end="2024-01-06", **common)
    first_last = get_last_trade_date(db_path)

    summary = build_database(
        db_path=db_path, mode="incremental", end="2024-01-13", **common
    )

    assert first_last == date(2024, 1, 5)
    assert summary["mode"] == "incremental"
    assert summary["start"] == "2024-01-06"
    assert summary["end_exclusive"] == "2024-01-13"
    assert get_last_trade_date(db_path) == date(2024, 1, 12)
    assert summary["rows_written"] == 2 * 5  # two tickers x five new weekdays
    assert summary["net_new_rows"] == 10
    assert summary["up_to_date"] is False


def test_incremental_backfills_only_new_constituents(tmp_path: Path):
    db_path = tmp_path / "stocks.sqlite"
    calls: list[dict] = []
    build_database(
        db_path=db_path,
        mode="full",
        end="2024-01-06",
        constituents_fetcher=lambda: _constituents(["AAA"]),
        downloader=_fake_downloader(calls),
        batch_pause=0,
        retry_pause=0,
    )
    calls.clear()

    build_database(
        db_path=db_path,
        mode="incremental",
        end="2024-01-10",
        constituents_fetcher=lambda: _constituents(["AAA", "NEW"]),
        downloader=_fake_downloader(calls),
        batch_pause=0,
        retry_pause=0,
    )

    by_ticker = {
        ticker: call["start"]
        for call in calls
        for ticker in call["tickers"]
    }
    assert by_ticker["AAA"] == "2024-01-06"
    assert by_ticker["NEW"] == "2014-01-10"
    meta = StockDatabase(db_path).meta()
    new_ticker = next(row for row in meta["tickers"] if row["ticker"] == "NEW")
    assert new_ticker["first_date"] == "2014-01-10"


def test_incremental_requires_existing_database(tmp_path: Path):
    with pytest.raises(RuntimeError, match="requires an existing"):
        build_database(
            db_path=tmp_path / "missing.sqlite",
            mode="incremental",
            constituents_fetcher=lambda: _constituents(["AAA"]),
        )


def test_manager_runs_real_incremental_builder_with_fake_downloader(tmp_path: Path):
    db_path = tmp_path / "stocks.sqlite"
    constituents = lambda: _constituents(["AAA", "BBB"])
    downloader = _fake_downloader()

    build_database(
        db_path=db_path,
        mode="full",
        start="2024-01-01",
        end="2024-01-06",
        constituents_fetcher=constituents,
        downloader=downloader,
        batch_pause=0,
        retry_pause=0,
    )

    def builder(path: Path, mode: str, progress, logger):
        return build_database(
            db_path=path,
            mode=mode,
            end="2024-01-13",
            constituents_fetcher=constituents,
            downloader=downloader,
            progress=progress,
            logger=logger,
            batch_pause=0,
            retry_pause=0,
        )

    manager = IngestionManager(db_path, builder=builder)
    started = manager.start("incremental")
    assert started["state"] == "running"
    assert started["mode"] == "incremental"

    deadline = time.time() + 10
    status = manager.status()
    while time.time() < deadline and status["state"] == "running":
        time.sleep(0.02)
        status = manager.status()

    assert status["state"] == "success", status
    assert status["summary"]["date_max"] == "2024-01-12"
    assert get_last_trade_date(db_path) == date(2024, 1, 12)


def test_build_fails_when_every_ticker_download_fails(tmp_path: Path):
    def empty_downloader(*, tickers, start, end, **kwargs):
        if len(tickers) == 1:
            return pd.DataFrame()
        return pd.DataFrame()

    with pytest.raises(RuntimeError, match="No ticker downloads succeeded"):
        build_database(
            db_path=tmp_path / "stocks.sqlite",
            mode="full",
            start="2024-01-01",
            end="2024-01-06",
            constituents_fetcher=lambda: _constituents(["AAA", "BBB"]),
            downloader=empty_downloader,
            max_retries=1,
            batch_pause=0,
            retry_pause=0,
        )


def test_incremental_when_already_current_is_noop(tmp_path: Path):
    db_path = tmp_path / "stocks.sqlite"
    calls: list[dict] = []
    constituent_calls: list[int] = []

    def constituents():
        constituent_calls.append(1)
        return _constituents(["AAA", "BBB"])

    common = dict(
        constituents_fetcher=constituents,
        downloader=_fake_downloader(calls),
        batch_pause=0,
        retry_pause=0,
    )
    build_database(
        db_path=db_path,
        mode="full",
        start="2024-01-01",
        end="2024-01-06",
        **common,
    )

    def snapshot():
        con = sqlite3.connect(db_path)
        try:
            count = con.execute("SELECT COUNT(*) FROM daily_prices").fetchone()[0]
            duplicates = con.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT ticker, trade_date, COUNT(*) c
                    FROM daily_prices
                    GROUP BY ticker, trade_date
                    HAVING c > 1
                )
                """
            ).fetchone()[0]
            rows = con.execute(
                """
                SELECT ticker, trade_date, close, adj_close
                FROM daily_prices ORDER BY ticker, trade_date
                """
            ).fetchall()
            return count, duplicates, rows
        finally:
            con.close()

    before = snapshot()
    download_calls_before = len(calls)
    constituent_calls_before = len(constituent_calls)

    # The database already contains the most recent completed day. No network
    # request (and no constituents request) should be made.
    summary = build_database(
        db_path=db_path,
        mode="incremental",
        end="2024-01-06",
        **common,
    )
    after = snapshot()

    assert summary["up_to_date"] is True
    assert summary["rows_written"] == 0
    assert summary["net_new_rows"] == 0
    assert summary["price_rows_before"] == after[0]
    assert len(calls) == download_calls_before
    assert len(constituent_calls) == constituent_calls_before
    assert after[0] == before[0]
    assert after[1] == 0
    assert after[2] == before[2]
    assert get_last_trade_date(db_path) == date(2024, 1, 5)


def test_incremental_weekend_window_skips_network(tmp_path: Path):
    db_path = tmp_path / "stocks.sqlite"
    calls: list[dict] = []
    common = dict(
        constituents_fetcher=lambda: _constituents(["AAA", "BBB"]),
        downloader=_fake_downloader(calls),
        batch_pause=0,
        retry_pause=0,
    )
    build_database(
        db_path=db_path,
        mode="full",
        start="2024-01-01",
        end="2024-01-06",
        **common,
    )
    calls.clear()

    # Friday close is stored; Monday's end-exclusive window covers only the
    # weekend, so there is nothing new to download.
    summary = build_database(
        db_path=db_path,
        mode="incremental",
        end="2024-01-08",
        **common,
    )

    assert summary["up_to_date"] is True
    assert summary["rows_written"] == 0
    assert summary["net_new_rows"] == 0
    assert calls == []


def test_incremental_all_empty_response_is_treated_as_up_to_date(tmp_path: Path):
    db_path = tmp_path / "stocks.sqlite"
    build_database(
        db_path=db_path,
        mode="full",
        start="2024-01-01",
        end="2024-01-06",
        constituents_fetcher=lambda: _constituents(["AAA", "BBB"]),
        downloader=_fake_downloader(),
        batch_pause=0,
        retry_pause=0,
    )

    def empty_downloader(*, tickers, start, end, **kwargs):
        return pd.DataFrame()

    summary = build_database(
        db_path=db_path,
        mode="incremental",
        end="2024-01-09",
        constituents_fetcher=lambda: _constituents(["AAA", "BBB"]),
        downloader=empty_downloader,
        max_retries=1,
        batch_pause=0,
        retry_pause=0,
    )

    assert summary["up_to_date"] is True
    assert summary["rows_written"] == 0
    assert summary["net_new_rows"] == 0
    assert summary["tickers_failed"] == []


def test_manager_reports_up_to_date_without_downloading(tmp_path: Path):
    db_path = tmp_path / "stocks.sqlite"
    build_database(
        db_path=db_path,
        mode="full",
        start="2024-01-01",
        end="2024-01-06",
        constituents_fetcher=lambda: _constituents(["AAA", "BBB"]),
        downloader=_fake_downloader(),
        batch_pause=0,
        retry_pause=0,
    )

    def must_not_download(**kwargs):
        raise AssertionError("up-to-date update must not call the downloader")

    def must_not_fetch_constituents():
        raise AssertionError("up-to-date update must not fetch constituents")

    def builder(path: Path, mode: str, progress, logger):
        return build_database(
            db_path=path,
            mode=mode,
            end="2024-01-06",
            constituents_fetcher=must_not_fetch_constituents,
            downloader=must_not_download,
            batch_pause=0,
            retry_pause=0,
        )

    manager = IngestionManager(db_path, builder=builder)
    manager.start("incremental")
    deadline = time.time() + 10
    status = manager.status()
    while time.time() < deadline and status["state"] == "running":
        time.sleep(0.02)
        status = manager.status()

    assert status["state"] == "success", status
    assert status["summary"]["up_to_date"] is True
    assert status["summary"]["rows_written"] == 0
    assert status["summary"]["net_new_rows"] == 0
    assert "already up to date" in status["message"].lower()
