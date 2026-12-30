"""The platform's record prune applies the retentions stored in the server settings, without a restart."""

import uuid
from datetime import UTC, datetime, timedelta

import jasil.retention as jasil_retention
import pytest
import sqlalchemy as sa
from jasil.event_log.models import EventLog
from jasil.jobs.models import ProcessingJob

import core.exceptions as core_exceptions
import modules.server_settings.models as server_settings_models
from tests._factories.server_settings import edit_server_settings

_OLD = datetime.now(UTC) - timedelta(days=45)


@pytest.fixture(autouse=True)
def _records_of_an_old_day(committed_sessions):
    """Store one event and one completed job, both 45 days old."""
    with committed_sessions() as db:
        db.add(
            EventLog(
                id=str(uuid.uuid4()),
                event_type="activity.created",
                event_source="test",
                event_payload={},
                status="completed",
                created_at=_OLD,
            )
        )
        db.add(
            ProcessingJob(
                id=str(uuid.uuid4()),
                event_id=str(uuid.uuid4()),
                event_type="activity.created",
                subscriber_id="activity_thumbnail.generate",
                source="test",
                payload={},
                status="completed",
                max_attempts=5,
                available_at=_OLD,
                created_at=_OLD,
                updated_at=_OLD,
                completed_at=_OLD,
            )
        )
        db.commit()


def _save(committed_sessions, **fields) -> None:
    with committed_sessions() as db:
        edit_server_settings(db, **fields)
        db.commit()


def _kept(committed_sessions) -> tuple[int, int]:
    """Count the stored events and jobs."""
    with committed_sessions() as db:
        events = db.scalar(sa.select(sa.func.count()).select_from(EventLog))
        jobs = db.scalar(sa.select(sa.func.count()).select_from(ProcessingJob))
        return events, jobs


def test_a_new_install_keeps_ninety_days(committed_sessions):
    jasil_retention.prune_expired_records()

    assert _kept(committed_sessions) == (1, 1)


@pytest.mark.parametrize(("field", "kept"), [("event_log_retention_days", (0, 1)), ("jobs_retention_days", (1, 0))])
def test_a_shorter_retention_saved_between_two_runs_prunes_its_own_records_at_the_next_one(
    committed_sessions, field, kept
):
    jasil_retention.prune_expired_records()
    assert _kept(committed_sessions) == (1, 1)

    _save(committed_sessions, **{field: 30})
    jasil_retention.prune_expired_records()

    assert _kept(committed_sessions) == kept


def test_zero_days_keeps_everything(committed_sessions):
    with committed_sessions() as db:
        db.execute(sa.update(EventLog).values(created_at=_OLD - timedelta(days=4000)))
        db.execute(sa.update(ProcessingJob).values(completed_at=_OLD - timedelta(days=4000)))
        db.commit()
    _save(committed_sessions, event_log_retention_days=0, jobs_retention_days=0)

    jasil_retention.prune_expired_records()

    assert _kept(committed_sessions) == (1, 1)


def test_without_a_settings_row_a_run_deletes_nothing(committed_sessions):
    with committed_sessions() as db:
        db.execute(sa.delete(server_settings_models.ServerSettings))
        db.execute(sa.update(EventLog).values(created_at=_OLD - timedelta(days=4000)))
        db.commit()

    with pytest.raises(core_exceptions.ServiceUnavailableError):
        jasil_retention.prune_expired_records()

    assert _kept(committed_sessions) == (1, 1)
