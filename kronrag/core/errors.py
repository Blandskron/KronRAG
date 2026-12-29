"""Errores con código estable. La API los traduce a ``application/problem+json`` (RFC 9457)."""


class KronRAGError(Exception):
    """Un fallo esperado. ``detail`` se enseña a quien llama: nunca lleva secretos."""

    status = 400
    code = "bad_request"

    def __init__(self, detail: str, *, code: str | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        if code:
            self.code = code


class Unauthorized(KronRAGError):
    status = 401
    code = "unauthorized"


class Forbidden(KronRAGError):
    status = 403
    code = "forbidden"


class NotFound(KronRAGError):
    status = 404
    code = "not_found"


class Conflict(KronRAGError):
    status = 409
    code = "conflict"


class TooLarge(KronRAGError):
    status = 413
    code = "too_large"


class Unsupported(KronRAGError):
    status = 415
    code = "unsupported_media_type"


class Invalid(KronRAGError):
    status = 422
    code = "invalid"


class TooMany(KronRAGError):
    status = 429
    code = "too_many_attempts"


class QuotaExceeded(TooMany):
    code = "quota_exceeded"

    def __init__(self, detail: str, retry_after: int, *, code: str | None = None) -> None:
        super().__init__(detail, code=code)
        self.retry_after = retry_after


class ProviderError(KronRAGError):
    """Falló un modelo. ``retryable`` dice si repetir puede servir."""

    status = 502
    code = "provider_error"

    def __init__(self, detail: str, *, retryable: bool = False, code: str | None = None) -> None:
        super().__init__(detail, code=code)
        self.retryable = retryable


class StorageError(KronRAGError):
    """No se pudo guardar o leer un archivo original. Repetir puede servir."""

    status = 503
    code = "storage_error"


class BlockedAddress(KronRAGError):
    """La dirección apunta a una red que no se ha autorizado."""

    status = 422
    code = "blocked_address"


class IdentityUnavailable(KronRAGError):
    """No se pudo preguntar quién es la persona. Sin saberlo, no se responde."""

    status = 503
    code = "identity_unavailable"
