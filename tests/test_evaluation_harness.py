"""Unit tests for the Spider evaluation harness (no LLM, no FalkorDB)."""

import pytest

from evaluation.executor import results_match
from evaluation.methods.knn_template import _normalise_quotes, link_score, question_values
from evaluation.methods.llm_full_schema import extract_sql
from evaluation.spider import SPIDER_DIR, eval_hardness, structure_labels

needs_spider = pytest.mark.skipif(not (SPIDER_DIR / "dev.json").exists(), reason="Spider data not present")


def test_results_match_ignores_row_order_but_not_multiplicity():
    assert results_match([(1, "a"), (2, "b")], [(2, "b"), (1, "a")])
    assert results_match([(2.0,)], [(2,)])
    assert not results_match([(1,), (1,)], [(1,)])
    assert not results_match([(1, "a")], [("a", 1)])


def test_extract_sql_from_fenced_reply():
    reply = "Here you go:\n```sql\nSELECT name FROM singer;\n```\nThis lists names."
    assert extract_sql(reply) == "SELECT name FROM singer"
    assert extract_sql("SELECT 1; SELECT 2") == "SELECT 1"


def test_knn_text_helpers():
    assert _normalise_quotes('SELECT * FROM t WHERE c = "France"') == "SELECT * FROM t WHERE c = 'France'"
    assert link_score("song_name", {"song", "name"}) == 1.0
    strings, numbers = question_values('Which singers from "France" are older than 30?')
    assert strings == ["France"] and numbers == ["30"]


@needs_spider
def test_hardness_matches_official_dev_distribution():
    from collections import Counter  # pylint: disable=import-outside-toplevel
    from evaluation.spider import load_dev  # pylint: disable=import-outside-toplevel
    counts = Counter(e.difficulty for e in load_dev())
    assert counts == {"easy": 248, "medium": 446, "hard": 174, "extra": 166}


@needs_spider
def test_structure_labels_for_a_join_query():
    from evaluation.spider import load_dev  # pylint: disable=import-outside-toplevel
    ex = next(e for e in load_dev() if " JOIN " in e.gold_sql.upper() and "GROUP BY" in e.gold_sql.upper())
    labels = structure_labels(ex.sql)
    assert labels["join"] and labels["group_by"]
    assert eval_hardness(ex.sql) in {"medium", "hard", "extra"}
