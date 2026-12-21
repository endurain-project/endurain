"""The likes and comments a user left, in the profile export; an import skips them."""

import io
import json
import zipfile

import pytest
from sqlalchemy import func, select

import modules.activities.activity_social.integration_service as activity_social_integration
import modules.activities.activity_social.models as activity_social_models
import modules.users.users_profile.import_service as import_service
from tests._factories.activities import make_activity, make_comment, make_like
from tests._factories.profile import RELEASE_ENTRY, archive_of, export_archive, profile_archive


@pytest.fixture
def storage(_publish_local_platform):
    return _publish_local_platform.storage


@pytest.fixture
def given(committed_sessions, people, make_owned_activity):
    """The stranger comments and likes on the owner's activity and on one of the follower's; others do as well."""
    owner_activity = make_owned_activity()
    with committed_sessions() as db:
        follower_activity = make_activity(db, people.follower.id)
        mine = make_comment(db, owner_activity, people.stranger.id, "On the owner's")
        also_mine = make_comment(db, follower_activity, people.stranger.id, "On the follower's")
        own = make_comment(db, follower_activity, people.follower.id, "Own activity")
        liked = make_like(db, owner_activity, people.stranger.id)
        also_liked = make_like(db, follower_activity, people.stranger.id)
        others_like = make_like(db, owner_activity, people.follower.id)
        db.commit()
    return {
        "comments": [mine, also_mine],
        "likes": [liked, also_liked],
        "others": [own.id, others_like.id],
        "activities": (owner_activity, follower_activity),
    }


class TestSections:
    def test_both_are_export_only(self):
        comments = activity_social_integration.profile_comments_section()
        likes = activity_social_integration.profile_likes_section()

        assert (comments.key, comments.restore) == ("activity_comments", None)
        assert (likes.key, likes.restore) == ("activity_likes", None)

    def test_the_export_lists_the_comments_the_user_wrote_anywhere_and_no_one_elses(
        self, committed_sessions, people, given
    ):
        with committed_sessions() as db:
            exported = activity_social_integration.profile_comments_section().export(people.stranger.id, db)

        assert {record.id for record in exported} == {comment.id for comment in given["comments"]}
        assert {record.activity_id for record in exported} == {activity.id for activity in given["activities"]}
        assert {record.body for record in exported} == {"On the owner's", "On the follower's"}

    def test_the_export_lists_the_likes_the_user_gave_anywhere_and_no_one_elses(
        self, committed_sessions, people, given
    ):
        with committed_sessions() as db:
            exported = activity_social_integration.profile_likes_section().export(people.stranger.id, db)

        assert {record.id for record in exported} == {like.id for like in given["likes"]}
        assert {record.activity_id for record in exported} == {activity.id for activity in given["activities"]}

    def test_a_user_who_left_none_exports_none(self, committed_sessions, people, given):
        with committed_sessions() as db:
            assert activity_social_integration.profile_comments_section().export(people.blocked.id, db) == []
            assert activity_social_integration.profile_likes_section().export(people.blocked.id, db) == []


class TestArchive:
    def test_the_archive_holds_what_the_user_left_and_counts_it(self, committed_sessions, storage, people, given):
        with committed_sessions() as db:
            archive = export_archive(people.stranger.id, storage, db)

        with zipfile.ZipFile(io.BytesIO(archive)) as zipf:
            comments = json.loads(zipf.read("data/activity_comments.json"))
            likes = json.loads(zipf.read("data/activity_likes.json"))
            counts = json.loads(zipf.read("counts.json"))[0]
        assert {row["id"] for row in comments} == {str(comment.id) for comment in given["comments"]}
        assert {row["id"] for row in likes} == {str(like.id) for like in given["likes"]}
        assert set(comments[0]) == {"id", "activity_id", "user_id", "body", "created_at"}
        assert set(likes[0]) == {"id", "activity_id", "user_id", "created_at"}
        assert (counts["activity_comments"], counts["activity_likes"]) == (2, 2)

    def test_importing_the_archive_creates_no_like_or_comment_and_does_not_fail(
        self, committed_sessions, storage, people, given
    ):
        with committed_sessions() as db:
            archive = export_archive(people.stranger.id, storage, db)
        entries = {"data/user.json": [{"username": people.stranger.username, "email": people.stranger.email}]}
        with zipfile.ZipFile(io.BytesIO(archive)) as zipf:
            entries.update(
                {
                    name: json.loads(zipf.read(name))
                    for name in ("data/activity_comments.json", "data/activity_likes.json")
                }
            )
        with committed_sessions() as db:
            before = _stored(db)

        with committed_sessions() as db:
            counts = import_service.ImportService(
                people.stranger.id, storage, db, import_service.ImportPerformanceConfig(max_memory_mb=1_000_000)
            ).import_from_zip_data(archive_of({**RELEASE_ENTRY, **entries}))
            db.commit()

        with committed_sessions() as db:
            assert _stored(db) == before
        assert "activity_comments" not in counts
        assert "activity_likes" not in counts

    def test_an_archive_without_the_entries_still_imports(self, committed_sessions, storage, people):
        archive = profile_archive(people.stranger, user_goals=[])

        with committed_sessions() as db:
            import_service.ImportService(
                people.stranger.id, storage, db, import_service.ImportPerformanceConfig(max_memory_mb=1_000_000)
            ).import_from_zip_data(archive)


def _stored(db) -> tuple[int, int]:
    return (
        db.scalar(select(func.count()).select_from(activity_social_models.ActivityComment)),
        db.scalar(select(func.count()).select_from(activity_social_models.ActivityLike)),
    )
