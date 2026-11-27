"""Regression tests: the schema reaching the SQL prompt carries keys and FK targets.

Covers the three defects that degraded multi-table SQL:
* foreign keys were stringified, then dropped by the formatter (no join targets);
* column keys were read from ``columns.key`` / compared with 'PRI', which no
  loader writes, so every key read as null;
* ``load_to_graph`` only ever CREATEs, so reconnecting duplicated the schema.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from api.agents.analysis_agent import AnalysisAgent
from api.graph import _get_unique_tables, _parse_foreign_keys

FKS = [{"constraint_name": "fk_concert_0", "column": "Stadium_ID",
        "referenced_table": "stadium", "referenced_column": "Stadium_ID"}]


def _row(name="concert"):
    cols = [
        {"columnName": "concert_ID", "description": "id", "dataType": "int",
         "keyType": "PRIMARY KEY", "nullable": "NO"},
        {"columnName": "Stadium_ID", "description": "stadium", "dataType": "text",
         "keyType": "FOREIGN KEY", "nullable": "YES"},
    ]
    return [name, "Concerts", json.dumps(FKS), cols]


def test_parse_foreign_keys_handles_json_list_and_garbage():
    assert _parse_foreign_keys(json.dumps(FKS)) == FKS
    assert _parse_foreign_keys(FKS) == FKS
    assert _parse_foreign_keys("") == []
    assert _parse_foreign_keys("not json") == []
    assert _parse_foreign_keys(None) == []


def test_unique_tables_keeps_structured_foreign_keys():
    tables = _get_unique_tables([_row(), _row()])
    assert len(tables) == 1
    assert tables[0][2] == FKS


def test_prompt_contains_join_target_and_keys():
    agent = AnalysisAgent([], [])
    text = agent._format_schema(_get_unique_tables([_row()]))  # pylint: disable=protected-access
    assert "Stadium_ID references stadium.Stadium_ID" in text
    assert "concert_ID (int, PRIMARY KEY, NOT NULL)" in text
    assert "Stadium_ID (text, FOREIGN KEY, NULLABLE)" in text
    assert "None" not in text


@pytest.mark.asyncio
async def test_load_to_graph_clears_previous_schema_and_keeps_rules():
    graph = MagicMock()
    graph.query = AsyncMock(side_effect=lambda q, *a, **k: SimpleNamespace(
        result_set=[["keep these rules"]] if "RETURN d.user_rules" in q else []))
    db = MagicMock()
    db.select_graph.return_value = graph

    entities = {"t": {"description": "Table t", "foreign_keys": [], "col_descriptions": ["c"],
                      "columns": {"c": {"description": "c", "type": "int", "null": "NO", "key": "NONE"}}}}
    with patch("api.loaders.graph_loader.vector_size_off_loop", AsyncMock(return_value=3)), \
            patch("api.loaders.graph_loader.embed_off_loop", AsyncMock(return_value=[[0.0, 0.0, 0.0]])), \
            patch("api.loaders.graph_loader.create_combined_description"), \
            patch("api.loaders.graph_loader.generate_db_description", return_value="desc"):
        from api.loaders.graph_loader import load_to_graph  # pylint: disable=import-outside-toplevel
        await load_to_graph("g", entities, {}, db=db)

    queries = [c.args[0] for c in graph.query.call_args_list]
    delete_at = next(i for i, q in enumerate(queries) if "DETACH DELETE" in q)
    create_db_at = next(i for i, q in enumerate(queries) if "CREATE (d:Database" in q)
    assert delete_at < create_db_at
    create_db_call = graph.query.call_args_list[create_db_at]
    assert create_db_call.args[1]["user_rules"] == "keep these rules"
