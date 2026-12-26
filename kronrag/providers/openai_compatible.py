"""Protocolo de OpenAI: ``/embeddings`` y ``/chat/completions``. Además, ``/rerank``.

Lo hablan OpenAI, Azure OpenAI (``https://<recurso>.openai.azure.com/openai/v1``), Ollama,
vLLM, LM Studio y, según su diseño, KronLLM. OpenAI no define ``/rerank``: es el de Jina, que
también hablan llama.cpp, vLLM, Infinity y, en ``https://api.cohere.com/v2``, Cohere.
"""

import json
import math
from collections.abc import Iterator
from typing import Any

import httpx

from kronrag.core import metrics, net
from kronrag.core.errors import ProviderError
from kronrag.providers import Target, Usage, call

_RETRYABLE = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})


def _failure(response: httpx.Response) -> ProviderError:
    # El texto del proveedor no se reenvía: puede llevar datos de la cuenta.
    status = response.status_code
    reason = {
        400: "rechazó la petición",
        401: "rechazó la credencial",
        403: "no permite usar ese modelo",
        404: "no encuentra el modelo o la ruta",
        413: "considera la petición demasiado grande",
        429: "limitó las peticiones o agotó la cuota",
    }.get(status, "falló")
    retryable = status in _RETRYABLE
    return ProviderError(f"El proveedor {reason} (HTTP {status}).", retryable=retryable)


def _network(error: httpx.HTTPError) -> ProviderError:
    slow = isinstance(error, httpx.TimeoutException)
    detail = "El proveedor tardó demasiado." if slow else "No se pudo conectar con el proveedor."
    return ProviderError(detail, retryable=True)


class OpenAICompatible:
    def __init__(self, target: Target) -> None:
        self._target = target
        self.usage = Usage()

    def _url(self, path: str) -> str:
        return f"{self._target.base_url.rstrip('/')}/{path}"

    def _headers(self) -> dict[str, str]:
        key = self._target.api_key
        return {"Authorization": f"Bearer {key}"} if key else {}

    # --- Embeddings ---

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        with (
            call("embeddings", self._target, self.usage),
            net.client("provider") as http,
        ):
            for start in range(0, len(texts), self._target.batch):
                vectors += self._embed_batch(http, texts[start : start + self._target.batch])
        return vectors

    def _embed_batch(self, http: httpx.Client, texts: list[str]) -> list[list[float]]:
        body: dict[str, Any] = {"model": self._target.model, "input": texts}
        body["encoding_format"] = "float"
        if self._target.request_dimensions:
            body["dimensions"] = self._target.request_dimensions
        try:
            try:
                response = http.post(self._url("embeddings"), json=body, headers=self._headers())
            except httpx.HTTPError as error:
                raise _network(error) from error
            if response.status_code != 200:
                raise _failure(response)
            vectors = self._vectors(response, len(texts))
        except ProviderError:
            metrics.PROVIDER.labels("embeddings", "error").inc()
            raise
        metrics.PROVIDER.labels("embeddings", "ok").inc()
        return vectors

    def _vectors(self, response: httpx.Response, expected: int) -> list[list[float]]:
        try:
            payload = response.json()
            rows = sorted(payload["data"], key=lambda row: row["index"])
            vectors = [[float(value) for value in row["embedding"]] for row in rows]
        except (ValueError, KeyError, TypeError) as error:
            raise ProviderError("El proveedor devolvió embeddings ilegibles.") from error
        if len(vectors) != expected or len({len(vector) for vector in vectors}) != 1:
            raise ProviderError("El proveedor no devolvió un vector por texto.")
        for vector in vectors:
            norm = math.fsum(value * value for value in vector)
            if not math.isfinite(norm) or norm == 0:
                raise ProviderError("El proveedor devolvió un vector nulo o no numérico.")
        tokens = (payload.get("usage") or {}).get("prompt_tokens")
        if isinstance(tokens, int):
            self.usage.input_tokens = (self.usage.input_tokens or 0) + tokens
            metrics.TOKENS.labels("embeddings").inc(tokens)
        return vectors

    # --- Reordenar ---

    def rerank(self, query: str, texts: list[str], *, timeout: float) -> list[float]:
        body = {
            "model": self._target.model,
            "query": query,
            "documents": texts,
            "top_n": len(texts),
        }
        try:
            with call("rerank", self._target, self.usage):
                try:
                    with net.client("provider", timeout=timeout) as http:
                        response = http.post(
                            self._url("rerank"), json=body, headers=self._headers()
                        )
                except httpx.HTTPError as error:
                    raise _network(error) from error
                scores = self._scores(response, len(texts))
        except ProviderError:
            metrics.PROVIDER.labels("rerank", "error").inc()
            raise
        metrics.PROVIDER.labels("rerank", "ok").inc()
        return scores

    def _scores(self, response: httpx.Response, expected: int) -> list[float]:
        if response.status_code != 200:
            raise _failure(response)
        try:
            payload = response.json()
            scores = {
                int(row["index"]): float(row["relevance_score"]) for row in payload["results"]
            }
        except (ValueError, KeyError, TypeError) as error:
            raise ProviderError("El proveedor devolvió un orden ilegible.") from error
        # Se nombra por posición: una que no se envió no puede colar otro fragmento.
        if set(scores) != set(range(expected)) or not all(map(math.isfinite, scores.values())):
            raise ProviderError("El proveedor no puntuó todos los fragmentos.")
        usage = payload.get("usage") or {}
        tokens = usage.get("prompt_tokens") or usage.get("total_tokens")
        if isinstance(tokens, int):
            self.usage.input_tokens = (self.usage.input_tokens or 0) + tokens
            metrics.TOKENS.labels("rerank").inc(tokens)
        return [scores[position] for position in range(expected)]

    # --- Respuestas ---

    def stream(self, messages: list[dict[str, str]], *, max_tokens: int) -> Iterator[str]:
        body = {
            "model": self._target.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        result = "error"
        try:
            with (
                call("chat", self._target, self.usage, current=False),
                net.client("provider") as http,
                http.stream(
                    "POST", self._url("chat/completions"), json=body, headers=self._headers()
                ) as response,
            ):
                if response.status_code != 200:
                    raise _failure(response)
                yield from self._events(response)
            result = "ok"
        except httpx.HTTPError as error:
            raise _network(error) from error
        finally:
            metrics.PROVIDER.labels("chat", result).inc()

    def _events(self, response: httpx.Response) -> Iterator[str]:
        finished = False
        for line in response.iter_lines():
            data = line.removeprefix("data:").strip()
            if not line.startswith("data:") or not data:
                continue
            if data == "[DONE]":
                finished = True
                break
            try:
                event = json.loads(data)
                if event.get("error"):
                    raise ProviderError("El proveedor falló a mitad de la respuesta.")
                if usage := event.get("usage"):
                    self.usage.input_tokens = usage.get("prompt_tokens")
                    self.usage.output_tokens = usage.get("completion_tokens")
                for choice in event.get("choices") or []:
                    if text := (choice.get("delta") or {}).get("content"):
                        yield text
                    finished = finished or bool(choice.get("finish_reason"))
            except (ValueError, AttributeError, TypeError) as error:
                raise ProviderError("El proveedor devolvió una respuesta ilegible.") from error
        if not finished:
            raise ProviderError("El proveedor cortó la respuesta antes de terminar.")
        metrics.TOKENS.labels("chat").inc(
            (self.usage.input_tokens or 0) + (self.usage.output_tokens or 0)
        )
