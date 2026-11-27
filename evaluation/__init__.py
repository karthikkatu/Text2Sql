"""Spider evaluation harness and classical baselines for SQLTexter.

Entry points:

    uv run python -m evaluation.sample           # fix the registered dev sample
    uv run python -m evaluation.run_eval --method gold|knn|llm_full|pipeline
    uv run python -m evaluation.classical.structure_classifier
    uv run python -m evaluation.report           # build results/summary.json
"""
