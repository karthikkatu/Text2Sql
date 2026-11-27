"""Aggregate per-question results into ``evaluation/results/summary.json``.

    uv run python -m evaluation.report [--n 500 --seed 42]

The summary is what the web UI's Results page and the final report show.
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timezone
from statistics import median

from evaluation.run_eval import METHODS, results_path
from evaluation.sample import sample_path
from evaluation.spider import DIFFICULTIES, RESULTS_DIR

LABELS = {
    "gold": ("Gold SQL (sanity check)", "check", "Gold query scored against itself; must be 100%."),
    "knn": ("kNN template", "classical",
            "TF-IDF nearest train question; its SQL adapted to the target schema by lexical schema linking."),
    "llm_full": ("LLM variant A: full schema", "llm",
                 "Whole schema as CREATE TABLE statements, one LLM call, no validation or repair."),
    "pipeline": ("SQLTexter pipeline: B+C+D", "llm",
                 "Graph schema selection with FK expansion, sqlglot read-only validation, one repair call."),
}
BOOTSTRAP_ROUNDS = 10_000


def _pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def _load(method: str, n: int, seed: int) -> list[dict]:
    path = results_path(method, n, seed)
    if not path.exists():
        return []
    rows = {}
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            rows[row["qid"]] = row  # last write wins if a question was rerun
    return list(rows.values())


def summarise(method: str, rows: list[dict], expected: int) -> dict:
    name, family, desc = LABELS[method]
    by_diff = {}
    for d in DIFFICULTIES:
        sub = [r for r in rows if r["difficulty"] == d]
        by_diff[d] = {"n": len(sub), "ex": round(sum(r["correct"] for r in sub) / len(sub), 4) if sub else None}
    lat = [r["latency_s"] for r in rows]
    n = len(rows) or 1
    return {
        "method": method, "name": name, "family": family, "description": desc,
        "n": len(rows), "complete": len(rows) == expected,
        "execution_accuracy": round(sum(r["correct"] for r in rows) / n, 4),
        "validity": round(sum(r["valid"] for r in rows) / n, 4),
        "by_difficulty": by_diff,
        "avg_llm_calls": round(sum(r.get("llm_calls", 0) for r in rows) / n, 2),
        "avg_prompt_tokens": round(sum(r.get("prompt_tokens", 0) for r in rows) / n, 1),
        "avg_completion_tokens": round(sum(r.get("completion_tokens", 0) for r in rows) / n, 1),
        "latency_p50_s": round(median(lat), 3) if lat else None,
        "latency_p95_s": round(_pct(lat, 0.95), 3) if lat else None,
        "off_topic_refusals": sum(bool(r.get("off_topic")) for r in rows),
        "method_errors": sum(bool(r.get("method_error")) for r in rows),
    }


def paired_bootstrap(a: list[dict], b: list[dict], seed: int = 0) -> dict | None:
    """95% CI of EX(b) - EX(a) over the questions both methods answered."""
    ra, rb = {r["qid"]: r["correct"] for r in a}, {r["qid"]: r["correct"] for r in b}
    common = sorted(set(ra) & set(rb))
    if not common:
        return None
    diffs = [int(rb[q]) - int(ra[q]) for q in common]
    rng = random.Random(seed)
    m = len(diffs)
    stats = sorted(sum(diffs[rng.randrange(m)] for _ in range(m)) / m for _ in range(BOOTSTRAP_ROUNDS))
    return {
        "n": m,
        "delta": round(sum(diffs) / m, 4),
        "ci95": [round(stats[int(0.025 * BOOTSTRAP_ROUNDS)], 4), round(stats[int(0.975 * BOOTSTRAP_ROUNDS)], 4)],
        "b_only_correct": sum(d == 1 for d in diffs),
        "a_only_correct": sum(d == -1 for d in diffs),
    }


def build(n: int, seed: int) -> dict:
    sample = json.loads(sample_path(n, seed).read_text())
    loaded = {m: _load(m, n, seed) for m in METHODS}
    methods = [summarise(m, rows, sample["n"]) for m, rows in loaded.items() if rows]
    hyp = paired_bootstrap(loaded["llm_full"], loaded["pipeline"])
    struct_path = RESULTS_DIR / "structure_classifier.json"
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "benchmark": "Spider 1.0 dev",
        "sample": {k: sample[k] for k in ("n", "seed", "strata")},
        "metric": "Execution accuracy: predicted and gold results equal as multisets of rows "
                  "(order ignored); errors and timeouts count as wrong.",
        "methods": methods,
        "hypothesis": {
            "statement": "Pipeline (B+C+D) improves execution accuracy over variant A by at least 5 points.",
            "comparison": "pipeline - llm_full",
            **(hyp or {}),
            "supported": bool(hyp and hyp["delta"] >= 0.05),
        } if hyp else None,
        "structure_classifier": json.loads(struct_path.read_text()) if struct_path.exists() else None,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    summary = build(args.n, args.seed)
    path = RESULTS_DIR / "summary.json"
    path.write_text(json.dumps(summary, indent=2))
    print(f"{'method':<34}{'n':>5}{'EX':>8}{'valid':>8}" + "".join(f"{d:>8}" for d in DIFFICULTIES)
          + f"{'calls':>7}{'p50 s':>8}{'p95 s':>8}")
    for m in summary["methods"]:
        diffs = "".join(f"{(m['by_difficulty'][d]['ex'] or 0):>8.1%}" for d in DIFFICULTIES)
        print(f"{m['name']:<34}{m['n']:>5}{m['execution_accuracy']:>8.1%}{m['validity']:>8.1%}{diffs}"
              f"{m['avg_llm_calls']:>7}{m['latency_p50_s']:>8}{m['latency_p95_s']:>8}")
    if summary["hypothesis"]:
        h = summary["hypothesis"]
        print(f"\npipeline - variant A: {h['delta']:+.1%}  95% CI [{h['ci95'][0]:+.1%}, {h['ci95'][1]:+.1%}]"
              f"  (n={h['n']}; hypothesis {'supported' if h['supported'] else 'not supported'})")
    print(f"wrote {path}")


if __name__ == "__main__":
    main()
