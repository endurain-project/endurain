"""What the replay data migration calls: the owners to visit and the settling of one of them."""

import uuid
from datetime import UTC, datetime

import modules.training.training_threshold_detection.migration_service as detection_migration
import modules.training.training_thresholds.crud as training_thresholds_crud
from tests._factories.activities import make_activity_at, make_samples
from tests._factories.users import make_user


def _owner(db):
    user = make_user(db, timezone="UTC")
    offsets = list(range(0, 3_600_001, 60_000))
    for start in (datetime(2024, 2, 26, 8, tzinfo=UTC), datetime(2024, 3, 4, 8, tzinfo=UTC)):
        run = make_activity_at(db, user.id, start)
        make_samples(db, run, offsets, heart_rate=[150.0] * len(offsets))
    return user


def test_owners_are_listed_and_counted_in_id_order_after_a_position(db):
    owners = sorted(_owner(db).id for _ in range(3))
    make_user(db, timezone="UTC")

    assert detection_migration.count_owners_after(None) == 3
    assert detection_migration.list_owner_ids_after(None, 2) == owners[:2]
    assert detection_migration.list_owner_ids_after(owners[1], 2) == owners[2:]
    assert detection_migration.count_owners_after(owners[0]) == 2


def test_settling_a_user_detects_their_thresholds(db):
    user = _owner(db)

    changed = detection_migration.settle_user(user.id)

    assert changed == 2
    assert len(training_thresholds_crud.list_thresholds(user.id, db)) == 2


def test_settling_a_user_who_is_gone_changes_nothing(db):
    assert detection_migration.settle_user(uuid.uuid4()) == 0
