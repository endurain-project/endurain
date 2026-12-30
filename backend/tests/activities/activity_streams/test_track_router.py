"""The global map's tracks route, through the production application."""

import uuid
from datetime import UTC, datetime, time, timedelta

import pytest

import core.config as core_config
import modules.users.users.integration_service as users_integration
from tests._factories.activities import make_activity_at, make_multisport, make_samples
from tests._factories.users import limit_account, make_user

_URL = f"{core_config.ROOT_PATH}/activities/tracks"


@pytest.fixture
def owner(committed_sessions):
    with committed_sessions() as db:
        user = make_user(db)
        db.commit()
    return user


def _commit_tracks(committed_sessions, user_id: uuid.UUID, count: int) -> list[str]:
    """Commit ``count`` activities of a user, one a day from 1 July 2026, each with a drawable track.

    Returns:
        Their ids, newest first.
    """
    ids = []
    with committed_sessions() as db:
        for day in range(1, count + 1):
            activity = make_activity_at(db, user_id, datetime(2026, 7, day, 9, tzinfo=UTC))
            make_samples(db, activity, [0, 1000], latitude=[45.0, 45.01], longitude=[6.0, 6.01])
            ids.append(str(activity.id))
        db.commit()
    return ids[::-1]


class TestListActivityTracks:
    def test_the_owner_reads_a_slice_of_their_tracks_at_the_default_size(self, sign_in, owner, committed_sessions):
        with committed_sessions() as db:
            activity = make_activity_at(
                db,
                owner.id,
                datetime(2026, 7, 1, 9, tzinfo=UTC),
                name="Morning run",
                distance=10500,
                total_timer_time=3540.5,
            )
            make_samples(db, activity, [0, 1000], latitude=[45.0, 45.01], longitude=[6.0, 6.01])
            db.commit()
        activity_id = str(activity.id)

        response = sign_in(owner).client.get(_URL)

        assert response.status_code == 200
        body = response.json()
        assert (body["num_records"], body["next_cursor"], body["detail_days"]) == (25, None, None)
        assert body["items"] == [
            {
                "activity_id": activity_id,
                "activity_type": "run",
                "name": "Morning run",
                "distance": 10500,
                "total_timer_time": 3540.5,
                "started_at": "2026-07-01T09:00:00Z",
                "ended_at": "2026-07-01T10:00:00Z",
                "start_date": "2026-07-01",
                "end_date": "2026-07-01",
                "track": "_atqG_{rc@o}@o}@",
                "detail_locked": False,
                "legs": [],
            }
        ]

    def test_a_multisport_activity_is_one_item_with_each_leg_in_its_sport_and_its_track_if_any(
        self, sign_in, owner, committed_sessions
    ):
        with committed_sessions() as db:
            parent, (swim, _, ride, _, run) = make_multisport(db, owner.id, start=datetime(2026, 7, 1, 9, tzinfo=UTC))
            for leg in (swim, ride, run):
                make_samples(db, leg, [0, 1000], latitude=[45.0, 45.01], longitude=[6.0, 6.01])
            db.commit()

        items = sign_in(owner).client.get(_URL).json()["items"]

        assert [(item["activity_id"], item["activity_type"]) for item in items] == [(str(parent.id), "multisport")]
        assert (items[0]["track"], items[0]["legs"]) == (
            None,
            [
                {"activity_type": "open_water_swimming", "track": "_atqG_{rc@o}@o}@"},
                {"activity_type": "transition", "track": None},
                {"activity_type": "ride", "track": "_atqG_{rc@o}@o}@"},
                {"activity_type": "transition", "track": None},
                {"activity_type": "run", "track": "_atqG_{rc@o}@o}@"},
            ],
        )

    def test_the_next_cursor_leads_to_the_following_slice(self, sign_in, owner, committed_sessions):
        newest, oldest = _commit_tracks(committed_sessions, owner.id, 2)
        client = sign_in(owner).client

        first = client.get(_URL, params={"num_records": 1}).json()
        second = client.get(_URL, params={"num_records": 1, "cursor": first["next_cursor"]}).json()

        assert [item["activity_id"] for item in first["items"] + second["items"]] == [newest, oldest]
        assert second["next_cursor"] is None

    def test_another_users_tracks_are_never_listed(self, sign_in, owner, committed_sessions):
        _commit_tracks(committed_sessions, owner.id, 1)
        with committed_sessions() as db:
            stranger = make_user(db)
            db.commit()

        response = sign_in(stranger).client.get(_URL)

        assert response.status_code == 200
        assert response.json()["items"] == []

    def test_a_slice_above_the_page_cap_is_refused(self, sign_in, owner):
        response = sign_in(owner).client.get(_URL, params={"num_records": 201})

        assert response.status_code == 422

    def test_a_cursor_the_server_did_not_issue_is_refused(self, sign_in, owner):
        response = sign_in(owner).client.get(_URL, params={"cursor": "not-a-cursor"})

        assert response.status_code == 400

    def test_an_anonymous_request_is_refused(self, client):
        assert client.get(_URL).status_code == 401


