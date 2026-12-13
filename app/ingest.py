"""Background ingestion jobs and atomic database promotion.

The heavy lifting lives in :mod:`ingestion.build_db`. This module owns the job
state, progress reporting, temporary database handling, validation, and atomic
replacement so the running dashboard is never pointed at a half-written file.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from app.db import StockDatabase

ProgressFn = Callable[[str, int, int, str], None]
LoggerFn = Callable[[str], None]
BuilderFn = Callable[..., dict[str, Any]]


class IngestBusy(RuntimeError):
    """Raised when an ingestion job is already running."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class IngestState:
    state: str = "idle"
    mode: str | None = None
    phase: str = ""
    message: str = ""
    current: int = 0
    total: int = 0
    percent: float = 0.0
    error: str | None = None
    summary: dict[str, Any] | None = None
    started_at: str | None = None
    finished_at: str | None = None
    log_tail: list[str] = field(default_factory=list)

    def snapshot(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["log_tail"] = list(self.log_tail[-20:])
        return payload


class IngestionManager:
    def __init__(
        self,
        db_path: str | Path,
        builder: BuilderFn | None = None,
        reload_callback: Callable[[], Any] | None = None,
    ) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.temp_path = self.db_path.with_name(
            f".{self.db_path.name}.ingesting.sqlite"
        )
        self._builder = builder
        self._reload_callback = reload_callback
        self._lock = threading.RLock()
        self._state = IngestState()
        self._thread: threading.Thread | None = None
        self.cleanup_stale_temp()

    # ------------------------------------------------------------------
    # Temp cleanup / reporting
    # ------------------------------------------------------------------
    def cleanup_stale_temp(self) -> None:
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(f"{self.temp_path}{suffix}").unlink(missing_ok=True)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return self._state.snapshot()

    def _log(self, message: str) -> None:
        print(f"[ingest] {message}", flush=True)
        with self._lock:
            self._state.log_tail.append(message)
            if len(self._state.log_tail) > 200:
                del self._state.log_tail[:-200]

    @staticmethod
    def _percent(phase: str, current: int, total: int) -> float:
        ratio = (current / total) if total > 0 else 0.0
        ratio = max(0.0, min(1.0, ratio))
        if phase == "constituents":
            return round(ratio * 5.0, 1)
        if phase == "prices":
            return round(5.0 + ratio * 85.0, 1)
        if phase == "finalizing":
            return round(90.0 + ratio * 10.0, 1)
        return round(ratio * 100.0, 1)

    def _on_progress(
        self, phase: str, current: int, total: int, message: str
    ) -> None:
        with self._lock:
            self._state.phase = phase
            self._state.current = int(current)
            self._state.total = int(total)
            self._state.message = message
            self._state.percent = self._percent(phase, current, total)

    # ------------------------------------------------------------------
    # Start / run
    # ------------------------------------------------------------------
    def start(self, mode: str) -> dict[str, Any]:
        if mode not in ("full", "incremental"):
            raise ValueError("mode must be 'full' or 'incremental'.")
        with self._lock:
            if self._state.state == "running":
                raise IngestBusy("A database build is already running.")
            self.cleanup_stale_temp()
            self._state = IngestState(
                state="running",
                mode=mode,
                phase="preparing",
                message=(
                    "Preparing a full 10-year build…"
                    if mode == "full"
                    else "Preparing an incremental update…"
                ),
                started_at=_now(),
            )
            self._thread = threading.Thread(
                target=self._run,
                args=(mode,),
                name="market-db-ingest",
                daemon=True,
            )
            self._thread.start()
            return self._state.snapshot()

    def _run(self, mode: str) -> None:
        temp_path = self.temp_path
        try:
            if mode == "incremental":
                if not self.db_path.is_file():
                    raise RuntimeError(
                        "Incremental update requires an existing stocks.sqlite."
                    )
                self._log("Creating a consistent copy of the existing database…")
                self._copy_database(self.db_path, temp_path)

            builder = self._builder or _default_builder
            self._log(
                "Starting full build." if mode == "full" else "Starting incremental update."
            )
            summary = builder(
                temp_path,
                mode=mode,
                progress=self._on_progress,
                logger=self._log,
            )
            if not isinstance(summary, dict):
                summary = {}

            _checkpoint_sqlite(temp_path)
            temp_db = StockDatabase(temp_path)
            meta = temp_db.meta()
            if not meta.get("ticker_count"):
                raise RuntimeError("The built database contains no usable price data.")

            for suffix in ("-wal", "-shm", "-journal"):
                Path(f"{self.db_path}{suffix}").unlink(missing_ok=True)
            os.replace(temp_path, self.db_path)
            for suffix in ("-wal", "-shm", "-journal"):
                Path(f"{self.db_path}{suffix}").unlink(missing_ok=True)

            if self._reload_callback is not None:
                self._reload_callback()

            summary = {
                **summary,
                "database": str(self.db_path),
                "date_min": meta.get("date_min"),
                "date_max": meta.get("date_max"),
                "ticker_count": meta.get("ticker_count"),
                "price_rows": meta.get("price_rows"),
            }
            with self._lock:
                self._state.state = "success"
                self._state.phase = "done"
                self._state.percent = 100.0
                self._state.current = self._state.total
                if summary.get("up_to_date"):
                    self._state.message = (
                        summary.get("message") or "Database is already up to date."
                    )
                else:
                    self._state.message = (
                        "Database build complete."
                        if mode == "full"
                        else "Database update complete."
                    )
                self._state.summary = summary
                self._state.finished_at = _now()
            self._log(self._state.message)
        except Exception as exc:
            self.cleanup_stale_temp()
            self._log(f"Build failed: {exc}")
            self._log(traceback.format_exc(limit=8).strip())
            with self._lock:
                self._state.state = "error"
                self._state.phase = "error"
                self._state.error = str(exc)
                self._state.message = f"Database build failed: {exc}"
                self._state.finished_at = _now()
        finally:
            for suffix in ("-wal", "-shm", "-journal"):
                Path(f"{temp_path}{suffix}").unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # SQLite helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _copy_database(source: Path, destination: Path) -> None:
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(f"{destination}{suffix}").unlink(missing_ok=True)
        uri = f"file:{quote(str(source.resolve()))}?mode=ro"
        src = sqlite3.connect(uri, uri=True, timeout=30)
        dst = sqlite3.connect(destination, timeout=30)
        try:
            src.backup(dst)
            dst.commit()
        finally:
            dst.close()
            src.close()
        _checkpoint_sqlite(destination)


def _checkpoint_sqlite(path: Path) -> None:
    if not path.is_file():
        return
    conn = sqlite3.connect(path, timeout=30)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.commit()
    finally:
        conn.close()
    for suffix in ("-wal", "-shm", "-journal"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def _default_builder(
    db_path: Path,
    mode: str,
    progress: ProgressFn,
    logger: LoggerFn,
) -> dict[str, Any]:
    try:
        from ingestion.build_db import build_database
    except ImportError as exc:
        raise RuntimeError(
            "Ingestion dependencies are missing. Install app/requirements.txt."
        ) from exc
    return build_database(
        db_path=db_path,
        mode=mode,
        progress=progress,
        logger=logger,
    )
