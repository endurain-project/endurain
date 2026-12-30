"""Entry point of the migration step: brings the database to this release, then exits.

Deploy with ``APP_ROLE=migrate`` (see ``docker/start.sh``) before the other roles, which then run with
``MIGRATE_ON_STARTUP=false`` and need no right to change the schema. It upgrades the application's and the platform's
schemas, runs the data migrations startup runs and publishes the audit catalog. The data migrations that walk the
database in passes are not run here: the process that runs the scheduler requests them, and the job workers run them.

It starts no scheduler, event bus, job worker or HTTP server.
"""

import asyncio

import jasil.audit as jasil_audit
import jasil.lifecycle as jasil_lifecycle
import jasil.runtime as platform_runtime

import bootstrap
import core.config as core_config
import core.logger as core_logger
import migrations.startup as migrations_startup
import model_registry as orm_model_registry
import module_registry as runtime_module_registry

logger = core_logger.get_logger(__name__)


def run_migrations() -> None:
    """Bring the schema, the data and the audit catalog to the current version, and log what changed.

    Raises:
        Exception: Propagates any migration failure.
    """
    logger.info("Database migration starting", extra=core_logger.context(console=True, version=core_config.API_VERSION))
    before = migrations_startup.read_schema_revisions()
    # This process does not import the whole module tree, so the ORM registry would miss the models no migration
    # touches, which the relationships of those it does touch name.
    orm_model_registry.import_all_models()
    # The data migrations read and write files through the storage provider.
    platform_runtime.set_active_platform(bootstrap.build_platform(core_config.settings))
    try:
        # Registers every audit action: syncing a shorter catalog would mark the missing ones deprecated.
        runtime_module_registry.configure_application()
        asyncio.run(migrations_startup.migrate_schema_and_data())
        catalog = jasil_audit.sync_catalog()
    finally:
        runtime_module_registry.shutdown_module_pools()
        jasil_lifecycle.shutdown()
    after = migrations_startup.read_schema_revisions()
    logger.info(
        "Database migrated",
        extra=core_logger.context(
            console=True,
            schema_before=before.application,
            schema_after=after.application,
            platform_schema_before=before.platform,
            platform_schema_after=after.platform,
            audit_actions_added=catalog.added,
            audit_actions_updated=catalog.updated,
            audit_actions_deprecated=catalog.deprecated,
        ),
    )


def main() -> None:
    """Validate the environment, configure logging and run the migrations.

    Raises:
        Exception: Propagates any failure, so the process exits with a non-zero status.
    """
    core_config.check_environment()
    core_logger.setup_main_logger()
    try:
        run_migrations()
    except Exception as err:
        logger.error("Database migration failed", exc_info=err, extra=core_logger.context(console=True))
        raise


if __name__ == "__main__":  # pragma: no cover - process entrypoint
    main()
