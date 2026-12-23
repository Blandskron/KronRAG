"""Clave maestra, cifrado de credenciales y secretos de un solo sentido."""

import hashlib
import os
import secrets
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from kronrag.core.config import settings


class KeyProblem(Exception):
    """Falta la clave maestra o no es la de estos datos."""


def key_path() -> Path:
    return settings().master_key_file or settings().data_dir / "master.key"


def create_master_key() -> bool:
    """Crea la clave si no existe. Nunca sustituye una: sin ella no se abren las credenciales."""
    path = key_path()
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "w", encoding="ascii") as file:
        file.write(secrets.token_hex(32))
    return True


def _key(purpose: str) -> bytes:
    try:
        master = bytes.fromhex(key_path().read_text("ascii").strip())
    except (OSError, ValueError) as error:
        raise KeyProblem(f"No se puede leer la clave maestra en {key_path()}.") from error
    if len(master) != 32:
        raise KeyProblem("La clave maestra debe tener 32 bytes en hexadecimal.")
    return HKDF(SHA256(), 32, salt=None, info=f"kronrag/{purpose}".encode()).derive(master)


def fingerprint() -> str:
    """Identifica la clave sin revelarla: se guarda en la base para detectar que se cambió."""
    return _key("fingerprint").hex()[:32]


def encrypt(plain: str, *, context: str) -> bytes:
    """``context`` ata el cifrado a su fila: copiado a otra, no se abre."""
    nonce = secrets.token_bytes(12)
    return nonce + AESGCM(_key("credentials")).encrypt(nonce, plain.encode(), context.encode())


def decrypt(data: bytes, *, context: str) -> str:
    try:
        plain = AESGCM(_key("credentials")).decrypt(data[:12], data[12:], context.encode())
    except InvalidTag as error:
        raise KeyProblem("La credencial no se abre con la clave maestra actual.") from error
    return plain.decode()


def digest(secret: str) -> str:
    """SHA-256. Solo para secretos aleatorios de 128 bits o más, nunca para contraseñas."""
    return hashlib.sha256(secret.encode()).hexdigest()
