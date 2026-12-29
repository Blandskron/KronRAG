"""Una señal calibrada orienta la abstención, no certifica una respuesta."""

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Literal

from kronrag.providers import Target
from kronrag.retrieval.config import EvidencePolicy, RetrievalConfig

Status = Literal["sufficient", "insufficient", "unknown"]
Signal = Literal["semantic", "rerank"]


@dataclass(frozen=True, slots=True)
class Evidence:
    status: Status = "unknown"
    reason: str = "uncalibrated"
    signal: Signal | None = None
    score: float | None = None
    profile: str | None = None


def profile(index_id: str, connection_id: str, target: Target, config: RetrievalConfig) -> str:
    """Se invalida al cambiar el índice, conexión, modelo o modo efectivo de buscar."""
    data = {
        "index": index_id,
        "connection": connection_id,
        "model": target.model,
        "url": target.base_url,
        "query_prefix": target.query_prefix,
        "document_prefix": target.document_prefix,
        "configuration": config.model_dump(exclude={"evidence"}),
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def decide(
    *,
    signals: list[dict[str, dict[str, float]]],
    warnings: list[str],
    signal: Signal | None = None,
    fingerprint: str | None = None,
    policy: EvidencePolicy | None = None,
) -> Evidence:
    if warnings:
        return Evidence(reason="incomplete_search")
    if not signals:
        return Evidence("insufficient", "no_passages", signal, None, fingerprint)
    if not signal or not fingerprint:
        return Evidence(reason="unavailable_signal")
    values = [information[signal]["score"] for information in signals if signal in information]
    if not values or not all(map(math.isfinite, values)):
        return Evidence(reason="unavailable_signal", signal=signal, profile=fingerprint)
    maximum = max(values)
    if policy is None or policy.signal != signal or policy.profile != fingerprint:
        return Evidence("unknown", "uncalibrated", signal, maximum, fingerprint)
    # Para declarar que no hay suficiente evidencia se necesita una nota de cada pasaje.
    if len(values) != len(signals) and maximum < policy.minimum:
        return Evidence("unknown", "incomplete_signal", signal, maximum, fingerprint)
    status: Status = "sufficient" if maximum >= policy.minimum else "insufficient"
    return Evidence(status, "calibrated_score", signal, maximum, fingerprint)
