"""Classical baseline: nearest-neighbour template retrieval + schema substitution.

1. All train questions are indexed with TF-IDF (word 1-2 grams).
2. For a dev question, the k most similar train questions are retrieved.
3. The neighbour's gold SQL is parsed with sqlglot and used as a template:
   tables, columns and literal values are substituted with the dev database's
   tables/columns ranked by lexical schema linking against the question, and
   join conditions are rewritten to the dev schema's foreign keys.
4. Candidates are tried in similarity order; the first adapted query that
   executes without error is returned (otherwise the top one).

No neural model and no LLM is involved. Only train data is indexed.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from functools import lru_cache

import sqlglot
from sqlglot import exp

from evaluation.executor import execute
from evaluation.spider import Example, Schema, load_schema, load_train

K = 10
_STOP = {
    "the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "is", "are", "was", "were", "be",
    "what", "which", "who", "whom", "whose", "how", "many", "much", "list", "show", "give", "find",
    "return", "all", "each", "every", "with", "by", "that", "than", "from", "their", "its", "his",
    "her", "do", "does", "did", "have", "has", "had", "me", "there", "this", "those", "these", "as",
    "at", "it", "number", "count", "name", "names", "different", "distinct",
}


# ----------------------------------------------------------------- text utilities

def _split_ident(name: str) -> list[str]:
    name = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    return [t for t in re.split(r"[^A-Za-z0-9]+", name.lower()) if t]


def _stem(tok: str) -> str:
    for suf in ("ies", "es", "s"):
        if tok.endswith(suf) and len(tok) > len(suf) + 2:
            return tok[: -len(suf)] + ("y" if suf == "ies" else "")
    return tok


def _q_stems(question: str) -> set[str]:
    return {_stem(t) for t in re.findall(r"[a-z0-9]+", question.lower()) if t not in _STOP}


def link_score(name: str, q_stems: set[str]) -> float:
    """Fraction of an identifier's tokens found (exactly or fuzzily) in the question."""
    toks = [_stem(t) for t in _split_ident(name)]
    if not toks:
        return 0.0
    hit = 0.0
    for t in toks:
        if t in q_stems:
            hit += 1
        elif any(len(t) > 3 and SequenceMatcher(None, t, q).ratio() >= 0.85 for q in q_stems):
            hit += 0.7
    return hit / len(toks)


def question_values(question: str) -> tuple[list[str], list[str]]:
    """Candidate string and numeric literals mentioned in the question."""
    strings = re.findall(r"[\"“']([^\"”']+)[\"”']", question)
    if not strings:
        # Capitalised spans not at the start of the sentence, e.g. "from United States".
        words = question.rstrip("?.").split()
        span: list[str] = []
        for i, w in enumerate(words):
            clean = w.strip(",;:()")
            if i > 0 and clean[:1].isupper() and clean.lower() not in _STOP:
                span.append(clean)
            elif span:
                strings.append(" ".join(span))
                span = []
        if span:
            strings.append(" ".join(span))
    numbers = re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", question)
    return strings, numbers


# -------------------------------------------------------------------- the index

@lru_cache(maxsize=1)
def _index():
    from sklearn.feature_extraction.text import TfidfVectorizer  # pylint: disable=import-outside-toplevel

    train = load_train()
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True)
    matrix = vec.fit_transform([e.question for e in train])
    return train, vec, matrix


def neighbours(question: str, k: int = K) -> list[tuple[Example, float]]:
    train, vec, matrix = _index()
    sims = (matrix @ vec.transform([question]).T).toarray().ravel()
    top = sims.argsort()[::-1][:k]
    return [(train[i], float(sims[i])) for i in top]


# ------------------------------------------------------------- template adapting

def _normalise_quotes(sql: str) -> str:
    """Spider writes string values in double quotes; SQLite-dialect sqlglot reads those as identifiers."""
    return re.sub(r'"([^"]*)"', lambda m: "'" + m.group(1).replace("'", "''") + "'", sql)


def _rank_tables(schema: Schema, q: set[str]) -> list[str]:
    def score(t: str) -> float:
        cols = [c for c, _ in schema.columns[t]]
        col_part = max((link_score(c, q) for c in cols), default=0.0)
        return link_score(t, q) * 2 + col_part * 0.5
    return sorted(schema.tables, key=lambda t: (-score(t), schema.tables.index(t)))


def _connected(schema: Schema, t1: str, t2: str) -> bool:
    return schema.fk_between(t1, t2) is not None


def _map_tables(train_tables: list[str], tschema: Schema, dschema: Schema, q: set[str]) -> dict[str, str]:
    ranked = _rank_tables(dschema, q)
    mapping: dict[str, str] = {}
    for tt in train_tables:
        if tt in mapping:
            continue
        # Prefer a dev table FK-linked to the dev table we mapped this table's train neighbour to.
        anchors = [dt for o, dt in mapping.items() if _connected(tschema, tt, o)]
        used = set(mapping.values())
        choice = None
        for cand in ranked:
            if cand in used and len(used) < len(ranked):
                continue
            if anchors and not any(_connected(dschema, cand, a) for a in anchors):
                continue
            choice = cand
            break
        if choice is None:
            choice = next((c for c in ranked if c not in used), ranked[0])
        mapping[tt] = choice
    return mapping


