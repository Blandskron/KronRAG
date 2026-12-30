"""Clasifica una proposición frente al pasaje citado, no decide el umbral."""

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any


class Verifier:
    def __init__(self, folder: Path) -> None:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        torch.set_num_threads(4)
        torch.set_num_interop_threads(1)
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(
            folder, local_files_only=True, trust_remote_code=False, use_fast=True
        )
        self.model = AutoModelForSequenceClassification.from_pretrained(
            folder, local_files_only=True, trust_remote_code=False, use_safetensors=True
        )
        labels = self.model.config.label2id
        if set(labels) != {"entailment", "neutral", "contradiction"}:
            raise ValueError("Etiquetas NLI inesperadas.")
        self.labels = labels
        self.model.eval()

    def classify(self, premise: str, hypothesis: str) -> dict[str, Any]:
        if not premise.strip() or not hypothesis.strip():
            return {"score": None, "reason": "invalid_input"}
        # No trunca el texto donde puede estar la evidencia. Si no cabe, unknown.
        tokens = self.tokenizer(premise, hypothesis, return_tensors="pt")
        if tokens["input_ids"].shape[-1] > 512:
            return {"score": None, "reason": "input_limit"}
        with self.torch.inference_mode():
            probabilities = self.model(**tokens).logits[0].softmax(dim=-1).tolist()
        if len(probabilities) != 3 or not all(math.isfinite(v) for v in probabilities):
            return {"score": None, "reason": "invalid_logits"}
        return {
            "score": probabilities[self.labels["entailment"]],
            "reason": "entailment",
            "probabilities": {label: probabilities[index] for label, index in self.labels.items()},
            "input_tokens": int(tokens["input_ids"].shape[-1]),
        }


def main(folder: Path) -> None:
    model = Verifier(folder)
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        try:
            value = json.loads(line)
            result = model.classify(value["premise"], value["hypothesis"])
        except (TypeError, KeyError, ValueError, RuntimeError) as error:
            result = {"score": None, "reason": type(error).__name__}
        print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    main(parser.parse_args().folder)
