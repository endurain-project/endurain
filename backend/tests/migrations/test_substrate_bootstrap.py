"""The substrate schema bootstrap against a real PostgreSQL database.

JASIL's own revisions create the substrate tables on a fresh database and bring a versioned one to head. A schema
JASIL did not version is refused, not adopted: every v0.22.x install already holds JASIL's version table.
"""

import jasil.migrations as jasil_migrations
import jasil.orm as jasil_orm
import pytest
from sqlalchemy import inspect, text

import core.database as core_database
import migrations.startup as migrations_startup


def _drop_jasil_tables(engine) -> None:
    """Remove JASIL's tables under both naming schemes, and its version table."""
    with engine.begin() as connection:
        for name in jasil_orm.jasil_table_names() | jasil_orm.legacy_table_names():
            connection.execute(text(f"DROP TABLE IF EXISTS {name} CASCADE"))
        connection.execute(text(f"DROP TABLE IF EXISTS {jasil_migrations.VERSION_TABLE}"))


@pytest.fixture
def engine(committed_sessions):
    """The worker database's engine, with JASIL's tables and version table removed before and after the test."""
    bound = core_database.engine
    _drop_jasil_tables(bound)
    yield bound
    _drop_jasil_tables(bound)


def _unversioned(engine, revision: str | None = None) -> None:
    """Leave JASIL's tables at ``revision`` (its head when ``None``) with no version table."""
    jasil_migrations.upgrade(engine, revision or "head")
    with engine.begin() as connection:
        connection.execute(text(f"DROP TABLE {jasil_migrations.VERSION_TABLE}"))


def test_a_fresh_database_gets_the_substrate_tables_at_head(engine):
    migrations_startup.bootstrap_substrate_schema(engine)

    assert jasil_migrations.db_revision(engine) == jasil_migrations.head_revision()
    assert jasil_orm.jasil_table_names() <= set(inspect(engine).get_table_names())


def test_the_bootstrap_is_idempotent_across_restarts(engine):
    migrations_startup.bootstrap_substrate_schema(engine)
    recorded = jasil_migrations.db_revision(engine)

    migrations_startup.bootstrap_substrate_schema(engine)

    assert jasil_migrations.db_revision(engine) == recorded


@pytest.mark.parametrize("revision", ["rev0001", None], ids=["unprefixed legacy tables", "tables at head"])
def test_an_unversioned_schema_is_refused_not_adopted(engine, revision):
    _unversioned(engine, revision)

    with pytest.raises(jasil_migrations.SchemaCompatibilityError):
        migrations_startup.bootstrap_substrate_schema(engine)

    assert jasil_migrations.db_revision(engine) is None
