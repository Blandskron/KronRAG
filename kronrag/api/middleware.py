"""Lo que envuelve a toda petición: identificador, tamaño, cabeceras y métricas."""

import logging
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kronrag.core import metrics
from kronrag.core.config import settings
from kronrag.core.logs import request_id

log = logging.getLogger("kronrag.http")

_CONSOLE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)
# Swagger UI y ReDoc insertan estilos, y ReDoc usa un worker.
_DOCS_CSP = _CONSOLE_CSP.replace("style-src 'self'", "style-src 'self' 'unsafe-inline'") + (
    "; worker-src 'self' blob:"
)
# Margen para los campos que acompañan al archivo.
_FORM_MARGIN = 1024 * 1024


class _TooLarge(Exception):
    pass


class Envelope:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        identifier = uuid.uuid4().hex
        token = request_id.set(identifier)
        limit = settings().max_upload_mb * 1024 * 1024 + _FORM_MARGIN
        started, status, received = time.perf_counter(), 500, 0
        responded = False

        async def limited() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _TooLarge
            return message

        async def enveloped(message: Message) -> None:
            nonlocal status, responded
            if message["type"] == "http.response.start":
                status, responded = message["status"], True
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = identifier
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                docs = scope["path"].startswith("/api/docs") or scope["path"] == "/api/redoc"
                headers["Content-Security-Policy"] = _DOCS_CSP if docs else _CONSOLE_CSP
                if scope["path"].startswith("/api/v1"):
                    headers["Cache-Control"] = "no-store"
                if settings().secure_cookies:
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            await send(message)

        async def refuse() -> None:
            body = (
                '{"type":"about:blank","title":"Payload Too Large","status":413,'
                '"detail":"La petición es demasiado grande.","code":"too_large",'
                f'"request_id":"{identifier}"}}'
            ).encode()
            headers = [(b"content-type", b"application/problem+json"), (b"connection", b"close")]
            await enveloped({"type": "http.response.start", "status": 413, "headers": headers})
            await send({"type": "http.response.body", "body": body})

        try:
            declared = Headers(scope=scope).get("content-length", "0")
            if not declared.isdigit() or int(declared) > limit:
                await refuse()
            else:
                await self._app(scope, limited, enveloped)
        except _TooLarge:
            if not responded:
                await refuse()
        finally:
            seconds = time.perf_counter() - started
            route = getattr(scope.get("route"), "path", "otra")
            metrics.HTTP.labels(scope["method"], route, status).observe(seconds)
            if route not in ("/health/live", "/health/ready", "/metrics"):
                log.info(
                    "Petición",
                    extra={
                        "method": scope["method"],
                        "route": route,
                        "status": status,
                        "milliseconds": int(seconds * 1000),
                    },
                )
            request_id.reset(token)
