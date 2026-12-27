"""Alembic: the migrations build the same schema as the models, an existing pre-Alembic database can be stamped without changing a row, and the app
refuses to start on a database that is not at the latest revision. Every test uses its own temporary database, never docuagent.db."""

import re
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import inspect

import backend.database as database
from backend import models  # noqa: F401
from backend.database import Base, SchemaOutOfDate, alembic_config, check_schema_current, latest_revision, make_engine
from backend.main import app

ROOT = Path(__file__).resolve().parents[1]

# The schema EXACTLY as `create_all` made it before Alembic existed. Frozen on purpose: later revisions change the models, never this text.
PRE_ALEMBIC_SQL = """
CREATE TABLE documents (
    id INTEGER NOT NULL, status VARCHAR(16) NOT NULL, filename VARCHAR(255) NOT NULL, content_type VARCHAR(64) NOT NULL,
    file_hash VARCHAR(64) NOT NULL, file_path VARCHAR(512) NOT NULL, provider VARCHAR(32), data JSON NOT NULL, issues JSON NOT NULL,
    duplicate JSON, vendor_key VARCHAR(255), invoice_number_key VARCHAR(128), total FLOAT, invoice_date VARCHAR(10),
    created_at DATETIME NOT NULL, confirmed_at DATETIME, PRIMARY KEY (id)
);
CREATE INDEX ix_documents_status ON documents (status);
CREATE UNIQUE INDEX ix_documents_file_hash ON documents (file_hash);
CREATE INDEX ix_documents_vendor_key ON documents (vendor_key);
CREATE INDEX ix_documents_invoice_number_key ON documents (invoice_number_key);
CREATE TABLE chat_sessions (
    id VARCHAR(64) NOT NULL, document_id INTEGER, messages JSON NOT NULL, pending_action JSON,
    created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL, PRIMARY KEY (id)
);
"""
OLD_ROWS = [
    ("INSERT INTO documents VALUES (1,'confirmed','a.pdf','application/pdf','h1','uploads/h1.pdf','groq','{\"vendor_name\": \"Acme\"}','[]',NULL,'acme','inv1',10.5,'2024-03-01','2026-11-01 09:00:00.000000','2026-11-02 09:00:00.000000')"),
    ("INSERT INTO documents VALUES (2,'draft','b.pdf','application/pdf','h2','uploads/h2.pdf',NULL,'{}','[{\"code\": \"x\"}]','{\"kind\": \"exact\"}',NULL,NULL,NULL,NULL,'2026-11-03 09:00:00.000000',NULL)"),
    ("INSERT INTO chat_sessions VALUES ('doc-2',2,'[{\"role\": \"user\", \"content\": \"hi\"}]','{\"document_id\": 2}','2026-11-03 09:00:00.000000','2026-11-03 09:05:00.000000')"),
]


def url_of(tmp_path: Path, name: str = "test.db") -> str:
    return f"sqlite:///{(tmp_path / name).as_posix()}"


def differences(engine):
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True, "target_metadata": Base.metadata})
        return compare_metadata(context, Base.metadata)


def schema_of(engine):
    """Tables, columns (name, type, nullable), indexes and unique constraints as the database really has them: to compare two databases with each other."""
    inspector = inspect(engine)
    return {
        table: {
            "columns": sorted((c["name"], str(c["type"]), c["nullable"]) for c in inspector.get_columns(table)),
            "indexes": sorted((i["name"], tuple(i["column_names"]), bool(i["unique"])) for i in inspector.get_indexes(table)),
            "unique": sorted((u["name"], tuple(u["column_names"])) for u in inspector.get_unique_constraints(table)),
            "foreign_keys": sorted((tuple(f["constrained_columns"]), f["referred_table"], tuple(f["referred_columns"])) for f in inspector.get_foreign_keys(table)),
        }
        for table in inspector.get_table_names() if table != "alembic_version"
    }


OLD_DOCUMENT_COLUMNS = ("id, status, filename, content_type, file_hash, file_path, provider, data, issues, duplicate, vendor_key, invoice_number_key, "
                        "total, invoice_date, created_at, confirmed_at")           # the columns the pre-Alembic table had: later revisions add more


