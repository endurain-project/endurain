"""The locks on a user's threshold values against real PostgreSQL.

Every write of a user's values takes the user's thresholds lock, and so does the detection, so an entered value and a
detected one for the same threshold, sport and date are never staged side by side. Replacing the detected values
also locks their rows, so an activity deleted meanwhile cannot remove one under it. Only separate connections can
exercise them.
"""

from collections.abc import Callable
from datetime import date

import pytest
from sqlalchemy import delete, text
from sqlalchemy.exc import OperationalError

import modules.activities.activity.models as activity_models
import modules.training.training_thresholds.contracts as training_thresholds_contracts
import modules.training.training_thresholds.crud as training_thresholds_crud
import modules.training.training_thresholds.integration_service as training_thresholds_integration
import modules.training.training_thresholds.schema as training_thresholds_schema
import modules.training.training_thresholds.service as training_thresholds_service
from tests._factories.training import make_detected_threshold, make_threshold
from tests._factories.users import make_user


@pytest.fixture
def owners(committed_sessions):
    """Two committed users; the first has an entered max heart rate."""
    with committed_sessions() as db:
        first, second = make_user(db, timezone="UTC"), make_user(db, timezone="UTC")
        entered = make_threshold(db, first.id)
        db.commit()
    return first.id, second.id, entered.id


def _blocks(factory, holder_user_id, write: Callable) -> bool:
    """Whether a write is refused within one second while another session holds a user's thresholds lock."""
    with factory() as holder, factory() as waiter:
        training_thresholds_integration.lock_user_thresholds(holder_user_id, holder)
        waiter.execute(text("SET LOCAL lock_timeout = '1s'"))
        try:
            write(waiter)
        except OperationalError:
            return True
        return False


class TestWritesWaitForTheUsersLock:
    def test_recording_a_value_waits(self, committed_sessions, owners):
        user_id, _, _ = owners
        data = training_thresholds_schema.TrainingThresholdCreate(
            metric="ftp", sport="bike", value=250, effective_from=date(2024, 2, 1)
        )

        assert _blocks(
            committed_sessions,
            user_id,
            lambda db: training_thresholds_service.create_threshold(user_id, data, db),
        )

    def test_changing_a_value_waits(self, committed_sessions, owners):
        user_id, _, threshold_id = owners

        assert _blocks(
            committed_sessions,
            user_id,
            lambda db: training_thresholds_service.update_threshold(
                user_id, threshold_id, training_thresholds_schema.TrainingThresholdUpdate(value=191), db, if_match='"1"'
            ),
        )

    def test_deleting_a_value_waits(self, committed_sessions, owners):
        user_id, _, threshold_id = owners

        assert _blocks(
            committed_sessions,
            user_id,
            lambda db: training_thresholds_service.delete_threshold(user_id, threshold_id, db, if_match='"1"'),
        )

    def test_another_user_is_not_held_up(self, committed_sessions, owners):
        user_id, other_id, _ = owners
        data = training_thresholds_schema.TrainingThresholdCreate(
            metric="ftp", sport="bike", value=250, effective_from=date(2024, 2, 1)
        )

        assert not _blocks(
            committed_sessions,
            user_id,
            lambda db: training_thresholds_service.create_threshold(other_id, data, db),
        )


class TestReplacingDetectedValuesLocksThem:
    def test_deleting_the_activity_of_a_detected_value_waits_for_the_replacement(self, committed_sessions):
        with committed_sessions() as db:
            user_id = make_user(db, timezone="UTC").id
            detected = make_detected_threshold(db, user_id)
            db.commit()
        kept = training_thresholds_contracts.DetectedThreshold(
            metric=detected.metric,
            sport=detected.sport,
            value=detected.value,
            effective_from=detected.effective_from,
            activity_id=detected.activity_id,
        )

        with committed_sessions() as holder, committed_sessions() as waiter:
            assert training_thresholds_crud.replace_detected(user_id, [kept], holder) == 0
            waiter.execute(text("SET LOCAL lock_timeout = '1s'"))

            with pytest.raises(OperationalError):
                waiter.execute(
                    delete(activity_models.Activity).where(activity_models.Activity.id == detected.activity_id)
                )
