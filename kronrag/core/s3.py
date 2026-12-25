"""Lo justo de S3: guardar, leer, borrar y listar, firmado con AWS Signature V4.

Por ``net``, como todo lo que sale; el SDK de AWS traería su propia red y buscaría credenciales
en sitios que aquí se bloquean. Las direcciones llevan el contenedor en la ruta, que es lo que
entienden todos los servicios compatibles.
"""

import hashlib
import hmac
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx
from defusedxml import ElementTree

from kronrag.core import net
from kronrag.core.errors import StorageError

_EMPTY = hashlib.sha256(b"").hexdigest()
_TIMEOUT = 60


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def sign(
    method: str,
    url: httpx.URL,
    *,
    region: str,
    access_key: str,
    secret_key: str,
    digest: str,
    at: datetime,
    headers: dict[str, str] | None = None,
) -> dict[str, str]:
    """Las cabeceras que hay que añadir. La ruta y los parámetros llegan ya codificados."""
    stamp = at.strftime("%Y%m%dT%H%M%SZ")
    signed = {
        **{name.lower(): value for name, value in (headers or {}).items()},
        "host": url.netloc.decode("ascii"),
        "x-amz-content-sha256": digest,
        "x-amz-date": stamp,
    }
    names = ";".join(sorted(signed))
    query = "&".join(sorted(url.query.decode("ascii").split("&"))) if url.query else ""
    canonical = "\n".join(
        [
            method,
            url.raw_path.decode("ascii").split("?")[0],
            query,
            *(f"{name}:{signed[name]}" for name in sorted(signed)),
            "",
            names,
            digest,
        ]
    )
    scope = f"{stamp[:8]}/{region}/s3/aws4_request"
    hashed = hashlib.sha256(canonical.encode()).hexdigest()
    key = f"AWS4{secret_key}".encode()
    for part in (stamp[:8], region, "s3", "aws4_request"):
        key = _hmac(key, part)
    signature = _hmac(key, f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n{hashed}").hex()
    signed["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
        f"SignedHeaders={names}, Signature={signature}"
    )
    return signed


@dataclass(frozen=True, slots=True)
class Bucket:
    endpoint: str
    name: str
    region: str
    access_key: str
    secret_key: str = field(repr=False)

    @contextmanager
    def _send(
        self, method: str, key: str = "", query: str = "", data: bytes = b""
    ) -> Iterator[httpx.Response]:
        path = "/".join(quote(part, safe="-._~") for part in (self.name, *key.split("/")) if part)
        url = httpx.URL(f"{self.endpoint.rstrip('/')}/{path}{'?' if query else ''}{query}")
        headers = sign(
            method,
            url,
            region=self.region,
            access_key=self.access_key,
            secret_key=self.secret_key,
            # El servicio lo comprueba al recibirlo: un archivo a medias no se da por guardado.
            digest=hashlib.sha256(data).hexdigest() if data else _EMPTY,
            at=datetime.now(UTC),
        )
        try:
            with (
                net.client("storage", timeout=_TIMEOUT) as http,
                http.stream(method, url, content=data or None, headers=headers) as response,
            ):
                yield response
        except httpx.HTTPError as error:
            raise StorageError("El almacén de archivos no responde.") from error

    @staticmethod
    def _check(response: httpx.Response) -> None:
        if not response.is_success:
            # Su mensaje no se reenvía: puede llevar nombres y direcciones internas.
            status = response.status_code
            raise StorageError(f"El almacén de archivos rechazó la petición (HTTP {status}).")

    def put(self, key: str, data: bytes) -> None:
        with self._send("PUT", key, data=data) as response:
            self._check(response)

    @contextmanager
    def get(self, key: str) -> Iterator[Iterator[bytes] | None]:
        """Su contenido por partes, o nada si no está."""
        with self._send("GET", key) as response:
            if response.status_code == 404:
                yield None
                return
            self._check(response)
            yield response.iter_bytes(1024 * 1024)

    def delete(self, key: str) -> None:
        with self._send("DELETE", key) as response:
            if response.status_code != 404:
                self._check(response)

    def list(self, prefix: str) -> Iterator[tuple[str, int, datetime]]:
        """Nombre, tamaño y fecha de cada archivo."""
        token = ""
        while True:
            pairs = {"list-type": "2", "prefix": prefix, "continuation-token": token}
            query = "&".join(
                f"{name}={quote(value, safe='-._~')}" for name, value in pairs.items() if value
            )
            with self._send("GET", query=query) as response:
                self._check(response)
                body = response.read()
            page: Any = ElementTree.fromstring(body)
            for item in page.iterfind("{*}Contents"):
                modified = datetime.fromisoformat(item.findtext("{*}LastModified"))
                yield item.findtext("{*}Key"), int(item.findtext("{*}Size")), modified
            token = page.findtext("{*}NextContinuationToken") or ""
            if not token:
                return
