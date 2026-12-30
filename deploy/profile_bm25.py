"""T5-10: perfila el motor real, variantes de consulta y localidad física en una BD efímera."""

import argparse
import json
import os
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import psycopg
from sqlalchemy import text
from sqlalchemy.orm import Session

from deploy.measure_bm25 import equivalent
from deploy.measure_scale import SERVER, Pattern, pg_memory, seed, summary
from kronrag.core.db import engine, transaction
from kronrag.retrieval import lexical, lexical_packed
from kronrag.stores import Hit, Visibility
from kronrag.stores.visibility import condition

VARIANTS = ("actual", "sin-materializar", "join-directo")


class Rows(list[Any]):
    def all(self) -> list[Any]:
        return self


def variant_sql(statement: str, variant: str, visibility: Visibility) -> str:
    if "matches AS MATERIALIZED" not in statement:
        return statement
    if variant == "sin-materializar":
        return statement.replace("matches AS MATERIALIZED", "matches AS NOT MATERIALIZED")
    if variant == "join-directo":
        visible, _ = condition(visibility)
        return statement.replace(
            "JOIN allowed a ON a.id = p.document_id",
            "JOIN document d ON d.id = p.document_id "
            "JOIN knowledge_index i ON i.id = p.index_id "
            "AND i.organization_id = :organization_id "
            "AND i.knowledge_base_id = d.knowledge_base_id",
        ).replace(
            "WHERE p.organization_id = :organization_id AND p.index_id = :index_id",
            f"WHERE p.organization_id = :organization_id AND p.index_id = :index_id AND {visible}",
        )
    return statement


class Profile:
    """Misma función productiva; registra exclusivamente tiempos, conteos y planes sintéticos."""

    def __init__(
        self, session: Session, variant: str, visibility: Visibility, *, explain: bool = False
    ) -> None:
        self.session, self.variant, self.visibility = session, variant, visibility
        self.explain = explain
        self.stages: dict[str, float] = {}
        self.plans: dict[str, Any] = {}
        self.occurrences = 0
        self.candidates = 0
        self.fallback = False

    def execute(self, statement: Any, params: dict[str, Any]) -> Rows:
        query = variant_sql(statement.text, self.variant, self.visibility)
        kind = (
            "blocks"
            if "matches AS " in query and "lexical_posting" in query
            else "uuid"
            if "lexical_number = r.number" in query
            else "exact"
        )
        if self.explain:
            self.plans[kind] = self.session.scalar(
                text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query), params
            )
        started = time.perf_counter()
        rows = Rows(self.session.execute(text(query), params).all())
        self.stages[kind] = (time.perf_counter() - started) * 1000
        if kind == "blocks":
            self.occurrences = sum(row.df or 0 for row in rows)
        elif kind == "uuid":
            self.candidates = len(params["numbers"])
        else:
            self.fallback = True
        return rows


def sample(
    index: uuid.UUID, visibility: Visibility, question: str, variant: str, *, explain: bool = False
) -> tuple[list[Hit], dict[str, Any], dict[str, Any]]:
    started = time.perf_counter()
    with transaction() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        profile = Profile(session, variant, visibility, explain=explain)
        ranking = lexical_packed.search(
            cast(Session, profile), index, "simple", question, limit=50, visibility=visibility
        )
    elapsed = (time.perf_counter() - started) * 1000
    stages = profile.stages
    # El residual incluye NumPy, conexión, commit y otros costes Python; no solo el cálculo.
    stages["residual"] = max(0.0, elapsed - sum(stages.values()))
    return (
        ranking,
        {
            "ms": elapsed,
            "stages": stages,
            "occurrences": profile.occurrences,
            "candidates": profile.candidates,
            "fallback": profile.fallback,
        },
        profile.plans,
    )


def aggregate(rows: list[dict[str, Any]], seconds: float) -> dict[str, Any]:
    result = summary(rows, seconds)
    result["fallbacks"] = sum(row["fallback"] for row in rows if "fallback" in row)
    result["max_occurrences"] = max((row.get("occurrences", 0) for row in rows), default=0)
    result["max_candidates"] = max((row.get("candidates", 0) for row in rows), default=0)
    result["stages"] = {}
    for stage in ("blocks", "uuid", "exact", "residual"):
        times = [
            {"ms": row["stages"][stage], "status": row["status"], "ids": ["x"]}
            for row in rows
            if stage in row.get("stages", {})
        ]
        if times:
            stats = summary(times, seconds)
            result["stages"][stage] = {k: stats[k] for k in ("requests", "p50_ms", "p95_ms")}
    return result


