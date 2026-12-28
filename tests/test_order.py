"""Cargas y bajas con ``source_version``: gana la última de la aplicación, llegue cuando llegue."""

import json
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.usefixtures("consistent")
OPEN = {"attributes": {}, "allowed_principals": None}


def _load(api, base, version, content="Contenido.", expect=202, **fields):
    fields = {**OPEN, "external_id": "x", "source_version": version, **fields}
    return api.text(base, content, expect, **fields)


def _remove(api, base, version, expect=204, name="x"):
    params = {"external_id": name, "source_version": version}
    return api("DELETE", f"/knowledge-bases/{base}/documents", expect, params=params)


def test_an_old_load_does_not_replace_a_new_one(api, work):
    base = api.base()
    assert _load(api, base, 5, "Lo nuevo.")["document"]["source_version"] == 5
    for version, content in ((4, "Lo viejo."), (4, "Lo nuevo."), (5, "Lo distinto.")):
        refused = _load(api, base, version, content, 409, allowed_principals=["ana"])
        assert refused["code"] == "stale_version"
    work()
    assert [r["text"] for r in api.search(base, "nuevo viejo distinto")] == ["Lo nuevo."]
    assert _load(api, base, 6, "Lo último.")["document"]["source_version"] == 6


def test_repeating_a_version_does_nothing(api, work):
    base = api.base()
    document = _load(api, base, 1)["document"]["id"]
    work()
    # Lo editado a mano después sigue ahí.
    api("PATCH", f"/documents/{document}", json={"title": "A mano"})
    work()
    again = _load(api, base, 1, expect=200)
    assert (again["duplicate"], again["job_id"]) == (True, None)
    assert again["document"]["title"] == "A mano"
    # Con otros permisos no es la misma: contestar que ya está diría que se aplicaron.
    refused = _load(api, base, 1, expect=409, allowed_principals=["ana"])
    assert refused["code"] == "stale_version"
    # Con otra versión, el mismo contenido solo cambia sus datos.
    newer = _load(api, base, 2, expect=202, attributes={"n": 2})["document"]
    assert (newer["source_version"], newer["attributes"]) == (2, {"n": 2})
    work()
    assert _load(api, base, 3, expect=200)["document"]["source_version"] == 3


def test_a_removal_beats_the_loads_it_follows(api, work):
    base = api.base()
    # Llega antes que la carga a la que sustituye.
    _remove(api, base, 5)
    _remove(api, base, 5)
    for version in (4, 5):
        assert _load(api, base, version, expect=409)["code"] == "stale_version"
    assert api("GET", f"/knowledge-bases/{base}/documents")["total"] == 0
    _load(api, base, 6)
    for version in (5, 6):
        assert _remove(api, base, version, 409)["code"] == "stale_version"
    _remove(api, base, 7)
    _remove(api, base, 6, 409)
    work()
    assert api.search(base, "contenido") == []
    assert _load(api, base, 7, expect=409)["code"] == "stale_version"
    # La marca no dice cómo se llamaba lo borrado, y se va con la base.
    from kronrag.core.db import transaction

    with transaction() as session:
        assert "'x'" not in str(session.execute(text("SELECT * FROM document_removal")).all())
    api("DELETE", f"/knowledge-bases/{base}", 204)
    work()
    with transaction() as session:
        assert session.scalar(text("SELECT count(*) FROM document_removal")) == 0


def test_a_versioned_load_says_everything(api):
    """Callar los permisos dejaría abierto un documento si se adelanta a la carga que los puso."""
    base = api.base()
    for missing in ("external_id", "attributes", "allowed_principals"):
        body = {"text": "Uno.", "external_id": "x", "source_version": 1, **OPEN}
        del body[missing]
        refused = api("POST", f"/knowledge-bases/{base}/documents/text", 422, json=body)
        assert refused["code"] == "incomplete_version"
        assert missing in refused["detail"]
    fields = {"external_id": "x", "source_version": "1", "attributes": "{}"}
    assert api.file(base, "a.txt", b"Uno.", 422, **fields)["code"] == "incomplete_version"
    empty = {**fields, "allowed_principals": ""}
    assert api.file(base, "a.txt", b"Uno.", 422, **empty)["code"] == "incomplete_version"
    api.file(base, "a.txt", b"Uno.", **fields, allowed_principals="null")


def test_versions_are_not_mixed_with_loads_without_them(api):
    base = api.base()
    # Quien empieza a usarlas no tiene que volver a cargarlo todo.
    api.text(base, "Sin versión.", external_id="x")
    _load(api, base, 1)
    refused = api.text(base, "Sin versión.", 409, external_id="x")
    assert refused["code"] == "version_required"
    _remove(api, base, 2)
    refused = api.text(base, "Sin versión.", 409, external_id="x")
    assert refused["code"] == "version_required"
    # Un borrado sin versión no opina sobre el orden.
    document = _load(api, base, 3)["document"]["id"]
    api("DELETE", f"/documents/{document}", 204)
    _load(api, base, 1)


@pytest.mark.parametrize("version", [-1, 2**63, "uno"])
def test_the_version_is_a_number_that_fits(api, version):
    base = api.base()
    _load(api, base, version, expect=422)
    _remove(api, base, version, 422)


def test_the_same_content_with_another_title_is_found_by_it(api, work):
    base = api.base()
    api.text(base, "Un texto.", external_id="x", title="Azafrán")
    work()
    api.text(base, "Un texto.", external_id="x", title="Cúrcuma")
    work()
    assert api.search(base, "azafrán") == []
    assert len(api.search(base, "cúrcuma")) == 1


