"""A bulk import announces its end once, with its outcome and counts, on both delivery profiles."""

from datetime import UTC, datetime

import jasil.jobs.registry as jobs_registry
import pytest

import core.config as core_config
import modules.activities.activity_calories.subscribers as calories_subscribers
import modules.activities.activity_ingestion.bulk_import_service as bulk_import_service
import modules.activities.activity_ingestion.events as ingestion_events
import modules.activities.activity_ingestion.subscribers as ingestion_subscribers
from tests._factories.garmin import activity_gpx
from tests._factories.ingestion import archive_of, queued_events

_BULK = f"{core_config.ROOT_PATH}/activities/bulk-import"


@pytest.fixture
def me(make_signed_in):
    return make_signed_in()


@pytest.fixture
def finished(platform) -> list:
    """The ``activity.bulk_import_finished`` events delivered on the bus."""
    events: list = []
    platform.events.subscribe(ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED, events.append)
    return events


def _import(user, members=None):
    members = members or {"a.gpx": activity_gpx(start=datetime(2026, 3, 1, 8, tzinfo=UTC), name="Ride")}
    return user.client.post(_BULK, files={"file": ("export.zip", archive_of(members))})


def _payload(user, response, **changes) -> dict:
    return {
        "user_id": str(user.user.id),
        "job_id": response.json()["id"],
        "import_source": "generic",
        "outcome": "succeeded",
        "error_code": None,
        "files_imported": 1,
        "files_skipped": 0,
        "files_failed": 0,
    } | changes


def test_the_end_of_an_import_is_published_once_with_what_it_did(me, pool, finished):
    response = _import(me)
    pool.drain()

    [event] = finished
    assert event.payload == _payload(me, response)


def test_an_import_that_added_nothing_is_published_with_its_files_as_skipped(me, pool, finished):
    _import(me)
    pool.drain()
    finished.clear()

    response = _import(me)
    pool.drain()

    [event] = finished
    assert event.payload == _payload(me, response, files_imported=0, files_skipped=1)


def test_a_file_that_cannot_be_imported_is_counted_as_failed(me, pool, finished):
    response = _import(me, {"broken.gpx": b"not a gpx file"})
    pool.drain()

    [event] = finished
    assert event.payload == _payload(me, response, files_imported=0, files_failed=1)


def test_an_import_that_fails_as_a_whole_is_published_with_its_reason(me, pool, finished, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise RuntimeError("the batch broke")

    monkeypatch.setattr(bulk_import_service, "_run_batch", refuse)
    response = _import(me)
    pool.drain()

    [event] = finished
    assert event.payload == _payload(me, response, outcome="failed", error_code="processing_failed", files_imported=0)


def test_on_the_durable_profile_the_event_is_staged_with_the_end_of_the_job(me, durable_jobs, committed_sessions):
    calories_subscribers.register_durable_handlers(jobs_registry.registry)
    job_id = _import(me).json()["id"]
    [batch] = queued_events(committed_sessions)
    assert batch.event_type == ingestion_events.ACTIVITY_BULK_IMPORT_CONTINUE

    jobs_registry.registry.get(ingestion_subscribers.BULK_IMPORT_SUBSCRIBER_ID)(batch)

    [event] = [
        queued
        for queued in queued_events(committed_sessions)
        if queued.event_type == ingestion_events.ACTIVITY_BULK_IMPORT_FINISHED
    ]
    assert event.payload["job_id"] == job_id
