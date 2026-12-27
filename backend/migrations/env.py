"""Alembic environment. The URL comes from the app's settings (DATABASE_URL), the metadata from the models.

Three ways in: `alembic ...` on the command line (URL from settings), `alembic ... --sql` (offline, prints SQL), and code/tests that hand over a
ready connection (`config.attributes["connection"]`) or a URL (`sqlalchemy.url`)."""

from logging.config import fileConfig

from alembic import context

from backend import models  # noqa: F401  (registers the tables on Base.metadata)
from backend.config import get_settings
from backend.database import Base, make_engine

config = context.config
target_metadata = Base.metadata

if config.config_file_name is not None and config.attributes.get("connection") is None and not config.attributes.get("no_logging"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)   # only for the command line: code that calls us keeps its own logging


def _url() -> str:
    return config.get_main_option("sqlalchemy.url") or get_settings().sqlalchemy_url


# batch mode: SQLite cannot ALTER most things, so Alembic rebuilds the table; harmless on Postgres.
# compare_type: a changed column type is a difference worth a migration (the migration test relies on it).
_options = dict(target_metadata=target_metadata, render_as_batch=True, compare_type=True)


def run_migrations_offline() -> None:
    context.configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"}, **_options)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection, **_options)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = make_engine(_url(), foreign_keys=False)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, **_options)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
