"""API-level tests against a controlled test database."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.helpers import make_fake_builder, wait_for_ingest

D0, D1, D2, D3, D4, D5 = (
    "2020-01-02",
    "2020-01-03",
    "2020-01-06",
    "2020-01-07",
    "2020-01-08",
    "2020-01-09",
)


def ticker(ticker: str, weight: float = 1.0, excluded: bool = False) -> dict:
    return {"ticker": ticker, "weight": weight, "excluded": excluded}


def payload(
    name: str,
    tickers: list[dict],
    weighting: str = "equal",
    color: str | None = None,
    rebalance: str | None = None,
    strategy: str | None = None,
) -> dict:
    body = {"name": name, "weighting": weighting, "tickers": tickers}
    if color:
        body["color"] = color
    if rebalance:
        body["rebalance"] = rebalance
    if strategy:
        body["strategy"] = strategy
    return body


def compare_body(
    baskets: list[dict],
    start: str = D0,
    end: str = D5,
    mode: str = "pct",
) -> dict:
    return {"start": start, "end": end, "mode": mode, "baskets": baskets}


# ----------------------------------------------------------------------
# Pages / metadata
# ----------------------------------------------------------------------
def test_index_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Basket Lab" in response.text
    assert "/static/app.js" in response.text


def test_frontend_assets_disable_caching(client):
    index = client.get("/")
    assert index.headers["cache-control"] == "no-store, max-age=0"
    assert "/static/app.js?v=" in index.text
    assert "/static/styles.css?v=" in index.text

    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert script.headers["cache-control"] == "no-store, max-age=0"


def test_static_assets_are_served(client):
    js = client.get("/static/app.js")
    css = client.get("/static/styles.css")
    favicon = client.get("/favicon.svg")

    assert js.status_code == 200
    assert "Cumulative comparison" in client.get("/").text
    assert css.status_code == 200
    assert ":root" in css.text
    assert favicon.status_code == 200


def test_meta_endpoint(client):
    response = client.get("/api/meta")
    assert response.status_code == 200
    body = response.json()

    assert body["database"] == "stocks.sqlite"
    assert body["date_min"] == D0
    assert body["date_max"] == "2020-02-03"
    assert body["ticker_count"] == 7
    assert body["price_rows"] == 29
    tickers = {row["ticker"]: row for row in body["tickers"]}
    assert tickers["AAA"]["name"] == "Alpha Corp"
    assert tickers["AAA"]["sector"] == "Information Technology"
    assert tickers["NODATA"]["partial"] is True
    assert body["modes"][0]["id"] == "pct"
    assert {item["id"] for item in body["strategies"]} == {
        "buy_and_hold",
        "daily_momentum",
    }
    assert body["default_strategy"] == "buy_and_hold"
    assert "not official benchmark indices" in body["disclaimer"]


def test_health_endpoint(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["ticker_count"] == 7
    assert body["matrix_shape"][1] == 7


# ----------------------------------------------------------------------
# Basket CRUD
# ----------------------------------------------------------------------
def test_basket_crud_flow(client):
    assert client.get("/api/baskets").json()["count"] == 0

    created = client.post(
        "/api/baskets",
        json=payload("Core", [ticker("AAA"), ticker("BBB")]),
    )
    assert created.status_code == 201
    basket = created.json()
    assert basket["id"]
    assert basket["name"] == "Core"
    assert basket["weighting"] == "equal"
    assert basket["rebalance"] == "quarterly"
    assert basket["strategy"] == "buy_and_hold"
    assert basket["color"].startswith("#")

    listed = client.get("/api/baskets").json()
    assert listed["count"] == 1
    assert listed["baskets"][0]["name"] == "Core"

    updated = client.put(
        f"/api/baskets/{basket['id']}",
        json=payload(
            "Core renamed",
            [ticker("AAA", 2.0), ticker("CCC", 1.0, excluded=True)],
            weighting="custom",
            rebalance="monthly",
            strategy="daily_momentum",
        ),
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Core renamed"
    assert updated.json()["weighting"] == "custom"
    assert updated.json()["rebalance"] == "monthly"
    assert updated.json()["strategy"] == "daily_momentum"
    assert updated.json()["tickers"][1]["excluded"] is True

    duplicated = client.post(f"/api/baskets/{basket['id']}/duplicate")
    assert duplicated.status_code == 201
    assert duplicated.json()["name"] == "Core renamed (copy)"
    assert duplicated.json()["rebalance"] == "monthly"
    assert duplicated.json()["strategy"] == "daily_momentum"
    assert duplicated.json()["id"] != basket["id"]

    assert client.delete(f"/api/baskets/{basket['id']}").status_code == 204
    assert client.delete(f"/api/baskets/{basket['id']}").status_code == 404
    assert client.get("/api/baskets").json()["count"] == 1


def test_create_basket_rejects_unknown_ticker(client):
    response = client.post("/api/baskets", json=payload("Bad", [ticker("NOPE")]))
    assert response.status_code == 422
    assert "Unknown ticker" in response.json()["detail"]


def test_patch_basket_strategy_only_updates_strategy(client):
    created = client.post(
        "/api/baskets",
        json=payload("Strategy target", [ticker("AAA"), ticker("BBB")]),
    )
    assert created.status_code == 201
    basket = created.json()

    patched = client.patch(
        f"/api/baskets/{basket['id']}/strategy",
        json={"strategy": "daily_momentum"},
    )
    assert patched.status_code == 200
    updated = patched.json()
    assert updated["id"] == basket["id"]
    assert updated["name"] == "Strategy target"
    assert updated["strategy"] == "daily_momentum"
    assert updated["weighting"] == basket["weighting"]
    assert updated["rebalance"] == basket["rebalance"]
    assert updated["tickers"] == basket["tickers"]

    listed = client.get("/api/baskets").json()["baskets"]
    persisted = next(item for item in listed if item["id"] == basket["id"])
    assert persisted["strategy"] == "daily_momentum"

    duplicated = client.post(f"/api/baskets/{basket['id']}/duplicate")
    assert duplicated.json()["strategy"] == "daily_momentum"


def test_patch_basket_strategy_rejects_invalid_strategy_and_missing_basket(client):
    created = client.post("/api/baskets", json=payload("Patch me", [ticker("AAA")]))
    basket_id = created.json()["id"]

    invalid = client.patch(
        f"/api/baskets/{basket_id}/strategy",
        json={"strategy": "moon_phase"},
    )
    assert invalid.status_code == 422
    assert "Unknown investment strategy" in invalid.json()["detail"]

    missing = client.patch(
        "/api/baskets/does-not-exist/strategy",
        json={"strategy": "daily_momentum"},
    )
    assert missing.status_code == 404


def test_create_basket_rejects_duplicate_ticker(client):
    response = client.post(
        "/api/baskets", json=payload("Dup", [ticker("AAA"), ticker("AAA")])
    )
    assert response.status_code == 422
    assert "Duplicate ticker" in response.json()["detail"]


def test_create_basket_rejects_negative_weight(client):
    response = client.post(
        "/api/baskets",
        json=payload("Negative", [ticker("AAA", -2.0)], weighting="custom"),
    )
    assert response.status_code == 422
    assert "negative" in response.json()["detail"].lower()


def test_create_basket_rejects_invalid_rebalance(client):
    body = payload("Bad rebalance", [ticker("AAA")], rebalance="weekly")
    response = client.post("/api/baskets", json=body)
    assert response.status_code == 422
    assert "rebalance" in response.text.lower()


def test_create_basket_rejects_invalid_strategy(client):
    body = payload("Bad strategy", [ticker("AAA")], strategy="moon_phase")
    response = client.post("/api/baskets", json=body)
    assert response.status_code == 422
    assert "Unknown investment strategy" in response.json()["detail"]


def test_create_basket_requires_name(client):
    response = client.post("/api/baskets", json=payload("   ", [ticker("AAA")]))
    assert response.status_code == 422
    assert "name" in response.json()["detail"].lower()


def test_empty_basket_can_be_saved_but_not_compared(client):
    created = client.post(
        "/api/baskets", json=payload("Empty", [], weighting="equal")
    )
    assert created.status_code == 201

    response = client.post(
        "/api/compare",
        json=compare_body([created.json()]),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["series"] == []
    assert len(body["errors"]) == 1
    assert "empty" in body["errors"][0]["message"].lower()


# ----------------------------------------------------------------------
# Comparison
# ----------------------------------------------------------------------
def test_compare_two_equal_weight_baskets(client):
    response = client.post(
        "/api/compare",
        json=compare_body(
            [
                payload("Tech", [ticker("AAA"), ticker("BBB")]),
                compare_basket_payload("Defensive", [ticker("BBB"), ticker("CCC")]),
            ]
        ),
    )
    assert response.status_code == 200
    body = response.json()

    assert body["mode"] == "pct"
    assert body["range"]["window_start"] == D0
    assert body["range"]["window_end"] == D5
    assert body["range"]["baseline_date"] is None
    assert body["range"]["effective_start"] == D0
    assert body["range"]["effective_end"] == D5
    assert len(body["dates"]) == 6
    assert len(body["series"]) == 2
    assert body["errors"] == []

    tech = body["series"][0]
    assert tech["values"][0] == pytest.approx(0.0)
    expected_tech = (
        (161.051 / 100.0 - 1.0) + (55.20404 / 50.0 - 1.0)
    ) / 2.0 * 100.0
    assert tech["metrics"]["total_return_pct"] == pytest.approx(expected_tech, abs=1e-5)
    assert tech["metrics"]["price_return_pct"] == pytest.approx(
        expected_tech, abs=1e-5
    )
    assert tech["metrics"]["final_growth_of_10000"] == pytest.approx(
        10_000.0 * (1.0 + expected_tech / 100.0), abs=0.01
    )
    assert tech["metrics"]["max_drawdown_pct"] is not None
    assert tech["weight_summary"]["included_count"] == 2
    tech_constituents = {
        item["ticker"]: item for item in tech["constituents"]
    }
    assert tech_constituents["AAA"]["return_pct"] == pytest.approx(
        (161.051 / 100.0 - 1.0) * 100.0, abs=1e-5
    )
    assert tech_constituents["BBB"]["return_pct"] == pytest.approx(
        (55.20404 / 50.0 - 1.0) * 100.0, abs=1e-5
    )
    assert tech_constituents["AAA"]["cagr_pct"] == pytest.approx(
        ((161.051 / 100.0) ** (365.25 / 7.0) - 1.0) * 100.0,
        rel=1e-6,
    )
    assert tech_constituents["BBB"]["cagr_pct"] == pytest.approx(
        ((55.20404 / 50.0) ** (365.25 / 7.0) - 1.0) * 100.0,
        rel=1e-6,
    )
    for item in body["series"]:
        assert len(item["drawdowns"]) == len(body["dates"])
        assert len(item["drawdown_peaks"]) == len(body["dates"])
        assert min(item["drawdowns"]) * 100.0 == pytest.approx(
            item["metrics"]["max_drawdown_pct"], abs=1e-4
        )
        assert item["monthly_returns"]
        assert item["annual_returns"]


def compare_basket_payload(name: str, tickers: list[dict]) -> dict:
    return payload(name, tickers)


def test_compare_custom_weights_are_applied_and_normalized(client):
    response = client.post(
        "/api/compare",
        json=compare_body(
            [
                payload(
                    "Weighted",
                    [ticker("AAA", 3.0), ticker("BBB", 1.0)],
                    weighting="custom",
                )
            ]
        ),
    )
    assert response.status_code == 200
    series = response.json()["series"][0]

    weights = {item["ticker"]: item["weight"] for item in series["constituents"]}
    assert weights["AAA"] == pytest.approx(0.75)
    assert weights["BBB"] == pytest.approx(0.25)
    expected = (
        0.75 * (161.051 / 100.0 - 1.0) + 0.25 * (55.20404 / 50.0 - 1.0)
    ) * 100.0
    assert series["metrics"]["total_return_pct"] == pytest.approx(expected, abs=1e-5)


def test_compare_late_lister_enters_without_resetting_index(client):
    response = client.post(
        "/api/compare",
        json=compare_body(
            [
                payload("Early", [ticker("AAA")]),
                payload("Late", [ticker("AAA"), ticker("LATE")]),
            ]
        ),
    )
    assert response.status_code == 200
    body = response.json()

    late = body["series"][1]
    assert all(value is not None for value in late["values"])
    assert late["values"][0] == pytest.approx(0.0)
    assert late["values"][3] == pytest.approx(33.1)
    assert late["metrics"]["start_date"] == D0
    assert late["additions"] == [
        {"ticker": "LATE", "date": D3, "weight_pct": 50.0}
    ]
    assert late["rebalance"] == "quarterly"
    assert late["weight_summary"]["initial_constituent_count"] == 1
    assert late["weight_summary"]["added_constituent_count"] == 1
    late_constituent = next(
        item for item in late["constituents"] if item["ticker"] == "LATE"
    )
    assert late_constituent["return_pct"] == pytest.approx(21.0)
    assert late_constituent["cagr_pct"] == pytest.approx(
        ((24.2 / 20.0) ** (365.25 / 2.0) - 1.0) * 100.0,
        rel=1e-6,
    )
    assert late_constituent["first_date"] == D3
    assert late_constituent["last_date"] == D5
    assert any("added on 2020-01-07" in warning for warning in late["warnings"])


def test_compare_daily_momentum_uses_next_day_exposure(client):
    response = client.post(
        "/api/compare",
        json=compare_body(
            [
                payload(
                    "CCC momentum",
                    [ticker("CCC")],
                    rebalance="none",
                    strategy="daily_momentum",
                )
            ],
            mode="growth_10k",
        ),
    )
    assert response.status_code == 200
    series = response.json()["series"][0]

    assert series["strategy"] == "daily_momentum"
    assert series["strategy_name"] == "Daily Momentum (Long/Cash)"
    assert series["values"] == pytest.approx(
        [10_000.0, 9_000.0, 9_000.0, 9_818.181818, 8_181.818182, 8_181.818182]
    )
    # The -10% day is earned, then cash avoids the following +22% day. The
    # portfolio re-enters at that close and earns the next +9% day.
    assert series["exposures"] == pytest.approx([1.0, 0.0, 1.0, 1.0, 0.0, 1.0])
    # Position held during each day. The sell on the -10% day happens at that
    # close, so the day itself was still invested.
    assert series["positions"] == pytest.approx([1.0, 1.0, 0.0, 1.0, 1.0, 0.0])
    assert series["portfolio_values"][0] == pytest.approx(10_000.0)
    assert series["portfolio_values"][1] == pytest.approx(9_000.0)
    assert series["cash_values"][1] == pytest.approx(9_000.0)
    assert series["cash_values"][2] == pytest.approx(0.0)
    assert series["invested_values"][1] == pytest.approx(0.0)
    assert series["invested_values"][2] == pytest.approx(9_000.0)
    assert series["invested_values"][3] == pytest.approx(9_818.181818)
    assert series["daily_returns"][1] == pytest.approx(-0.1)
    assert min(series["drawdowns"]) * 100.0 == pytest.approx(
        series["metrics"]["max_drawdown_pct"], abs=1e-4
    )
    assert series["drawdown_peaks"][0] == pytest.approx(10_000.0)
    assert len(series["monthly_returns"]) == 1
    month = series["monthly_returns"][0]
    assert month["year"] == 2020
    assert month["month"] == 1
    assert month["return_pct"] == pytest.approx(-18.181818, abs=1e-5)
    assert month["start_value"] == pytest.approx(10_000.0)
    assert month["end_value"] == pytest.approx(8_181.82)
    assert month["partial"] is True
    assert month["start_date"] == D0
    assert month["end_date"] == D5
    assert series["annual_returns"][0]["year"] == 2020
    assert series["annual_returns"][0]["partial"] is True
    assert series["metrics"]["trade_count"] == 5
    assert series["metrics"]["strategy_trade_count"] == 4
    assert series["metrics"]["days_invested"] == 3
    assert series["metrics"]["pct_time_invested"] == pytest.approx(60.0)
    assert [trade["action"] for trade in series["trades"]] == [
        "buy",
        "sell",
        "buy",
        "sell",
        "buy",
    ]
    assert any(
        "applied from the next trading day" in warning
        for warning in series["warnings"]
    )


def test_compare_buy_and_hold_default_matches_basket_series(client):
    response = client.post(
        "/api/compare",
        json=compare_body([payload("Default", [ticker("CCC")])], mode="growth_10k"),
    )
    series = response.json()["series"][0]

    assert series["strategy"] == "buy_and_hold"
    assert series["metrics"]["strategy_trade_count"] == 0
    assert series["metrics"]["trade_count"] == 1
    assert series["metrics"]["total_return_pct"] == pytest.approx(
        series["metrics"]["basket_total_return_pct"]
    )


def test_compare_same_basket_with_two_strategies_gets_unique_series_ids(client):
    buy_hold = payload("CCC", [ticker("CCC")], strategy="buy_and_hold")
    momentum = payload("CCC", [ticker("CCC")], strategy="daily_momentum")
    buy_hold["id"] = "same-basket"
    momentum["id"] = "same-basket"

    response = client.post(
        "/api/compare",
        json=compare_body([buy_hold, momentum], mode="growth_10k"),
    )
    assert response.status_code == 200
    series = response.json()["series"]

    assert len(series) == 2
    assert {item["strategy"] for item in series} == {
        "buy_and_hold",
        "daily_momentum",
    }
    assert series[0]["id"] != series[1]["id"]
    assert series[0]["values"][-1] != series[1]["values"][-1]
    assert abs(
        series[0]["monthly_returns"][0]["return_pct"]
        - series[1]["monthly_returns"][0]["return_pct"]
    ) > 1e-6
    for item in series:
        assert min(item["drawdowns"]) * 100.0 == pytest.approx(
            item["metrics"]["max_drawdown_pct"], abs=1e-4
        )


def test_compare_constituent_exit_reallocates_to_remaining(client):
    response = client.post(
        "/api/compare",
        json=compare_body([payload("Exiting", [ticker("AAA"), ticker("EXIT")])]),
    )
    assert response.status_code == 200
    series = response.json()["series"][0]

    assert series["exits"] == [
        {"ticker": "EXIT", "date": D3, "weight_pct": 50.0}
    ]
    assert series["weight_summary"]["exited_constituent_count"] == 1
    assert series["weight_summary"]["active_at_end_count"] == 1
    exited = next(item for item in series["constituents"] if item["ticker"] == "EXIT")
    assert exited["status"] == "exited"
    assert exited["exit_date"] == D3
    assert exited["active_at_end"] is False
    assert exited["weight_pct"] == pytest.approx(0.0)
    assert exited["return_pct"] == pytest.approx(
        (39.93 / 30.0 - 1.0) * 100.0, abs=1e-5
    )
    assert exited["cagr_pct"] == pytest.approx(
        ((39.93 / 30.0) ** (365.25 / 5.0) - 1.0) * 100.0,
        rel=1e-6,
    )
    assert all(value is not None for value in series["values"])
    assert series["metrics"]["end_date"] == D5
    assert any("left after 2020-01-07" in warning for warning in series["warnings"])


def test_compare_growth_mode(client):
    response = client.post(
        "/api/compare",
        json=compare_body([payload("Tech", [ticker("AAA")])], mode="growth_10k"),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode_label"] == "Growth of $10,000"
    assert body["series"][0]["values"][0] == pytest.approx(10_000.0)
    assert body["series"][0]["values"][-1] == pytest.approx(16_105.1)


def test_compare_start_date_includes_prior_trading_close(client):
    response = client.post(
        "/api/compare",
        json=compare_body(
            [payload("Tech", [ticker("AAA")])],
            start=D1,
            end=D5,
        ),
    )
    assert response.status_code == 200
    body = response.json()
    series = body["series"][0]

    assert body["range"]["window_start"] == D1
    assert body["range"]["baseline_date"] == D0
    assert series["metrics"]["start_date"] == D1
    assert series["metrics"]["baseline_date"] == D0
    assert series["metrics"]["total_return_pct"] == pytest.approx(
        (161.051 / 100.0 - 1.0) * 100.0, abs=1e-5
    )
    assert series["metrics"]["price_return_pct"] == pytest.approx(
        series["metrics"]["total_return_pct"], abs=1e-5
    )


def test_compare_handles_unknown_ticker_as_basket_error(client):
    response = client.post(
        "/api/compare",
        json=compare_body([payload("Mystery", [ticker("NOPE")])]),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["series"] == []
    assert len(body["errors"]) == 1
    assert "usable adjusted-close prices" in body["errors"][0]["message"]


def test_compare_clamps_out_of_bounds_dates(client):
    response = client.post(
        "/api/compare",
        json=compare_body([payload("Tech", [ticker("AAA")])], start="2010-01-01", end="2030-01-01"),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["range"]["effective_start"] == D0
    assert any("first available date" in warning for warning in body["warnings"])
    assert any("last available date" in warning for warning in body["warnings"])


def test_compare_rejects_invalid_date_ranges(client):
    reversed_response = client.post(
        "/api/compare",
        json=compare_body([payload("Tech", [ticker("AAA")])], start=D5, end=D0),
    )
    equal_response = client.post(
        "/api/compare",
        json=compare_body([payload("Tech", [ticker("AAA")])], start=D2, end=D2),
    )
    assert reversed_response.status_code == 422
    assert "before" in reversed_response.json()["detail"]
    assert equal_response.status_code == 422


def test_compare_rejects_empty_basket_list(client):
    response = client.post("/api/compare", json=compare_body([]))
    assert response.status_code == 422
    assert "at least one basket" in response.json()["detail"]


def test_compare_rejects_duplicate_tickers_in_one_basket(client):
    response = client.post(
        "/api/compare",
        json=compare_body([payload("Dup", [ticker("AAA"), ticker("AAA")])]),
    )
    assert response.status_code == 422
    assert "Duplicate ticker" in response.json()["detail"]


def test_compare_returns_warning_for_missing_data_within_basket(client):
    response = client.post(
        "/api/compare",
        json=compare_body([payload("Mixed", [ticker("AAA"), ticker("NODATA")])]),
    )
    assert response.status_code == 200
    series = response.json()["series"][0]
    nodata = next(
        item for item in series["constituents"] if item["ticker"] == "NODATA"
    )
    assert nodata["status"] == "no_data"
    assert series["weight_summary"]["included_count"] == 1
    assert any("NODATA" in warning for warning in series["warnings"])


def test_compare_handles_ticker_with_gap(client):
    response = client.post(
        "/api/compare",
        json=compare_body([payload("Gappy", [ticker("GAP"), ticker("BBB")])]),
    )
    assert response.status_code == 200
    series = response.json()["series"][0]
    assert all(value is not None for value in series["values"])
    assert series["metrics"]["total_return_pct"] is not None


# ----------------------------------------------------------------------
# First-run database building / ingestion jobs
# ----------------------------------------------------------------------
def test_sample_baskets_are_derived_from_current_data(tmp_path, fixture_db):
    app = create_app(
        db_path=fixture_db,
        baskets_path=tmp_path / "baskets.json",
        seed_samples=True,
    )
    with TestClient(app) as client:
        meta = client.get("/api/meta").json()
        available = {row["ticker"] for row in meta["tickers"]}
        sectors = {row["sector"] for row in meta["tickers"]}
        baskets = client.get("/api/baskets").json()["baskets"]

        assert baskets
        assert all(
            ticker["ticker"] in available
            for basket in baskets
            for ticker in basket["tickers"]
        )
        assert all(
            any(sector in basket["name"] for sector in sectors)
            or basket["name"] == "Broad sample"
            for basket in baskets
        )


def test_first_run_without_database_serves_ui_and_status(tmp_path, fixture_db):
    app = create_app(
        db_path=tmp_path / "stocks.sqlite",
        baskets_path=tmp_path / "baskets.json",
        seed_samples=False,
        ingestion_builder=make_fake_builder(fixture_db),
    )
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        status = client.get("/api/db/status").json()
        assert status["available"] is False
        assert status["error"] is None
        assert status["ingest"]["state"] == "idle"

        assert client.get("/api/meta").status_code == 503
        health = client.get("/api/health").json()
        assert health["status"] == "unavailable"
        assert client.get("/api/baskets").json()["count"] == 0
        assert (
            client.post(
                "/api/baskets",
                json={"name": "No db", "tickers": [{"ticker": "AAA"}]},
            ).status_code
            == 503
        )


def test_full_build_job_creates_database_and_reloads_app(tmp_path, fixture_db):
    db_path = tmp_path / "stocks.sqlite"
    app = create_app(
        db_path=db_path,
        baskets_path=tmp_path / "baskets.json",
        seed_samples=False,
        ingestion_builder=make_fake_builder(fixture_db),
    )
    with TestClient(app) as client:
        started = client.post("/api/ingest")
        assert started.status_code == 202
        first = started.json()
        assert first["state"] == "running"
        assert first["mode"] == "full"

        final = wait_for_ingest(client)
        assert final["state"] == "success"
        assert final["mode"] == "full"
        assert final["percent"] == 100.0
        assert final["summary"]["ticker_count"] == 7
        assert db_path.is_file()

        status = client.get("/api/db/status").json()
        assert status["available"] is True
        assert status["date_max"] == "2020-02-03"
        assert status["ticker_count"] == 7
        assert status["ingest"]["state"] == "success"

        meta = client.get("/api/meta").json()
        assert meta["ticker_count"] == 7
        compare = client.post(
            "/api/compare",
            json=compare_body([payload("Tech", [ticker("AAA"), ticker("BBB")])]),
        )
        assert compare.status_code == 200
        assert len(compare.json()["series"]) == 1


def test_existing_database_uses_incremental_mode(tmp_path, fixture_db):
    db_path = tmp_path / "stocks.sqlite"
    db_path.write_bytes(fixture_db.read_bytes())
    modes: list[str] = []
    app = create_app(
        db_path=db_path,
        baskets_path=tmp_path / "baskets.json",
        seed_samples=False,
        ingestion_builder=make_fake_builder(fixture_db, modes=modes),
    )
    with TestClient(app) as client:
        assert client.get("/api/db/status").json()["available"] is True
        assert client.post("/api/ingest").status_code == 202
        final = wait_for_ingest(client)
        assert final["state"] == "success"
        assert final["mode"] == "incremental"
        assert modes == ["incremental"]
        assert client.get("/api/db/status").json()["available"] is True


def test_second_ingest_request_is_rejected_while_running(tmp_path, fixture_db):
    release = threading.Event()
    app = create_app(
        db_path=tmp_path / "stocks.sqlite",
        baskets_path=tmp_path / "baskets.json",
        seed_samples=False,
        ingestion_builder=make_fake_builder(fixture_db, wait_event=release),
    )
    with TestClient(app) as client:
        assert client.post("/api/ingest").status_code == 202
        time.sleep(0.05)
        second = client.post("/api/ingest")
        assert second.status_code == 409
        assert "already running" in second.json()["detail"].lower()
        release.set()
        final = wait_for_ingest(client)
        assert final["state"] == "success"


def test_failed_build_reports_error_and_keeps_app_unavailable(tmp_path, fixture_db):
    app = create_app(
        db_path=tmp_path / "stocks.sqlite",
        baskets_path=tmp_path / "baskets.json",
        seed_samples=False,
        ingestion_builder=make_fake_builder(fixture_db, fail=True),
    )
    with TestClient(app) as client:
        assert client.post("/api/ingest").status_code == 202
        final = wait_for_ingest(client)
        assert final["state"] == "error"
        assert "fake ingestion failure" in final["error"]
        assert not (tmp_path / "stocks.sqlite").exists()
        assert client.get("/api/db/status").json()["available"] is False
        # A retry is allowed after a failure.
        assert client.get("/api/meta").status_code == 503


def test_corrupt_database_is_reported_and_can_be_rebuilt(tmp_path, fixture_db):
    db_path = tmp_path / "stocks.sqlite"
    db_path.write_bytes(b"not a sqlite database")
    app = create_app(
        db_path=db_path,
        baskets_path=tmp_path / "baskets.json",
        seed_samples=False,
        ingestion_builder=make_fake_builder(fixture_db),
    )
    with TestClient(app) as client:
        status = client.get("/api/db/status").json()
        assert status["available"] is False
        assert status["error"]
        assert client.post("/api/ingest").status_code == 202
        final = wait_for_ingest(client)
        assert final["state"] == "success"
        assert final["mode"] == "full"
        assert client.get("/api/db/status").json()["available"] is True
