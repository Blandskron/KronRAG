"""Proveedor simulado con el protocolo de OpenAI. **No es un modelo real.**

Los embeddings son una bolsa de trigramas con hash: palabras parecidas quedan cerca, y nada
más. Sirve para probar el recorrido, no la calidad semántica.
"""

import hashlib
import json
import math
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def embed(text: str, dimensions: int) -> list[float]:
    vector = [0.0] * dimensions
    for word in re.findall(r"\w+", text.lower()):
        padded = f"^{word}$"
        for n in range(len(padded) - 2):
            digest = hashlib.blake2b(padded[n : n + 3].encode(), digest_size=8).digest()
            vector[int.from_bytes(digest) % dimensions] += 1.0
    vector[0] += 0.01
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector]


class FakeProvider:
    def __init__(self) -> None:
        self.dimensions = 64
        self.requests: list[dict[str, Any]] = []
        self.keys: list[str | None] = []
        # Otra forma de calcular los vectores, como los grabados de un modelo real.
        self.vectors: Callable[[list[str]], list[list[float]]] | None = None
        # Estados HTTP que devolverá antes de volver a la normalidad.
        self.failures: list[int] = []
        self.reply: Callable[[list[dict[str, str]]], str] = self.cite_first
        # Nota de cada texto para una consulta. Por defecto, cuántas palabras comparten.
        self.score: Callable[[str, str], float] = self.shared_words
        self.on_rerank: Callable[[], None] | None = None
        # Lo que devuelve al reordenar, para estropearlo.
        self.spoil: Callable[[list[Any]], list[Any]] = list
        # Corta el streaming antes de terminar.
        self.cut = False
        self.on_embed: Callable[[], None] | None = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    @staticmethod
    def shared_words(query: str, text: str) -> float:
        words = {word[:5] for word in re.findall(r"\w+", query.lower()) if len(word) > 3}
        return float(sum(word in text.lower() for word in words))

    @staticmethod
    def cite_first(messages: list[dict[str, str]]) -> str:
        found = re.search(r"\[1\] .*?\n(.+?)(?:\n|$)", messages[-1]["content"])
        return f"{found[1]} [1]" if found else "NO_EVIDENCE"

    def handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                pass

            def _json(self, status: int, body: object) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(body)
                fake.keys.append(self.headers.get("Authorization"))
                if fake.failures:
                    self._json(fake.failures.pop(0), {"error": {"message": "cuenta-secreta-123"}})
                elif self.path == "/v1/embeddings":
                    if fake.on_embed:
                        action, fake.on_embed = fake.on_embed, None
                        action()
                    if fake.vectors:
                        vectors = fake.vectors(body["input"])
                    else:
                        vectors = [embed(text, fake.dimensions) for text in body["input"]]
                    rows = [{"index": n, "embedding": found} for n, found in enumerate(vectors)]
                    # Desordenados a propósito: el orden lo da «index».
                    usage = {"prompt_tokens": 7 * len(rows)}
                    self._json(200, {"data": rows[::-1], "usage": usage})
                elif self.path == "/v1/rerank":
                    if fake.on_rerank:
                        action, fake.on_rerank = fake.on_rerank, None
                        action()
                    found = [
                        {"index": n, "relevance_score": fake.score(body["query"], text)}
                        for n, text in enumerate(body["documents"])
                    ]
                    # El protocolo los devuelve por nota, no en el orden en que llegaron.
                    found.sort(key=lambda row: -row["relevance_score"])
                    self._json(
                        200,
                        {"results": fake.spoil(found), "usage": {"total_tokens": 9 * len(found)}},
                    )
                elif self.path == "/v1/chat/completions":
                    self._stream(fake.reply(body["messages"]))
                else:
                    self._json(404, {})

            def _stream(self, text: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                pieces = re.findall(r"\S+\s*", text)
                events = [{"choices": [{"delta": {"content": piece}}]} for piece in pieces]
                if not fake.cut:
                    events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
                    usage = {"prompt_tokens": 50, "completion_tokens": len(pieces)}
                    events.append({"choices": [], "usage": usage})
                for event in events:
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                if not fake.cut:
                    self.wfile.write(b"data: [DONE]\n\n")

        return Handler


@contextmanager
def running(host: str = "127.0.0.1", port: int = 0) -> Iterator[FakeProvider]:
    fake = FakeProvider()
    server = ThreadingHTTPServer((host, port), fake.handler())
    fake.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    import sys

    with running("0.0.0.0", int(sys.argv[1])):
        threading.Event().wait()
