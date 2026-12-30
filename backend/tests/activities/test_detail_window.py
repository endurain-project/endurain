"""How far back an account's activity detail is served: streams, laps, sets, files and the detail read."""

from datetime import UTC, datetime, time, timedelta

import jasil.runtime as platform_runtime
import pytest
from jasil.audit.models import AuditLog
from sqlalchemy import select

import core.config as core_config
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_climbs.service as climbs_service
import modules.activities.activity_detail.service as detail_service
import modules.activities.activity_laps.integration_service as laps_integration
import modules.activities.activity_laps.service as laps_service
import modules.activities.activity_lengths.service as lengths_service
import modules.activities.activity_media.service as media_service
import modules.activities.activity_sets.service as sets_service
import modules.activities.activity_streams.integration_service as streams_integration
import modules.activities.activity_streams.service as streams_service
import modules.activities.activity_workout_steps.service as steps_service
from tests._factories.activities import (
    make_activity,
    make_climbs,
    make_laps,
    make_lengths,
    make_multisport,
    make_samples,
    make_sets,
    make_workout_steps,
)
from tests._factories.followers import make_follow
from tests._factories.ingestion import retain_file
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import make_user
from tests._helpers import images

_URL = f"{core_config.ROOT_PATH}/activities"
_Visibility = activity_constants.ActivityVisibility
_DAYS = 30
_LOCKED = "urn:endurain:error:activity-detail-locked"
#: How a page of each collection is read: by a signed-in viewer and by an anonymous one.
_COLLECTIONS = {
    "laps": (laps_service.list_activity_laps, laps_service.list_public_activity_laps),
    "lengths": (lengths_service.list_activity_lengths, lengths_service.list_public_activity_lengths),
    "sets": (sets_service.list_activity_sets, sets_service.list_public_activity_sets),
    "climbs": (climbs_service.list_activity_climbs, climbs_service.list_public_activity_climbs),
    "workout_steps": (steps_service.list_activity_workout_steps, steps_service.list_public_activity_workout_steps),
}
_CHANNELS = {
    "latitude": [38.7, 38.7001, 38.7002],
    "longitude": [-9.1, -9.1001, -9.1002],
    "heart_rate": [140.0, 141.0, 142.0],
    "power": [200.0, 210.0, 220.0],
}


def _days_ago(days: int, at: time = time(12)) -> datetime:
    """A moment of the UTC day the given number of days before today."""
    return datetime.combine(datetime.now(UTC).date() - timedelta(days=days), at, tzinfo=UTC)


def _recorded(db, owner, start, **fields):
    """A public activity with samples, a lap, a length, a set, a climb and a step that started at a moment."""
    activity = make_activity(
        db,
        owner.id,
        **{"visibility": _Visibility.PUBLIC, "start_time": start, "end_time": start + timedelta(hours=1), **fields},
    )
    make_samples(db, activity, [0, 1000, 2000], **_CHANNELS)
    make_laps(db, activity, [{"start_time": start}])
    make_lengths(db, activity, [{"number": 1}])
    make_sets(db, activity, [{"start_time": start.isoformat(), "duration": 30.0, "set_type": "active"}])
    make_climbs(db, activity, [{"start_time": start}])
    make_workout_steps(db, activity, [{"message_index": 0}])
    return activity


def _children(detail):
    """The collections of a detail read that follow the window."""
    return detail.laps, detail.lengths, detail.sets, detail.climbs, detail.workout_steps


@pytest.fixture
def owner(db):
    return make_user(db, activity_detail_days=_DAYS)


@pytest.fixture
def follower(db, owner):
    user = make_user(db)
    make_follow(db, user.id, owner.id, accepted=True)
    return user


@pytest.fixture
def read(db, owner, follower):
    """Read an activity's streams and detail as one viewer."""
    edit_server_settings(db, public_shareable_links=True)

    def run(viewer, activity):
        if viewer == "public":
            return (
                streams_service.get_public_activity_streams(activity.id, db),
                detail_service.get_public_activity_detail(activity.id, db),
            )
        user = {"owner": owner, "follower": follower}[viewer]
        return (
            streams_service.get_activity_streams(activity.id, user.id, db),
            detail_service.get_activity_detail(activity.id, user.id, db),
        )

    return run


