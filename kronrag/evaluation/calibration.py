"""Curva de abstención: el umbral se elige solo en ajuste y se observa en prueba."""

import math
from typing import Any


def _evaluate(rows: list[dict[str, Any]], minimum: float) -> dict[str, Any]:
    positives = sum(row["answerable"] for row in rows)
    negatives = len(rows) - positives
    rejected, detected, unknown = 0, 0, 0
    for row in rows:
        evidence = row["evidence"]
        score = evidence["score"]
        if score is None and evidence["reason"] != "no_passages":
            unknown += 1
            continue
        insufficient = score is None or score < minimum
        if insufficient and row["answerable"]:
            rejected += 1
        if insufficient and not row["answerable"]:
            detected += 1
    return {
        "positive": positives,
        "negative": negatives,
        "false_rejections": rejected,
        "detected": detected,
        "unknown": unknown,
        "false_rejection_rate": round(rejected / positives, 6) if positives else None,
        "detection_rate": round(detected / negatives, 6) if negatives else None,
    }


def calibration(rows: list[dict[str, Any]]) -> dict[str, Any]:
    adjustment = [row for row in rows if row["split"] == "ajuste"]
    test = [row for row in rows if row["split"] == "prueba"]
    scores = sorted(
        {r["evidence"]["score"] for r in adjustment if r["evidence"]["score"] is not None}
    )
    if not scores:
        return {"threshold": None, "reason": "no_signal"}
    # Con < mínimo, el cambio ocurre justo después de cada nota observada.
    thresholds = [scores[0], *(math.nextafter(score, math.inf) for score in scores)]
    curve: list[dict[str, Any]] = [
        {"threshold": minimum, "ajuste": _evaluate(adjustment, minimum)} for minimum in thresholds
    ]
    allowed = [
        point
        for point in curve
        if point["ajuste"]["false_rejection_rate"] is not None
        and point["ajuste"]["detection_rate"] is not None
        and point["ajuste"]["false_rejection_rate"] <= 0.05
    ]
    if not allowed:
        return {"threshold": None, "reason": "no_threshold", "curve": curve}
    selected = max(
        allowed,
        key=lambda point: (
            point["ajuste"]["detection_rate"],
            -point["ajuste"]["false_rejection_rate"],
            -point["threshold"],
        ),
    )
    threshold = selected["threshold"]
    result = _evaluate(test, threshold)
    meets = (
        result["detection_rate"] is not None
        and result["detection_rate"] >= 0.8
        and result["false_rejection_rate"] is not None
        and result["false_rejection_rate"] <= 0.05
    )
    return {
        **selected,
        "prueba": result,
        "meets_r7": meets,
        # Curva diagnóstica de la prueba: jamás se usa para elegir el umbral.
        "curve": [point | {"prueba": _evaluate(test, point["threshold"])} for point in curve],
    }
