"""Datos sensibles antes de indexar (T3-10): qué se reconoce y que lo oculto no quede."""

import json
import re
from pathlib import Path

import pytest

from kronrag.core.text import clean
from kronrag.ingestion.sensitive import MASKS, find, review

ROOT = Path(__file__).resolve().parent.parent
KINDS = ("email", "rut", "card", "iban")
VALUES = {
    "email": "ana.perez@acme.cl",
    "rut": "12.345.678-5",
    "card": "4111 1111 1111 1111",
    "iban": "ES91 2100 0418 4502 0005 1332",
}
MASK = dict.fromkeys(KINDS, "mask")


def measure():
    """Por tipo: acertados, inventados y perdidos. Un valor cortado cuenta como los dos."""
    counts = {kind: [0, 0, 0] for kind in KINDS}
    for line in (ROOT / "tests/sensitive/frases.jsonl").read_text("utf-8").splitlines():
        case = json.loads(line)
        text = clean(case["text"])
        expected = {(kind, clean(value)) for kind, value in case["values"]}
        assert all(value in text for _, value in expected), text
        found = {(f.kind, text[f.start : f.end]) for f in find(text)}
        for kind, _ in expected & found:
            counts[kind][0] += 1
        for kind, _ in found - expected:
            counts[kind][1] += 1
        for kind, _ in expected - found:
            counts[kind][2] += 1
    return counts


def test_the_published_numbers_are_the_measured_ones():
    names = {"email": "Correo", "rut": "RUT", "card": "Tarjeta", "iban": "IBAN"}
    page = (ROOT / "docs/seguridad.md").read_text("utf-8")
    for kind, (right, invented, lost) in measure().items():
        row = (
            f"| {names[kind]} | {right + lost} | {right / (right + invented):.2f} "
            f"| {right / (right + lost):.2f} |"
        )
        assert row in page, row


@pytest.mark.parametrize("kind", KINDS)
def test_masking_is_exact(kind):
    text, found = review(f"Antes {VALUES[kind]} después, y {VALUES[kind]}.", {kind: "mask"})
    assert text == f"Antes {MASKS[kind]} después, y {MASKS[kind]}."
    assert [text[f.start : f.end] for f in found] == [MASKS[kind]] * 2
    # Otra vez, no cambia nada: el título se revisa en cada proceso.
    assert review(text, MASK) == (text, [])


def test_what_the_rules_do_not_name_stays():
    text = f"{VALUES['email']} y {VALUES['rut']}"
    assert review(text, {}) == (text, [])
    assert review(text, {"rut": "warn"})[0] == text
    # Las cifras de un IBAN no se toman por otra cosa aunque solo se busque esa otra cosa.
    assert review(VALUES["iban"], {"card": "mask", "rut": "mask"}) == (VALUES["iban"], [])


