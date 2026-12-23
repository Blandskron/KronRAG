"""Normalización de texto y estimación de tokens. Puro."""

import re
import unicodedata

# Caracteres que no se ven pero que un modelo sí lee: ancho cero, control de dirección,
# etiquetas Unicode y selectores de variante. Sirven para esconder instrucciones.
_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u200e\u200f"
    "\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000e0000-\U000e0fff]"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SPACES = re.compile(r"[ \t\u00a0\u2000-\u200a\u202f\u205f\u3000]+")
# Letras y cifras unidas por puntos, guiones o barras.
_CODE = re.compile(r"[^\W_]+(?:[.\-/_][^\W_]+)+")
# Escrituras sin espacios entre palabras, donde un carácter suele ser un token o más.
_DENSE = re.compile(
    r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]"
)


def clean(text: str, *, keep_layout: bool = False) -> str:
    """Unifica Unicode y espacios. ``keep_layout`` conserva la sangría, como en el código."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", _INVISIBLE.sub("", text))
    if keep_layout:
        return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")
    lines = (_SPACES.sub(" ", line).strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def codes(text: str) -> str:
    """Otras formas de escribir los códigos del texto: RUT, SKU, contratos, facturas.

    PostgreSQL parte «CT-2024-00123» en «ct», «-2024» y «-00123», y deja «F001/000457» entero:
    quien busca «00123», «000457» o un RUT sin puntos no lo encontraría. Se añaden al indexar y
    al consultar, junto al original.
    """
    found: dict[str, None] = {}
    for code in _CODE.findall(text):
        if not any(map(str.isdigit, code)):
            continue
        whole = re.sub(r"[^\w]|_", "", code)
        # Con menos, «3.5» y «35» serían lo mismo.
        if len(whole) >= 6:
            found[whole] = None
        parts = re.split(r"[-/_]", code)
        found.update(dict.fromkeys(p for p in parts[1:] if len(p) >= 3 and p.isdigit()))
        if "/" in code and len(parts[0]) >= 3:
            found[parts[0]] = None
    return " ".join(found)


def estimate_tokens(text: str) -> int:
    """Tira hacia arriba (ADR-09): no es el tokenizador de ningún modelo."""
    dense = len(_DENSE.findall(text))
    return dense + (len(text) - dense + 2) // 3
