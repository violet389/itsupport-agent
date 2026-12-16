"""Advisory, local seven-queue classifier independent of the Chinese desk."""

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.multiclass import OneVsRestClassifier
from sklearn.pipeline import FeatureUnion

from ticket_data import load


def normalize(text):
    return " ".join(text.casefold().split())


def train(texts, labels, hybrid=True):
    features = [("word", TfidfVectorizer(sublinear_tf=True))]
    if hybrid:
        features.append(
            (
                "chars",
                TfidfVectorizer(
                    analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True
                ),
            )
        )
    vectorizer = FeatureUnion(features)
    matrix = vectorizer.fit_transform(texts)
    estimator = OneVsRestClassifier(
        LogisticRegression(
            C=4, solver="liblinear", class_weight="balanced", random_state=42
        )
    ).fit(matrix, labels)
    return vectorizer, estimator


def score(model, texts):
    vectorizer, estimator = model
    matrix = vectorizer.transform(texts)
    probabilities = estimator.predict_proba(matrix)
    for row, nonempty in zip(probabilities, matrix.getnnz(axis=1)):
        order = np.argsort(-row, kind="stable")[:2]
        best, runner_up = order
        yield {
            "first": str(estimator.classes_[best]),
            "second": str(estimator.classes_[runner_up]),
            "margin": round(float(row[best] - row[runner_up]), 6) if nonempty else None,
        }


def choose_threshold(predictions, labels):
    # Select maximum coverage on a fixed grid with >=85% observed accuracy.
    for step in range(1, 21):
        threshold = step / 20
        accepted = [
            p["first"] == y
            for p, y in zip(predictions, labels)
            if p["margin"] is not None and p["margin"] >= threshold
        ]
        if len(accepted) >= 50 and sum(accepted) >= 0.85 * len(accepted):
            return threshold
    return None


def decision(result, threshold):
    if result["margin"] is None:
        return {"status": "review", "queue": None, "alternatives": [], "margin": None}
    ok = threshold is not None and result["margin"] >= threshold
    return {
        "status": "suggest" if ok else "review",
        "queue": result["first"] if ok else None,
        "alternatives": [result["first"], result["second"]],
        "margin": result["margin"],
    }


class Router:
    def __init__(self, rows):
        texts = np.array([normalize(text) for _, text, _ in rows])
        labels = np.array([label for _, _, label in rows])
        self.classes = sorted(set(labels.tolist()))
        folds = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)
        oof = [None] * len(rows)
        for fit, hold in folds.split(texts, labels, groups=texts):
            fold = train(texts[fit], labels[fit])
            for index, item in zip(hold, score(fold, texts[hold])):
                oof[index] = item
        self.threshold = choose_threshold(oof, labels)
        self.model = train(texts, labels)

    def suggest(self, text):
        result = next(score(self.model, [normalize(text)]))
        return decision(result, self.threshold)


def from_directory(directory):
    return Router(load(directory, "train"))