def without_pending_requests(rows):
    """The old rows as they must look after 0004: the same, except that a save request waiting in an old chat is cleared (column 3 of a chat row)."""
    return {**rows, "chat_sessions": [(*row[:3], None, *row[4:]) for row in rows["chat_sessions"]]}


def dump(path: Path):
    """The rows as the OLD schema knew them (so a revision that adds a column is not mistaken for one that changed a row)."""
    connection = sqlite3.connect(path)
    try:
        return {"documents": connection.execute(f"SELECT {OLD_DOCUMENT_COLUMNS} FROM documents ORDER BY 1").fetchall(),
                "chat_sessions": connection.execute("SELECT id, document_id, messages, pending_action, created_at, updated_at FROM chat_sessions ORDER BY 1").fetchall()}
    finally:
        connection.close()


@pytest.fixture
def engine_for(tmp_path):
    made = []

    def make(name="test.db"):
        engine = make_engine(url_of(tmp_path, name))
        made.append(engine)
        return engine

    yield make
    for engine in made:
        engine.dispose()


def old_database(tmp_path: Path, name: str = "old.db") -> Path:
    path = tmp_path / name
    connection = sqlite3.connect(path)
    connection.executescript(PRE_ALEMBIC_SQL)
    for statement in OLD_ROWS:
        connection.execute(statement)
    connection.commit()
    connection.close()
    return path


# --- the migrations and the models agree -------------------------------------------------------------------------------------------------------
def test_upgrade_head_on_a_new_database_gives_exactly_the_schema_the_models_describe(tmp_path, engine_for):
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    engine = engine_for()
    assert differences(engine) == []
    inspector = inspect(engine)
    assert {"documents", "chat_sessions", "alembic_version"} <= set(inspector.get_table_names())
    check_schema_current(engine)                                                            # and the start-up check is satisfied


def test_the_baseline_keeps_the_indexes_that_matter(tmp_path, engine_for):
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    indexes = {i["name"]: i for i in inspect(engine_for()).get_indexes("documents")}
    assert not indexes["ix_documents_file_hash"]["unique"]                                  # a file hash is unique per COMPANY since 0003 (below), not globally
    assert {"ix_documents_status", "ix_documents_vendor_key", "ix_documents_invoice_number_key"} <= set(indexes)


def test_downgrade_to_base_and_up_again(tmp_path, engine_for):
    config = alembic_config(url_of(tmp_path))
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    assert set(inspect(engine_for()).get_table_names()) == {"alembic_version"}
    command.upgrade(config, "head")
    assert differences(engine_for()) == []


# --- a database made before Alembic -----------------------------------------------------------------------------------------------------------
def test_the_old_schema_is_exactly_what_revision_0001_builds_so_stamping_is_truthful(tmp_path, engine_for):
    old_database(tmp_path)
    command.upgrade(alembic_config(url_of(tmp_path, "fresh.db")), "0001")
    assert schema_of(engine_for("old.db")) == schema_of(engine_for("fresh.db"))
    assert set(schema_of(engine_for("old.db"))) == {"documents", "chat_sessions"}


def test_stamp_then_upgrade_leaves_every_row_exactly_as_it_was(tmp_path, engine_for):
    path = old_database(tmp_path)
    before = dump(path)
    assert len(before["documents"]) == 2 and len(before["chat_sessions"]) == 1
    config = alembic_config(url_of(tmp_path, "old.db"))

    command.stamp(config, "0001")
    command.upgrade(config, "head")

    assert dump(path) == without_pending_requests(before)                                   # the one deliberate change: 0004 clears a waiting save request
    check_schema_current(engine_for("old.db"))
    assert differences(engine_for("old.db")) == []


def test_running_the_baseline_on_the_old_database_without_stamping_fails_instead_of_damaging_it(tmp_path):
    path = old_database(tmp_path)
    before = dump(path)
    with pytest.raises(Exception, match="already exists"):
        command.upgrade(alembic_config(url_of(tmp_path, "old.db")), "head")
    assert dump(path) == before


