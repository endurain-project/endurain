"""Training zone sets against the real database: one set per kind and sport, and the set in force for a sport."""

import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

import core.exceptions as core_exceptions
import modules.training.training_zones.constants as constants
import modules.training.training_zones.crud as crud
import modules.training.training_zones.models as models
import modules.training.training_zones.schema as schema
import modules.users.users.models as users_models
from tests._factories.training import make_zone_set
from tests._factories.users import make_user

_PACE = {"kind": "pace", "method": "percent_threshold_pace", "edges_percent": [130, 110, 100]}
_POWER = {"kind": "power", "method": "percent_ftp", "edges_percent": [56, 76, 91]}


class TestCreate:
    def test_a_created_set_is_read_back_with_version_one(self, db, user):
        created = make_zone_set(db, user.id, sport="run", edges_percent=[50, 60, 70])

        assert (created.user_id, created.kind, created.sport, created.method) == (
            user.id,
            "heart_rate",
            "run",
            "percent_max_hr",
        )
        assert (created.edges_percent, created.version) == ([50, 60, 70], 1)
        assert crud.get_zone_set(user.id, created.id, db) == created

    def test_a_second_set_of_the_same_kind_for_all_sports_is_a_conflict(self, db, user):
        make_zone_set(db, user.id)

        with pytest.raises(core_exceptions.ConflictError):
            make_zone_set(db, user.id, edges_percent=[50, 60])

    def test_a_second_set_of_the_same_kind_and_sport_is_a_conflict(self, db, user):
        make_zone_set(db, user.id, sport="run")

        with pytest.raises(core_exceptions.ConflictError):
            make_zone_set(db, user.id, sport="run", edges_percent=[50, 60])

    def test_the_same_kind_for_another_sport_or_another_kind_or_another_user_is_accepted(self, db, user, other):
        make_zone_set(db, user.id, sport="run")

        make_zone_set(db, user.id, sport="bike")
        make_zone_set(db, user.id, sport=None)
        make_zone_set(db, user.id, sport="run", **_POWER)
        make_zone_set(db, other.id, sport="run")

        assert crud.count_zone_sets(user.id, db) == 4

    def test_an_integrity_error_that_is_not_a_duplicate_is_not_turned_into_a_conflict(self, db):
        with pytest.raises(IntegrityError):
            make_zone_set(db, uuid.uuid4())


