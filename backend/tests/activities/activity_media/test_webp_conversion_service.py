"""The conversion of the stored photos to WebP: what a pass converts, leaves, deletes later, and how it is requested."""

import uuid
from datetime import timedelta

import jasil.providers as platform_providers
import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa
from jasil.backends.storage_local import LocalStorage
from jasil.events import new_event
from jasil.jobs import ContinueJob
from jasil.jobs.registry import JobHandlerRegistry

import core.file_uploads as core_file_uploads
import modules.activities.activity_media.constants as media_constants
import modules.activities.activity_media.crud as media_crud
import modules.activities.activity_media.events as media_events
import modules.activities.activity_media.models as media_models
import modules.activities.activity_media.scheduled_jobs as media_jobs
import modules.activities.activity_media.service as media_service
import modules.activities.activity_media.subscriber_registry as media_subscriber_registry
import modules.activities.activity_media.subscribers as media_subscribers
import modules.activities.activity_media.webp_conversion_service as conversion
import modules.server_settings.events as server_settings_events
from tests._factories.activities import make_activity, make_stored_media
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user
from tests._helpers import images
from tests._helpers.clock import memory_state, platform_clock

_AREA = media_constants.MEDIA_STORAGE_AREA
_LONG = 3600.0
_HOUR = timedelta(hours=1)


