"""Entorno de Alembic. Se usa desde ``kronrag migrate``, sin ``alembic.ini``."""

from alembic import context

from kronrag.core.db import engine
from kronrag.core.models import Base

with engine().connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        # Dos procesos que arrancan a la vez no migran a la vez.
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(7205759403792794)")
        context.run_migrations()
