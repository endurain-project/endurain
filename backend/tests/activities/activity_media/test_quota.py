"""The media quota of an account: what counts towards it, when a photo is refused, and what is never refused."""

import jasil.runtime as platform_runtime
import pytest
from sqlalchemy import select, update

import core.config as core_config
import core.exceptions as core_exceptions
import modules.activities.activity_media.constants as media_constants
import modules.activities.activity_media.models as media_models
import modules.activities.activity_media.service as media_service
import modules.users.users.models as users_models
from tests._factories.activities import make_activity, make_stored_media
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import limit_account, make_user
from tests._helpers import images

_AREA = media_constants.MEDIA_STORAGE_AREA


@pytest.fixture
def storage():
    return platform_runtime.get_active_platform().storage


@pytest.fixture
def owner(db):
    return make_user(db)


@pytest.fixture
def activity(db, owner):
    return make_activity(db, owner.id)


def _set_quota(db, user, quota: int | None) -> None:
    db.execute(update(users_models.Users).where(users_models.Users.id == user.id).values(media_quota_bytes=quota))
    db.commit()


def _store(db, activity, storage, data: bytes, name: str = "a.png"):
    return media_service.store_activity_media_bytes(activity.id, name, data, storage, db)


class TestUse:
    @pytest.mark.parametrize("webp", [False, True])
    def test_a_photo_counts_with_the_bytes_stored_not_the_bytes_received(self, db, owner, activity, storage, webp):
        edit_server_settings(db, activity_photos_webp_enabled=webp)

        record = _store(db, activity, storage, images.jpeg_with_exif(), "a.jpg")

        assert media_service.get_used_bytes(owner.id, db) == len(storage.get(_AREA, record.media_path))

    def test_the_photos_of_all_the_accounts_activities_count_and_no_others(self, db, owner, activity, storage):
        first = _store(db, activity, storage, images.png_with_text())
        second = _store(db, make_activity(db, owner.id), storage, images.png_with_text())
        _store(db, make_activity(db, make_user(db).id), storage, images.png_with_text())

        assert media_service.get_used_bytes(owner.id, db) == sum(
            len(storage.get(_AREA, record.media_path)) for record in (first, second)
        )

    def test_a_photo_whose_size_is_not_known_counts_as_nothing(self, db, owner, activity, storage):
        _store(db, activity, storage, images.png_with_text())
        db.execute(update(media_models.ActivityMedia).values(size_bytes=None))

        assert media_service.get_used_bytes(owner.id, db) == 0

    def test_a_deleted_photo_no_longer_counts(self, db, owner, activity, storage):
        record = _store(db, activity, storage, images.png_with_text())

        media_service.delete_activity_media(activity.id, record.id, owner.id, storage, db)

        assert media_service.get_used_bytes(owner.id, db) == 0


class TestQuota:
    def test_a_photo_is_refused_once_the_quota_is_reached_and_leaves_no_row_and_no_file(
        self, db, owner, activity, storage
    ):
        first = _store(db, activity, storage, images.png_with_text())
        _set_quota(db, owner, media_service.get_used_bytes(owner.id, db))

        with pytest.raises(core_exceptions.QuotaExceededError):
            _store(db, activity, storage, images.jpeg_with_exif(), "b.jpg")

        assert list(storage.list_keys(_AREA, f"{activity.id}_")) == [first.media_path]
        assert db.scalars(select(media_models.ActivityMedia.id)).all() == [first.id]

    def test_the_photo_that_passes_the_quota_is_stored(self, db, owner, activity, storage):
        _set_quota(db, owner, 1)

        _store(db, activity, storage, images.png_with_text())

        assert media_service.get_used_bytes(owner.id, db) > 1

    def test_a_photo_already_stored_is_answered_past_the_quota(self, db, owner, activity, storage):
        first = _store(db, activity, storage, images.png_with_text())
        _set_quota(db, owner, 1)

        assert _store(db, activity, storage, images.png_with_text()).id == first.id

    def test_zero_lifts_the_server_default(self, db, owner, activity, storage):
        edit_server_settings(db, media_quota_bytes=1)
        _store(db, activity, storage, images.png_with_text())
        _set_quota(db, owner, 0)

        _store(db, activity, storage, images.jpeg_with_exif(), "b.jpg")

    def test_the_quota_of_the_owner_applies_to_a_server_side_import(self, db, owner, activity, storage):
        edit_server_settings(db, media_quota_bytes=1)
        make_stored_media(db, activity, images.png_with_text(), "a.png")

        with pytest.raises(core_exceptions.QuotaExceededError):
            _store(db, activity, storage, images.jpeg_with_exif(), "b.jpg")


class TestOverHttp:
    def test_an_upload_past_the_quota_is_a_409_and_the_limits_report_the_use(
        self, sign_in, people, make_owned_activity, committed_sessions
    ):
        me, activity = sign_in(people.owner).client, make_owned_activity()
        url = f"{core_config.ROOT_PATH}/activities/{activity.id}/media"
        limit_account(committed_sessions, people.owner.id, media_quota_bytes=1)
        assert me.post(url, files={"file": ("a.png", images.png_with_text(), "image/png")}).status_code == 201

        response = me.post(url, files={"file": ("b.jpg", images.jpeg_with_exif(), "image/jpeg")})

        assert response.status_code == 409
        assert response.json()["type"] == "urn:endurain:error:quota-exceeded"
        assert me.get(url).json()["total"] == 1
        limits = me.get(f"{core_config.ROOT_PATH}/profile/limits").json()
        assert (limits["media_quota_bytes"], limits["media_used_bytes"] > 1) == (1, True)
