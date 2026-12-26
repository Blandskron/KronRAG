"""¿Coinciden archivos, documentos, fragmentos y vectores? Es ``kronrag verify``."""

from datetime import timedelta

from sqlalchemy import select, text

from kronrag.core.db import transaction
from kronrag.core.models import DocumentVersion, now
from kronrag.ingestion import files, retention

_CHECKS = {
    "Fragmentos cuyo texto no es el de su documento": """
        SELECT count(*) FROM chunk c JOIN document_version v ON v.id = c.version_id
        WHERE c.text IS DISTINCT FROM
              substr(v.text, c.char_start + 1, c.char_end - c.char_start)""",
    "Fragmentos de una versión que no es la actual": """
        SELECT count(*) FROM chunk c JOIN document d ON d.id = c.document_id
        WHERE c.version_id IS DISTINCT FROM d.current_version_id""",
    "Documentos listos sin fragmentos en el índice activo": """
        SELECT count(*) FROM document d
        JOIN knowledge_index i ON i.knowledge_base_id = d.knowledge_base_id AND i.status = 'active'
        WHERE d.current_version_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM chunk c WHERE c.document_id = d.id AND c.index_id = i.id)""",
    "Fragmentos sin su vector": """
        SELECT count(*) FROM chunk c JOIN knowledge_index i ON i.id = c.index_id
        WHERE i.embedding_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM chunk_vector v WHERE v.chunk_id = c.id)""",
    "Vectores de otra dimensión que la de su índice": """
        SELECT count(*) FROM chunk_vector v JOIN knowledge_index i ON i.id = v.index_id
        WHERE vector_dims(v.embedding) <> i.dimensions""",
    "Bases sin un índice activo": """
        SELECT count(*) FROM knowledge_base b WHERE NOT EXISTS (
            SELECT 1 FROM knowledge_index i
            WHERE i.knowledge_base_id = b.id AND i.status = 'active')""",
}
# Un archivo reciente puede ser de una carga que aún no ha confirmado.
_GRACE = timedelta(hours=1)


def check(*, clean: bool = False) -> list[str]:
    problems = []
    with transaction() as session:
        for name, query in _CHECKS.items():
            if count := session.scalar(text(query)):
                problems.append(f"{name}: {count}.")
        problems += retention.overdue(session)
        known = set(session.scalars(select(DocumentVersion.storage_key)))
        pending = session.scalars(
            text(
                "SELECT jsonb_array_elements_text(payload -> 'files') FROM job "
                "WHERE kind = 'purge' AND status IN ('queued', 'running')"
            )
        )
        known_or_leaving = known | set(pending)
    store = files.store()
    stored = store.listing()
    problems += [f"Falta el archivo {key}." for key in sorted(known - stored.keys())]
    for key in sorted(stored.keys() - known_or_leaving):
        if stored[key].modified > now() - _GRACE:
            continue
        problems.append(f"Archivo sin documento: {key}.")
        if clean:
            store.remove(key)
    return problems