def _train_col_info(tschema: Schema, table: str, col: str) -> tuple[str, bool]:
    for c, typ in tschema.columns.get(table, []):
        if c.lower() == col.lower():
            return typ, c in tschema.primary_keys.get(table, [])
    return "text", False


def _pick_column(dschema: Schema, dtable: str, tcol: str, ttype: str, tpk: bool,  # pylint: disable=too-many-arguments,too-many-positional-arguments
                 q: set[str], used: set[str]) -> str:
    def score(item: tuple[str, str]) -> float:
        c, typ = item
        s = link_score(c, q) * 2
        s += 0.4 if typ == ttype else 0.0
        s += 0.6 if (c in dschema.primary_keys.get(dtable, [])) == tpk and tpk else 0.0
        s += 1.0 if c.lower() == tcol.lower() else 0.0
        s += link_score(c, set(_split_ident(tcol))) * 0.5
        s -= 0.5 if c in used else 0.0
        return s
    cols = dschema.columns.get(dtable) or [("*", "text")]
    return max(cols, key=score)[0]


def adapt(template: Example, ex: Example) -> str | None:  # pylint: disable=too-many-locals
    """Rewrite the neighbour's gold SQL onto the dev question's database."""
    tschema, dschema = load_schema(template.db_id), load_schema(ex.db_id)
    q = _q_stems(ex.question)
    try:
        tree = sqlglot.parse_one(_normalise_quotes(template.gold_sql), read="sqlite")
    except Exception:  # pylint: disable=broad-exception-caught
        return None

    canon = {t.lower(): t for t in tschema.tables}
    tables = list(tree.find_all(exp.Table))
    train_tables = [canon.get(t.name.lower(), t.name) for t in tables]
    tmap = _map_tables(train_tables, tschema, dschema, q)
    alias_to_train: dict[str, str] = {}
    for node, tt in zip(tables, train_tables):
        if node.alias:
            alias_to_train[node.alias.lower()] = tt
        node.set("this", exp.to_identifier(tmap[tt]))

    single = train_tables[0] if len(set(train_tables)) == 1 else None
    colmap: dict[tuple[str, str], str] = {}
    used: dict[str, set[str]] = {}
    for col in tree.find_all(exp.Column):
        name = col.name
        if not name or name == "*":
            continue
        qual = col.table.lower() if col.table else ""
        if qual:
            tt = alias_to_train.get(qual) or canon.get(qual)
        else:
            tt = single or next((t for t in train_tables
                                 if any(c.lower() == name.lower() for c, _ in tschema.columns.get(t, []))),
                                train_tables[0] if train_tables else None)
        if tt is None or tt not in tmap:
            continue
        key = (tt, name.lower())
        if key not in colmap:
            ttype, tpk = _train_col_info(tschema, tt, name)
            dt = tmap[tt]
            colmap[key] = _pick_column(dschema, dt, name, ttype, tpk, q, used.setdefault(dt, set()))
            used[dt].add(colmap[key])
        col.set("this", exp.to_identifier(colmap[key]))
        if qual and qual in canon:  # qualified by table name rather than alias
            col.set("table", exp.to_identifier(tmap[tt]))

    _rewrite_joins(tree, alias_to_train, canon, tmap, dschema)
    _rewrite_literals(tree, ex.question)
    return tree.sql(dialect="sqlite")


def _rewrite_joins(tree, alias_to_train, canon, tmap, dschema: Schema) -> None:
    for join in tree.find_all(exp.Join):
        on = join.args.get("on")
        if not isinstance(on, exp.EQ):
            continue
        left, right = on.this, on.expression
        if not (isinstance(left, exp.Column) and isinstance(right, exp.Column)):
            continue
        lt = alias_to_train.get(left.table.lower()) or canon.get(left.table.lower())
        rt = alias_to_train.get(right.table.lower()) or canon.get(right.table.lower())
        if lt not in tmap or rt not in tmap:
            continue
        fk = dschema.fk_between(tmap[lt], tmap[rt])
        if fk:
            left.set("this", exp.to_identifier(fk[0]))
            right.set("this", exp.to_identifier(fk[1]))


def _rewrite_literals(tree, question: str) -> None:
    strings, numbers = question_values(question)
    si = ni = 0
    for lit in list(tree.find_all(exp.Literal)):
        if isinstance(lit.parent, exp.Limit):
            continue
        if lit.is_string and si < len(strings):
            val, pre, post = lit.this, "", ""
            if val.startswith("%"):
                pre = "%"
            if val.endswith("%") and len(val) > 1:
                post = "%"
            lit.replace(exp.Literal.string(f"{pre}{strings[si]}{post}"))
            si += 1
        elif lit.is_number and ni < len(numbers):
            lit.replace(exp.Literal.number(numbers[ni]))
            ni += 1


def predict(ex: Example) -> dict:
    first = None
    for template, sim in neighbours(ex.question):
        sql = adapt(template, ex)
        if not sql:
            continue
        if first is None:
            first = (sql, template, sim)
        if execute(ex.db_id, sql, timeout_s=5).ok:
            return {"pred_sql": sql, "neighbour": template.qid, "neighbour_sim": round(sim, 3)}
    if first:
        return {"pred_sql": first[0], "neighbour": first[1].qid, "neighbour_sim": round(first[2], 3)}
    return {"pred_sql": ""}
