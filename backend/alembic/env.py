"""Alembic migration environment.

The database URL is injected from FFWMS_DATABASE_URL so credentials are never
committed. target_metadata comes from the FactoryFlow declarative base.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from factoryflow.config import settings
from factoryflow.db import Base
from factoryflow.audit import models as audit_models  # noqa: F401  (register models)
from factoryflow.domain import statements as statement_models  # noqa: F401
from factoryflow.domain import reporting as report_models  # noqa: F401
from factoryflow.domain import business_origin as origin_models  # noqa: F401
from factoryflow.domain import flows as flow_models  # noqa: F401
from factoryflow.domain import document_review as review_models  # noqa: F401
from factoryflow.domain import hu as hu_models  # noqa: F401  (register HU models)
from factoryflow.domain import masterdata as md_models  # noqa: F401
from factoryflow.domain import models  # noqa: F401  (register all models)
from factoryflow.domain import reservation as reservation_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    # disable_existing_loggers=False keeps application loggers alive, so running
    # a migration never silences FactoryFlow's structured logging.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Prefer an explicit URL (programmatic override, e.g. migration drill tools and
# tests); otherwise fall back to the environment-driven setting. This keeps
# credentials out of the repo while still allowing a caller to target a scratch
# database without mutating global settings.
_url = config.get_main_option("sqlalchemy.url")
if not _url:
    # ConfigParser consumes percent escapes. Preserve URL-encoded credentials.
    config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
