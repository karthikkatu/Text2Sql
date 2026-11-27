"""Spider 1.0 data access: questions, schemas, difficulty and structure labels."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SPIDER_DIR = REPO_ROOT / "data" / "spider_data"
EVAL_DIR = Path(__file__).resolve().parent
RESULTS_DIR = EVAL_DIR / "results"

# Index constants from the official Spider evaluation (process_sql.py).
WHERE_OPS = ("not", "between", "=", ">", "<", ">=", "<=", "!=", "in", "like", "is", "exists")
AGG_OPS = ("none", "max", "min", "count", "sum", "avg")
DIFFICULTIES = ("easy", "medium", "hard", "extra")


@dataclass
class Example:
    """One Spider question with its gold SQL and derived labels."""

    qid: str
    db_id: str
    question: str
    gold_sql: str
    sql: dict = field(repr=False)

    @property
    def difficulty(self) -> str:
        return eval_hardness(self.sql)

    @property
    def labels(self) -> dict[str, Any]:
        return structure_labels(self.sql)


def _load(split_files: list[str], prefix: str) -> list[Example]:
    out: list[Example] = []
    for name in split_files:
        rows = json.loads((SPIDER_DIR / name).read_text())
        for row in rows:
            out.append(Example(
                qid=f"{prefix}_{len(out):04d}",
                db_id=row["db_id"],
                question=row["question"],
                gold_sql=row["query"],
                sql=row["sql"],
            ))
    return out


@lru_cache(maxsize=1)
def load_dev() -> list[Example]:
    """The 1,034 dev questions. Used only for reporting, never for tuning."""
    return _load(["dev.json"], "dev")


@lru_cache(maxsize=1)
def load_train() -> list[Example]:
    """The 8,659 train questions (train_spider + train_others)."""
    return _load(["train_spider.json", "train_others.json"], "train")


def db_path(db_id: str) -> Path:
    return SPIDER_DIR / "database" / db_id / f"{db_id}.sqlite"


def sqlite_url(db_id: str) -> str:
    """URL accepted by SQLTexter's SQLite loader (relative to SQLITE_DATA_DIR=data/)."""
    return f"sqlite:///spider_data/database/{db_id}/{db_id}.sqlite"


# --------------------------------------------------------------------------- schema

@dataclass
class Schema:
    """Schema of one Spider database, as listed in tables.json."""

    db_id: str
    tables: list[str]                              # original names
    columns: dict[str, list[tuple[str, str]]]      # table -> [(column, type)]
    primary_keys: dict[str, list[str]]
    foreign_keys: list[tuple[str, str, str, str]]  # (table, col, ref_table, ref_col)

    def fk_between(self, t1: str, t2: str) -> tuple[str, str] | None:
        """Columns (on t1, on t2) joining two tables, if a foreign key links them."""
        for a, ac, b, bc in self.foreign_keys:
            if a.lower() == t1.lower() and b.lower() == t2.lower():
                return ac, bc
            if a.lower() == t2.lower() and b.lower() == t1.lower():
                return bc, ac
        return None


@lru_cache(maxsize=1)
def _tables_json() -> dict[str, dict]:
    return {d["db_id"]: d for d in json.loads((SPIDER_DIR / "tables.json").read_text())}


@lru_cache(maxsize=None)
def load_schema(db_id: str) -> Schema:
    d = _tables_json()[db_id]
    tables = d["table_names_original"]
    columns: dict[str, list[tuple[str, str]]] = {t: [] for t in tables}
    col_ref: list[tuple[str, str]] = []
    for (t_idx, col), typ in zip(d["column_names_original"], d["column_types"]):
        if t_idx < 0:
            col_ref.append(("", col))
            continue
        columns[tables[t_idx]].append((col, typ))
        col_ref.append((tables[t_idx], col))
    pks: dict[str, list[str]] = {t: [] for t in tables}
    for pk in d["primary_keys"]:
        for idx in (pk if isinstance(pk, list) else [pk]):
            t, c = col_ref[idx]
            pks[t].append(c)
    fks = [(*col_ref[a], *col_ref[b]) for a, b in d["foreign_keys"]]
    return Schema(db_id, tables, columns, pks, fks)


