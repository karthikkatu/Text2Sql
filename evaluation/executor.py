"""Read-only SQL execution with a timeout, and execution-accuracy comparison."""

from __future__ import annotations

import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

from evaluation.spider import db_path

DEFAULT_TIMEOUT_S = 30.0
MAX_ROWS = 100_000


@dataclass
class ExecResult:
    ok: bool
    rows: list[tuple] | None = None
    error: str | None = None
    seconds: float = 0.0


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def execute(db_id: str, sql: str, timeout_s: float = DEFAULT_TIMEOUT_S) -> ExecResult:
    """Run *sql* on the Spider database, read-only, aborting after *timeout_s*."""
    if not sql or not sql.strip():
        return ExecResult(False, error="empty SQL")
    start = time.monotonic()
    deadline = start + timeout_s
    conn = sqlite3.connect(f"{db_path(db_id).as_uri()}?mode=ro", uri=True, check_same_thread=False)
    conn.text_factory = _decode
    conn.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
    try:
        cur = conn.execute(sql)
        rows = cur.fetchmany(MAX_ROWS) if cur.description is not None else []
        return ExecResult(True, rows=[tuple(r) for r in rows], seconds=time.monotonic() - start)
    except Exception as e:  # pylint: disable=broad-exception-caught
        msg = "timeout" if time.monotonic() > deadline else f"{type(e).__name__}: {e}"
        return ExecResult(False, error=msg, seconds=time.monotonic() - start)
    finally:
        conn.close()


def _norm(value: Any) -> Any:
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        return round(value, 6)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return value


def _key(row: tuple) -> tuple:
    return tuple((type(v).__name__ if v is not None else "", str(v)) for v in row)


def results_match(pred: list[tuple], gold: list[tuple]) -> bool:
    """Execution equivalence: same multiset of rows, compared after sorting.

    Row order is ignored (the proposal's "compared after sorting"). Column
    order must match. Floats are rounded to 6 places so 2.5 and 2.50000001
    compare equal; an integral float equals the integer.
    """
    p = Counter(_key(tuple(_norm(v) for v in r)) for r in pred)
    g = Counter(_key(tuple(_norm(v) for v in r)) for r in gold)
    return p == g


def score(db_id: str, pred_sql: str, gold_sql: str) -> dict[str, Any]:
    """Execute prediction and gold; return correctness, validity and error."""
    gold = execute(db_id, gold_sql)
    pred = execute(db_id, pred_sql)
    return {
        "valid": pred.ok,
        "correct": bool(pred.ok and gold.ok and results_match(pred.rows, gold.rows)),
        "gold_ok": gold.ok,
        "exec_error": pred.error,
        "exec_seconds": round(pred.seconds, 4),
    }
