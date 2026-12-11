"""API-level tests against a controlled test database."""

from __future__ import annotations

import pytest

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
) -> dict:
    body = {"name": name, "weighting": weighting, "tickers": tickers}
    if color:
        body["color"] = color
    if rebalance:
        body["rebalance"] = rebalance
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
        ),
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Core renamed"
    assert updated.json()["weighting"] == "custom"
    assert updated.json()["rebalance"] == "monthly"
    assert updated.json()["tickers"][1]["excluded"] is True

    duplicated = client.post(f"/api/baskets/{basket['id']}/duplicate")
    assert duplicated.status_code == 201
    assert duplicated.json()["name"] == "Core renamed (copy)"
    assert duplicated.json()["rebalance"] == "monthly"
    assert duplicated.json()["id"] != basket["id"]

    assert client.delete(f"/api/baskets/{basket['id']}").status_code == 204
    assert client.delete(f"/api/baskets/{basket['id']}").status_code == 404
    assert client.get("/api/baskets").json()["count"] == 1


def test_create_basket_rejects_unknown_ticker(client):
    response = client.post("/api/baskets", json=payload("Bad", [ticker("NOPE")]))
    assert response.status_code == 422
    assert "Unknown ticker" in response.json()["detail"]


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
    assert tech["metrics"]["final_growth_of_10000"] == pytest.approx(
        10_000.0 * (1.0 + expected_tech / 100.0), abs=0.01
    )
    assert tech["metrics"]["max_drawdown_pct"] is not None
    assert tech["weight_summary"]["included_count"] == 2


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
    assert any("added on 2020-01-07" in warning for warning in late["warnings"])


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
