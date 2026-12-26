"""Datos sensibles en el texto extraído, antes de fragmentar (ADR-24). Puro.

Solo tipos que se reconocen por su forma y, salvo el correo, por un dígito de control. No
reconoce nombres, direcciones ni teléfonos. Lo que mide está en ``docs/seguridad.md``.
"""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from kronrag.extraction.model import Block

Action = Literal["off", "warn", "mask", "reject"]
# Las posiciones son para revisar; el recuento siempre es completo.
_MAX_POSITIONS = 1000


class SensitiveRules(BaseModel):
    """Qué hacer con cada tipo: nada, avisar, enmascarar o rechazar el documento."""

    model_config = ConfigDict(extra="forbid")

    email: Action = "off"
    rut: Action = "off"
    card: Action = "off"
    iban: Action = "off"

    def active(self) -> dict[str, str]:
        return {kind: action for kind, action in self.model_dump().items() if action != "off"}


_NAMES = {
    "email": ("correo", "correos"),
    "rut": ("RUT", "RUT"),
    "card": ("tarjeta", "tarjetas"),
    "iban": ("IBAN", "IBAN"),
}
MASKS = {"email": "[CORREO]", "rut": "[RUT]", "card": "[TARJETA]", "iban": "[IBAN]"}


@dataclass(frozen=True, slots=True)
class Finding:
    kind: str
    start: int
    end: int


# --- Reconocer ----------------------------------------------------------------------------

_EMAIL = re.compile(
    r"(?<![\w.+%\-])[\w.+%\-]{1,64}@"
    r"(?:[^\W_](?:[\w\-]{0,61}[^\W_])?\.){1,8}[^\W\d_]{2,24}(?![\w\-])"
)
_HYPHEN = "[\\-\u2010-\u2013\u2212]"
_RUT = re.compile(
    rf"(?<![\w.])(?<![0-9]-)(?:([0-9]{{1,2}}(?:\.[0-9]{{3}}){{2}}) ?{_HYPHEN} ?"
    rf"|([0-9]{{7,8}}){_HYPHEN})([0-9kK])(?!\w|[.\-][0-9])"
)
# Sin guion, cualquier número de nueve cifras valdría una de cada once veces: solo si lo dice.
_NAMED_RUT = re.compile(
    r"(?<!\w)R\.?U\.?[TN]\.?(?: ?(?:n\.?[º°o]?|número|:))* ?"
    r"([0-9]{1,2}(?:\.[0-9]{3}){2}|[0-9]{7,8}) ?([0-9kK])(?!\w|[.\-][0-9])",
    re.IGNORECASE,
)
_IBAN = re.compile(r"(?<![^\W_])([A-Za-z]{2})[0-9]{2}(?=[ \n\-]?[A-Za-z0-9])")
_DIGITS = re.compile(r"[0-9](?:[ \n.\-]?[0-9]){12,}")

# Longitud por país, del registro de SWIFT: sin ella no se sabe dónde acaba.
_IBAN_LENGTHS = {
    **dict.fromkeys(("NO",), 15),
    **dict.fromkeys(("BE",), 16),
    **dict.fromkeys(("DK", "FI", "FO", "GL", "NL"), 18),
    **dict.fromkeys(("MK", "SI"), 19),
    **dict.fromkeys(("AT", "BA", "EE", "KZ", "LT", "LU", "XK"), 20),
    **dict.fromkeys(("CH", "HR", "LI", "LV"), 21),
    **dict.fromkeys(("BG", "BH", "CR", "DE", "GB", "GE", "IE", "ME", "RS", "VA"), 22),
    **dict.fromkeys(("AE", "GI", "IL", "IQ", "TL"), 23),
    **dict.fromkeys(("AD", "CZ", "ES", "MD", "PK", "RO", "SA", "SE", "SK", "TN", "VG"), 24),
    **dict.fromkeys(("LY", "PT", "ST"), 25),
    **dict.fromkeys(("IS", "TR"), 26),
    **dict.fromkeys(("FR", "GR", "IT", "MC", "MR", "SM"), 27),
    **dict.fromkeys(("AL", "AZ", "BY", "CY", "DO", "GT", "HU", "LB", "PL", "SV"), 28),
    **dict.fromkeys(("BR", "EG", "PS", "QA", "UA"), 29),
    **dict.fromkeys(("JO", "KW", "MU"), 30),
    **dict.fromkeys(("MT", "SC"), 31),
    **dict.fromkeys(("LC",), 32),
}
# Cómo se escribe una tarjeta: seguida, o en estos grupos.
_CARD_GROUPS = {(4, 4, 4, 4), (4, 6, 5), (4, 6, 4), (4, 4, 4, 4, 3), (6, 13)}


def rut_digit(body: str) -> str:
    total = sum(int(d) * (2 + i % 6) for i, d in enumerate(reversed(body)))
    return "0123456789K0"[11 - total % 11]


def _valid_rut(body: str, digit: str) -> bool:
    body = body.replace(".", "")
    return int(body) >= 1_000_000 and rut_digit(body) == digit.upper()


def luhn(digits: str) -> bool:
    doubled = (int(d) * (1 + i % 2) for i, d in enumerate(reversed(digits)))
    return sum(n - 9 if n > 9 else n for n in doubled) % 10 == 0


