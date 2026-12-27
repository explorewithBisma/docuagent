"""chat_sessions belong to a company and a user

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-27

* `chat_sessions.company_id` (NOT NULL, foreign key) and `chat_sessions.user_id` (foreign key, NULL allowed).
* An existing chat gets the company of its document. A chat whose document no longer exists (or that never had one) belongs to nobody and is DELETED:
  there is no company to give it to, and it only holds the history of a document that is gone.
* An existing chat has NO user (`user_id` NULL): nobody can open it, because every chat lookup matches company AND user. `adopt-legacy` (Task 23
  step 5) gives the old chats to the owner of the default company.
* A save request that was waiting in an old chat is cleared (it was made before anyone owned the chat; the user can ask for it again).
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("chat_sessions") as batch:
        batch.add_column(sa.Column("company_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("user_id", sa.Integer(), nullable=True))

    connection = op.get_bind()
    connection.execute(sa.text("UPDATE chat_sessions SET company_id = (SELECT documents.company_id FROM documents WHERE documents.id = chat_sessions.document_id)"))
    connection.execute(sa.text("DELETE FROM chat_sessions WHERE company_id IS NULL"))
    connection.execute(sa.text("UPDATE chat_sessions SET pending_action = NULL"))

    with op.batch_alter_table("chat_sessions") as batch:
        batch.alter_column("company_id", existing_type=sa.Integer(), nullable=False)
        batch.create_foreign_key(op.f("fk_chat_sessions_company_id_companies"), "companies", ["company_id"], ["id"])
        batch.create_foreign_key(op.f("fk_chat_sessions_user_id_users"), "users", ["user_id"], ["id"])
        batch.create_index(op.f("ix_chat_sessions_company_id"), ["company_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("chat_sessions") as batch:
        batch.drop_index(op.f("ix_chat_sessions_company_id"))
        batch.drop_constraint(op.f("fk_chat_sessions_user_id_users"), type_="foreignkey")
        batch.drop_constraint(op.f("fk_chat_sessions_company_id_companies"), type_="foreignkey")
        batch.drop_column("user_id")
        batch.drop_column("company_id")
