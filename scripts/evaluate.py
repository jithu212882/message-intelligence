from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from py_config import settings
from py_llm import analyze_with_llm


def _normalize_pair(pair: dict[str, str]) -> str:
    return f"{pair.get('label', '').strip().lower()}::{pair.get('value', '').strip().lower()}"


def evaluate() -> None:
    root = Path(__file__).resolve().parent.parent
    dataset_path = root / "data" / "test_messages.json"
    dataset: list[dict[str, Any]] = json.loads(dataset_path.read_text(encoding="utf-8"))

    total = len(dataset)
    cat_correct = 0
    pri_correct = 0
    sent_correct = 0
    rev_correct = 0

    tp = 0
    fp = 0
    fn = 0
    failures: list[dict[str, Any]] = []

    for item in dataset:
        try:
            pred = analyze_with_llm(item["message"])
        except Exception as exc:
            failures.append({"id": item["id"], "message": item["message"], "error": str(exc)})
            continue

        exp = item["expected"]
        cat_ok = pred["category"] == exp["category"]
        pri_ok = pred["priority"] == exp["priority"]
        sent_ok = pred["sentiment"] == exp["sentiment"]
        rev_ok = pred["reviewRequired"] == exp["reviewRequired"]

        if cat_ok:
            cat_correct += 1
        if pri_ok:
            pri_correct += 1
        if sent_ok:
            sent_correct += 1
        if rev_ok:
            rev_correct += 1

        exp_set = {_normalize_pair(p) for p in exp.get("details", [])}
        pred_set = {_normalize_pair(p) for p in pred.get("details", [])}

        tp += len(exp_set & pred_set)
        fp += len(pred_set - exp_set)
        fn += len(exp_set - pred_set)

        if not (cat_ok and pri_ok and sent_ok and rev_ok):
            failures.append(
                {
                    "id": item["id"],
                    "message": item["message"],
                    "expected": exp,
                    "predicted": {
                        "category": pred["category"],
                        "priority": pred["priority"],
                        "sentiment": pred["sentiment"],
                        "reviewRequired": pred["reviewRequired"],
                    },
                }
            )

    pct = lambda n: f"{(n / total * 100):.1f}%" if total else "0.0%"
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    lines = [
        "# Evaluation Report (Python)",
        "",
        f"- **Provider / Model**: {settings.llm_provider} / {settings.llm_model}",
        f"- **Dataset size**: {total} messages (`data/test_messages.json`)",
        "",
        "## Accuracy Summary",
        "",
        "| Metric | Score |",
        "| --- | --- |",
        f"| Category accuracy | {cat_correct}/{total} ({pct(cat_correct)}) |",
        f"| Priority accuracy | {pri_correct}/{total} ({pct(pri_correct)}) |",
        f"| Sentiment accuracy | {sent_correct}/{total} ({pct(sent_correct)}) |",
        f"| Review flag accuracy | {rev_correct}/{total} ({pct(rev_correct)}) |",
        f"| Entity precision | {precision * 100:.1f}% |",
        f"| Entity recall | {recall * 100:.1f}% |",
        f"| Entity F1 | {f1 * 100:.1f}% |",
        "",
        f"## Failed / Mismatched Cases ({len(failures)})",
        "",
    ]

    for fail in failures:
        lines.append(f"### Case #{fail['id']}")
        lines.append(f"- **Message**: {fail['message']}")
        if "error" in fail:
            lines.append(f"- **Error**: {fail['error']}")
        else:
            e = fail["expected"]
            p = fail["predicted"]
            lines.append(
                f"- **Expected**: `category={e['category']}`, `priority={e['priority']}`, "
                f"`sentiment={e['sentiment']}`, `reviewRequired={e['reviewRequired']}`"
            )
            lines.append(
                f"- **Predicted**: `category={p['category']}`, `priority={p['priority']}`, "
                f"`sentiment={p['sentiment']}`, `reviewRequired={p['reviewRequired']}`"
            )
        lines.append("")

    report_path = root / "evaluation_report.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    print(
        f"Category: {pct(cat_correct)} Priority: {pct(pri_correct)} "
        f"Sentiment: {pct(sent_correct)} Review: {pct(rev_correct)} Entity F1: {f1 * 100:.1f}%"
    )


if __name__ == "__main__":
    evaluate()
