# Spider evaluation and classical baselines

Everything runs on Spider 1.0 in `data/spider_data/` (gitignored). Install the extra first: `uv sync --all-extras`.

## Methods

| Method | `--method` | What it does |
|---|---|---|
| Gold sanity check | `gold` | Gold SQL scored against itself. Must be 100%. |
| kNN template (classical) | `knn` | TF-IDF nearest train question. Its gold SQL is rewritten onto the target schema with sqlglot, by lexical schema linking and the target's foreign keys. No LLM. |
| LLM variant A | `llm_full` | Whole schema as normalised `CREATE TABLE` statements, one call, no validation or repair. |
| SQLTexter pipeline (B+C+D) | `pipeline` | The app's own pipeline through the SDK: graph schema selection with FK expansion, sqlglot read-only check, one repair call. Needs FalkorDB. |

Structure classifiers (logistic regression per sketch label, decision tree for difficulty) are in `classical/structure_classifier.py`.

## Reproduce

```bash
make docker-falkordb                                   # pipeline only
uv run python -m evaluation.sample --n 500 --seed 42   # already committed: samples/dev_n500_seed42.json
uv run python -m evaluation.run_eval --method gold
uv run python -m evaluation.run_eval --method knn
uv run python -m evaluation.run_eval --method llm_full --concurrency 3
uv run python -m evaluation.run_eval --method pipeline --concurrency 4
uv run python -m evaluation.classical.structure_classifier
uv run python -m evaluation.report                     # writes results/summary.json
```

Runs resume. A question is retried only if its method failed, for example on a gateway error. LLM calls are cached in `cache/llm/`, keyed by a hash of the request.

## Scoring

Execution accuracy: the predicted and gold SQL both run read-only on the database, with a 30 s timeout. A prediction is correct when the two results hold the same multiset of rows. Row order is ignored, column order is not. Errors, empty SQL, refusals and timeouts count as wrong. Difficulty uses the official Spider hardness rules, which reproduce the published dev counts of 248/446/174/166.

## Demo

`make run-dev` (or `uv run uvicorn api.index:app --port 5000`), then:

* **Live query:** connect a Spider database from the UI with `sqlite:///spider_data/database/car_1/car_1.sqlite` and ask a question.
* **Results:** the chart icon in the sidebar opens `/results`, which reads `results/summary.json`.
