"""SQLAlchemy 2 engine and session. SQLite locally, Postgres (e.g. Neon) in production: both come from DATABASE_URL.

The schema is changed only by Alembic revisions (backend/migrations). The app does not create tables: at start-up it checks that the database is at the
latest revision and refuses to start otherwise (`check_schema_current`)."""

from collections.abc import Iterator
from typing import Optional

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import PROJECT_ROOT, get_settings

# Names for constraints that would otherwise be anonymous, so a later migration can drop or change them by name (SQLite batch mode needs this).
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def make_engine(url: str, foreign_keys: bool = True) -> Engine:
    """`foreign_keys`: SQLite ignores foreign keys unless told to enforce them (Postgres always does), so the app switches them on.
    Alembic's own engine switches them off: rebuilding a table (batch mode) is the documented exception."""
    # SQLite connections are used from FastAPI's worker threads, so the same-thread check is switched off for it.
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True)
    if url.startswith("sqlite") and foreign_keys:
        @event.listens_for(engine, "connect")
        def _enforce_foreign_keys(dbapi_connection, record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine


engine = make_engine(get_settings().sqlalchemy_url)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


# --- migrations ---------------------------------------------------------------------------------------------------------------------
BASELINE_REVISION = "0001"


class SchemaOutOfDate(RuntimeError):
    """The database is not at the latest Alembic revision. The message says what to run."""


def alembic_config(url: Optional[str] = None) -> Config:
    """Alembic's settings with absolute paths (so it works from any folder). `url` overrides DATABASE_URL (tests); logging stays untouched."""
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "migrations"))
    if url is not None:
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))     # configparser would read a % as interpolation
    config.attributes["no_logging"] = True
    return config


def latest_revision() -> str:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    assert head is not None, "no Alembic revisions found"
    return head


def check_schema_current(bind: Engine) -> None:
    """Raises SchemaOutOfDate unless the database is at the latest revision. It never changes the database."""
    head = latest_revision()
    with bind.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
        has_tables = inspect(connection).has_table("documents")
    if current == head:
        return
    if current is None and has_tables:
        raise SchemaOutOfDate(
            "This database has tables but no migration record (it was made before Alembic). Back it up, then run once, from the repo root: "
            f"alembic stamp {BASELINE_REVISION}   and then   alembic upgrade head")
    if current is None:
        raise SchemaOutOfDate("The database is empty. Create the tables with: alembic upgrade head   (from the repo root, inside .venv)")
    known = {script.revision for script in ScriptDirectory.from_config(alembic_config()).walk_revisions()}
    if current not in known:
        raise SchemaOutOfDate(f"The database is at revision {current}, which this code does not know: it is newer than this code. Update the code, do not downgrade the database.")
    raise SchemaOutOfDate(f"The database is at revision {current} but this code needs {head}. Back it up, then run: alembic upgrade head")


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    with SessionLocal() as session:
        yield session