class TestReadOne:
    def test_another_users_set_is_not_found(self, db, user, other):
        theirs = make_zone_set(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            crud.get_zone_set(user.id, theirs.id, db)

    def test_a_missing_set_is_not_found(self, db, user):
        with pytest.raises(core_exceptions.NotFoundError):
            crud.get_zone_set(user.id, uuid.uuid4(), db)

    def test_a_set_exists_for_its_owner_only(self, db, user, other):
        mine = make_zone_set(db, user.id)

        assert crud.zone_set_exists(user.id, mine.id, db)
        assert not crud.zone_set_exists(other.id, mine.id, db)
        assert not crud.zone_set_exists(user.id, uuid.uuid4(), db)


class TestPage:
    def test_the_page_is_ordered_by_kind_then_sport_with_all_sports_first(self, db, user):
        run_pace = make_zone_set(db, user.id, sport="run", **_PACE)
        bike_hr = make_zone_set(db, user.id, sport="bike")
        all_power = make_zone_set(db, user.id, sport=None, **_POWER)
        all_hr = make_zone_set(db, user.id, sport=None)
        run_hr = make_zone_set(db, user.id, sport="run")

        page = crud.get_zone_sets_page(user.id, db, limit=10, offset=0)

        assert [item.id for item in page] == [all_hr.id, bike_hr.id, run_hr.id, run_pace.id, all_power.id]

    def test_a_kind_filters_the_page_and_the_count(self, db, user):
        make_zone_set(db, user.id, sport="run")
        power = make_zone_set(db, user.id, **_POWER)

        page = crud.get_zone_sets_page(user.id, db, constants.ZoneKind.POWER, limit=10, offset=0)

        assert [item.id for item in page] == [power.id]
        assert crud.count_zone_sets(user.id, db, constants.ZoneKind.POWER) == 1
        assert crud.count_zone_sets(user.id, db) == 2

    def test_the_window_limits_and_skips(self, db, user):
        for sport in ("bike", "run", "swim"):
            make_zone_set(db, user.id, sport=sport)

        page = crud.get_zone_sets_page(user.id, db, limit=1, offset=1)

        assert [item.sport for item in page] == ["run"]

    def test_only_the_users_sets_are_listed(self, db, user, other):
        make_zone_set(db, other.id)
        mine = make_zone_set(db, user.id)

        assert [item.id for item in crud.list_zone_sets(user.id, db)] == [mine.id]
        assert crud.count_zone_sets(user.id, db) == 1


class TestReplace:
    def test_the_method_and_edges_are_replaced_and_the_version_bumped(self, db, user):
        created = make_zone_set(db, user.id)

        replaced = crud.replace_zone_set(
            user.id,
            created.id,
            schema.TrainingZoneSetReplace(method="percent_threshold_hr", edges_percent=[85, 95]),
            db,
            if_match='"1"',
        )

        assert (replaced.method, replaced.edges_percent, replaced.version) == ("percent_threshold_hr", [85, 95], 2)
        assert (replaced.kind, replaced.sport) == (created.kind, created.sport)

    def test_a_stale_version_is_refused_and_the_set_is_unchanged(self, db, user):
        created = make_zone_set(db, user.id)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            crud.replace_zone_set(
                user.id,
                created.id,
                schema.TrainingZoneSetReplace(method="percent_hrr", edges_percent=[50, 60]),
                db,
                if_match='"9"',
            )

        assert crud.get_zone_set(user.id, created.id, db) == created

    def test_another_users_set_is_not_found(self, db, user, other):
        theirs = make_zone_set(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            crud.replace_zone_set(
                user.id,
                theirs.id,
                schema.TrainingZoneSetReplace(method="percent_hrr", edges_percent=[50, 60]),
                db,
                if_match='"1"',
            )


class TestDelete:
    def test_the_set_is_deleted(self, db, user):
        created = make_zone_set(db, user.id)

        crud.delete_zone_set(user.id, created.id, db, if_match='"1"')

        assert not crud.zone_set_exists(user.id, created.id, db)

    def test_a_stale_version_keeps_the_set(self, db, user):
        created = make_zone_set(db, user.id)

        with pytest.raises(core_exceptions.PreconditionFailedError):
            crud.delete_zone_set(user.id, created.id, db, if_match='"4"')

        assert crud.zone_set_exists(user.id, created.id, db)

    def test_another_users_set_is_not_found_and_stays(self, db, user, other):
        theirs = make_zone_set(db, other.id)

        with pytest.raises(core_exceptions.NotFoundError):
            crud.delete_zone_set(user.id, theirs.id, db, if_match='"1"')

        assert crud.zone_set_exists(other.id, theirs.id, db)

    def test_deleting_the_user_deletes_their_sets(self, db):
        member = make_user(db, timezone="UTC")
        make_zone_set(db, member.id)
        make_zone_set(db, member.id, sport="run")

        db.execute(delete(users_models.Users).where(users_models.Users.id == member.id))

        remaining = db.execute(select(models.TrainingZoneSet).where(models.TrainingZoneSet.user_id == member.id))
        assert remaining.scalars().all() == []


class TestResolve:
    def test_a_user_with_no_sets_has_none_in_force(self, db, user):
        assert crud.resolve_zone_set(user.id, constants.ZoneKind.HEART_RATE, "run", db) is None
        assert crud.resolve_zone_set(user.id, constants.ZoneKind.HEART_RATE, None, db) is None

    def test_the_set_for_the_sport_is_in_force(self, db, user):
        run = make_zone_set(db, user.id, sport="run")
        make_zone_set(db, user.id, sport="bike", edges_percent=[50, 60])

        assert crud.resolve_zone_set(user.id, constants.ZoneKind.HEART_RATE, "run", db) == run

    @pytest.mark.parametrize(
        ("kind", "values"),
        [
            (constants.ZoneKind.HEART_RATE, {}),
            (constants.ZoneKind.POWER, _POWER),
        ],
        ids=["heart_rate", "power"],
    )
    def test_heart_rate_and_power_fall_back_to_the_set_for_all_sports(self, db, user, kind, values):
        every = make_zone_set(db, user.id, sport=None, **values)
        make_zone_set(db, user.id, sport="bike", **{**values, "edges_percent": [50, 60]})

        assert crud.resolve_zone_set(user.id, kind, "run", db) == every

    @pytest.mark.parametrize(
        ("kind", "values"),
        [
            (constants.ZoneKind.HEART_RATE, {}),
            (constants.ZoneKind.POWER, _POWER),
        ],
        ids=["heart_rate", "power"],
    )
    def test_the_set_for_the_sport_wins_over_the_set_for_all_sports(self, db, user, kind, values):
        make_zone_set(db, user.id, sport=None, **values)
        run = make_zone_set(db, user.id, sport="run", **{**values, "edges_percent": [50, 60]})

        assert crud.resolve_zone_set(user.id, kind, "run", db) == run

    def test_pace_never_falls_back_to_a_set_for_all_sports(self, db, user):
        # The schema refuses a pace set for all sports, so the row is staged directly to prove the lookup ignores it.
        db.add(
            models.TrainingZoneSet(
                user_id=user.id, kind="pace", sport=None, method="percent_threshold_pace", edges_percent=[130, 110, 100]
            )
        )
        db.flush()

        assert crud.resolve_zone_set(user.id, constants.ZoneKind.PACE, "run", db) is None

    def test_without_a_sport_only_the_set_for_all_sports_counts(self, db, user):
        make_zone_set(db, user.id, sport="run")
        assert crud.resolve_zone_set(user.id, constants.ZoneKind.HEART_RATE, None, db) is None

        every = make_zone_set(db, user.id, sport=None, edges_percent=[50, 60])

        assert crud.resolve_zone_set(user.id, constants.ZoneKind.HEART_RATE, None, db) == every

    def test_another_users_set_is_never_in_force(self, db, user, other):
        make_zone_set(db, other.id)

        assert crud.resolve_zone_set(user.id, constants.ZoneKind.HEART_RATE, "run", db) is None
