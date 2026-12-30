"""Worker QA experimental. Recibe solo pregunta y textos, sin etiquetas ni red."""

import argparse
import json
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

MAX_ANSWER_TOKENS = 30
MAX_LENGTH = 384
STRIDE = 128


def best_span(
    starts: Sequence[float],
    ends: Sequence[float],
    context: Sequence[bool],
    offsets: Sequence[tuple[int, int]],
    null: int,
) -> tuple[float, int, int] | None:
    """Mayor logit conjunto de tramo literal menos logit conjunto de CLS."""
    if not (len(starts) == len(ends) == len(context) == len(offsets)) or not 0 <= null < len(
        starts
    ):
        return None
    if not all(math.isfinite(value) for values in (starts, ends) for value in values):
        return None
    baseline = starts[null] + ends[null]
    best = None
    for i, is_context in enumerate(context):
        if not is_context or offsets[i][0] >= offsets[i][1]:
            continue
        for j in range(i, min(i + MAX_ANSWER_TOKENS, len(context))):
            if not context[j]:
                break
            if offsets[j][1] <= offsets[i][0]:
                continue
            candidate = (starts[i] + ends[j] - baseline, offsets[i][0], offsets[j][1])
            if best is None or candidate[0] > best[0]:
                best = candidate
    return best


def confidence(margin: float) -> float:
    # Score monotónico, no probabilidad calibrada.
    return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, margin))))


class Reader:
    def __init__(self, folder: Path) -> None:
        import torch
        from transformers import AutoModelForQuestionAnswering, AutoTokenizer

        torch.set_num_threads(4)
        torch.set_num_interop_threads(1)
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(
            folder, local_files_only=True, trust_remote_code=False, use_fast=True
        )
        if not self.tokenizer.is_fast:
            raise ValueError("Se requiere tokenizador rápido con offsets.")
        self.model = AutoModelForQuestionAnswering.from_pretrained(
            folder, local_files_only=True, trust_remote_code=False, use_safetensors=True
        )
        self.model.eval()

    def read(self, query: str, passages: list[str]) -> dict[str, Any]:
        if not passages or len(passages) > 10 or not query.strip():
            return {"score": None, "reason": "invalid_input"}
        enc = self.tokenizer(
            [query] * len(passages),
            passages,
            truncation="only_second",
            max_length=MAX_LENGTH,
            stride=STRIDE,
            padding=True,
            return_overflowing_tokens=True,
            return_offsets_mapping=True,
            return_tensors="pt",
        )
        if len(enc["input_ids"]) > 64:
            return {"score": None, "reason": "input_limit"}
        winner: tuple[float, int, int, int] | None = None
        total_tokens = 0
        # Batches pequeños: limita memoria y mantiene el mismo cálculo por ventana.
        with self.torch.inference_mode():
            for low in range(0, len(enc["input_ids"]), 4):
                high = min(low + 4, len(enc["input_ids"]))
                inputs = {k: enc[k][low:high] for k in ("input_ids", "attention_mask")}
                out = self.model(**inputs)
                total_tokens += int(inputs["attention_mask"].sum().item())
                for local, index in enumerate(range(low, high)):
                    ids = enc["input_ids"][index].tolist()
                    null = ids.index(self.tokenizer.cls_token_id)
                    allowed = [seq == 1 for seq in enc.sequence_ids(index)]
                    offsets = [tuple(pair) for pair in enc["offset_mapping"][index].tolist()]
                    best = best_span(
                        out.start_logits[local].tolist(),
                        out.end_logits[local].tolist(),
                        allowed,
                        offsets,
                        null,
                    )
                    if best is None:
                        return {"score": None, "reason": "invalid_span"}
                    source = int(enc["overflow_to_sample_mapping"][index].item())
                    candidate = (best[0], source, best[1], best[2])
                    if winner is None or candidate[0] > winner[0]:
                        winner = candidate
        if winner is None:
            return {"score": None, "reason": "invalid_span"}
        margin, source, start, end = winner
        if not 0 <= start < end <= len(passages[source]):
            return {"score": None, "reason": "invalid_offsets"}
        quote = passages[source][start:end]
        if not quote.strip():
            return {"score": None, "reason": "empty_quote"}
        return {
            "score": confidence(margin),
            "reason": "extractive_margin",
            "margin": margin,
            "source": source + 1,
            "quote": quote,
            "start": start,
            "end": end,
            "input_tokens": total_tokens,
        }


def main(folder: Path) -> None:
    reader = Reader(folder)
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        try:
            item = json.loads(line)
            answer = reader.read(item["query"], item["passages"])
        except (ValueError, RuntimeError, KeyError, TypeError, IndexError):
            answer = {"score": None, "reason": "inference_error"}
        print(json.dumps(answer, ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    main(parser.parse_args().folder)
