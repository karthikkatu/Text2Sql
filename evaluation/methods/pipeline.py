"""SQLTexter's own pipeline (variants B + C + D) run in-process through the SDK.

* B: graph schema selection (vector search over table/column descriptions,
  then foreign-key neighbours and connecting paths in FalkorDB).
* C: sqlglot validation (read-only check) before execution.
* D: repair loop (HealerAgent) on execution error. The app allows up to 3
  repair calls; ``REPAIR_ATTEMPTS`` below sets it for evaluation.

The final "explain the result in English" call does not affect the SQL, so it
is replaced by a no-op here to save one call per question. The relevancy
check stays: an off-topic verdict yields no SQL and is scored as wrong.
"""

from __future__ import annotations

import asyncio
import json

from evaluation.spider import EVAL_DIR, Example, sqlite_url

USER_ID = "eval"                       # keeps benchmark graphs out of the UI's list
LOADED_MARKER = EVAL_DIR / "cache" / "pipeline_loaded_dbs.json"
REPAIR_ATTEMPTS = 1                    # proposal variant D: one repair call

_client = None  # pylint: disable=invalid-name
_client_lock = asyncio.Lock()
_db_locks: dict[str, asyncio.Lock] = {}


def _loaded() -> set[str]:
    return set(json.loads(LOADED_MARKER.read_text())) if LOADED_MARKER.exists() else set()


def _mark_loaded(db_id: str) -> None:
    done = _loaded() | {db_id}
    LOADED_MARKER.parent.mkdir(parents=True, exist_ok=True)
    LOADED_MARKER.write_text(json.dumps(sorted(done)))


def _patch_pipeline() -> None:
    import api.core.text2sql as t2s  # pylint: disable=import-outside-toplevel
    from api.agents.healer_agent import HealerAgent  # pylint: disable=import-outside-toplevel

    t2s.format_ai_response = lambda **_kwargs: ""

    class _BoundedHealer(HealerAgent):  # pylint: disable=too-few-public-methods
        def __init__(self, max_healing_attempts: int = 3):
            super().__init__(max_healing_attempts=min(max_healing_attempts, REPAIR_ATTEMPTS))

    t2s.HealerAgent = _BoundedHealer


async def _get_client():
    global _client  # pylint: disable=global-statement
    async with _client_lock:
        if _client is None:
            from sqltexter import SQLTexter  # pylint: disable=import-outside-toplevel
            _patch_pipeline()
            _client = SQLTexter(user_id=USER_ID)
    return _client


async def ensure_loaded(db_id: str) -> None:
    """Load the schema graph once per database (bug-2 fix makes reloads idempotent)."""
    client = await _get_client()
    lock = _db_locks.setdefault(db_id, asyncio.Lock())
    async with lock:
        if db_id in _loaded():
            return
        conn = await client.connect_database(sqlite_url(db_id))
        if not conn.success:
            raise RuntimeError(f"failed to load {db_id}: {conn.message}")
        _mark_loaded(db_id)


async def apredict(ex: Example) -> dict:
    client = await _get_client()
    await ensure_loaded(ex.db_id)
    result = await client.query(ex.db_id, ex.question)
    return {
        "pred_sql": result.sql_query or "",
        "pipeline_valid": result.is_valid,
        "pipeline_error": result.error_message,
        "off_topic": (result.ai_response or "").startswith("Off topic"),
    }


async def close() -> None:
    if _client is not None:
        await _client.close()