def test_a_version_that_ends_late_does_not_rename_the_next(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, "Un texto.", external_id="x")

    def overtake():
        provider.on_embed = None
        api.text(base, "Otro texto.", external_id="x", title="Cúrcuma")

    provider.on_embed = overtake
    work()
    (found,) = api.search(base, "cúrcuma", retrieval={"mode": "lexical"})
    assert (found["title"], found["text"]) == ("Cúrcuma", "Otro texto.")


def _operations(chance, names, size):
    """``size`` operaciones en su orden. Algunas se repiten, y otras solo cambian los datos."""
    operations, last, versions = [], {}, Counter()
    while len(operations) < size:
        name = f"doc-{chance.randrange(names)}"
        if name in last and chance.random() < 0.15:
            operations.append(last[name])
            continue
        versions[name] += chance.randint(1, 3)
        fields = {"external_id": name, "source_version": versions[name]}
        if chance.random() < 0.2:
            last[name] = ("remove", fields)
        else:
            before = last.get(name, ("remove", {}))[1].get("text")
            keep = before and chance.random() < 0.3
            fields["text"] = before if keep else f"Texto {chance.randrange(10**6)} de {name}."
            fields["attributes"] = {"n": chance.randrange(5)} if chance.random() < 0.5 else {}
            groups = [None, ["ana"], ["eva", "ventas"]]
            fields["allowed_principals"] = chance.choice(groups)
            if chance.random() < 0.5:
                fields["title"] = f"Título {chance.randrange(100)}"
            last[name] = (chance.choice(["text", "file"]), fields)
            if last[name][0] == "text" and chance.random() < 0.5:
                fields["source_uri"] = f"https://example.org/{chance.randrange(100)}"
        operations.append(last[name])
    return operations


def _send(api, base, operation):
    kind, fields = operation
    path = f"/api/v1/knowledge-bases/{base}/documents"
    headers = {"Authorization": f"Bearer {api.key}"}
    if kind == "remove":
        response = api.client.delete(path, params=fields, headers=headers)
    elif kind == "text":
        response = api.client.post(f"{path}/text", json=fields, headers=headers)
    else:
        sent = {**fields}
        file = {"file": (f"{fields['external_id']}.txt", sent.pop("text").encode())}
        for name in ("attributes", "allowed_principals"):
            sent[name] = json.dumps(sent[name])
        response = api.client.post(path, data=sent, files=file, headers=headers)
    code = response.json().get("code", "") if response.status_code == 409 else ""
    return f"{response.status_code} {code}".strip()


def _state(base):
    """Todo lo que se ve o se busca de cada documento. Sin identificadores ni fechas."""
    from kronrag.core.db import transaction

    query = """
        SELECT d.external_id, d.source_version, d.title, d.source, d.source_uri,
               d.attributes::text, d.allowed_principals, d.status, v.text, v.filename,
               array_agg(c.text || c.context || c.terms::text ORDER BY c.ordinal)
        FROM document d
        JOIN document_version v ON v.id = d.current_version_id
        JOIN chunk c ON c.document_id = d.id
        WHERE d.knowledge_base_id = :base GROUP BY d.id, v.id"""
    with transaction() as session:
        return {row[0]: tuple(row[1:]) for row in session.execute(text(query), {"base": base})}


def test_a_thousand_operations_in_any_order_end_the_same(api):
    """R3: barajadas y a la vez, con workers en marcha, acaban como en su orden."""
    from kronrag import worker
    from kronrag.core.db import transaction

    chance = random.Random(20)
    operations = _operations(chance, names=60, size=1000)
    shuffled = chance.sample(operations, len(operations))
    ordered_base, shuffled_base = api.base("En orden"), api.base("Barajada")
    names = sorted({fields["external_id"] for _, fields in operations})
    stop = threading.Event()

    def in_order(name):
        mine = [each for each in operations if each[1]["external_id"] == name]
        return [_send(api, ordered_base, each) for each in mine]

    def process():
        while True:
            finishing = stop.is_set()
            if not worker.run_one():
                if finishing:
                    return
                time.sleep(0.05)

    with ThreadPoolExecutor(3) as workers, ThreadPoolExecutor(6) as clients:
        # Sin workers todavía: de la base de referencia solo se procesa lo último.
        ordered = [code for codes in clients.map(in_order, names) for code in codes]
        running = [workers.submit(process) for _ in range(3)]
        try:
            mixed = list(clients.map(lambda each: _send(api, shuffled_base, each), shuffled))
        finally:
            stop.set()
        for each in running:
            each.result(timeout=120)
    # Ningún trabajo falló ni tuvo que repetirse.
    with transaction() as session:
        assert session.scalar(text("SELECT count(*) FROM job WHERE attempts <> 1")) == 0

    # En su orden no se rechaza nada; barajadas, solo por llegar tarde.
    assert set(ordered) == {"200", "202", "204"}
    assert set(mixed) == {"200", "202", "204", "409 stale_version"}
    expected = _state(ordered_base)
    last = {fields["external_id"]: (kind, fields) for kind, fields in operations}
    assert set(expected) == {name for name, (kind, _) in last.items() if kind != "remove"}
    assert _state(shuffled_base) == expected
    for name, row in expected.items():
        assert row[5] == last[name][1]["allowed_principals"]
        assert row[7] == last[name][1]["text"]
