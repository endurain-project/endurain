"""How far back an account's health data is served: lists, charts, single records and the sync of its records."""

import uuid
from datetime import UTC, date, datetime, timedelta
from functools import partial

import jasil.runtime as platform_runtime
import pytest
import sqlalchemy as sa

import core.config as core_config
import core.exceptions as core_exceptions
import core.timezone as core_timezone
import modules.health.health_dashboard.service as health_dashboard_service
import modules.health.health_fasting.service as health_fasting_service
import modules.health.health_sleep.integration_service as health_sleep_integration
import modules.health.health_weight.integration_service as health_weight_integration
import modules.health.record_service as health_record_service
import modules.sync.service as sync_service
import modules.users.users.models as users_models
from tests._factories import health as health_factories
from tests._factories.server_settings import edit_server_settings
from tests._factories.users import limit_account, make_user

_URL = f"{core_config.ROOT_PATH}/health"
_LOCKED = "urn:endurain:error:health-data-locked"
_DAYS = 30
_FAR_FUTURE = datetime(2100, 1, 1, tzinfo=UTC)

#: Days before today: two inside the window, the last of them its first day, and two before it.
_OPEN = (1, _DAYS)
_OLD = (_DAYS + 1, 200)


def _day(days_ago: int) -> date:
    return core_timezone.today_in("UTC") - timedelta(days=days_ago)


def _noon(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12, tzinfo=UTC)


def _fast(db, user_id, day):
    return health_factories.make_health_fasting(
        db, user_id, fast_start_time=_noon(day), fast_end_time=_noon(day) + timedelta(hours=10), status="completed"
    )


_DATED = {
    "steps": health_factories.make_health_steps,
    "weight": health_factories.make_health_weight,
    "water": health_factories.make_health_water,
    "sleep": partial(health_factories.make_health_sleep, overnight_hrv_ms=50.0),
}
_KINDS = {
    **{kind: lambda db, uid, day, make=make: make(db, uid, date=day) for kind, make in _DATED.items()},
    "poop": lambda db, uid, day: health_factories.make_health_poop(db, uid, date_time=_noon(day)),
    "fasting": _fast,
}
_CHANGES = {
    "steps": {"steps": 5},
    "weight": {"weight_kg": 71.5},
    "water": {"amount_ml": 900},
    "sleep": {"total_sleep_seconds": 27000},
    "poop": {"notes": "changed"},
    "fasting": {"notes": "changed"},
}
_every_kind = pytest.mark.parametrize("kind", list(_KINDS))


@pytest.fixture
def user(committed_sessions):
    with committed_sessions() as db:
        created = make_user(db, timezone="UTC")
        db.commit()
    return created


@pytest.fixture
def me(sign_in, user):
    return sign_in(user)


@pytest.fixture
def records(committed_sessions, user):
    """Stage a record of every kind on both sides of the window; return ``{kind: {days_ago: id}}``."""
    with committed_sessions() as db:
        staged = {
            kind: {ago: str(stage(db, user.id, _day(ago)).id) for ago in (*_OPEN, *_OLD)}
            for kind, stage in _KINDS.items()
        }
        db.commit()
    return staged


@pytest.fixture
def limited(committed_sessions, user, records):
    limit_account(committed_sessions, user.id, health_detail_days=_DAYS)


