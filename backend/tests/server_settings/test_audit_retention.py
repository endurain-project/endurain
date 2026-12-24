"""The audit maintenance applies the retention and the legal hold stored in the server settings, without a restart."""

from datetime import UTC, datetime, timedelta

import jasil.audit as jasil_audit
import jasil.runtime as jasil_runtime
import pytest
import sqlalchemy as sa
from jasil.audit.models import AuditCheckpoint, AuditLog

import modules.server_settings.audit_actions as server_settings_audit_actions
import modules.server_settings.models as server_settings_models
from tests._factories.server_settings import edit_server_settings

_OLD_DAY = (datetime.now(UTC) - timedelta(days=45)).date()
_OLD_PARTITION = f"jasil_audit_log_p{_OLD_DAY:%Y%m%d}"


@pytest.fixture(autouse=True)
def _trail_with_an_old_day(committed_sessions):
    """Give the audit trail a partition 45 days old and one recent row, so a run has a window to seal."""
    with committed_sessions() as db:
        db.execute(
            sa.text(
                f"CREATE TABLE {_OLD_PARTITION} PARTITION OF jasil_audit_log "
                f"FOR VALUES FROM ('{_OLD_DAY}T00:00:00Z') TO ('{_OLD_DAY + timedelta(days=1)}T00:00:00Z')"
            )
        )
        jasil_audit.stage(
            db,
            server_settings_audit_actions.SETTINGS_UPDATE,
            details=server_settings_audit_actions.SettingsChangeDetails(changed_fields=["units"]),
        )
        db.commit()


def _save(committed_sessions, **fields) -> None:
    with committed_sessions() as db:
        edit_server_settings(db, **fields)
        db.commit()


def _run_maintenance() -> None:
    """Run the maintenance once a new checkpoint window can be sealed, as the 5-minute job does over time."""
    jasil_runtime.get_active_platform().clock.advance(30 * 60)
    jasil_audit.run_audit_maintenance()


def _old_day_is_kept(committed_sessions) -> bool:
    with committed_sessions() as db:
        return sa.inspect(db.connection()).has_table(_OLD_PARTITION)


def _newest_checkpoint(committed_sessions) -> tuple[int, bool]:
    with committed_sessions() as db:
        row = db.execute(
            sa.select(AuditCheckpoint.retention_days, AuditCheckpoint.legal_hold)
            .order_by(AuditCheckpoint.window_start.desc())
            .limit(1)
        ).one()
        return row.retention_days, row.legal_hold


def test_a_new_install_keeps_ninety_days_without_a_hold(committed_sessions):
    _run_maintenance()

    assert _newest_checkpoint(committed_sessions) == (90, False)
    assert _old_day_is_kept(committed_sessions)


def test_a_shorter_retention_saved_between_two_runs_prunes_at_the_next_one(committed_sessions):
    _run_maintenance()
    assert _old_day_is_kept(committed_sessions)

    _save(committed_sessions, audit_retention_days=30)
    _run_maintenance()

    assert _newest_checkpoint(committed_sessions) == (30, False)
    assert not _old_day_is_kept(committed_sessions)
    with committed_sessions() as db:
        (change,) = db.scalars(sa.select(AuditLog).where(AuditLog.action_id == "audit.retention.change"))
        assert (change.details["retention_days_before"], change.details["retention_days_after"]) == (90, 30)


def test_a_legal_hold_stops_the_prune_until_it_is_lifted(committed_sessions):
    _save(committed_sessions, audit_retention_days=30, audit_legal_hold=True)
    _run_maintenance()

    assert _newest_checkpoint(committed_sessions) == (30, True)
    assert _old_day_is_kept(committed_sessions)

    _save(committed_sessions, audit_legal_hold=False)
    _run_maintenance()

    assert not _old_day_is_kept(committed_sessions)


def test_zero_days_keeps_everything(committed_sessions):
    _save(committed_sessions, audit_retention_days=0)

    _run_maintenance()

    assert _newest_checkpoint(committed_sessions) == (0, False)
    assert _old_day_is_kept(committed_sessions)


def test_without_a_settings_row_a_run_seals_and_prunes_nothing(committed_sessions):
    with committed_sessions() as db:
        db.execute(sa.delete(server_settings_models.ServerSettings))
        db.commit()

    _run_maintenance()

    assert _old_day_is_kept(committed_sessions)
    with committed_sessions() as db:
        assert db.scalar(sa.select(sa.func.count()).select_from(AuditCheckpoint)) == 0
