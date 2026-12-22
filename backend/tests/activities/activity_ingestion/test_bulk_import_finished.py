"""A bulk import that added something announces its end once, on both delivery profiles."""

from datetime import UTC, datetime

import jasil.jobs.registry as jobs_registry
import pytest

import core.config as core_config
import modules.activities.activity_calories.subscribers as calories_subscribers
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


def _import(user):
    members = {"a.gpx": activity_gpx(start=datetime(2026, 3, 1, 8, tzinfo=UTC), name="Ride")}
    return user.client.post(_BULK, files={"file": ("export.zip", archive_of(members))})


def test_the_end_of_an_import_is_published_once_naming_the_job(me, pool, finished):
    response = _import(me)
    pool.drain()

    [event] = finished
    assert event.payload == {"user_id": str(me.user.id), "job_id": response.json()["id"]}


def test_an_import_that_added_nothing_publishes_nothing(me, pool, finished):
    _import(me)
    pool.drain()
    finished.clear()

    _import(me)
    pool.drain()

    assert finished == []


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