@lru_cache(maxsize=None)
def create_table_ddl(db_id: str) -> str:
    """Full schema as normalised CREATE TABLE statements built from PRAGMA metadata.

    Every table with every column, its declared type, primary key and foreign
    keys. The DDL text stored in the Spider files is not used verbatim: its
    style varies per database (MySQL dumps with backticks and DEFAULT '' chains,
    comments), and the ASU gateway's web firewall rejects some of those dumps
    outright (world_1, dog_kennels). A uniform rendering avoids both.
    """
    def q(name: str) -> str:
        return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else '"' + name.replace('"', '""') + '"'

    conn = sqlite3.connect(f"{db_path(db_id).as_uri()}?mode=ro", uri=True)
    conn.text_factory = lambda b: b.decode("utf-8", errors="replace")
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        out = []
        for t in tables:
            cols = conn.execute(f"PRAGMA table_info({q(t)})").fetchall()  # cid, name, type, notnull, dflt, pk
            pks = [c[1] for c in sorted(cols, key=lambda c: c[5]) if c[5]]
            lines = [f"  {q(c[1])} {(c[2] or '').strip() or 'TEXT'}" for c in cols]
            if pks:
                lines.append(f"  PRIMARY KEY ({', '.join(q(p) for p in pks)})")
            for fk in conn.execute(f"PRAGMA foreign_key_list({q(t)})").fetchall():  # id, seq, table, from, to
                ref_col = f" ({q(fk[4])})" if fk[4] else ""
                lines.append(f"  FOREIGN KEY ({q(fk[3])}) REFERENCES {q(fk[2])}{ref_col}")
            out.append(f"CREATE TABLE {q(t)} (\n" + ",\n".join(lines) + "\n);")
    finally:
        conn.close()
    return "\n\n".join(out)


# ---------------------------------------------------------------- difficulty (official)

def _has_agg(unit) -> bool:
    return unit[0] != AGG_OPS.index("none")


def _count_agg(units) -> int:
    return len([u for u in units if _has_agg(u)])


def _nested(sql: dict) -> list[dict]:
    nested = []
    for cond in sql["from"]["conds"][::2] + sql["where"][::2] + sql["having"][::2]:
        if isinstance(cond[3], dict):
            nested.append(cond[3])
        if isinstance(cond[4], dict):
            nested.append(cond[4])
    for key in ("intersect", "except", "union"):
        if sql[key] is not None:
            nested.append(sql[key])
    return nested


def _count_component1(sql: dict) -> int:
    count = 0
    if len(sql["where"]) > 0:
        count += 1
    if len(sql["groupBy"]) > 0:
        count += 1
    if len(sql["orderBy"]) > 0:
        count += 1
    if sql["limit"] is not None:
        count += 1
    if len(sql["from"]["table_units"]) > 0:
        count += len(sql["from"]["table_units"]) - 1
    ao = sql["from"]["conds"][1::2] + sql["where"][1::2] + sql["having"][1::2]
    count += len([t for t in ao if t == "or"])
    conds = sql["from"]["conds"][::2] + sql["where"][::2] + sql["having"][::2]
    count += len([c for c in conds if c[1] == WHERE_OPS.index("like")])
    return count


def _count_others(sql: dict) -> int:
    count = 0
    agg = _count_agg(sql["select"][1])
    agg += _count_agg(sql["where"][::2])
    agg += _count_agg(sql["groupBy"])
    if len(sql["orderBy"]) > 0:
        agg += _count_agg([u[1] for u in sql["orderBy"][1] if u[1]]
                          + [u[2] for u in sql["orderBy"][1] if u[2]])
    agg += _count_agg(sql["having"])
    if agg > 1:
        count += 1
    if len(sql["select"][1]) > 1:
        count += 1
    if len(sql["where"]) > 1:
        count += 1
    if len(sql["groupBy"]) > 1:
        count += 1
    return count


def eval_hardness(sql: dict) -> str:  # pylint: disable=too-many-boolean-expressions,chained-comparison
    """Spider difficulty level, identical to ``Evaluator.eval_hardness``."""
    c1, c2, co = _count_component1(sql), len(_nested(sql)), _count_others(sql)
    if c1 <= 1 and co == 0 and c2 == 0:
        return "easy"
    if (co <= 2 and c1 <= 1 and c2 == 0) or (c1 <= 2 and co < 2 and c2 == 0):
        return "medium"
    if ((co > 2 and c1 <= 2 and c2 == 0) or (2 < c1 <= 3 and co <= 2 and c2 == 0)
            or (c1 <= 1 and co == 0 and c2 <= 1)):
        return "hard"
    return "extra"


# --------------------------------------------------------- structure labels (targets)

STRUCTURE_LABELS = ("join", "group_by", "order_by", "having", "nested", "limit", "where")


def structure_labels(sql: dict) -> dict[str, Any]:
    """Query-sketch labels derived from the parsed gold SQL.

    These are the targets of the classical structure classifiers: binary flags
    for each clause plus the aggregation of the first SELECT item.
    """
    select_units = sql["select"][1]
    first_agg = AGG_OPS[select_units[0][0]] if select_units else "none"
    return {
        "join": len(sql["from"]["table_units"]) > 1,
        "group_by": len(sql["groupBy"]) > 0,
        "order_by": len(sql["orderBy"]) > 0,
        "having": len(sql["having"]) > 0,
        "nested": len(_nested(sql)) > 0,
        "limit": sql["limit"] is not None,
        "where": len(sql["where"]) > 0,
        "agg": first_agg,
    }
