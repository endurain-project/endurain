"""The startup data migration that gives the activities' escaped text its characters back."""

import pytest
import sqlalchemy as sa

import core.pagination as core_pagination
import migrations.activity_text as activity_text
import migrations.models as migrations_models
import migrations.utils as migrations_utils
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.models as activity_models
from tests._factories.activities import make_activity
from tests._factories.users import make_user


@pytest.fixture(autouse=True)
def pending(db) -> None:
    """Set the migration pending, as on a database that stored escaped text before it."""
    db.get(migrations_models.Migration, activity_text.MIGRATION_ID).executed = False
    db.commit()


def _store(db, user_id, description: str | None, private_notes: str | None = None):
    activity = make_activity(db, user_id)
    db.execute(
        sa.update(activity_models.Activity)
        .where(activity_models.Activity.id == activity.id)
        .values(description=description, private_notes=private_notes)
    )
    db.commit()
    return activity.id


def _read(db, activity_id) -> tuple[str | None, str | None, int]:
    db.expire_all()
    row = db.get(activity_models.Activity, activity_id)
    return row.description, row.private_notes, row.version


def test_escaped_text_gets_its_characters_back_and_a_new_version(db):
    user = make_user(db)
    activity_id = _store(db, user.id, "&gt; warm-up -&gt; 5&nbsp;km", "R&amp;D, HR &lt; 150")
    version = _read(db, activity_id)[2]

    activity_text.rewrite_escaped_activity_text(db)

    assert _read(db, activity_id) == ("> warm-up -> 5\u00a0km", "R&D, HR < 150", version + 1)
    assert db.get(migrations_models.Migration, activity_text.MIGRATION_ID).executed


def test_text_that_would_read_as_markup_and_text_without_escapes_are_left_alone(db):
    user = make_user(db)
    kept = [_store(db, user.id, text) for text in ("&amp;lt;b", "plain & simple", None)]
    before = [_read(db, activity_id) for activity_id in kept]

    activity_text.rewrite_escaped_activity_text(db)

    assert [_read(db, activity_id) for activity_id in kept] == before


@pytest.mark.parametrize(
    "text",
    [
        "R&amp;D <zone2 today, a long note",
        '<a href="http://x.y">z</a> ' * 89 + "&gt; tail",
        "<pre>\n\nx &gt; y</pre>",
    ],
    ids=["never sanitized", "longer once cleaned", "restructured by the cleaner"],
)
def test_text_that_cleaning_would_change_beyond_its_escapes_is_left_alone(db, text):
    user = make_user(db)
    activity_id = _store(db, user.id, text, "a -&gt; b")
    version = _read(db, activity_id)[2]

    activity_text.rewrite_escaped_activity_text(db)

    assert _read(db, activity_id) == (text, "a -> b", version + 1)


def test_a_text_edited_since_it_was_read_is_kept_and_the_other_is_rewritten(db):
    user = make_user(db)
    activity_id = _store(db, user.id, "edited", "a -&gt; b")

    assert activity_crud.rewrite_text(activity_id, {"description": ("&gt; old", "> old")}, db) is False
    assert activity_crud.rewrite_text(
        activity_id, {"description": ("&gt; old", "> old"), "private_notes": ("a -&gt; b", "a -> b")}, db
    )

    assert _read(db, activity_id)[:2] == ("edited", "a -> b")


def test_every_page_is_rewritten_and_a_second_run_changes_nothing(db, monkeypatch):
    monkeypatch.setattr(core_pagination, "DEFAULT_MAINTENANCE_BATCH_SIZE", 2)
    user = make_user(db)
    ids = [_store(db, user.id, f"{number} &gt; 0") for number in range(5)]

    activity_text.rewrite_escaped_activity_text(db)
    first = [_read(db, activity_id) for activity_id in ids]
    activity_text.rewrite_escaped_activity_text(db)

    assert [text for text, _, _ in first] == [f"{number} > 0" for number in range(5)]
    assert [_read(db, activity_id) for activity_id in ids] == first


def test_startup_runs_it():
    assert migrations_utils._SYNC_MIGRATIONS[27] is activity_text.rewrite_escaped_activity_text
