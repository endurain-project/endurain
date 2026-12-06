"""The startup data migration that makes private the activities that lost a Strava id they shared."""

import pytest
import sqlalchemy as sa

import migrations.lost_strava_copies as lost_strava_copies
import migrations.models as migrations_models
import migrations.utils as migrations_utils
import modules.activities.activity.audit_actions as activity_audit_actions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.events as activity_events
import modules.activities.activity.models as activity_models
from tests._factories.activities import make_activity
from tests._factories.users import audit_rows_of, make_user

_Visibility = activity_constants.ActivityVisibility


@pytest.fixture
def updated(_publish_local_platform) -> list:
    """The ``activity.updated`` events the bus delivered so far (best-effort delivery runs inline on commit)."""
    delivered: list = []
    _publish_local_platform.events.subscribe(activity_events.ACTIVITY_UPDATED, delivered.append)
    return delivered


def _record(db, *activity_ids) -> None:
    db.add_all(migrations_models.LostStravaCopy(activity_id=activity_id) for activity_id in activity_ids)
    db.flush()


def _executed(db) -> bool:
    return db.get(migrations_models.Migration, lost_strava_copies.MIGRATION_ID).executed


def test_a_recorded_copy_is_made_private_with_its_audit_row_and_event(db, updated):
    owner = make_user(db)
    copy = make_activity(db, owner.id, visibility=_Visibility.PUBLIC)
    version = copy.version
    _record(db, copy.id)

    lost_strava_copies.make_lost_strava_copies_private(db)

    db.expire_all()
    activity = db.get(activity_models.Activity, copy.id)
    assert (activity.visibility, activity.version > version) == (_Visibility.PRIVATE.stored, True)
    [row] = audit_rows_of(db, activity_audit_actions.VISIBILITY_UPDATE.id)
    assert (row.target_id, row.target_owner_id, row.details["changed_fields"]) == (
        str(copy.id),
        str(owner.id),
        ["visibility"],
    )
    assert [event.payload["activity_id"] for event in updated] == [str(copy.id)]


def test_an_activity_already_private_or_not_recorded_is_left_as_it_is(db, updated):
    owner = make_user(db)
    private = make_activity(db, owner.id, visibility=_Visibility.PRIVATE)
    unrecorded = make_activity(db, owner.id, visibility=_Visibility.PUBLIC)
    versions = {private.id: private.version, unrecorded.id: unrecorded.version}
    _record(db, private.id)

    lost_strava_copies.make_lost_strava_copies_private(db)

    db.expire_all()
    activities = {activity_id: db.get(activity_models.Activity, activity_id) for activity_id in versions}
    assert {activity_id: activity.version for activity_id, activity in activities.items()} == versions
    assert activities[unrecorded.id].visibility == _Visibility.PUBLIC.stored
    assert audit_rows_of(db, activity_audit_actions.VISIBILITY_UPDATE.id) == []
    assert updated == []


def test_the_record_is_emptied_and_the_migration_marked_executed(db):
    owner = make_user(db)
    _record(db, make_activity(db, owner.id, visibility=_Visibility.PUBLIC).id, make_activity(db, owner.id).id)

    lost_strava_copies.make_lost_strava_copies_private(db)

    assert db.scalars(sa.select(migrations_models.LostStravaCopy)).all() == []
    assert _executed(db)


async def test_startup_runs_it_while_it_is_pending(db):
    owner = make_user(db)
    copy = make_activity(db, owner.id, visibility=_Visibility.FOLLOWERS)
    _record(db, copy.id)
    assert not _executed(db)

    await migrations_utils.check_migrations_not_executed(db)

    db.expire_all()
    assert db.get(activity_models.Activity, copy.id).visibility == _Visibility.PRIVATE.stored
    assert _executed(db)