def measure(
    index: uuid.UUID,
    organization: uuid.UUID,
    questions: list[str],
    output: Path,
    report: dict[str, Any],
    *,
    query_count: int = 50,
    concurrencies: tuple[int, ...] = (1, 10, 50),
    cluster: bool = True,
) -> None:
    scopes = {
        "publica": Visibility(organization),
        "ana": Visibility(organization, ("ana",)),
        "ajena": Visibility(uuid.uuid4()),
    }
    references = {}
    with transaction() as session:
        for name, scope in scopes.items():
            references[name] = [
                lexical.search(session, index, "simple", query, limit=50, visibility=scope)
                for query in questions
            ]
    if any(references["ajena"]):
        raise RuntimeError("La referencia devolvió resultados ajenos.")
    for layout in ("ingesta", "agrupado") if cluster else ("ingesta",):
        if layout == "agrupado":
            started = time.perf_counter()
            with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.execute(text("CLUSTER lexical_posting USING pk_lexical_posting"))
                conn.execute(text("VACUUM ANALYZE lexical_posting"))
            report["cluster_seconds"] = round(time.perf_counter() - started, 2)
        with transaction() as session:
            report["storage"][layout] = session.scalar(
                text("SELECT pg_total_relation_size('lexical_posting')")
            )
        for variant in VARIANTS:
            for name, scope in scopes.items():
                checks = [
                    equivalent(expected, sample(index, scope, query, variant)[0])
                    for query, expected in zip(questions, references[name], strict=True)
                ]
                report["equivalence"][f"{layout}/{variant}/{name}"] = all(checks)
                if not all(checks):
                    output.write_text(json.dumps(report, indent=2) + "\n")
                    raise RuntimeError(f"Rank o score distintos: {layout}/{variant}/{name}")
            for kind, query in (("comun", questions[0]), ("rara", questions[1])):
                _, _, plans = sample(index, scopes["publica"], query, variant, explain=True)
                report["plans"][f"{layout}/{variant}/{kind}"] = plans
        for kind, indices in (
            ("comun", list(range(0, len(questions), 2))),
            ("rara", list(range(1, len(questions), 2))),
        ):
            # Mismo corpus, mismas consultas y clientes para cada alternativa.
            for concurrency in concurrencies:
                variants = VARIANTS if concurrency == 1 else tuple(reversed(VARIANTS))
                for variant in variants:

                    def call(
                        number: int, variant: str = variant, indices: list[int] = indices
                    ) -> dict[str, Any]:
                        i = indices[number % len(indices)]
                        start = time.perf_counter()
                        try:
                            found, row, _ = sample(index, scopes["publica"], questions[i], variant)
                            if not equivalent(references["publica"][i], found):
                                raise RuntimeError("Ranking distinto en carga")
                            return {**row, "status": 200, "ids": [str(x.chunk_id) for x in found]}
                        except Exception as exc:
                            return {
                                "ms": (time.perf_counter() - start) * 1000,
                                "status": 500,
                                "ids": [],
                                "error": type(exc).__name__,
                            }

                    call(0)
                    started = time.perf_counter()
                    with ThreadPoolExecutor(max_workers=concurrency) as executor:
                        results = list(executor.map(call, range(query_count)))
                    result = {
                        "layout": layout,
                        "variant": variant,
                        "kind": kind,
                        "concurrency": concurrency,
                        **aggregate(results, time.perf_counter() - started),
                    }
                    report["measurements"].append(result)
                    print("PERFIL_CARGA", json.dumps(result), flush=True)
                    output.write_text(json.dumps(report, indent=2) + "\n")
    report["postgres_peak_cgroup_bytes"] = pg_memory()
    try:
        import resource

        report["python_peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    except ImportError:
        report["python_peak_rss_bytes"] = None
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        "PERFIL_RESULTADO",
        json.dumps({k: v for k, v in report.items() if k != "plans"}),
        flush=True,
    )
    if any(row["ok"] != row["requests"] for row in report["measurements"]):
        raise RuntimeError("La comparación tuvo fallos; consultar resultados.")


def run(corpus: str, output: Path) -> None:
    from kronrag.access import services
    from kronrag.core.models import KnowledgeBase, KnowledgeIndex

    count, base_count = 100_000, 1000
    pattern = Pattern()
    if corpus == "distinto":
        pattern.templates.extend(pattern.body() for _ in range(count - len(pattern.templates)))
    started = time.perf_counter()
    with transaction() as session:
        organization = services.create_organization(
            session, organization="M", name="M", email="m@example.com", password=uuid.uuid4().hex
        ).organization_id
        pairs = []
        for i in range(base_count):
            base = KnowledgeBase(
                organization_id=organization,
                name=f"M{i}",
                language="simple",
                chunking={},
                retrieval={},
            )
            session.add(base)
            session.flush()
            index = KnowledgeIndex(
                organization_id=organization,
                knowledge_base_id=base.id,
                number=1,
                status="active",
                language="simple",
                chunking={},
                dimensions=384,
            )
            session.add(index)
            session.flush()
            pairs.append((base.id, index.id))
    for i, (base_id, index_id) in enumerate(pairs):
        seed(organization, base_id, index_id, count if i == 0 else 20, pattern)
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM ANALYZE"))
        total = conn.scalar(text("SELECT count(*) FROM chunk"))
    if total != count + (base_count - 1) * 20:
        raise RuntimeError("Cardinalidad incorrecta")
    report = {
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "corpus": corpus,
        "count_main": count,
        "bases": base_count,
        "count_total": total,
        "unique_templates": len(set(pattern.templates)),
        "cpu": os.cpu_count(),
        "load_seconds": round(time.perf_counter() - started, 2),
        "storage": {},
        "equivalence": {},
        "plans": {},
        "measurements": [],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    measure(pairs[0][1], organization, pattern.questions, output, report)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", choices=("repetido", "distinto"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    database = f"kronrag_profile_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{database}"')
    os.environ["KRONRAG_DATABASE_URL"] = f"{SERVER}/{database}"
    try:
        with tempfile.TemporaryDirectory() as folder:
            os.environ["KRONRAG_DATA_DIR"] = folder
            from kronrag.cli import _migrate

            _migrate()
            try:
                run(args.corpus, args.output)
            finally:
                engine().dispose()
    finally:
        with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{database}" WITH (FORCE)')


if __name__ == "__main__":
    main()
