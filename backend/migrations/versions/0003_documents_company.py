"""documents belong to a company; usage_events for the daily caps

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-27

* `documents.company_id` (NOT NULL, foreign key). A database that already has documents gets ONE company, "Default company", and every existing document
  is put in it (the app cannot work with an owner-less row). Nobody is a member of it yet: the owner claims it later with `python -m backend.cli adopt-legacy`
  (Task 23 step 5). The old files stay where they are (their `file_path` is kept); only NEW uploads go to `uploads/<company_id>/`.
* `file_hash` stops being unique on its own: it is unique per company (`uq_documents_company_id_file_hash`), so company B can upload a file company A has.
* `usage_events`: one row per AI call a company spends (an upload that reaches the AI; later a chat message), for the per-company daily caps.
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "usage_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_usage_events_company_id_companies")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_usage_events_user_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_events")),
    )
    op.create_index("ix_usage_events_company_id_kind_at", "usage_events", ["company_id", "kind", "at"], unique=False)

    connection = op.get_bind()
    with op.batch_alter_table("documents") as batch:
        batch.add_column(sa.Column("company_id", sa.Integer(), nullable=True))

    if connection.execute(sa.text("SELECT COUNT(*) FROM documents")).scalar_one() > 0:
        companies = sa.table("companies", sa.column("id", sa.Integer), sa.column("name", sa.String), sa.column("created_at", sa.DateTime(timezone=True)))
        connection.execute(sa.insert(companies).values(name="Default company", created_at=datetime.now(timezone.utc)))
        default_id = connection.execute(sa.text("SELECT MAX(id) FROM companies")).scalar_one()
        connection.execute(sa.text("UPDATE documents SET company_id = :company"), {"company": default_id})

    with op.batch_alter_table("documents") as batch:
        batch.alter_column("company_id", existing_type=sa.Integer(), nullable=False)
        batch.create_foreign_key(op.f("fk_documents_company_id_companies"), "companies", ["company_id"], ["id"])
        batch.drop_index("ix_documents_file_hash")
        batch.create_index("ix_documents_file_hash", ["file_hash"], unique=False)
        batch.create_unique_constraint("uq_documents_company_id_file_hash", ["company_id", "file_hash"])


def downgrade() -> None:
    connection = op.get_bind()
    clash = connection.execute(sa.text("SELECT COUNT(*) FROM (SELECT file_hash FROM documents GROUP BY file_hash HAVING COUNT(*) > 1)")).scalar_one()
    if clash:
        raise RuntimeError("Cannot go back: two companies hold the same file, and before this revision a file could exist only once.")
    with op.batch_alter_table("documents") as batch:
        batch.drop_constraint("uq_documents_company_id_file_hash", type_="unique")
        batch.drop_index("ix_documents_file_hash")
        batch.create_index("ix_documents_file_hash", ["file_hash"], unique=True)
        batch.drop_constraint(op.f("fk_documents_company_id_companies"), type_="foreignkey")
        batch.drop_column("company_id")
    op.drop_index("ix_usage_events_company_id_kind_at", table_name="usage_events")
    op.drop_table("usage_events")
