"""Reproduce the aggregate report without persisting raw text or ticket IDs."""

import argparse
import json
from pathlib import Path

from sklearn.metrics import accuracy_score, classification_report, confusion_matrix

import ticket_data
from triage import Router, decision, normalize, score, train


def summarize(labels, guesses, classes):
    report = classification_report(
        labels, guesses, labels=classes, output_dict=True, zero_division=0
    )
    present = sorted(set(labels))
    return {
        "n": len(labels),
        "accuracy": round(accuracy_score(labels, guesses), 4),
        "macro_f1_present": round(
            sum(report[label]["f1-score"] for label in present) / len(present), 4
        ),
        "support": {label: int(report[label]["support"]) for label in classes},
        "f1": {
            label: round(report[label]["f1-score"], 4) if label in present else None
            for label in classes
        },
        "confusion_true_by_predicted": confusion_matrix(
            labels, guesses, labels=classes
        ).tolist(),
    }


def evaluate(directory):
    data = ticket_data.load(directory, "train")
    router = Router(data)
    training = [normalize(t) for _, t, _ in data]
    baseline = train(training, [y for _, _, y in data], hybrid=False)
    test = ticket_data.load(directory, "test")
    if {i for i, _, _ in data} & {i for i, _, _ in test}:
        raise ValueError("Overlapping IDs")
    texts = [normalize(t) for _, t, _ in test]
    word = list(score(baseline, texts))
    hybrid = list(score(router.model, texts))

    def metrics(indices):
        y = [test[i][2] for i in indices]
        accepted = [
            i for i in indices if decision(hybrid[i], router.threshold)["queue"]
        ]
        correct = sum(hybrid[i]["first"] == test[i][2] for i in accepted)
        return {
            "word": summarize(y, [word[i]["first"] for i in indices], router.classes),
            "hybrid": summarize(
                y, [hybrid[i]["first"] for i in indices], router.classes
            ),
            "selective": {
                "suggestions": len(accepted),
                "correct": correct,
                "review": len(y) - len(accepted),
                "coverage": round(len(accepted) / len(y), 4),
                "accuracy_on_suggestions": round(correct / len(accepted), 4)
                if accepted
                else None,
            },
        }

    known = set(training)
    unique = []
    for i, text in enumerate(texts):
        if text not in known:
            unique.append(i)
            known.add(text)
    return {
        "source": "https://zenodo.org/records/7648117",
        "train": len(training),
        "test": len(test),
        "class_order": router.classes,
        "threshold_from_train_grouped_oof": router.threshold,
        "normalized_text_overlap": len(set(training) & set(texts)),
        "official_test": metrics(range(len(texts))),
        "unseen_first_occurrence": metrics(unique),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=Path(".models/tickets"))
    p.add_argument("--download", action="store_true")
    p.add_argument("--output", type=Path, default=Path("triage-results.json"))
    args = p.parse_args()
    if args.download:
        ticket_data.download(args.data)
    report = evaluate(args.data)
    args.output.write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print("Report:", args.output)