def _issued(digits: str) -> bool:
    """¿Lo emite alguna marca? Quita nueve de cada diez números que pasan Luhn por azar."""
    size, two, three, four = len(digits), int(digits[:2]), int(digits[:3]), int(digits[:4])
    if digits[0] == "4":
        return size in (13, 16, 19)
    if 51 <= two <= 55 or 2221 <= four <= 2720:
        return size == 16
    if two in (34, 37):
        return size == 15
    if two in (36, 38, 39) or 300 <= three <= 305:
        return size == 14
    if four == 6011 or two in (62, 65) or 644 <= three <= 649 or 3528 <= four <= 3589:
        return 16 <= size <= 19
    return False


def _cards(text: str) -> Iterator[Finding]:
    for run in _DIGITS.finditer(text):
        groups = [m.span() for m in re.finditer(r"[0-9]+", run[0])]
        first = 0
        while first < len(groups):
            found = None
            for last in range(first, min(first + 5, len(groups))):
                sizes = tuple(end - start for start, end in groups[first : last + 1])
                if len(sizes) > 1 and sizes not in _CARD_GROUPS:
                    continue
                start, end = run.start() + groups[first][0], run.start() + groups[last][1]
                digits = re.sub(r"[^0-9]", "", text[start:end])
                around = text[max(start - 1, 0) : start] + text[end : end + 1]
                glued = any(c.isalnum() or c == "_" for c in around)
                if 13 <= len(digits) <= 19 and not glued and _issued(digits) and luhn(digits):
                    found = Finding("card", start, end)
                    first = last
            if found:
                yield found
            first += 1


def _ibans(text: str) -> Iterator[Finding]:
    for match in _IBAN.finditer(text):
        size = _IBAN_LENGTHS.get(match[1].upper())
        if size is None:
            continue
        letters: list[str] = []
        position = match.start()
        while len(letters) < size and position < len(text):
            character = text[position]
            if character.isascii() and character.isalnum():
                letters.append(character.upper())
            elif character not in " \n-" or text[position - 1] in " \n-":
                break
            position += 1
        if len(letters) < size or text[position : position + 1].isalnum():
            continue
        turned = "".join(letters[4:] + letters[:4])
        if int("".join(str(int(c, 36)) for c in turned)) % 97 == 1:
            yield Finding("iban", match.start(), position)


def _ruts(text: str) -> Iterator[Finding]:
    for match in _RUT.finditer(text):
        if _valid_rut(match[1] or match[2], match[3]):
            yield Finding("rut", match.start(), match.end())
    for match in _NAMED_RUT.finditer(text):
        if _valid_rut(match[1], match[2]):
            yield Finding("rut", match.start(1), match.end())


def find(text: str) -> list[Finding]:
    """Todos, en orden y sin solaparse: las cifras de un IBAN no son además una tarjeta."""
    found = [Finding("email", *match.span()) for match in _EMAIL.finditer(text)]
    found += [*_ibans(text), *_cards(text), *_ruts(text)]
    kept: list[Finding] = []
    for item in sorted(found, key=lambda f: (f.start, f.start - f.end)):
        if not kept or item.start >= kept[-1].end:
            kept.append(item)
    return kept


# --- Aplicar las reglas -------------------------------------------------------------------


def review(text: str, rules: dict[str, str]) -> tuple[str, list[Finding]]:
    """El texto con lo que toque enmascarado, y dónde quedó cada hallazgo en él."""
    if not rules or not text:
        return text, []
    parts, found, position, length = [], [], 0, 0
    for item in find(text):
        action = rules.get(item.kind)
        if action is None:
            continue
        value = MASKS[item.kind] if action == "mask" else text[item.start : item.end]
        before = text[position : item.start]
        length += len(before)
        found.append(Finding(item.kind, length, length + len(value)))
        length += len(value)
        position = item.end
        parts += [before, value]
    return "".join([*parts, text[position:]]), found


def mask_name(filename: str, rules: dict[str, str]) -> str:
    """El nombre de un archivo, sin perder su extensión."""
    name = PurePath(filename)
    return (review(name.stem, rules)[0] + name.suffix)[:255]


@dataclass(slots=True)
class Report:
    """Qué se encontró en un documento. Nunca los valores."""

    counts: Counter[str]
    placed: list[tuple[Block, Finding]]

    def text(self, action: str, rules: dict[str, str]) -> str:
        parts = [
            f"{count} {_NAMES[kind][count != 1]}"
            for kind, count in sorted(self.counts.items())
            if rules[kind] == action
        ]
        return " y ".join(filter(None, [", ".join(parts[:-1]), *parts[-1:]]))

    def stored(self) -> dict[str, Any]:
        """Después de ``assemble``, que es quien sabe dónde quedó cada bloque."""
        if not self.counts:
            return {}
        positions = [[f.kind, b.start + f.start, b.start + f.end] for b, f in self.placed]
        return {"counts": dict(self.counts), "positions": positions[:_MAX_POSITIONS]}


def screen(blocks: list[Block], title: str, rules: dict[str, str]) -> tuple[str, Report]:
    """Revisa título y bloques. Cambia el texto de los bloques si hay que enmascarar."""
    title, found = review(title, rules)
    report = Report(Counter(item.kind for item in found), [])
    for block in blocks:
        block.text, found = review(block.text, rules)
        report.counts.update(item.kind for item in found)
        report.placed += [(block, item) for item in found]
    return title, report
