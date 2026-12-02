from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path
from typing import Any

from tabulate import tabulate

from app.analyzer import MessageAnalyzer
from app.schemas import AnalyzeMessageRequest

TESTS_DIR = Path(__file__).resolve().parent
DATASET_PATH = TESTS_DIR / "test_messages_30.json"
REPORT_PATH = TESTS_DIR / "evaluation_report.json"


def _normalize_set(items: list[str]) -> set[str]:
    return {item.strip().lower() for item in items if item and item.strip()}


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[idx]


def run_evaluation() -> dict[str, Any]:
    with DATASET_PATH.open("r", encoding="utf-8") as fh:
        dataset: list[dict[str, Any]] = json.load(fh)

    analyzer = MessageAnalyzer()
    total = len(dataset)

    intent_correct = 0
    urgency_correct = 0
    action_correct = 0
    fallback_correct = 0

    entity_tp = 0
    entity_fp = 0
    entity_fn = 0

    latencies_ms: list[float] = []
    results: list[dict[str, Any]] = []

    for item in dataset:
        req = AnalyzeMessageRequest(
            message_text=item["message_text"],
            received_at=item.get("received_at"),
        )
        t0 = time.perf_counter()
        error_msg = None
        pred_dict: dict[str, Any] = {}
        try:
            pred = analyzer.analyze(req)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(latency_ms)
            pred_dict = pred.model_dump(mode="json")

            if pred.intent.value == item["expected_intent"]:
                intent_correct += 1
            if pred.urgency.value == item["expected_urgency"]:
                urgency_correct += 1
            if pred.recommended_action.value == item["expected_action"]:
                action_correct += 1
            if pred.needs_human_review == item["expects_human_review"]:
                fallback_correct += 1

            exp_entities = _normalize_set(item.get("expected_names", [])) | _normalize_set(
                item.get("expected_dates", [])
            )
            pred_entities = _normalize_set(pred.extracted_entities.names) | _normalize_set(
                [d.raw_text for d in pred.extracted_entities.dates]
            )

            entity_tp += len(exp_entities & pred_entities)
            entity_fp += len(pred_entities - exp_entities)
            entity_fn += len(exp_entities - pred_entities)
        except Exception as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(latency_ms)
            error_msg = str(exc)

        results.append(
            {
                "id": item["id"],
                "message_text": item["message_text"],
                "expected": {
                    "intent": item["expected_intent"],
                    "urgency": item["expected_urgency"],
                    "recommended_action": item["expected_action"],
                    "needs_human_review": item["expects_human_review"],
                    "names": item.get("expected_names", []),
                    "dates": item.get("expected_dates", []),
                },
                "predicted": pred_dict,
                "latency_ms": round(latency_ms, 2),
                "error": error_msg,
            }
        )

        delay_sec = float(os.getenv("EVAL_DELAY_SECONDS", "0.25"))
        if delay_sec > 0:
            time.sleep(delay_sec)

    precision = (entity_tp / (entity_tp + entity_fp) * 100.0) if (entity_tp + entity_fp) else 0.0
    recall = (entity_tp / (entity_tp + entity_fn) * 100.0) if (entity_tp + entity_fn) else 0.0
    avg_latency = sum(latencies_ms) / len(latencies_ms) if latencies_ms else 0.0
    p95_latency = _p95(latencies_ms)

    summary = {
        "total_cases": total,
        "intent_accuracy_pct": round((intent_correct / total) * 100.0, 2) if total else 0.0,
        "urgency_accuracy_pct": round((urgency_correct / total) * 100.0, 2) if total else 0.0,
        "recommended_action_accuracy_pct": round((action_correct / total) * 100.0, 2) if total else 0.0,
        "entity_precision_pct": round(precision, 2),
        "entity_recall_pct": round(recall, 2),
        "safe_fallback_accuracy_pct": round((fallback_correct / total) * 100.0, 2) if total else 0.0,
        "avg_latency_ms": round(avg_latency, 2),
        "p95_latency_ms": round(p95_latency, 2),
    }

    report = {"summary": summary, "results": results}
    with REPORT_PATH.open("w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)

    table = [
        ["Intent Accuracy", f"{summary['intent_accuracy_pct']}% ({intent_correct}/{total})"],
        ["Urgency Accuracy", f"{summary['urgency_accuracy_pct']}% ({urgency_correct}/{total})"],
        ["Recommended Action Accuracy", f"{summary['recommended_action_accuracy_pct']}% ({action_correct}/{total})"],
        ["Entity Precision", f"{summary['entity_precision_pct']}%"],
        ["Entity Recall", f"{summary['entity_recall_pct']}%"],
        ["Safe Fallback Accuracy", f"{summary['safe_fallback_accuracy_pct']}% ({fallback_correct}/{total})"],
        ["Average Latency", f"{summary['avg_latency_ms']} ms"],
        ["P95 Latency", f"{summary['p95_latency_ms']} ms"],
    ]
    print(tabulate(table, headers=["Metric", "Value"], tablefmt="github"))
    print(f"\nSaved detailed report to {REPORT_PATH}")
    return report


if __name__ == "__main__":
    run_evaluation()