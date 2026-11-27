"""Run one method on the registered dev sample and score it by execution.

    uv run python -m evaluation.run_eval --method gold          # sanity: must be 100%
    uv run python -m evaluation.run_eval --method knn
    uv run python -m evaluation.run_eval --method llm_full      # variant A
    uv run python -m evaluation.run_eval --method pipeline      # variants B+C+D

Predictions are appended to ``evaluation/results/<method>__<sample>.jsonl``
one line per question, so an interrupted run resumes where it stopped.
LLM calls are cached on disk by prompt hash (``evaluation/cache/llm``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time
from pathlib import Path

from evaluation import llm_accounting
from evaluation.executor import score
from evaluation.sample import load_sample, sample_path
from evaluation.spider import RESULTS_DIR, Example, load_dev

METHODS = ("gold", "knn", "llm_full", "pipeline")


def results_path(method: str, n: int, seed: int) -> Path:
    return RESULTS_DIR / f"{method}__{sample_path(n, seed).stem}.jsonl"


def _sync_predictor(method: str):
    if method == "gold":
        return lambda ex: {"pred_sql": ex.gold_sql}
    if method == "knn":
        from evaluation.methods import knn_template  # pylint: disable=import-outside-toplevel
        knn_template.neighbours("warm up the index")
        return knn_template.predict
    if method == "llm_full":
        from evaluation.methods import llm_full_schema  # pylint: disable=import-outside-toplevel
        return llm_full_schema.predict
    return None


async def _run_one(ex: Example, sync_pred, sem: asyncio.Semaphore) -> dict:
    async with sem:
        usage = llm_accounting.Usage()
        token = llm_accounting.bind(usage)
        started = time.perf_counter()
        error = None
        try:
            if sync_pred is not None:
                out = await asyncio.to_thread(sync_pred, ex)
            else:
                from evaluation.methods import pipeline  # pylint: disable=import-outside-toplevel
                out = await pipeline.apredict(ex)
        except Exception as e:  # pylint: disable=broad-exception-caught
            out, error = {"pred_sql": ""}, f"{type(e).__name__}: {e}"
        finally:
            llm_accounting.unbind(token)
        latency = time.perf_counter() - started
        scored = await asyncio.to_thread(score, ex.db_id, out.get("pred_sql", ""), ex.gold_sql)
        return {
            "qid": ex.qid, "db_id": ex.db_id, "difficulty": ex.difficulty,
            "question": ex.question, "gold_sql": ex.gold_sql,
            **out, **scored, **usage.as_dict(),
            "latency_s": round(latency, 3), "method_error": error,
        }


async def run(method: str, n: int, seed: int, concurrency: int, limit: int | None) -> Path:  # pylint: disable=too-many-locals
    if method in ("llm_full", "pipeline"):
        llm_accounting.install()
    qids = load_sample(n, seed)
    by_id = {e.qid: e for e in load_dev()}
    out_path = results_path(method, n, seed)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # A question counts as done once it has a row without a method error.
    # Rows that failed for infrastructure reasons (gateway 5xx, timeouts) are
    # retried on the next run; the report keeps the latest row per question.
    latest: dict[str, dict] = {}
    if out_path.exists():
        for line in out_path.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                latest[row["qid"]] = row
    done = {q for q, row in latest.items() if not row.get("method_error")}
    todo = [by_id[q] for q in qids if q not in done]
    if limit is not None:
        todo = todo[:limit]
    print(f"{method}: {len(done)} done, {len(todo)} to run -> {out_path.relative_to(RESULTS_DIR.parent.parent)}")

    sync_pred = _sync_predictor(method)
    if method == "pipeline":
        from evaluation.methods import pipeline  # pylint: disable=import-outside-toplevel
        # Load each schema graph first, sequentially, so question latency excludes setup.
        for db_id in sorted({e.db_id for e in todo}):
            print(f"  loading schema graph {db_id} ...", flush=True)
            await pipeline.ensure_loaded(db_id)

    sem = asyncio.Semaphore(concurrency)
    correct = finished = 0
    tasks = [asyncio.create_task(_run_one(ex, sync_pred, sem)) for ex in todo]
    with out_path.open("a") as fh:
        for fut in asyncio.as_completed(tasks):
            row = await fut
            fh.write(json.dumps(row, default=str) + "\n")
            fh.flush()
            finished += 1
            correct += row["correct"]
            if finished % 25 == 0 or finished == len(todo):
                print(f"  {finished}/{len(todo)}  EX so far {correct / finished:.1%}", flush=True)

    if method == "pipeline":
        from evaluation.methods import pipeline  # pylint: disable=import-outside-toplevel
        await pipeline.close()
    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--method", choices=METHODS, required=True)
    ap.add_argument("--n", type=int, default=500, help="registered sample size")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--limit", type=int, default=None, help="run at most this many new questions")
    args = ap.parse_args()
    # Configure first: api.graph calls basicConfig(INFO) at import, which is a
    # no-op once the root logger has a handler. Keeps per-call INFO lines quiet.
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(run(args.method, args.n, args.seed, args.concurrency, args.limit))


if __name__ == "__main__":
    main()
