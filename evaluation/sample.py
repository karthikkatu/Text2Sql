"""Fix the registered dev sample: stratified by difficulty, seed published.

    uv run python -m evaluation.sample --n 500 --seed 42

Writes ``evaluation/samples/dev_n{N}_seed{SEED}.json`` holding the question
ids. Every method must be run on exactly this file.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

from evaluation.spider import DIFFICULTIES, EVAL_DIR, load_dev

SAMPLES_DIR = EVAL_DIR / "samples"


def sample_path(n: int, seed: int) -> Path:
    return SAMPLES_DIR / f"dev_n{n}_seed{seed}.json"


def make_sample(n: int, seed: int) -> dict:
    dev = load_dev()
    by_diff: dict[str, list[str]] = defaultdict(list)
    for ex in dev:
        by_diff[ex.difficulty].append(ex.qid)

    rng = random.Random(seed)
    total = len(dev)
    # Proportional allocation (largest remainder) keeps the dev difficulty mix.
    quotas = {d: n * len(by_diff[d]) / total for d in DIFFICULTIES}
    alloc = {d: int(q) for d, q in quotas.items()}
    for d in sorted(DIFFICULTIES, key=lambda d: quotas[d] - alloc[d], reverse=True)[: n - sum(alloc.values())]:
        alloc[d] += 1

    chosen: list[str] = []
    for d in DIFFICULTIES:
        chosen += rng.sample(sorted(by_diff[d]), alloc[d])
    chosen.sort()
    return {
        "split": "dev",
        "n": len(chosen),
        "seed": seed,
        "strata": {d: alloc[d] for d in DIFFICULTIES},
        "population": {d: len(by_diff[d]) for d in DIFFICULTIES},
        "qids": chosen,
    }


def load_sample(n: int, seed: int) -> list[str]:
    return json.loads(sample_path(n, seed).read_text())["qids"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    sample = make_sample(args.n, args.seed)
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    path = sample_path(args.n, args.seed)
    path.write_text(json.dumps(sample, indent=1))
    print(f"wrote {path.relative_to(EVAL_DIR.parent)}: {sample['strata']} (population {sample['population']})")


if __name__ == "__main__":
    main()
