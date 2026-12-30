"""Bloques léxicos derivados de chunk, mantenidos en su misma transacción."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chunk",
        sa.Column("lexical_number", sa.BigInteger(), sa.Identity(always=True), nullable=False),
    )
    op.create_unique_constraint("uq_chunk_lexical_number", "chunk", ["lexical_number"])
    op.create_table(
        "lexical_document",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("index_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("ready", sa.Boolean(), nullable=False),
        sa.Column("n", sa.BigInteger(), nullable=False),
        sa.Column("total_length", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint(
            "organization_id", "index_id", "document_id", name="pk_lexical_document"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name="fk_lexical_document_organization_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["index_id"],
            ["knowledge_index.id"],
            name="fk_lexical_document_index_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["document.id"],
            name="fk_lexical_document_document_id",
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "lexical_posting",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("index_id", sa.Uuid(), nullable=False),
        sa.Column("lexeme", sa.Text(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("df", sa.BigInteger(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint(
            "organization_id", "index_id", "lexeme", "document_id", name="pk_lexical_posting"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "index_id", "document_id"],
            [
                "lexical_document.organization_id",
                "lexical_document.index_id",
                "lexical_document.document_id",
            ],
            name="fk_lexical_posting_organization_id",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "df > 0 AND octet_length(data) = df * 16", name=op.f("ck_lexical_posting_packed_size")
        ),
    )
    op.create_index(
        "ix_lexical_posting_document",
        "lexical_posting",
        ["organization_id", "index_id", "document_id"],
    )
    op.create_index("ix_lexical_document_document", "lexical_document", ["document_id"])
    op.create_index("ix_lexical_document_index", "lexical_document", ["index_id"])

    # La migración de chunk ya toma bloqueo exclusivo, no hay un hueco entre copia y triggers.
    op.execute("""
        INSERT INTO lexical_document (organization_id, index_id, document_id, ready, n, total_length)
        SELECT organization_id, index_id, document_id, true, count(*), sum(length)
        FROM chunk GROUP BY organization_id, index_id, document_id
    """)
    op.execute("""
        INSERT INTO lexical_posting (organization_id, index_id, lexeme, document_id, df, data)
        SELECT c.organization_id, c.index_id, t.lexeme, c.document_id,
               count(*), string_agg(
                   int8send(c.lexical_number) || int4send(c.length) || int4send(cardinality(t.positions)),
                   ''::bytea ORDER BY c.lexical_number
               )
        FROM chunk c CROSS JOIN LATERAL unnest(c.terms) t
        GROUP BY c.organization_id, c.index_id, t.lexeme, c.document_id
        ORDER BY c.organization_id, c.index_id, t.lexeme, c.document_id
    """)
    op.execute("""
        CREATE FUNCTION kronrag_lexical_dirty(org uuid, idx uuid, doc uuid)
        RETURNS void LANGUAGE plpgsql AS $$
        DECLARE invalidated integer;
        BEGIN
            -- La fila de estado serializa por grupo. Si un padre ya se borró, el FK
            -- retira los datos derivados; no se crean filas bajo padres que ya no existen.
            INSERT INTO lexical_document (organization_id, index_id, document_id, ready, n, total_length)
            SELECT org, idx, doc, false, 0, 0
            FROM document d JOIN knowledge_index i ON i.knowledge_base_id = d.knowledge_base_id
            JOIN organization o ON o.id = d.organization_id
            WHERE d.id = doc AND d.organization_id = org AND i.id = idx AND i.organization_id = org
            ON CONFLICT (organization_id, index_id, document_id)
            DO UPDATE SET ready = false, n = 0, total_length = 0
            WHERE lexical_document.ready
            RETURNING 1 INTO invalidated;

            -- Nunca quedan términos viejos en una fila sucia, incluso tras una baja parcial.
            -- En una ingesta por lotes solo el primer cambio retira los bloques previos.
            IF invalidated IS NOT NULL THEN
                DELETE FROM lexical_posting p
                WHERE p.organization_id = org AND p.index_id = idx AND p.document_id = doc;
            END IF;

            DELETE FROM lexical_document l
            WHERE l.organization_id = org AND l.index_id = idx AND l.document_id = doc
              AND NOT EXISTS (
                  SELECT 1 FROM chunk c
                  WHERE c.organization_id = org AND c.index_id = idx AND c.document_id = doc
              );
        END;
        $$
    """)
    op.execute("""
        CREATE FUNCTION kronrag_lexical_refresh(org uuid, idx uuid, doc uuid)
        RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
            PERFORM kronrag_lexical_dirty(org, idx, doc);
            INSERT INTO lexical_posting (organization_id, index_id, lexeme, document_id, df, data)
            SELECT org, idx, t.lexeme, doc, count(*), string_agg(
                int8send(c.lexical_number) || int4send(c.length) || int4send(cardinality(t.positions)),
                ''::bytea ORDER BY c.lexical_number
            )
            FROM chunk c CROSS JOIN LATERAL unnest(c.terms) t
            WHERE c.organization_id = org AND c.index_id = idx AND c.document_id = doc
            GROUP BY t.lexeme;
            UPDATE lexical_document l
            SET ready = true, n = s.n, total_length = s.total_length
            FROM (
                SELECT count(*) AS n, sum(length) AS total_length FROM chunk c
                WHERE c.organization_id = org AND c.index_id = idx AND c.document_id = doc
                HAVING count(*) > 0
            ) s
            WHERE l.organization_id = org AND l.index_id = idx AND l.document_id = doc;
        END;
        $$
    """)
    # Los triggers solo invalidan; la publicación recompone una vez, no por fragmento.
    # Los tres son separados porque PostgreSQL exige una transición por tipo de operación.
    for event, tables, groups in (
        (
            "insert",
            "NEW TABLE AS new_rows",
            "SELECT organization_id, index_id, document_id FROM new_rows",
        ),
        (
            "delete",
            "OLD TABLE AS old_rows",
            "SELECT organization_id, index_id, document_id FROM old_rows",
        ),
        (
            "update",
            "OLD TABLE AS old_rows NEW TABLE AS new_rows",
            "SELECT organization_id, index_id, document_id FROM old_rows "
            "UNION SELECT organization_id, index_id, document_id FROM new_rows",
        ),
    ):
        op.execute(f"""
            CREATE FUNCTION kronrag_lexical_{event}() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE affected record;
            BEGIN
                FOR affected IN SELECT DISTINCT organization_id, index_id, document_id
                    FROM ({groups}) g ORDER BY organization_id, index_id, document_id
                LOOP
                    PERFORM kronrag_lexical_dirty(
                        affected.organization_id, affected.index_id, affected.document_id
                    );
                END LOOP;
                RETURN NULL;
            END;
            $$
        """)  # noqa: S608
        op.execute(f"""
            CREATE TRIGGER lexical_{event} AFTER {event.upper()} ON chunk
            REFERENCING {tables} FOR EACH STATEMENT EXECUTE FUNCTION kronrag_lexical_{event}()
        """)
    op.execute("""
        CREATE FUNCTION kronrag_lexical_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM lexical_document;
            RETURN NULL;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER lexical_truncate AFTER TRUNCATE ON chunk
        FOR EACH STATEMENT EXECUTE FUNCTION kronrag_lexical_truncate()
    """)


def downgrade() -> None:
    for event in ("insert", "delete", "update", "truncate"):
        op.execute(f"DROP TRIGGER lexical_{event} ON chunk")
        op.execute(f"DROP FUNCTION kronrag_lexical_{event}()")
    op.execute("DROP FUNCTION kronrag_lexical_refresh(uuid, uuid, uuid)")
    op.execute("DROP FUNCTION kronrag_lexical_dirty(uuid, uuid, uuid)")
    op.drop_table("lexical_posting")
    op.drop_table("lexical_document")
    op.drop_constraint("uq_chunk_lexical_number", "chunk", type_="unique")
    op.drop_column("chunk", "lexical_number")
