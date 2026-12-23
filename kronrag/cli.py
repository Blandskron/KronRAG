"""Orden ``kronrag``: arrancar, migrar, recuperar el acceso, comprobar y evaluar."""

import argparse
import getpass
import json
import logging
import sys
from pathlib import Path

from kronrag import __version__

log = logging.getLogger("kronrag")


def _migrate() -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.dialects.postgresql import insert

    from kronrag.core import crypto
    from kronrag.core.db import transaction
    from kronrag.core.models import Setting

    config = Config()
    config.set_main_option("script_location", "kronrag:migrations")
    command.upgrade(config, "head")
    created = crypto.create_master_key()
    with transaction() as session:
        current = crypto.fingerprint()
        session.execute(
            insert(Setting).values(key="master_key", value=current).on_conflict_do_nothing()
        )
        known = session.get_one(Setting, "master_key").value
    if known != current:
        # Seguir adelante cifraría cosas nuevas con otra clave y dejaría ilegibles las viejas.
        if created:
            crypto.key_path().unlink()
        raise SystemExit(
            f"La clave maestra de {crypto.key_path()} no es la de esta base de datos. "
            "Recupera la original de tu copia de seguridad."
        )


def _announce_setup() -> None:
    from kronrag.access import services
    from kronrag.core.config import settings
    from kronrag.core.db import transaction

    with transaction() as session:
        if not services.needs_setup(session):
            return
        code = services.new_setup_code(session)
    # En el fragmento: el navegador no lo envía al servidor ni queda en sus registros.
    print(
        f"\n  Crea el propietario de KronRAG en:\n  {settings().public_url}/#/setup/{code}\n",
        flush=True,
    )


def serve(_: argparse.Namespace) -> None:
    import uvicorn

    from kronrag.api.app import create_app
    from kronrag.core import logs
    from kronrag.core.config import settings
    from kronrag.ingestion.worker import Worker

    config = settings()
    _migrate()
    logs.configure(config.log_level)
    if config.role != "worker":
        _announce_setup()
    worker = Worker(config.workers) if config.role != "api" else None
    log.info("KronRAG arranca", extra={"version": __version__, "role": config.role})
    uvicorn.run(
        create_app(worker=worker),
        host=config.host,
        port=config.port,
        log_config=None,
        access_log=False,
        server_header=False,
        timeout_graceful_shutdown=20,
    )


def migrate(_: argparse.Namespace) -> None:
    _migrate()
    print("Base de datos al día.")


def setup_code(_: argparse.Namespace) -> None:
    _announce_setup()


def _password() -> str:
    # Por la entrada estándar, nunca como argumento: los argumentos se ven en la lista de procesos.
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("Contraseña nueva: ")
    if getpass.getpass("Repítela: ") != first:
        raise SystemExit("No coinciden.")
    return first


def set_password(options: argparse.Namespace) -> None:
    from kronrag.access import services
    from kronrag.core.db import transaction

    with transaction() as session:
        services.set_password(session, options.email, _password())
    print("Contraseña cambiada. Se cerraron sus sesiones.")


def create_organization(options: argparse.Namespace) -> None:
    from kronrag.access import services
    from kronrag.core.db import transaction

    with transaction() as session:
        services.create_organization(
            session,
            organization=options.organization,
            name=options.name,
            email=options.email,
            password=_password(),
        )
    print(f"Organización «{options.organization}» creada.")


def verify(options: argparse.Namespace) -> None:
    from kronrag.ingestion.consistency import check

    problems = check(clean=options.clean)
    for problem in problems:
        print(problem)
    if problems and not options.clean:
        raise SystemExit(f"{len(problems)} problemas.")
    print(
        "Archivos, documentos, fragmentos y vectores son coherentes." if not problems else "Hecho."
    )


def evaluate(options: argparse.Namespace) -> None:
    from kronrag.evaluation.runner import run

    report = run(
        dataset=options.dataset,
        base_url=options.url,
        knowledge_base=options.knowledge_base,
        modes=options.mode or ["lexical", "semantic", "hybrid"],
        k=options.k,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if options.min_recall is not None:
        worst = min(mode["recall"] for mode in report["modes"].values())
        if worst < options.min_recall:
            raise SystemExit(f"Recall@{options.k} {worst:.3f}: por debajo de {options.min_recall}.")


def healthcheck(_: argparse.Namespace) -> None:
    import urllib.request

    from kronrag.core.config import settings

    try:
        url = f"http://127.0.0.1:{settings().port}/health/ready"
        with urllib.request.urlopen(url, timeout=4) as response:
            healthy = response.status == 200
    except OSError:
        healthy = False
    raise SystemExit(0 if healthy else 1)


def main() -> None:
    from kronrag.core.errors import KronRAGError

    parser = argparse.ArgumentParser(prog="kronrag", description="KronRAG by BLANDSKRON")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(required=True, metavar="orden")

    def add(name: str, action: object, summary: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=summary, description=summary)
        command.set_defaults(action=action)
        return command

    add("serve", serve, "Migra y arranca según KRONRAG_ROLE")
    add("migrate", migrate, "Pone la base de datos al día y crea la clave maestra si falta")
    add("setup-code", setup_code, "Da un código nuevo para crear el primer propietario")
    add("healthcheck", healthcheck, "Sale con 0 si el servicio está listo")
    command = add("set-password", set_password, "Cambia la contraseña de una cuenta")
    command.add_argument("email")
    command = add(
        "create-organization", create_organization, "Crea otra organización y su propietario"
    )
    command.add_argument("organization")
    command.add_argument("--name", required=True)
    command.add_argument("--email", required=True)
    command = add("verify", verify, "Comprueba archivos, documentos, fragmentos y vectores")
    command.add_argument("--clean", action="store_true", help="borra los archivos sin documento")
    command = add("evaluate", evaluate, "Mide la recuperación con un conjunto de preguntas")
    command.add_argument("dataset", type=Path)
    command.add_argument("--knowledge-base", required=True)
    command.add_argument("--url", default="http://localhost:8060")
    command.add_argument("--mode", action="append", choices=["lexical", "semantic", "hybrid"])
    command.add_argument("-k", type=int, default=10)
    command.add_argument("--min-recall", type=float, help="falla si algún modo queda por debajo")

    options = parser.parse_args()
    try:
        options.action(options)
    except KronRAGError as error:
        raise SystemExit(error.detail) from error


if __name__ == "__main__":
    main()