# --- revision 0002: the account tables ----------------------------------------------------------------------------------------------------------
ACCOUNT_TABLES = {"companies", "users", "memberships", "auth_sessions", "auth_attempts"}


def test_0002_adds_the_account_tables_and_leaves_every_existing_row_alone(tmp_path, engine_for):
    path = old_database(tmp_path)
    before = dump(path)
    config = alembic_config(url_of(tmp_path, "old.db"))
    command.stamp(config, "0001")
    command.upgrade(config, "0002")
    assert dump(path) == before
    assert ACCOUNT_TABLES <= set(inspect(engine_for("old.db")).get_table_names())


def test_0002_enforces_one_company_per_user_and_unique_emails_in_the_database_itself(tmp_path):
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    connection = sqlite3.connect(tmp_path / "test.db")
    now = "2026-12-27 10:00:00.000000"
    connection.executescript(f"""
        INSERT INTO companies (id, name, created_at) VALUES (1, 'A', '{now}'), (2, 'B', '{now}');
        INSERT INTO users (id, email, password_hash, is_active, created_at) VALUES (1, 'x@example.com', 'h', 1, '{now}');
        INSERT INTO memberships (user_id, company_id, role, created_at) VALUES (1, 1, 'owner', '{now}');
    """)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(f"INSERT INTO memberships (user_id, company_id, role, created_at) VALUES (1, 2, 'member', '{now}')")
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(f"INSERT INTO users (id, email, password_hash, is_active, created_at) VALUES (2, 'x@example.com', 'h', 1, '{now}')")
    connection.close()


def test_0002_downgrade_removes_only_its_own_tables(tmp_path, engine_for):
    path = old_database(tmp_path)
    before = dump(path)
    config = alembic_config(url_of(tmp_path, "old.db"))
    command.stamp(config, "0001")
    command.upgrade(config, "0002")
    command.downgrade(config, "0001")
    assert dump(path) == before
    assert set(inspect(engine_for("old.db")).get_table_names()) == {"documents", "chat_sessions", "alembic_version"}


# --- revision 0003: documents belong to a company -----------------------------------------------------------------------------------------------
def test_0003_puts_every_existing_document_in_one_default_company_and_changes_nothing_else(tmp_path, engine_for):
    path = old_database(tmp_path)
    before = dump(path)
    config = alembic_config(url_of(tmp_path, "old.db"))
    command.stamp(config, "0001")
    command.upgrade(config, "0003")
    assert dump(path) == before                                                             # every old column of every row is exactly as it was
    connection = sqlite3.connect(path)
    companies = connection.execute("SELECT id, name FROM companies").fetchall()
    owners = connection.execute("SELECT DISTINCT company_id FROM documents").fetchall()
    members = connection.execute("SELECT COUNT(*) FROM memberships").fetchone()[0]
    connection.close()
    assert [name for _, name in companies] == ["Default company"] and owners == [(companies[0][0],)]
    assert members == 0                                                                     # nobody owns it until `adopt-legacy` (step 5)


def test_0003_on_a_new_database_makes_no_company(tmp_path):
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    connection = sqlite3.connect(tmp_path / "test.db")
    assert connection.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 0
    connection.close()


def test_0003_a_file_is_unique_per_company_in_the_database_itself(tmp_path):
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    connection = sqlite3.connect(tmp_path / "test.db")
    connection.execute("PRAGMA foreign_keys=ON")
    now = "2026-12-27 10:00:00.000000"
    connection.executescript(f"INSERT INTO companies (id, name, created_at) VALUES (1, 'A', '{now}'), (2, 'B', '{now}');")

    def add(company, file_hash):
        connection.execute("INSERT INTO documents (company_id, status, filename, content_type, file_hash, file_path, data, issues, created_at) "
                           f"VALUES ({company}, 'draft', 'x.pdf', 'application/pdf', '{file_hash}', 'x', '{{}}', '[]', '{now}')")

    add(1, "same")
    add(2, "same")                                                                          # another company may hold the same file
    with pytest.raises(sqlite3.IntegrityError):
        add(1, "same")                                                                      # the same company may not
    with pytest.raises(sqlite3.IntegrityError):
        add(99, "other")                                                                    # a company that does not exist
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute("INSERT INTO documents (status, filename, content_type, file_hash, file_path, data, issues, created_at) "
                           f"VALUES ('draft', 'x.pdf', 'application/pdf', 'h', 'x', '{{}}', '[]', '{now}')")         # no company at all
    connection.close()


