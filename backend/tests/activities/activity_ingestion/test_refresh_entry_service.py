"""A refresh asks every linked provider, and a provider that fails is reported the way its failure deserves."""

import logging
import uuid

import psycopg
import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

import core.exceptions as core_exceptions
import core.sync_range as core_sync_range
import modules.activities.activity_ingestion.provider_registry as ingestion_provider_registry
import modules.activities.activity_ingestion.refresh_entry_service as refresh_entry_service
from tests._helpers import database as test_database

_USER_ID = uuid.UUID("00000000-0000-4000-8000-0000000000d1")


def _register(
    name: str,
    error: BaseException | None,
    asked: list[str],
    window: core_sync_range.WindowLimit = core_sync_range.WindowLimit(None),
) -> None:
    def fetch_window(user_id, window_start, window_end, touch):
        asked.append(name)
        if error is not None:
            raise error
        return []

    ingestion_provider_registry.register(
        ingestion_provider_registry.ActivityProvider(name, fetch_window, lambda *_args, **_kwargs: iter(()), window)
    )


def _failures(app_log) -> list[logging.LogRecord]:
    return [record for record in app_log.records if record.getMessage().startswith("Provider refresh failed")]


class TestAFailingProvider:
    def test_a_database_outage_is_a_warning_and_is_raised_once_every_provider_was_asked(self, db, providers, app_log):
        asked: list[str] = []
        _register("down", test_database.lost_connection_error(), asked)
        _register("fine", None, asked)

        # The outage stays the cause, so the job runner defers the refresh instead of spending an attempt.
        with pytest.raises(core_exceptions.ProcessingError) as raised:
            refresh_entry_service.sync_linked_providers(_USER_ID, touch=lambda: None)

        assert isinstance(raised.value.__cause__, OperationalError)
        assert asked == ["down", "fine"]
        [record] = _failures(app_log)
        assert record.levelno == logging.WARNING
        assert record.exc_info is None
        assert (record.provider, record.error) == ("down", "OperationalError")

    @pytest.mark.parametrize(
        "error",
        [
            ValueError("unexpected payload"),
            IntegrityError("INSERT", {}, psycopg.errors.UniqueViolation("duplicate key")),
        ],
        ids=["defect", "database-refusal"],
    )
    def test_any_other_failure_is_an_error_with_its_traceback(self, providers, app_log, error):
        asked: list[str] = []
        _register("broken", error, asked)

        with pytest.raises(core_exceptions.ProcessingError) as raised:
            refresh_entry_service.sync_linked_providers(_USER_ID, touch=lambda: None)

        assert raised.value.__cause__ is error

        [record] = _failures(app_log)
        assert record.levelno == logging.ERROR
        assert record.exc_info is not None


class TestALostClaim:
    def test_ends_the_pass_unchanged_and_is_not_a_provider_failure(self, providers, app_log):
        asked: list[str] = []

        def lost() -> None:
            raise core_exceptions.JobClaimLostError()

        def fetch_window(user_id, window_start, window_end, touch):
            asked.append("first")
            touch()
            return []

        ingestion_provider_registry.register(
            ingestion_provider_registry.ActivityProvider(
                "first", fetch_window, lambda *_args, **_kwargs: iter(()), core_sync_range.WindowLimit(None)
            )
        )
        _register("second", None, asked)

        with pytest.raises(core_exceptions.JobClaimLostError):
            refresh_entry_service.sync_linked_providers(_USER_ID, touch=lost)

        assert asked == ["first"]
        assert _failures(app_log) == []


class TestTheWindowLimit:
    def test_a_named_provider_walks_by_its_own_limit(self, providers):
        _register("weekly", None, [], core_sync_range.WindowLimit(7))
        _register("open", None, [])

        assert refresh_entry_service.window_limit(_USER_ID, "open") == core_sync_range.WindowLimit(None)
        assert refresh_entry_service.window_limit(_USER_ID, "weekly") == core_sync_range.WindowLimit(7)

    def test_with_no_provider_named_the_strictest_registered_limit_applies(self, providers):
        _register("open", None, [])
        _register("fortnight", None, [], core_sync_range.WindowLimit(14))
        _register("weekly", None, [], core_sync_range.WindowLimit(7))

        assert refresh_entry_service.window_limit(_USER_ID, None) == core_sync_range.WindowLimit(7)

    def test_a_limit_longer_than_a_checkpoint_is_no_stricter_than_none(self, providers):
        _register("open", None, [])
        _register("long", None, [], core_sync_range.WindowLimit(90))

        assert refresh_entry_service.window_limit(_USER_ID, None).chunk_days() == core_sync_range.CHECKPOINT_DAYS

    def test_with_nothing_registered_the_walk_uses_checkpoint_sized_chunks(self, providers):
        assert refresh_entry_service.window_limit(_USER_ID, None) == core_sync_range.WindowLimit(None)

    def test_a_named_provider_missing_from_this_process_is_a_processing_error(self, providers):
        with pytest.raises(core_exceptions.ProcessingError):
            refresh_entry_service.window_limit(_USER_ID, "absent")
