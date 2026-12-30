"""The startup data migration that stores the login photo kept as ``login.png`` as the square WebP an upload stores."""

import io

import jasil.runtime as jasil_runtime
import pytest
from PIL import Image

import migrations.login_photo_webp as login_photo_webp
import migrations.models as migrations_models
import migrations.utils as migrations_utils
import modules.server_settings.audit_actions as server_settings_audit_actions
import modules.server_settings.constants as server_settings_constants
import modules.server_settings.crud as server_settings_crud
from tests._factories.users import audit_rows_of
from tests._helpers import images

_AREA = server_settings_constants.LOGIN_PHOTO_STORAGE_AREA
_KEY = server_settings_constants.LOGIN_PHOTO_STORAGE_KEY
_FORMER_KEY = "login.png"
_SIDE = server_settings_constants.LOGIN_PHOTO_SIZE


@pytest.fixture(autouse=True)
def pending(db) -> None:
    """Set the migration pending, as on a database whose login photo was set before it."""
    db.get(migrations_models.Migration, login_photo_webp.MIGRATION_ID).executed = False
    server_settings_crud.set_login_photo(True, db)
    db.commit()


def _storage():
    return jasil_runtime.get_active_platform().storage


def _store_former(data: bytes) -> None:
    _storage().save(_AREA, _FORMER_KEY, data, "image/png")


def _format_and_size(data: bytes) -> tuple[str | None, tuple[int, int]]:
    with Image.open(io.BytesIO(data)) as image:
        return image.format, image.size


def _executed(db) -> bool:
    return db.get(migrations_models.Migration, login_photo_webp.MIGRATION_ID).executed


def _photo_set(db) -> bool:
    db.expire_all()
    stored = server_settings_crud.get_server_settings(db)
    assert stored is not None
    return stored.login_photo_set


def test_the_former_photo_becomes_the_square_webp_and_the_former_blob_is_deleted(db):
    _store_former(images.png_with_text((_SIDE * 2, _SIDE + 80), mode="RGB"))

    login_photo_webp.convert_login_photo_to_webp(db)

    stored = _storage().get(_AREA, _KEY)
    assert stored is not None
    assert _format_and_size(stored) == ("WEBP", (_SIDE, _SIDE))
    assert not images.has_metadata(stored)
    assert _storage().get(_AREA, _FORMER_KEY) is None
    assert _photo_set(db)
    assert _executed(db)


def test_a_former_photo_smaller_than_the_photo_size_keeps_its_own_size(db):
    _store_former(images.png_with_text((600, 400), mode="RGB"))

    login_photo_webp.convert_login_photo_to_webp(db)

    stored = _storage().get(_AREA, _KEY)
    assert stored is not None
    assert _format_and_size(stored) == ("WEBP", (400, 400))


def test_without_a_former_photo_nothing_is_stored_and_the_migration_is_executed(db):
    login_photo_webp.convert_login_photo_to_webp(db)

    assert _storage().get(_AREA, _KEY) is None
    assert _executed(db)


def test_a_former_photo_that_cannot_be_read_is_removed_so_the_default_photo_shows(db):
    _store_former(b"not an image at all")

    login_photo_webp.convert_login_photo_to_webp(db)

    assert not _photo_set(db)
    assert _storage().get(_AREA, _FORMER_KEY) is None
    assert _storage().get(_AREA, _KEY) is None
    assert len(audit_rows_of(db, server_settings_audit_actions.LOGIN_PHOTO_DELETE.id)) == 1
    assert _executed(db)


async def test_startup_runs_it_while_it_is_pending(db):
    _store_former(images.png_with_text((_SIDE, _SIDE), mode="RGB"))

    await migrations_utils.check_migrations_not_executed(db)

    assert _storage().get(_AREA, _KEY) is not None
    assert _storage().get(_AREA, _FORMER_KEY) is None
    assert _executed(db)