def test_0003_downgrade_gives_back_the_old_schema_and_refuses_when_two_companies_share_a_file(tmp_path, engine_for):
    path = old_database(tmp_path)
    before = dump(path)
    config = alembic_config(url_of(tmp_path, "old.db"))
    command.stamp(config, "0001")
    command.upgrade(config, "0003")
    command.downgrade(config, "0002")
    assert dump(path) == before
    command.upgrade(config, "0003")
    connection = sqlite3.connect(path)
    now = "2026-12-27 10:00:00.000000"
    other = connection.execute(f"INSERT INTO companies (name, created_at) VALUES ('B', '{now}')").lastrowid
    connection.execute("INSERT INTO documents (company_id, status, filename, content_type, file_hash, file_path, data, issues, created_at) "
                       f"VALUES ({other}, 'draft', 'x.pdf', 'application/pdf', 'h1', 'x', '{{}}', '[]', '{now}')")           # the same file as document 1, in company 2
    connection.commit()
    connection.close()
    with pytest.raises(Exception, match="two companies hold the same file"):
        command.downgrade(config, "0002")


# --- revision 0004: chats belong to a company and a user ------------------------------------------------------------------------------------------
def test_0004_gives_an_old_chat_its_documents_company_no_user_and_no_waiting_request_and_changes_nothing_else(tmp_path, engine_for):
    path = old_database(tmp_path)
    before = dump(path)
    config = alembic_config(url_of(tmp_path, "old.db"))
    command.stamp(config, "0001")
    command.upgrade(config, "0003")
    command.upgrade(config, "0004")
    assert dump(path) == without_pending_requests(before)
    connection = sqlite3.connect(path)
    chat = connection.execute("SELECT company_id, user_id FROM chat_sessions").fetchall()
    document_company = connection.execute("SELECT company_id FROM documents WHERE id = 2").fetchone()[0]
    connection.close()
    assert chat == [(document_company, None)]                                               # the document's company; nobody owns it until adopt-legacy
    assert differences(engine_for("old.db")) == []


def test_0004_deletes_a_chat_whose_document_is_gone_or_that_never_had_one(tmp_path):
    path = old_database(tmp_path)
    config = alembic_config(url_of(tmp_path, "old.db"))
    command.stamp(config, "0001")
    command.upgrade(config, "0003")
    connection = sqlite3.connect(path)
    now = "2026-12-27 10:00:00.000000"
    connection.execute(f"INSERT INTO chat_sessions VALUES ('gone', 99, '[]', NULL, '{now}', '{now}')")
    connection.execute(f"INSERT INTO chat_sessions VALUES ('none', NULL, '[]', NULL, '{now}', '{now}')")
    connection.commit()
    connection.close()
    command.upgrade(config, "0004")
    connection = sqlite3.connect(path)
    assert [row[0] for row in connection.execute("SELECT id FROM chat_sessions")] == ["doc-2"]
    connection.close()


def test_0004_enforces_the_company_and_the_user_in_the_database_itself(tmp_path):
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    connection = sqlite3.connect(tmp_path / "test.db")
    connection.execute("PRAGMA foreign_keys=ON")
    now = "2026-12-27 10:00:00.000000"
    connection.execute(f"INSERT INTO companies (id, name, created_at) VALUES (1, 'A', '{now}')")
    connection.execute("INSERT INTO chat_sessions (id, company_id, messages, created_at, updated_at) "
                       f"VALUES ('ok', 1, '[]', '{now}', '{now}')")                              # no user: an old chat
    for company, user in ((None, None), (99, None), (1, 99)):
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO chat_sessions (id, company_id, user_id, messages, created_at, updated_at) "
                               f"VALUES ('bad', {company or 'NULL'}, {user or 'NULL'}, '[]', '{now}', '{now}')")
    connection.close()