@pytest.mark.parametrize("viewer", ["owner", "follower", "public"])
@pytest.mark.parametrize("hide_start_time", [False, True])
class TestEveryViewer:
    def test_an_activity_inside_the_window_is_served_whole(self, db, owner, read, viewer, hide_start_time):
        # The first moment of the last day served.
        activity = _recorded(db, owner, _days_ago(_DAYS, time.min), hide_start_time=hide_start_time)

        streams, detail = read(viewer, activity)

        assert (streams.detail_locked, detail.detail_locked) == (False, False)
        assert streams.offsets_ms == [0, 1000, 2000]
        assert streams.heart_rate == _CHANNELS["heart_rate"]
        assert [(page.total, page.detail_locked) for page in _children(detail)] == [(1, False)] * 5

    def test_an_older_activity_keeps_its_totals_but_no_samples_laps_sets_or_steps(
        self, db, owner, read, viewer, hide_start_time
    ):
        # The last moment of the first day not served.
        activity = _recorded(db, owner, _days_ago(_DAYS + 1, time.max), hide_start_time=hide_start_time)

        streams, detail = read(viewer, activity)

        assert (streams.detail_locked, detail.detail_locked) == (True, True)
        assert streams.offsets_ms == []
        assert {value for name, value in streams if name not in {"detail_locked", "offsets_ms"}} == {None}
        assert detail.activity.distance == 10000
        assert [(page.items, page.total, page.next, page.detail_locked) for page in _children(detail)] == [
            ([], 0, None, True)
        ] * 5


class TestCollections:
    @pytest.fixture(params=_COLLECTIONS)
    def pages(self, db, owner, follower, request):
        """Read a page of one collection of an activity as each viewer, as its own routes do."""
        edit_server_settings(db, public_shareable_links=True)
        for_requester, public = _COLLECTIONS[request.param]

        def run(activity, **page):
            return [
                for_requester(activity.id, owner.id, db, **page),
                for_requester(activity.id, follower.id, db, **page),
                public(activity.id, db, **page),
            ]

        return run

    def test_the_rows_of_an_older_activity_are_left_out_for_every_viewer(self, db, owner, pages):
        locked = pages(_recorded(db, owner, _days_ago(_DAYS + 1)))
        served = pages(_recorded(db, owner, _days_ago(_DAYS)))

        assert [(page.items, page.total, page.detail_locked) for page in locked] == [([], 0, True)] * 3
        assert [(len(page.items), page.total, page.detail_locked) for page in served] == [(1, 1, False)] * 3

    def test_a_later_page_of_an_older_activity_is_left_out_too(self, db, owner, pages):
        locked = pages(_recorded(db, owner, _days_ago(_DAYS + 1)), page_number=2, num_records=1)

        assert [(page.items, page.next, page.detail_locked) for page in locked] == [([], None, True)] * 3

    def test_an_older_activity_without_rows_has_nothing_locked(self, db, owner, pages):
        start = _days_ago(_DAYS + 1)
        activity = make_activity(db, owner.id, visibility=_Visibility.PUBLIC, start_time=start, end_time=start)

        assert [(page.total, page.detail_locked) for page in pages(activity)] == [(0, False)] * 3

    def test_rows_the_owner_hides_are_not_revealed_as_locked(self, db, owner, pages):
        hidden = {"hide_laps": True, "hide_workout_sets_steps": True}

        own, *others = pages(_recorded(db, owner, _days_ago(_DAYS + 1), **hidden))

        assert own.detail_locked is True
        assert [(page.total, page.detail_locked) for page in others] == [(0, False)] * 2

    def test_the_viewers_own_window_changes_nothing(self, db, follower):
        generous = make_user(db)
        make_follow(db, follower.id, generous.id, accepted=True)
        follower.activity_detail_days = 1
        db.flush()

        page = laps_service.list_activity_laps(_recorded(db, generous, _days_ago(5000)).id, follower.id, db)

        assert (page.total, page.detail_locked) == (1, False)