def _get(me, path: str, **params):
    response = me.client.get(f"{_URL}/{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _patch(me, kind: str, record_id: str, etag: str = '"1"'):
    return me.client.patch(f"{_URL}/{kind}/{record_id}", json=_CHANGES[kind], headers={"If-Match": etag})


class TestLists:
    @_every_kind
    def test_a_list_and_its_total_leave_out_the_days_before_the_window(self, me, records, limited, kind):
        page = _get(me, kind, num_records=1, page_number=2)

        assert [item["id"] for item in page["items"]] == [records[kind][_DAYS]]
        assert page["total"] == len(_OPEN)
        assert _get(me, kind, num_records=1, page_number=3)["items"] == []

    @_every_kind
    def test_a_range_before_the_window_is_empty(self, me, limited, kind):
        page = _get(me, kind, start_date=_day(300).isoformat(), end_date=_day(_DAYS + 1).isoformat())

        assert (page["items"], page["total"]) == ([], 0)

    @_every_kind
    def test_an_interval_inside_the_window_is_not_widened(self, me, records, limited, kind):
        page = _get(me, kind, interval="last_7_days")

        assert [item["id"] for item in page["items"]] == [records[kind][1]]

    @pytest.mark.parametrize("kind", list(_DATED))
    def test_the_days_leave_out_those_before_the_window(self, me, limited, kind):
        page = _get(me, f"{kind}/days")

        assert [item["date"] for item in page["items"]] == [_day(ago).isoformat() for ago in _OPEN]
        assert page["total"] == len(_OPEN)

    @_every_kind
    def test_an_account_without_a_limit_lists_everything(self, me, records, kind):
        assert _get(me, kind)["total"] == len(records[kind])

    def test_the_window_follows_the_users_own_day(self, db):
        # 23:00 UTC is already the next day in Tokyo.
        platform_runtime.get_active_platform().clock.moment = datetime(2026, 3, 31, 23, tzinfo=UTC)
        tokyo = make_user(db, timezone="Asia/Tokyo", health_detail_days=1)
        utc = make_user(db, timezone="UTC", health_detail_days=1)

        assert health_record_service.first_open_day(tokyo.id, db) == date(2026, 3, 31)
        assert health_record_service.first_open_day(utc.id, db) == date(2026, 3, 30)


class TestWhichLimitApplies:
    @pytest.mark.parametrize(("own", "served"), [(None, len(_OPEN)), (0, len(_OPEN) + len(_OLD)), (1, 1)])
    def test_the_accounts_own_limit_wins_over_the_server_default(
        self, me, user, records, committed_sessions, own, served
    ):
        with committed_sessions() as db:
            edit_server_settings(db, health_detail_days=_DAYS)
            db.commit()
        limit_account(committed_sessions, user.id, health_detail_days=own)

        assert _get(me, "steps")["total"] == served

    def test_the_activity_limit_does_not_change_health(self, me, user, records, committed_sessions):
        limit_account(committed_sessions, user.id, activity_detail_days=1)

        assert _get(me, "steps")["total"] == len(records["steps"])


class TestCharts:
    @pytest.mark.parametrize(
        "chart",
        ["steps/chart", "weight/chart", "water/chart", "sleep/chart", "sleep/chart/overnight-hrv", "poop/chart"],
    )
    def test_a_chart_opens_at_the_first_day_of_the_window(self, me, limited, chart):
        points = _get(me, chart, interval="all_time")["points"]

        assert [point["date"] for point in points] == [_day(ago).isoformat() for ago in reversed(_OPEN)]

    def test_a_chart_range_before_the_window_has_no_points(self, me, limited):
        assert _get(me, "poop/chart", start_date="2020-01-01", end_date=_day(_DAYS + 1).isoformat())["points"] == []

    @pytest.mark.parametrize("limit", [365, 3650])
    def test_the_first_week_of_the_poop_chart_is_not_diluted(self, me, user, committed_sessions, limit):
        # A movement a day for longer than a chart shows day by day, from a day in the middle of a week.
        first = 380 if _day(380).weekday() else 381
        with committed_sessions() as db:
            for ago in range(first + 1):
                health_factories.make_health_poop(db, user.id, date_time=_noon(_day(ago)))
            db.commit()
        limit_account(committed_sessions, user.id, health_detail_days=limit)

        chart = _get(me, "poop/chart", interval="all_time")

        assert chart["points"][0]["date"] == _day(min(first, limit)).isoformat()
        assert {point["value"] for point in chart["points"]} == {1.0}


class TestOneRecord:
    @_every_kind
    def test_an_old_record_is_not_served_and_not_changed(self, me, records, limited, kind):
        record_id = records[kind][_DAYS + 1]

        for response in (me.client.get(f"{_URL}/{kind}/{record_id}"), _patch(me, kind, record_id)):
            assert response.status_code == 403
            assert response.json()["type"] == _LOCKED

    @_every_kind
    def test_a_record_of_the_first_open_day_is_served_and_changed(self, me, records, limited, kind):
        record_id = records[kind][_DAYS]
        read = me.client.get(f"{_URL}/{kind}/{record_id}")

        assert read.status_code == 200
        assert _patch(me, kind, record_id, read.headers["ETag"]).status_code == 200

    @_every_kind
    def test_an_old_record_can_be_deleted(self, me, records, limited, kind):
        path = f"{_URL}/{kind}/{records[kind][_DAYS + 1]}"

        assert me.client.delete(path, headers={"If-Match": '"1"'}).status_code == 204
        assert me.client.get(path).status_code == 404

    def test_an_old_record_can_be_created_and_is_not_listed(self, me, limited):
        response = me.client.post(f"{_URL}/weight", json={"date": _day(90).isoformat(), "weight_kg": 70})

        assert response.status_code == 201
        assert _get(me, "weight")["total"] == len(_OPEN)

    def test_another_users_old_record_is_not_found(self, me, records, limited, sign_in, committed_sessions):
        with committed_sessions() as db:
            other = make_user(db, health_detail_days=_DAYS)
            db.commit()

        assert sign_in(other).client.get(f"{_URL}/steps/{records['steps'][200]}").status_code == 404

    def test_the_refusal_is_logged_without_the_records_day(self, db, caplog):
        user = make_user(db, timezone="UTC", health_detail_days=_DAYS)
        record = health_factories.make_health_poop(db, user.id, date_time=_noon(_day(200)))

        with pytest.raises(core_exceptions.HealthDataLockedError):
            health_record_service.require_open(user.id, record.id, record.date_time, db)

        (entry,) = [entry for entry in caplog.records if "outside the account's window" in entry.message]
        assert (entry.levelname, entry.record_id) == ("WARNING", record.id)


class TestFasting:
    @pytest.fixture
    def limited_user(self, db):
        return make_user(db, timezone="UTC", health_detail_days=1)

    def test_a_fast_in_progress_is_served_however_long_ago_it_started(self, db, limited_user):
        fast = health_factories.make_health_fasting(
            db, limited_user.id, fast_start_time=_noon(_day(5)), fast_end_time=None, status="in_progress"
        )

        assert health_fasting_service.get_health_fasting(limited_user.id, fast.id, db).id == fast.id
        assert health_dashboard_service.get_daily_stats(limited_user.id, db, include_targets=False).fasting is not None

    def test_a_fast_is_served_until_the_day_it_ended_is_outside(self, db, limited_user):
        fast = health_factories.make_health_fasting(
            db,
            limited_user.id,
            fast_start_time=_noon(_day(5)),
            fast_end_time=_noon(_day(1)),
            status="completed",
        )

        assert health_fasting_service.get_health_fasting(limited_user.id, fast.id, db).id == fast.id

    def test_the_statistics_count_the_whole_history(self, me, limited):
        assert _get(me, "fasting/stats")["total_fasts"] == len(_OPEN) + len(_OLD)


class TestDashboard:
    @pytest.mark.parametrize(("ago", "shown"), [(_DAYS, True), (_DAYS + 1, False)])
    def test_the_latest_weight_is_left_out_when_it_is_older(self, db, ago, shown):
        user = make_user(db, timezone="UTC", health_detail_days=_DAYS)
        health_factories.make_health_weight(db, user.id, date=_day(ago))

        stats = health_dashboard_service.get_daily_stats(user.id, db, include_targets=False)

        assert (stats.weight is not None) is shown


class TestWhatStaysOpen:
    def test_calculations_read_the_whole_history(self, db):
        user = make_user(db, timezone="UTC", health_detail_days=1)
        health_factories.make_health_weight(db, user.id, date=_day(200))
        health_factories.make_health_sleep(db, user.id, date=_day(200), resting_heart_rate=48)

        assert len(health_weight_integration.list_health_weight(user.id, db)) == 1
        assert health_sleep_integration.list_resting_heart_rates(user.id, None, _day(0), db) == [(_day(200), 48)]


class TestSync:
    @pytest.fixture
    def sync(self, db):
        """Sync a user's health records, everything settled."""

        def run(user, cursor=None, num_records=100):
            return sync_service.sync(
                user.id,
                {"health:read"},
                db,
                cursor=cursor,
                types=None,
                num_records=num_records,
                now=datetime.now(UTC),
            )

        return run

    @pytest.fixture
    def settled(self, monkeypatch):
        monkeypatch.setattr("core.sync.settled_until", lambda db, settle: _FAR_FUTURE)

    @pytest.fixture
    def limited_user(self, db, settled):
        user = make_user(db, timezone="UTC", health_detail_days=_DAYS)
        for stage in _KINDS.values():
            for ago in (*_OLD, *_OPEN):
                stage(db, user.id, _day(ago))
        return user

    @staticmethod
    def _set_limit(db, user_id: uuid.UUID, days: int | None) -> None:
        db.execute(
            sa.update(users_models.Users).where(users_models.Users.id == user_id).values(health_detail_days=days)
        )

    def test_old_records_are_left_out_and_the_pages_stay_full(self, db, sync, limited_user):
        sizes, cursor, more = [], None, True
        while more:
            page = sync(limited_user, cursor, num_records=5)
            sizes.append(len(page.changes))
            cursor, more = page.next_cursor, page.has_more

        assert sizes == [5, 5, 2]
        assert len(_KINDS) * len(_OPEN) == sum(sizes)

    def test_a_fast_that_ended_inside_the_window_is_reported(self, db, sync, settled):
        user = make_user(db, timezone="UTC", health_detail_days=1)
        fast = health_factories.make_health_fasting(
            db, user.id, fast_start_time=_noon(_day(5)), fast_end_time=_noon(_day(1)), status="completed"
        )
        assert [change.id for change in sync(user).changes] == [fast.id]

    def test_a_fast_in_progress_is_reported(self, db, sync, settled):
        user = make_user(db, timezone="UTC", health_detail_days=1)
        fast = health_factories.make_health_fasting(
            db, user.id, fast_start_time=_noon(_day(5)), fast_end_time=None, status="in_progress"
        )
        assert [change.id for change in sync(user).changes] == [fast.id]

    def test_the_deletion_of_an_old_record_is_reported(self, me, records, limited, committed_sessions, settled, user):
        old = records["steps"][200]
        me.client.delete(f"{_URL}/steps/{old}", headers={"If-Match": '"1"'})

        with committed_sessions() as db:
            page = sync_service.sync(
                user.id, {"health:read"}, db, cursor=None, types=None, num_records=100, now=datetime.now(UTC)
            )

        assert [str(change.id) for change in page.changes if change.record is None] == [old]

    @pytest.mark.parametrize("longer", [_DAYS + 1, 0])
    def test_a_longer_limit_expires_the_cursor(self, db, sync, limited_user, longer):
        cursor = sync(limited_user).next_cursor
        self._set_limit(db, limited_user.id, longer)

        with pytest.raises(core_exceptions.SyncExpiredError):
            sync(limited_user, cursor)

    @pytest.mark.parametrize("days", [_DAYS, _DAYS - 1])
    def test_an_equal_or_shorter_limit_keeps_the_cursor(self, db, sync, limited_user, days):
        cursor = sync(limited_user).next_cursor
        self._set_limit(db, limited_user.id, days)

        assert sync(limited_user, cursor).changes == []

    def test_a_first_limit_keeps_the_cursor_and_lifting_it_expires_the_next(self, db, sync, limited_user):
        self._set_limit(db, limited_user.id, None)
        cursor = sync(limited_user).next_cursor
        self._set_limit(db, limited_user.id, _DAYS)
        cursor = sync(limited_user, cursor).next_cursor
        self._set_limit(db, limited_user.id, None)

        with pytest.raises(core_exceptions.SyncExpiredError):
            sync(limited_user, cursor)