def test_0004_downgrade_gives_back_the_old_chat_table(tmp_path):
    path = old_database(tmp_path)
    config = alembic_config(url_of(tmp_path, "old.db"))
    command.stamp(config, "0001")
    command.upgrade(config, "0004")
    command.downgrade(config, "0003")
    connection = sqlite3.connect(path)
    assert [row[1] for row in connection.execute("PRAGMA table_info(chat_sessions)")] == ["id", "document_id", "messages", "pending_action", "created_at", "updated_at"]
    assert connection.execute("SELECT id FROM chat_sessions").fetchall() == [("doc-2",)]
    connection.close()


# --- the start-up check --------------------------------------------------------------------------------------------------------------------
def test_an_empty_database_is_refused_with_the_command_to_run(engine_for):
    with pytest.raises(SchemaOutOfDate, match="alembic upgrade head"):
        check_schema_current(engine_for())


def test_a_database_without_a_migration_record_is_refused_and_told_to_stamp(tmp_path, engine_for):
    old_database(tmp_path)
    with pytest.raises(SchemaOutOfDate, match=r"alembic stamp 0001.*alembic upgrade head"):
        check_schema_current(engine_for("old.db"))
    assert dump(tmp_path / "old.db")["documents"]                                           # the check changed nothing


def test_a_database_behind_the_code_is_refused(tmp_path, engine_for, monkeypatch):
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    monkeypatch.setattr(database, "latest_revision", lambda: "0005")
    with pytest.raises(SchemaOutOfDate, match=r"revision 0004 but this code needs 0005.*alembic upgrade head"):
        check_schema_current(engine_for())


def test_a_database_ahead_of_the_code_is_refused_without_advice_to_downgrade(tmp_path, engine_for):
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    connection = sqlite3.connect(tmp_path / "test.db")
    connection.execute("UPDATE alembic_version SET version_num = '9999'")
    connection.commit()
    connection.close()
    with pytest.raises(SchemaOutOfDate, match="newer than this code"):
        check_schema_current(engine_for())


def test_the_app_will_not_start_on_an_out_of_date_database_and_starts_on_a_current_one(tmp_path, engine_for, monkeypatch):
    monkeypatch.setattr("backend.main.engine", engine_for())                                # a temporary database, never docuagent.db
    with pytest.raises(SchemaOutOfDate):
        with TestClient(app):
            pass
    command.upgrade(alembic_config(url_of(tmp_path)), "head")
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}


def test_the_latest_revision_is_known():
    assert latest_revision() == "0004"                                                      # bump together with each new revision


# --- guards ------------------------------------------------------------------------------------------------------------------------------------
def test_the_app_never_creates_tables_itself():
    offenders = [str(p.relative_to(ROOT)) for p in (ROOT / "backend").rglob("*.py") if "create_all" in p.read_text(encoding="utf-8") and "migrations" not in p.parts]
    assert offenders == [], "the schema changes only through an Alembic revision (create_all is for tests)"


def test_revisions_use_plain_sqlalchemy_types_and_never_import_app_code():
    for path in (ROOT / "backend" / "migrations" / "versions").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(from|import)\s+backend", text, re.M), f"{path.name} imports app code, which can change later"


def test_the_revision_ids_form_one_straight_line():
    from alembic.script import ScriptDirectory
    script = ScriptDirectory.from_config(alembic_config())
    assert len(script.get_heads()) == 1                                                     # two heads would mean two branches nobody merged


def test_a_percent_sign_in_the_url_survives_the_config_file_format():
    url = "postgresql+psycopg://user:p%40ss@host/db"
    assert alembic_config(url).get_main_option("sqlalchemy.url") == url
