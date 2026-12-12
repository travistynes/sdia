"""Test-only helpers for network-free ingestion verification."""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Callable

from fastapi.testclient import TestClient


def make_fake_builder(
    source_db: Path,
    *,
    delay: float = 0.03,
    fail: bool = False,
    wait_event=None,
    modes: list[str] | None = None,
) -> Callable:
    """A network-free stand-in for ingestion.build_db.build_database."""

    def builder(path: Path, mode: str, progress, logger):
        if modes is not None:
            modes.append(mode)
        progress("constituents", 0, 1, "Fetching fake constituents…")
        time.sleep(delay)
        if fail:
            raise RuntimeError("fake ingestion failure")
        progress("constituents", 1, 1, "Loaded fake constituents")
        if wait_event is not None:
            wait_event.wait(timeout=10)
        time.sleep(delay)
        shutil.copyfile(source_db, path)
        progress("prices", 1, 1, "Fake prices written")
        progress("finalizing", 0, 1, "Finalizing fake database…")
        time.sleep(delay)
        progress("finalizing", 1, 1, "Fake database complete")
        logger("fake builder finished")
        return {"rows_written": 123, "tickers_failed": []}

    return builder


def wait_for_ingest(client: TestClient, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get("/api/ingest/status").json()
        if last.get("state") in ("success", "error"):
            return last
        time.sleep(0.02)
    raise AssertionError(f"ingestion did not finish; last status={last}")
