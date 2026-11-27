"""Benchmark results route (``/evaluation/results``) for the web UI's Results page.

Serves ``evaluation/results/summary.json``, written by
``uv run python -m evaluation.report``. Read-only; the server never runs the
benchmark itself. Not tagged as an MCP tool.
"""

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException

SUMMARY_PATH = Path(__file__).resolve().parents[2] / "evaluation" / "results" / "summary.json"

evaluation_router = APIRouter(tags=["Evaluation"])


@evaluation_router.get("/results")
async def get_results() -> dict:
    """Return the latest Spider evaluation summary, or 404 if none was built."""
    try:
        return json.loads(SUMMARY_PATH.read_text())
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail="No evaluation results yet. Run: uv run python -m evaluation.report",
        ) from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="Evaluation summary is not valid JSON") from exc
