"""KronIAM simulado: descubrimiento e introspección. Lo real se prueba en ``test_kroniam``."""

import base64
import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

AUDIENCE = "https://api.example.org"
TENANT = "11111111-1111-4111-8111-111111111111"
SECRET = "secreto-del-cliente"


class FakeIdentity:
    def __init__(self) -> None:
        self.port = 0
        self.asked: list[str] = []
        self.tokens: dict[str, dict[str, Any]] = {}
        self.metadata: dict[str, Any] = {}
        self.status = 200

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def token(self, value: str, **changes: Any) -> str:
        """Un token válido, salvo lo que se cambie. ``None`` quita el campo."""
        answer = {
            "active": True,
            "iss": self.url,
            "sub": "ana",
            "aud": [AUDIENCE],
            "exp": int(time.time()) + 600,
            "organization": TENANT,
            "roles": [],
            **changes,
        }
        self.tokens[value] = {k: v for k, v in answer.items() if v is not None}
        return value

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

            def do_GET(self) -> None:
                endpoint = f"{fake.url}/oauth/introspect"
                self._json(
                    200, {"issuer": fake.url, "introspection_endpoint": endpoint, **fake.metadata}
                )

            def do_POST(self) -> None:
                body = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                expected = base64.b64encode(f"api:{SECRET}".encode()).decode()
                if self.headers.get("Authorization") != f"Basic {expected}":
                    self._json(401, {"error": "invalid_client"})
                    return
                token = body["token"][0]
                fake.asked.append(token)
                self._json(fake.status, fake.tokens.get(token, {"active": False}))

        return Handler


@contextmanager
def running_identity() -> Iterator[FakeIdentity]:
    fake = FakeIdentity()
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake.handler())
    fake.port = server.server_port
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.start()
    try:
        yield fake
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
