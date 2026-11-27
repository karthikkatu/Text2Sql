"""Classical structure classifiers: predict the query sketch from the question.

    uv run python -m evaluation.classical.structure_classifier

Features: question TF-IDF (word 1-2 grams) + hand-crafted indicator words
("how many", "average", "each", ...) + schema-match counts from lexical
schema linking. Targets, derived from the parsed gold SQL:
join / group_by / order_by / having / nested / limit / where (binary),
aggregation of the first SELECT item (multiclass), and Spider difficulty.

Models: logistic regression for the sketch labels; a decision tree for
difficulty (proposal §4.1). Cross-validation on train uses GroupKFold over
databases so no database appears in both folds, matching Spider's
cross-domain split. The dev set is scored once, at the end.

Writes ``evaluation/results/structure_classifier.json``.
"""

from __future__ import annotations

import json
import re
import warnings

import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, precision_recall_fscore_support
from sklearn.model_selection import GroupKFold
from sklearn.tree import DecisionTreeClassifier

from evaluation.methods.knn_template import _q_stems, link_score, question_values
from evaluation.spider import RESULTS_DIR, STRUCTURE_LABELS, Example, load_dev, load_schema, load_train

INDICATORS = [
    "how many", "number of", "count", "average", "mean", "total", "sum", "maximum", "max", "highest",
    "most", "largest", "biggest", "minimum", "min", "lowest", "least", "smallest", "fewest", "each",
    "per", "for each", "every", "order", "sorted", "sort", "ascending", "descending", "alphabetical",
    "top", "first", "not", "never", "without", "no ", "both", "either", " or ", " and ", "more than",
    "less than", "at least", "at most", "greater", "older", "younger", "above", "below", "than average",
    "than the average", "all", "distinct", "different", "which", "whose", "between", "except",
    "also", "but not", "at least two", "more than one", "same", "largest number", "most common",
    "in descending", "in ascending", "of all", "list", "give", "find", "show",
]
CV_FOLDS = 5


def hand_features(ex: Example) -> list[float]:
    q = " " + ex.question.lower() + " "
    schema = load_schema(ex.db_id)
    stems = _q_stems(ex.question)
    table_hits = sum(link_score(t, stems) >= 0.5 for t in schema.tables)
    col_hits = sum(link_score(c, stems) >= 0.5 for cols in schema.columns.values() for c, _ in cols)
    strings, numbers = question_values(ex.question)
    feats = [float(ind in q) for ind in INDICATORS]
    feats += [
        len(ex.question.split()) / 20.0,
        len(numbers), len(strings),
        table_hits, col_hits / 3.0,
        float(table_hits >= 2),
        len(schema.tables) / 10.0,
        len(re.findall(r"\b(and|or)\b", q)),
    ]
    return feats


class Featurizer:
    def __init__(self) -> None:
        self.tfidf = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=2)

    def fit_transform(self, exs: list[Example]):
        text = self.tfidf.fit_transform([e.question for e in exs])
        return sparse.hstack([text, sparse.csr_matrix([hand_features(e) for e in exs])]).tocsr()

    def transform(self, exs: list[Example]):
        text = self.tfidf.transform([e.question for e in exs])
        return sparse.hstack([text, sparse.csr_matrix([hand_features(e) for e in exs])]).tocsr()


def _targets(exs: list[Example]) -> dict[str, np.ndarray]:
    labels = [e.labels for e in exs]
    out = {name: np.array([int(lab[name]) for lab in labels]) for name in STRUCTURE_LABELS}
    out["agg"] = np.array([lab["agg"] for lab in labels])
    out["difficulty"] = np.array([e.difficulty for e in exs])
    return out


def _model(target: str):
    if target == "difficulty":
        return DecisionTreeClassifier(max_depth=12, min_samples_leaf=5, random_state=0)
    return LogisticRegression(C=2.0, max_iter=3000, class_weight="balanced")


def _metrics(target: str, y_true, y_pred) -> dict:
    if target in STRUCTURE_LABELS:
        p, r, f, _ = precision_recall_fscore_support(y_true, y_pred, average="binary", zero_division=0)
        return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3),
                "accuracy": round(accuracy_score(y_true, y_pred), 3),
                "positive_rate": round(float(np.mean(y_true)), 3)}
    return {"macro_f1": round(f1_score(y_true, y_pred, average="macro", zero_division=0), 3),
            "accuracy": round(accuracy_score(y_true, y_pred), 3)}


def _majority_accuracy(y_train, y_eval) -> float:
    values, counts = np.unique(y_train, return_counts=True)
    return round(float(np.mean(y_eval == values[counts.argmax()])), 3)


def run() -> dict:  # pylint: disable=too-many-locals
    train, dev = load_train(), load_dev()
    groups = np.array([e.db_id for e in train])
    y_tr, y_dev = _targets(train), _targets(dev)

    # Grouped CV on train: refit the featurizer per fold so TF-IDF never sees held-out text.
    cv: dict[str, list[float]] = {t: [] for t in y_tr}
    for fold, (tr_idx, va_idx) in enumerate(GroupKFold(n_splits=CV_FOLDS).split(train, groups=groups)):
        feat = Featurizer()
        x_tr = feat.fit_transform([train[i] for i in tr_idx])
        x_va = feat.transform([train[i] for i in va_idx])
        for target, y in y_tr.items():
            pred = _model(target).fit(x_tr, y[tr_idx]).predict(x_va)
            m = _metrics(target, y[va_idx], pred)
            cv[target].append(m.get("f1", m.get("macro_f1")))
        print(f"  CV fold {fold + 1}/{CV_FOLDS} done", flush=True)

    feat = Featurizer()
    x_train, x_dev = feat.fit_transform(train), feat.transform(dev)
    results = {}
    for target, y in y_tr.items():
        pred = _model(target).fit(x_train, y).predict(x_dev)
        results[target] = {
            "model": "decision_tree" if target == "difficulty" else "logistic_regression",
            "cv_f1_mean": round(float(np.mean(cv[target])), 3),
            "cv_f1_std": round(float(np.std(cv[target])), 3),
            "dev": _metrics(target, y_dev[target], pred),
            "dev_majority_baseline_accuracy": _majority_accuracy(y, y_dev[target]),
        }
    return {
        "train_questions": len(train), "dev_questions": len(dev), "cv": f"GroupKFold({CV_FOLDS}) by db_id",
        "features": (f"TF-IDF 1-2gram ({len(feat.tfidf.vocabulary_)} terms) + {len(INDICATORS)} indicator words"
                     " + 8 schema/length counts"),
        "labels": results,
    }


def main() -> None:
    warnings.filterwarnings("ignore")
    out = run()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / "structure_classifier.json"
    path.write_text(json.dumps(out, indent=2))
    print(f"\n{'label':<11}{'model':<22}{'CV F1':>8}{'dev F1':>9}{'dev acc':>9}{'majority':>10}")
    for name, r in out["labels"].items():
        f1 = r["dev"].get("f1", r["dev"].get("macro_f1"))
        print(f"{name:<11}{r['model']:<22}{r['cv_f1_mean']:>8.3f}{f1:>9.3f}{r['dev']['accuracy']:>9.3f}"
              f"{r['dev_majority_baseline_accuracy']:>10.3f}")
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
