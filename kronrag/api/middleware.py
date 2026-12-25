"""Lo que envuelve a toda petición: identificador, tamaño, cabeceras y métricas."""

import logging
import time
import uuid

from opentelemetry.trace import SpanKind, Status, StatusCode
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kronrag.core import metrics, tracing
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
_PROBES = ("/health/live", "/health/ready", "/metrics")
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

        async def respond() -> None:
            try:
                declared = Headers(scope=scope).get("content-length", "0")
                if not declared.isdigit() or int(declared) > limit:
                    await refuse()
                else:
                    await self._app(scope, limited, enveloped)
            except _TooLarge:
                if not responded:
                    await refuse()

        def finish() -> str:
            route: str = getattr(scope.get("route"), "path", "otra")
            seconds = time.perf_counter() - started
            metrics.HTTP.labels(scope["method"], route, status).observe(seconds)
            if route not in _PROBES:
                log.info(
                    "Petición",
                    extra={
                        "method": scope["method"],
                        "route": route,
                        "status": status,
                        "milliseconds": int(seconds * 1000),
                    },
                )
            return route

        try:
            if scope["path"] in _PROBES:
                try:
                    await respond()
                finally:
                    finish()
                return
            attributes = {
                "http.request.method": scope["method"],
                "url.scheme": scope["scheme"],
                "kronrag.request_id": identifier,
            }
            origin = tracing.parent(Headers(scope=scope))
            with tracing.span("HTTP", attributes, kind=SpanKind.SERVER, parent=origin) as span:
                try:
                    await respond()
                finally:
                    route = finish()
                    # FastAPI la da sin el prefijo con que se incluyó. La métrica sigue así.
                    if route.startswith("/") and scope["path"].startswith("/api/v1/"):
                        route = f"/api/v1{route}"
                    # Con la plantilla de la ruta: la dirección real puede llevar cualquier cosa.
                    span.update_name(f"{scope['method']} {route}")
                    span.set_attribute("http.route", route)
                    span.set_attribute("http.response.status_code", status)
                    if status >= 500:
                        span.set_status(Status(StatusCode.ERROR))
        finally:
            request_id.reset(token)