class TestDays:
    @pytest.mark.parametrize(("viewer", "days"), [("owner", _DAYS), ("follower", None)])
    def test_only_the_owner_of_a_locked_activity_learns_the_number_of_days(self, db, owner, read, viewer, days):
        _, locked = read(viewer, _recorded(db, owner, _days_ago(_DAYS + 1)))
        _, served = read(viewer, _recorded(db, owner, _days_ago(1)))

        assert (locked.detail_days, served.detail_days) == (days, None)

    def test_the_public_detail_has_no_number_of_days_at_all(self, db, owner, read):
        _, detail = read("public", _recorded(db, owner, _days_ago(_DAYS + 1)))

        assert "detail_days" not in detail.model_dump()

    def test_nothing_is_locked_by_default(self, db):
        user = make_user(db)
        activity = _recorded(db, user, _days_ago(5000))

        assert streams_service.get_activity_streams(activity.id, user.id, db).detail_locked is False
        assert detail_service.get_activity_detail(activity.id, user.id, db).detail_locked is False

    def test_the_server_default_applies_and_zero_lifts_it_for_one_account(self, db):
        edit_server_settings(db, activity_detail_days=_DAYS)
        follows, lifted = make_user(db), make_user(db, activity_detail_days=0)

        locked = [
            activity_integration.get_locked_detail_days(_recorded(db, user, _days_ago(_DAYS + 1)).id, db)
            for user in (follows, lifted)
        ]

        assert locked == [_DAYS, None]

    def test_the_locked_ones_of_several_activities_follow_each_owners_days(self, db, owner):
        unlimited = make_user(db)
        old, recent = _recorded(db, owner, _days_ago(_DAYS + 5)), _recorded(db, owner, _days_ago(1))
        others = _recorded(db, unlimited, _days_ago(_DAYS + 5))

        locked = activity_integration.list_locked_activity_ids([old.id, recent.id, others.id], db)

        assert locked == {old.id}


class TestMultisport:
    def test_the_legs_open_and_close_with_their_multisport_activity(self, db, owner):
        # The race starts on the last day not served and its later legs start on the first day served.
        legs = [{"activity_type": activity_constants.ActivityType.RUN.stored, "distance": 1000, "minutes": 90}] * 2
        parent, (first, second) = make_multisport(db, owner.id, start=_days_ago(_DAYS + 1, time(23)), legs=legs)

        locked = {activity_integration.get_locked_detail_days(each.id, db) for each in (parent, first, second)}

        assert second.start_time.date() > parent.start_time.date()
        assert locked == {_DAYS}


class TestPhotos:
    @pytest.fixture
    def upload(self, db):
        """Upload a photo that says where and when it was taken, as the owner of an activity."""
        data = images.jpeg_taken(
            latitude=("N", (38.0, 42.0, 0.0)),
            longitude=("W", (9.0, 8.0, 0.0)),
            taken="2025:03:10 09:30:00",
            offset="+01:00",
        )
        storage = platform_runtime.get_active_platform().storage

        def run(activity):
            return media_service.store_activity_media(activity.id, activity.user_id, "a.jpg", lambda: data, storage, db)

        return run

    @pytest.fixture
    def seen(self, db, owner, follower, read):
        """The photo of an activity as each route gives it to each viewer."""

        def run(activity):
            pages = [
                media_service.list_activity_media(activity.id, owner.id, db),
                media_service.list_activity_media(activity.id, follower.id, db),
                media_service.list_public_activity_media(activity.id, db),
            ]
            details = [read(viewer, activity)[1].activity.media for viewer in ("owner", "follower", "public")]
            return [photo for photos in [*(page.items for page in pages), *details] for photo in photos]

        return run

    def test_a_photo_of_an_older_activity_is_served_without_its_position(self, db, owner, upload, seen):
        activity = _recorded(db, owner, _days_ago(_DAYS + 1, time.max))

        photos = [upload(activity), *seen(activity)]

        assert [(photo.latitude, photo.longitude) for photo in photos] == [(None, None)] * 7
        assert None not in {photo.taken_at for photo in photos}

    def test_a_photo_inside_the_window_keeps_its_position(self, db, owner, upload, seen):
        activity = _recorded(db, owner, _days_ago(_DAYS, time.min))

        photos = [upload(activity), *seen(activity)]

        assert len(photos) == 7
        assert None not in {value for photo in photos for value in (photo.latitude, photo.longitude)}

    def test_a_list_of_activities_leaves_out_the_position_of_the_older_one_only(self, db, owner, upload):
        old, recent = _recorded(db, owner, _days_ago(_DAYS + 1)), _recorded(db, owner, _days_ago(1))
        upload(old)
        upload(recent)

        listed = media_service.list_media_for_activities([old, recent], owner.id, db)

        assert listed[old.id][0].latitude is None
        assert listed[recent.id][0].latitude is not None

    def test_the_position_is_kept_and_served_again_once_the_limit_is_lifted(self, db, upload):
        edit_server_settings(db, activity_detail_days=_DAYS)
        user = make_user(db)
        activity = _recorded(db, user, _days_ago(_DAYS + 1))
        assert upload(activity).latitude is None

        edit_server_settings(db, activity_detail_days=0)

        [photo] = media_service.list_activity_media(activity.id, user.id, db).items
        assert None not in (photo.latitude, photo.longitude)