def test_a_long_text_does_not_block_it():
    import time

    # Tiempo de procesador, para que un equipo cargado no la haga fallar. Crece con el largo:
    # unos 15 segundos en un portátil. Si creciera con su cuadrado, serían muchos minutos.
    started = time.process_time()
    for piece in ("a.", "1 ", "4", "ES91 ", "a@", "1.234.", "RUT ", "x" * 63 + "."):
        find(piece * (300_000 // len(piece)))
    assert time.process_time() - started < 60


def everything(session):
    """Todo lo guardado en la base de datos, salvo los vectores."""
    from sqlalchemy import text

    from kronrag.core.models import Base

    parts = []
    for table in Base.metadata.tables:
        if table != "chunk_vector":
            rows = session.execute(text(f'SELECT row_to_json(t)::text FROM "{table}" t'))  # noqa: S608
            parts += [f"{table}: {row[0]}" for row in rows]
    return parts


def bare(text):
    return re.sub(r"[^a-z0-9@]", "", text.lower())


def leaks(texts):
    joined = [bare(text) for text in texts]
    return [kind for kind in KINDS if any(bare(VALUES[kind]) in text for text in joined)]


DOCUMENT = "\n\n".join(
    [
        f"# Ficha de {VALUES['email']}",
        f"El cliente, RUT {VALUES['rut']}, paga con {VALUES['card']}.",
        "| Dato | Valor |\n|---|---|\n" + f"| Cuenta | {VALUES['iban']} |",
        "Vive en Valdivia y compra café.",
    ]
)


def test_what_is_masked_is_nowhere(api, provider, work, consistent):
    from kronrag.core.db import transaction

    embedding, chat = api.connection(provider), api.connection(provider, "chat")
    base = api.base(embedding_id=embedding, chat_id=chat, sensitive=MASK)
    created = api.text(base, DOCUMENT, title=f"Cliente {VALUES['rut']}")["document"]["id"]
    work()
    body = {"query": "¿Quién compra café?", "knowledge_base_ids": [base]}
    answer = api("POST", "/answers", json=body)
    assert answer["sources"]
    with transaction() as session:
        assert leaks(everything(session)) == []
    # Lo que recibió el modelo, para los vectores y para responder.
    sent = [json.dumps(request, ensure_ascii=False) for request in provider.requests]
    assert any("Valdivia" in text for text in sent)
    assert leaks(sent) == []
    assert leaks([json.dumps(answer)]) == []
    document = api("GET", f"/documents/{created}")
    assert document["title"] == "Cliente [RUT]"
    version = document["versions"][0]
    assert version["sensitive"]["counts"] == {"email": 1, "rut": 1, "card": 1, "iban": 1}
    assert version["warnings"] == ["Enmascarado: 1 tarjeta, 1 correo, 1 IBAN y 1 RUT."]
    text = api("GET", f"/documents/{created}/text")["text"]
    marks = {text[start:end] for _, start, end in version["sensitive"]["positions"]}
    assert marks == set(MASKS.values())
    assert api.search(base, "tarjeta")[0]["text"]


def test_warning_leaves_the_text(api, work, consistent):
    base = api.base(sensitive={"email": "warn"})
    created = api.text(base, f"Escribe a {VALUES['email']}.")["document"]["id"]
    work()
    version = api("GET", f"/documents/{created}")["versions"][0]
    assert version["warnings"] == ["Contiene 1 correo."]
    text = api("GET", f"/documents/{created}/text")["text"]
    [[kind, start, end]] = version["sensitive"]["positions"]
    assert (kind, text[start:end]) == ("email", VALUES["email"])


def test_rejecting_says_why_and_indexes_nothing(api, work, consistent):
    base = api.base(sensitive={"card": "reject", "email": "mask"})
    created = api.text(base, f"Pagó con {VALUES['card']}.")["document"]["id"]
    api.text(base, "Pagó en efectivo.")
    work()
    document = api("GET", f"/documents/{created}")
    assert document["status"] == "failed"
    version = document["versions"][0]
    assert version["error_code"] == "sensitive_data"
    assert version["error"] == "Contiene 1 tarjeta, y esta base no lo admite."
    assert [r["text"] for r in api.search(base, "pagó")] == ["Pagó en efectivo."]


def test_new_rules_reach_what_was_there(api, provider, work, consistent):
    from kronrag.core.db import transaction

    base = api.base(embedding_id=api.connection(provider))
    first = {"external_id": "ficha", "title": "Ficha"}
    created = api.text(base, f"Antiguo: {VALUES['card']}", **first)["document"]["id"]
    work()
    old = api("GET", f"/documents/{created}")["current_version_id"]
    api.text(base, f"Ficha de {VALUES['rut']}", **first)
    api.text(base, "Sin nada que ocultar.")
    work()
    path = f"/knowledge-bases/{base}"
    assert not api("GET", path)["needs_reprocess"]
    changed = api("PATCH", path, json={"sensitive": MASK})
    assert changed["needs_reprocess"]
    assert not changed["needs_reindex"]
    assert api("POST", f"{path}/reprocess", 202) == {"documents": 2}
    assert api("POST", f"{path}/reprocess", 409)["code"] == "reprocessing"
    work()
    assert not api("GET", path)["needs_reprocess"]
    assert api.search(base, "ficha")[0]["text"] == "Ficha de [RUT]"
    # Tampoco en la versión sustituida, que se leyó con las reglas de antes.
    api("GET", f"/documents/{created}/text", 404, params={"version_id": old})
    with transaction() as session:
        assert leaks(everything(session)) == []
    api("PATCH", path, json={"sensitive": {}})
    assert api("GET", path)["needs_reprocess"]


def test_what_becomes_forbidden_stops_answering(api, provider, work, consistent):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, f"Ficha de {VALUES['rut']}", external_id="ficha")
    work()
    path = f"/knowledge-bases/{base}"
    api("PATCH", path, json={"sensitive": {"rut": "reject"}})
    api("POST", f"{path}/reprocess", 202)
    work()
    assert api.search(base, "ficha") == []
    [document] = api("GET", f"{path}/documents")["items"]
    assert (document["status"], document["current_version_id"]) == ("failed", None)
    # Si luego se decide enmascarar, basta con procesarlo otra vez.
    api("PATCH", path, json={"sensitive": {"rut": "mask"}})
    assert api("POST", f"{path}/reprocess", 202) == {"documents": 1}
    work()
    assert api.search(base, "ficha")[0]["text"] == "Ficha de [RUT]"


def test_a_rule_that_arrives_during_the_process_counts(api, provider, work, consistent):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, f"Ficha de {VALUES['rut']}")

    def change():
        provider.on_embed = None
        api("PATCH", f"/knowledge-bases/{base}", json={"sensitive": MASK})

    provider.on_embed = change
    work()
    assert api.search(base, "ficha")[0]["text"] == "Ficha de [RUT]"


def test_unknown_types_and_actions(api):
    for rules in ({"nombre": "mask"}, {"rut": "borrar"}):
        api("POST", "/knowledge-bases", 422, json={"name": "x", "sensitive": rules})


def test_a_file_name_counts_too(api, work, consistent):
    base = api.base(sensitive=MASK)
    created = api.file(base, f"Ficha {VALUES['rut']}.txt", b"Hola.")["document"]["id"]
    # Desde que llega: si no se puede leer, nadie más lo revisa.
    assert api("GET", f"/documents/{created}")["title"] == "Ficha [RUT]"
    work()
    document = api("GET", f"/documents/{created}")
    assert document["title"] == "Ficha [RUT]"
    assert document["versions"][0]["filename"] == "Ficha [RUT].txt"


def test_a_new_title_counts_too(api, work, consistent):
    base = api.base(sensitive=MASK)
    created = api.text(base, "Hola.", title="Ficha")["document"]["id"]
    work()
    changed = api("PATCH", f"/documents/{created}", json={"title": f"Ficha {VALUES['rut']}"})
    assert changed["title"] == "Ficha [RUT]"
    work()
    assert api("GET", f"/documents/{created}")["title"] == "Ficha [RUT]"
