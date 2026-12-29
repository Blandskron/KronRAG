"""Única salida de red. Resuelve, comprueba y fija la IP antes de conectar.

Sin esto, quien registra un modelo o carga una URL podría leer la red interna o los
metadatos de la nube (SSRF). No se siguen redirecciones por sí solas ni se usan proxies
del entorno.
"""

import ipaddress
import socket
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Literal

import httpx

from kronrag.core.config import settings
from kronrag.core.errors import BlockedAddress, Invalid

Purpose = Literal["provider", "source", "identity", "telemetry", "storage"]
# Lo que se escribe en la consola o en una petición: una red privada se autoriza aparte.
_VARIABLES: dict[Purpose, str] = {
    "provider": "PRIVATE_PROVIDERS",
    "source": "PRIVATE_SOURCES",
    "identity": "PRIVATE_IDENTITIES",
}
# Lo que pone en el entorno quien opera: escribirlo ya es autorizarlo, y nada más.
_FIXED: dict[Purpose, str] = {"telemetry": "otlp_endpoint", "storage": "s3_address"}

# Nunca, ni autorizadas: servicios de metadatos de las nubes.
_METADATA = frozenset(
    ipaddress.ip_address(ip)
    for ip in ("169.254.169.254", "169.254.170.2", "100.100.100.200", "fd00:ec2::254")
)

_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _plain(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        # Una IPv4 envuelta en IPv6 (mapeada, 6to4 o NAT64) se juzga como lo que es.
        if ip in _NAT64:
            return ipaddress.IPv4Address(ip.packed[-4:])
        return ip.ipv4_mapped or ip.sixtofour or ip
    return ip


def _port(url: httpx.URL) -> int:
    return url.port or (443 if url.scheme == "https" else 80)


def _allowed(host: str, port: int, purpose: Purpose) -> bool:
    if purpose in _FIXED:
        own = httpx.URL(getattr(settings(), _FIXED[purpose]))
        return (host, port) == (own.host.lower().rstrip("."), _port(own))
    names: frozenset[str] = getattr(settings(), _VARIABLES[purpose].lower())
    return f"{host}:{port}" in names or host in names


def resolve(url: httpx.URL, purpose: Purpose) -> str:
    """IP a la que se conectará, ya comprobada."""
    if url.scheme not in ("http", "https") or not url.host:
        raise BlockedAddress("La dirección debe empezar por http:// o https://.")
    if url.userinfo:
        raise BlockedAddress("La dirección no puede llevar usuario ni contraseña.")
    host = url.host.lower().rstrip(".")
    port = _port(url)
    private = _allowed(host, port, purpose)
    if purpose == "identity" and url.scheme == "http" and not private:
        # Van un secreto y el token de una persona: sin cifrar, solo por la red propia.
        raise BlockedAddress(f"{host}:{port} debe usar https://.")
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as error:
        raise BlockedAddress(f"No se encuentra el servidor {host}.", code="unresolved") from error
    addresses = [_plain(str(entry[4][0])) for entry in found]
    for ip in addresses:
        if ip in _METADATA or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise BlockedAddress(f"{host} apunta a una dirección que nunca se permite.")
        # Basta una privada para rechazar: elegir la pública dejaría elegir al DNS.
        if not ip.is_global and not private:
            if purpose in _FIXED:
                raise BlockedAddress(f"{host}:{port} no es la dirección configurada.")
            raise BlockedAddress(
                f"{host}:{port} está en una red privada. Para permitirlo, añádelo a "
                f"KRONRAG_{_VARIABLES[purpose]}."
            )
    # Primero IPv4: muchos contenedores resuelven IPv6 sin tener salida por ella.
    return str(min(addresses, key=lambda ip: ip.version))


def _pinned(request: httpx.Request, purpose: Purpose) -> httpx.Request:
    host = request.url.host
    address = resolve(request.url, purpose)
    request.headers["Host"] = request.url.netloc.decode("ascii")
    # El certificado se comprueba contra el nombre, no contra la IP.
    request.extensions = {**request.extensions, "sni_hostname": host}
    request.url = request.url.copy_with(host=address)
    return request


@lru_cache
def _tls() -> ssl.SSLContext:
    # Leer los certificados raíz cuesta cientos de milisegundos: una vez, no en cada llamada.
    return httpx.create_ssl_context(trust_env=False)


class _Transport(httpx.BaseTransport):
    def __init__(self, purpose: Purpose) -> None:
        self._purpose = purpose
        self._inner = httpx.HTTPTransport(verify=_tls(), retries=0)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        original = request.url
        response = self._inner.handle_request(_pinned(request, self._purpose))
        request.url = original
        return response

    def close(self) -> None:
        self._inner.close()


@contextmanager
def client(purpose: Purpose, *, timeout: float | None = None) -> Iterator[httpx.Client]:
    limit = timeout or settings().provider_timeout
    with httpx.Client(
        transport=_Transport(purpose),
        timeout=httpx.Timeout(limit, connect=min(limit, 10)),
        follow_redirects=False,
        trust_env=False,
        headers={"User-Agent": "KronRAG"},
    ) as http:
        yield http


def operator_client(url: str, headers: dict[str, str]) -> httpx.Client:
    """Solo la CLI: destino de administración elegido por quien ejecuta la orden.

    No es una dirección recibida por una ruta del servidor. Permite HTTPS también
    a una instalación privada; HTTP solo a loopback o al servicio del kit. Las
    llamadas del servidor a proveedores, fuentes e identidad siguen usando client()
    con su política de IP fijada.
    """
    try:
        address = httpx.URL(url)
    except httpx.InvalidURL:
        raise Invalid("La dirección de KronRAG no es válida.") from None
    if (
        not address.host
        or address.userinfo
        or address.query
        or address.fragment
        or address.scheme not in {"https", "http"}
        or (
            address.scheme == "http"
            and address.host not in {"localhost", "127.0.0.1", "::1", "kronrag"}
        )
    ):
        raise Invalid("Usa HTTPS para configurar una instancia remota.")
    return httpx.Client(
        base_url=url.rstrip("/") + "/api/v1",
        headers=headers,
        timeout=120,
        verify=_tls(),
        follow_redirects=False,
        trust_env=False,
    )
