"""Make private the activities that lost a Strava id they shared, as a startup data migration.

The data migration the ``migrations`` table tracks as row 17. Revision ``9e3b7a2c5d18`` gave the oldest of the
activities that shared a Strava id its Strava source and recorded each other copy with no other origin in
``migration_lost_strava_copies``: its data came from Strava, which only its owner sees, and no source says so any
more. A revision cannot write the audit row of a change of who can see an activity, so this runs at startup, before
the API serves, and makes each recorded copy private through the activity service: its ``version`` moves, it
publishes ``activity.updated`` and the change gets an audit row. A copy that is gone or already private is left as
it is, so a run that stopped is repeated without a second audit row.
"""

from sqlalchemy.orm import Session

import core.logger as core_logger
import migrations.crud as migrations_crud
import migrations.service as migrations_service
import modules.activities.activity.migration_service as activity_migration

logger = core_logger.get_logger(__name__)

#: The ``migrations`` row this handler completes; revision ``9e3b7a2c5d18`` adds the row.
MIGRATION_ID = 17


def make_lost_strava_copies_private(db: Session) -> None:
    """Make each recorded copy private, then empty the record and mark the migration executed.

    The activities are written and committed in a transaction of their own; the record and the migration row in
    ``db``'s, after them, so a crash in between leaves the record for the next start to repeat.

    Args:
        db: The startup session the migration row is read and marked in.
    """
    activity_ids = migrations_crud.list_lost_strava_copies(db)
    made_private = activity_migration.make_private(activity_ids)
    migrations_crud.delete_lost_strava_copies(activity_ids, db)
    migrations_service.mark_executed(MIGRATION_ID, db)
    logger.info(
        "Made private the activities that lost a shared Strava id",
        extra=core_logger.context(recorded=len(activity_ids), made_private=made_private, migration=MIGRATION_ID),
    )
