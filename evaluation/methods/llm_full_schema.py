"""LLM variant A: full schema as CREATE TABLE statements, one call, no repair.

The prompt below is the frozen variant-A template. Same model as the pipeline
(``Config.COMPLETION_MODEL``), temperature 0.
"""

from __future__ import annotations

import re

from evaluation.spider import Example, create_table_ddl

SYSTEM = "You are an expert SQLite developer. You translate questions into a single SQLite query."

TEMPLATE = """Database schema:

{ddl}

Question: {question}

Write one SQLite SELECT statement that answers the question.
Return only the SQL, with no explanation and no markdown."""

_FENCE = re.compile(r"```(?:sql|sqlite)?\s*(.*?)```", re.S | re.I)


def extract_sql(text: str) -> str:
    """Pull the SQL out of a model reply: code fence if any, first statement only."""
    text = (text or "").strip()
    m = _FENCE.search(text)
    if m:
        text = m.group(1).strip()
    # Drop leading prose such as "Here is the query:".
    m = re.search(r"\b(WITH|SELECT)\b", text, re.I)
    if m:
        text = text[m.start():]
    return text.split(";")[0].strip()


def predict(ex: Example) -> dict:
    from api.agents.utils import run_completion  # pylint: disable=import-outside-toplevel

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": TEMPLATE.format(ddl=create_table_ddl(ex.db_id), question=ex.question)},
    ]
    reply = run_completion(messages, label="eval.variant_a", temperature=0)
    return {"pred_sql": extract_sql(reply)}