class RefusingStorage(LocalStorage):
    """Local storage that refuses to read some keys, as a bucket policy does, or is out of reach for them."""

    def __init__(self, *args, refused: set[str], transient: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.refused = refused
        self._transient = transient

    def get(self, area: str, key: str):
        if key in self.refused:
            raise platform_providers.StorageBackendUnavailableError("refused", transient=self._transient)
        return super().get(area, key)


class DeletingStorage(LocalStorage):
    """Local storage whose save runs a callable first, as a request that deletes the photo meanwhile would."""

    def __init__(self, *args, before_save, **kwargs):
        super().__init__(*args, **kwargs)
        self._before_save = before_save

    def save(self, area: str, key: str, data: bytes, *args, **kwargs):
        self._before_save()
        return super().save(area, key, data, *args, **kwargs)


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def activity(db):
    return make_activity(db, make_user(db).id)


@pytest.fixture
def photo(db, activity):
    """A stored JPEG, from before the switch."""
    return make_stored_media(db, activity, images.jpeg_with_exif(), "a.jpg")


@pytest.fixture
def enabled(db, photo):
    """The switch on, with one JPEG already stored."""
    edit_server_settings(db, activity_photos_webp_enabled=True)
    db.commit()


@pytest.fixture
def requests() -> list:
    """The conversion requests the bus delivers during the test."""
    events: list = []
    platform_runtime.get_active_platform().events.subscribe(media_events.WEBP_CONVERSION_REQUESTED, events.append)
    return events


def _run(storage, *, state=None, time_budget: float = _LONG) -> bool:
    return conversion.run_pass(storage, state or memory_state(), platform_clock(), time_budget)


def _stored(db, media_id: uuid.UUID) -> media_models.ActivityMedia:
    db.expire_all()
    row = db.get(media_models.ActivityMedia, media_id)
    assert row is not None
    return row


def _plain(tmp_path, cls, **kwargs):
    return cls(str(tmp_path / "plain"), clock=platform_clock(), plain_areas=frozenset({_AREA}), **kwargs)


def _requested(event_id: str = "request"):
    return new_event(media_events.WEBP_CONVERSION_REQUESTED, {}, source="test", event_id=event_id)


class TestRunPass:
    def test_a_photo_is_replaced_by_a_webp_copy_under_the_same_id_and_hash(self, db, activity, photo, storage):
        assert _run(storage) is False

        row = _stored(db, photo.id)
        assert row.media_path.startswith(f"{activity.id}_") and row.media_path.endswith(".webp")
        assert row.content_hash == photo.content_hash
        converted = storage.get(_AREA, row.media_path)
        assert core_file_uploads.sniff_image_type(converted) == "image/webp"
        assert not images.has_metadata(converted)

    def test_the_size_of_the_copy_is_recorded_also_past_the_accounts_quota(self, db, activity, photo, storage):
        edit_server_settings(db, media_quota_bytes=1)
        db.commit()

        assert _run(storage) is False

        row = _stored(db, photo.id)
        assert row.media_path.endswith(".webp")
        assert row.size_bytes == len(storage.get(_AREA, row.media_path))

    def test_a_photo_already_webp_is_left_alone(self, db, activity, storage):
        photo = make_stored_media(db, activity, images.webp_with_exif(), "a.webp")

        _run(storage)

        assert _stored(db, photo.id).media_path == photo.media_path

    def test_importing_the_original_again_after_the_conversion_adds_nothing(self, db, activity, photo, storage):
        _run(storage)

        again = media_service.store_activity_media_bytes(activity.id, "a.jpg", images.jpeg_with_exif(), storage, db)

        assert again.id == photo.id

    def test_the_old_blob_stays_an_hour_for_its_readers_and_is_then_deleted(self, db, photo, storage):
        _run(storage)
        platform_clock().advance(_HOUR.total_seconds() - 1)
        _run(storage)
        assert storage.exists(_AREA, photo.media_path)

        platform_clock().advance(1)
        _run(storage)

        assert not storage.exists(_AREA, photo.media_path)
        assert db.scalar(sa.select(sa.func.count()).select_from(media_models.ActivityMediaReplacedBlob)) == 0
        assert storage.exists(_AREA, _stored(db, photo.id).media_path)

    def test_the_daily_sweep_leaves_a_replaced_blob_to_the_conversion(self, db, photo, storage):
        _run(storage)

        assert media_crud.get_existing_media_paths([photo.media_path, "gone.jpg"], db) == {photo.media_path}

    def test_a_photo_too_large_for_webp_is_marked_and_keeps_its_format(self, db, activity, storage):
        photo = make_stored_media(db, activity, images.png_with_text((16384, 1), mode="RGB"), "a.png")

        _run(storage)

        row = _stored(db, photo.id)
        assert (row.media_path, row.webp_unsupported) == (photo.media_path, True)
        assert media_crud.has_media_due_for_webp(db) is False
        assert storage.exists(_AREA, photo.media_path)

    def test_a_blob_that_is_not_an_image_is_marked_and_kept(self, db, photo, storage):
        storage.save(_AREA, photo.media_path, b"not an image")

        _run(storage)

        assert _stored(db, photo.id).webp_unsupported is True
        assert storage.get(_AREA, photo.media_path) == b"not an image"

    def test_a_missing_blob_is_not_marked_so_a_storage_that_comes_back_is_converted(self, db, photo, storage):
        data = storage.get(_AREA, photo.media_path)
        storage.delete(_AREA, photo.media_path)

        assert _run(storage) is False
        row = _stored(db, photo.id)
        assert (row.media_path, row.webp_unsupported) == (photo.media_path, False)

        storage.save(_AREA, photo.media_path, data)
        _run(storage)
        assert _stored(db, photo.id).media_path.endswith(".webp")

    def test_a_spent_budget_stops_after_one_photo_and_asks_for_another_pass(self, db, activity, photo, storage):
        make_stored_media(db, activity, images.png_with_text(), "b.png")

        assert _run(storage, time_budget=0) is True

        assert len(media_crud.list_media_due_for_webp(None, 10, db)) == 1

    def test_pages_are_walked_to_the_end(self, db, activity, photo, storage, monkeypatch):
        monkeypatch.setattr(conversion, "_BATCH_SIZE", 1)
        make_stored_media(db, activity, images.png_with_text(), "b.png")

        assert _run(storage) is False

        assert media_crud.has_media_due_for_webp(db) is False


class TestStorageFailures:
    def test_a_photo_the_storage_refuses_does_not_stop_the_others(self, db, activity, tmp_path):
        storage = _plain(tmp_path, RefusingStorage, refused=set())
        photos = [
            media_service.store_activity_media_bytes(activity.id, "a.png", data, storage, db)
            for data in (images.png_with_text((8, 8)), images.png_with_text((9, 9)))
        ]
        storage.refused.add(photos[0].media_path)

        assert _run(storage) is False

        [due] = media_crud.list_media_due_for_webp(None, 10, db)
        assert due.id == photos[0].id

    def test_a_pass_in_which_every_photo_failed_asks_for_no_other_pass(self, db, activity, tmp_path):
        storage = _plain(tmp_path, RefusingStorage, refused=set())
        photo = media_service.store_activity_media_bytes(activity.id, "a.png", images.png_with_text(), storage, db)
        storage.refused.add(photo.media_path)

        assert _run(storage, time_budget=0) is False

    def test_a_storage_out_of_reach_stops_the_pass_and_leaves_the_photo_due(self, db, activity, tmp_path):
        storage = _plain(tmp_path, RefusingStorage, refused=set(), transient=True)
        photo = media_service.store_activity_media_bytes(activity.id, "a.png", images.png_with_text(), storage, db)
        storage.refused.add(photo.media_path)

        with pytest.raises(platform_providers.StorageBackendUnavailableError):
            _run(storage)

        assert media_crud.has_media_due_for_webp(db) is True

    def test_a_photo_deleted_while_it_is_converted_leaves_no_blob(self, db, activity, tmp_path):
        plain = _plain(tmp_path, LocalStorage)
        photo = media_service.store_activity_media_bytes(activity.id, "a.png", images.png_with_text(), plain, db)

        def delete_photo() -> None:
            media_crud.delete_activity_media(photo.id, db)
            db.commit()

        _run(_plain(tmp_path, DeletingStorage, before_save=delete_photo))

        assert list(plain.list_keys(_AREA, f"{activity.id}_")) == [photo.media_path]


class TestRequest:
    def test_the_hourly_job_requests_a_pass_while_a_photo_is_due(self, enabled, requests):
        media_jobs.request_webp_conversion()

        assert len(requests) == 1

    def test_nothing_is_requested_while_the_switch_is_off(self, db, photo, requests):
        db.commit()

        media_jobs.request_webp_conversion()

        assert requests == []

    def test_nothing_is_requested_until_a_replaced_blob_has_aged(self, enabled, storage, requests):
        _run(storage)
        media_jobs.request_webp_conversion()
        assert requests == []

        platform_clock().advance(_HOUR.total_seconds())
        media_jobs.request_webp_conversion()

        assert len(requests) == 1

    def test_nothing_is_requested_while_passes_are_under_way_until_they_stop(self, db, activity, enabled, requests):
        make_stored_media(db, activity, images.png_with_text((16384, 1), mode="RGB"), "b.png")
        platform = platform_runtime.get_active_platform()
        make_media = images.png_with_text((9, 9))
        edit_server_settings(db, activity_photos_webp_enabled=False)
        make_stored_media(db, activity, make_media, "c.png")
        edit_server_settings(db, activity_photos_webp_enabled=True)
        db.commit()
        assert _run(platform.storage, state=platform.state, time_budget=0) is True

        media_jobs.request_webp_conversion()
        assert requests == []

        platform_clock().advance(_HOUR.total_seconds())
        media_jobs.request_webp_conversion()
        assert len(requests) == 1

    def test_a_state_out_of_reach_stops_neither_the_request_nor_the_pass(self, db, enabled, photo, storage, requests):
        class DownState:
            def get(self, *args, **kwargs):
                raise platform_providers.StateBackendUnavailableError("state down")

            set = delete = get

        conversion.request_conversion(platform_clock().now(), DownState(), db)
        assert len(requests) == 1

        _run(storage, state=DownState())
        assert _stored(db, photo.id).media_path.endswith(".webp")


class TestSubscribers:
    @pytest.fixture
    def budgets(self, monkeypatch):
        """Spend each pass's budget on its first photo."""
        monkeypatch.setattr("core.config.durable_pass_seconds", lambda: 0.0)

    @pytest.fixture
    def three_photos(self, db, activity, photo):
        for size in ((9, 9), (10, 10)):
            make_stored_media(db, activity, images.png_with_text(size), "b.png")
        edit_server_settings(db, activity_photos_webp_enabled=True)
        db.commit()

    def test_switching_it_on_converts_every_stored_photo_in_process(self, db, three_photos, budgets):
        events = platform_runtime.get_active_platform().events
        media_subscriber_registry.register_bus_subscribers(events)
        media_subscriber_registry.register_enrichment_bus_subscribers(events)

        events.publish(new_event(server_settings_events.ACTIVITY_PHOTOS_WEBP_ENABLED, {}, source="test"))

        assert media_crud.has_media_due_for_webp(db) is False

    def test_the_durable_handler_continues_its_job_until_no_photo_is_left(self, db, three_photos, budgets):
        registry = JobHandlerRegistry()
        media_subscriber_registry.register_durable_handlers(registry)
        handler = registry.get("activity_media.webp_conversion")

        for _ in range(3):
            with pytest.raises(ContinueJob):
                handler(_requested())
        handler(_requested())

        assert media_crud.has_media_due_for_webp(db) is False

    def test_a_storage_outage_reaches_the_durable_runner_but_not_the_bus(self, enabled, monkeypatch):
        def down(*args, **kwargs):
            raise platform_providers.StorageBackendUnavailableError("down")

        monkeypatch.setattr(conversion, "run_pass", down)

        with pytest.raises(platform_providers.StorageBackendUnavailableError):
            media_subscribers.convert_photos_for_event(_requested())
        media_subscribers.on_webp_conversion_requested(_requested())