class TestDetailWindow:
    """An account that sees 30 days of detail: the routes of older activities are not sent."""

    _DAYS = 30
    _ENCODED = "_atqG_{rc@o}@o}@"

    @staticmethod
    def _days_ago(days: int) -> datetime:
        return datetime.combine(datetime.now(UTC).date() - timedelta(days=days), time(12), tzinfo=UTC)

    @staticmethod
    def _sample(db, activity) -> None:
        make_samples(db, activity, [0, 1000], latitude=[45.0, 45.01], longitude=[6.0, 6.01])

    def test_an_older_activity_keeps_its_place_and_totals_without_its_route(self, sign_in, owner, committed_sessions):
        with committed_sessions() as db:
            older = make_activity_at(db, owner.id, self._days_ago(self._DAYS + 1), name="Older", distance=10500)
            newer = make_activity_at(db, owner.id, self._days_ago(self._DAYS), name="Newer")
            for activity in (older, newer):
                self._sample(db, activity)
            db.commit()
        limit_account(committed_sessions, owner.id, activity_detail_days=self._DAYS)

        body = sign_in(owner).client.get(_URL).json()

        assert body["detail_days"] == self._DAYS
        assert [(item["name"], item["track"], item["detail_locked"]) for item in body["items"]] == [
            ("Newer", self._ENCODED, False),
            ("Older", None, True),
        ]
        assert body["items"][1]["distance"] == 10500

    def test_no_leg_of_an_older_multisport_activity_has_its_route(self, sign_in, owner, committed_sessions):
        with committed_sessions() as db:
            _, legs = make_multisport(db, owner.id, start=self._days_ago(self._DAYS + 1))
            self._sample(db, legs[0])
            db.commit()
        limit_account(committed_sessions, owner.id, activity_detail_days=self._DAYS)

        (item,) = sign_in(owner).client.get(_URL).json()["items"]

        assert (item["track"], item["detail_locked"]) == (None, True)
        assert len(item["legs"]) == len(legs)
        assert {leg["track"] for leg in item["legs"]} == {None}

    def test_an_older_activity_without_a_route_is_still_left_out(self, sign_in, owner, committed_sessions):
        with committed_sessions() as db:
            make_activity_at(db, owner.id, self._days_ago(self._DAYS + 1))
            db.commit()
        limit_account(committed_sessions, owner.id, activity_detail_days=self._DAYS)

        assert sign_in(owner).client.get(_URL).json()["items"] == []

    def test_the_limits_are_read_once_for_a_whole_slice(self, sign_in, owner, committed_sessions, monkeypatch):
        with committed_sessions() as db:
            for days in (1, 2, self._DAYS + 1, self._DAYS + 2):
                self._sample(db, make_activity_at(db, owner.id, self._days_ago(days)))
            db.commit()
        limit_account(committed_sessions, owner.id, activity_detail_days=self._DAYS)
        client = sign_in(owner).client
        reads = []
        read = users_integration.get_account_limits

        def counted(user_id, db):
            reads.append(user_id)
            return read(user_id, db)

        monkeypatch.setattr(users_integration, "get_account_limits", counted)

        items = client.get(_URL).json()["items"]

        assert [item["detail_locked"] for item in items] == [False, False, True, True]
        assert reads == [owner.id]