class TestCalculations:
    def test_what_is_computed_from_the_samples_still_reads_those_of_a_locked_activity(self, db, owner):
        activity = _recorded(db, owner, _days_ago(_DAYS + 1))
        assert activity_integration.get_locked_detail_days(activity.id, db) == _DAYS

        # The thumbnail's route, the training load's effort, and what thresholds are detected from.
        [route] = streams_integration.get_routes_for_activities([activity.id], db)[activity.id]
        assert len(route.points) == 3
        assert streams_integration.training_effort_of(activity, db) is not None
        assert activity.id in streams_integration.get_peaks([activity.id], db)
        assert streams_integration.get_samples(activity, db).heart_rate == _CHANNELS["heart_rate"]
        assert len(laps_integration.list_laps(activity.id, db)) == 1


class TestDownloads:
    @pytest.fixture
    def arrange(self, committed_sessions):
        def run(step):
            with committed_sessions() as db:
                result = step(db)
                db.commit()
            return result

        return run

    @pytest.fixture
    def author(self, arrange):
        return arrange(lambda db: make_user(db, activity_detail_days=_DAYS))

    @pytest.fixture
    def me(self, sign_in, author):
        return sign_in(author)

    @pytest.fixture
    def storage(self, _publish_local_platform):
        return _publish_local_platform.storage

    @staticmethod
    def _audited(committed_sessions):
        with committed_sessions() as db:
            rows = db.scalars(select(AuditLog).where(AuditLog.action_id == "activities.file.download"))
            return [(row.outcome, row.target_id, row.details) for row in rows]

    def test_a_locked_activitys_original_file_is_refused_and_audited(
        self, committed_sessions, arrange, me, author, storage
    ):
        activity = arrange(lambda db: _recorded(db, author, _days_ago(_DAYS + 1)))
        retain_file(author.id, activity.id, b"fit-bytes", storage)

        response = me.client.get(f"{_URL}/{activity.id}/file")
        detail = me.client.get(f"{_URL}/{activity.id}/detail").json()

        assert (response.status_code, response.json()["type"]) == (403, _LOCKED)
        assert (detail["detail_locked"], detail["detail_days"], detail["original_file_format"]) == (True, _DAYS, None)
        assert self._audited(committed_sessions) == [
            ("denied", str(activity.id), {"file_format": "fit", "generated": False})
        ]

    @pytest.mark.parametrize("export_format", ["gpx", "tcx"])
    def test_a_locked_activity_is_not_written_as_a_file(self, committed_sessions, arrange, me, author, export_format):
        activity = arrange(lambda db: _recorded(db, author, _days_ago(_DAYS + 1)))

        response = me.client.get(f"{_URL}/{activity.id}/export", params={"format": export_format})

        assert (response.status_code, response.json()["type"]) == (403, _LOCKED)
        assert self._audited(committed_sessions) == [
            ("denied", str(activity.id), {"file_format": export_format, "generated": True})
        ]

    def test_an_activity_inside_the_window_is_downloaded_both_ways(self, arrange, me, author, storage):
        activity = arrange(lambda db: _recorded(db, author, _days_ago(1)))
        retain_file(author.id, activity.id, b"fit-bytes", storage)

        assert me.client.get(f"{_URL}/{activity.id}/file").content == b"fit-bytes"
        assert me.client.get(f"{_URL}/{activity.id}/export", params={"format": "tcx"}).status_code == 200

    def test_a_file_shared_with_a_locked_activity_is_refused_for_the_other_one_too(
        self, committed_sessions, arrange, me, author, storage
    ):
        old, recent = arrange(
            lambda db: (_recorded(db, author, _days_ago(_DAYS + 1)), _recorded(db, author, _days_ago(1)))
        )
        file_id = retain_file(author.id, old.id, b"fit-bytes", storage)
        arrange(lambda db: activity_integration.set_file_id(recent.id, file_id, db))

        response = me.client.get(f"{_URL}/{recent.id}/file")
        detail = me.client.get(f"{_URL}/{recent.id}/detail").json()

        assert (response.status_code, response.json()["type"]) == (403, _LOCKED)
        # The activity itself is served, and its own data can still be written as a file.
        assert (detail["detail_locked"], detail["original_file_format"]) == (False, "fit")
        assert me.client.get(f"{_URL}/{recent.id}/export", params={"format": "tcx"}).status_code == 200

    def test_a_locked_activity_without_an_original_file_has_none_to_refuse(
        self, committed_sessions, arrange, me, author
    ):
        activity = arrange(lambda db: _recorded(db, author, _days_ago(_DAYS + 1)))

        assert me.client.get(f"{_URL}/{activity.id}/file").status_code == 404
        assert self._audited(committed_sessions) == []
