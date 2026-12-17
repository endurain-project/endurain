"""The zones service: the zones in force per method, the defaults, and the refusals of a write, on the real database."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

import core.exceptions as core_exceptions
import core.pagination as core_pagination
import modules.training.training_zones.constants as constants
import modules.training.training_zones.schema as schema
import modules.training.training_zones.service as service
from tests._factories.training import make_threshold, make_zone_set
from tests._factories.users import make_user

_ON = date(2025, 3, 20)
_KIND = constants.ZoneKind
_METHOD = constants.ZoneMethod


def _tomorrow():
    """The day after today in UTC, a UTC user's future."""
    return datetime.now(UTC).date() + timedelta(days=1)


class TestDefaultZoneSet:
    @pytest.mark.parametrize("sport", [None, "run", "bike", "swim"])
    def test_heart_rate_has_the_max_heart_rate_default_for_every_sport(self, sport):
        assert service.default_zone_set(_KIND.HEART_RATE, sport) == (_METHOD.PERCENT_MAX_HR, (60, 70, 80, 90))

    @pytest.mark.parametrize("sport", [None, "walk", "rowing", "snow_ski"])
    def test_heart_rate_has_the_default_for_all_sports_and_the_sports_without_a_sport_specific_zone(self, sport):
        assert service.default_zone_set(_KIND.HEART_RATE, sport) == (_METHOD.PERCENT_MAX_HR, (60, 70, 80, 90))

    def test_power_has_the_coggan_default_for_cycling(self):
        assert service.default_zone_set(_KIND.POWER, "bike") == (_METHOD.PERCENT_FTP, (56, 76, 91, 106, 121, 151))

    def test_power_has_the_stryd_default_for_running(self):
        assert service.default_zone_set(_KIND.POWER, "run") == (_METHOD.PERCENT_FTP, (80, 90, 100, 115))

    @pytest.mark.parametrize("sport", [None, "swim", "walk", "rowing"])
    def test_power_has_no_default_for_the_other_sports_or_for_all_sports(self, sport):
        assert service.default_zone_set(_KIND.POWER, sport) is None

    def test_pace_has_the_friel_default_for_running(self):
        assert service.default_zone_set(_KIND.PACE, "run") == (
            _METHOD.PERCENT_THRESHOLD_PACE,
            (129, 113, 105, 100, 96, 89),
        )

    @pytest.mark.parametrize("sport", [None, "swim", "bike", "walk", "rowing"])
    def test_pace_has_no_default_for_the_other_sports_or_for_all_sports(self, sport):
        assert service.default_zone_set(_KIND.PACE, sport) is None


class TestZonesInForce:
    @pytest.mark.parametrize(
        ("kind", "sport", "thresholds", "method", "percents", "expected"),
        [
            (
                "heart_rate",
                "run",
                [{"metric": "max_hr", "value": 190}],
                "percent_max_hr",
                [60, 70, 80, 90],
                (114.0, 133.0, 152.0, 171.0),
            ),
            (
                "heart_rate",
                "run",
                [{"metric": "max_hr", "value": 190}, {"metric": "resting_hr", "value": 50}],
                "percent_hrr",
                [50, 75],
                (120.0, 155.0),
            ),
            (
                "heart_rate",
                "run",
                [{"metric": "threshold_hr", "sport": "run", "value": 160}],
                "percent_threshold_hr",
                [85, 90, 95, 100],
                (136.0, 144.0, 152.0, 160.0),
            ),
            (
                "power",
                "bike",
                [{"metric": "ftp", "sport": "bike", "value": 250}],
                "percent_ftp",
                [55, 75, 90],
                (137.5, 187.5, 225.0),
            ),
            (
                "pace",
                "run",
                [{"metric": "threshold_pace", "sport": "run", "value": 300}],
                "percent_threshold_pace",
                [120, 100, 80],
                (1000 / 360, 1000 / 300, 1000 / 240),
            ),
            (
                "pace",
                "swim",
                [{"metric": "css", "sport": "swim", "value": 100}],
                "percent_css",
                [120, 100],
                (100 / 120, 100 / 100),
            ),
        ],
        ids=["max_hr", "hrr", "threshold_hr", "ftp", "threshold_pace", "css"],
    )
    def test_each_method_turns_its_percentages_into_absolute_edges(
        self, db, user, kind, sport, thresholds, method, percents, expected
    ):
        for threshold in thresholds:
            make_threshold(db, user.id, **{"sport": None, **threshold})
        make_zone_set(db, user.id, kind=kind, sport=sport, method=method, edges_percent=percents)

        zones = service.zones_in_force(user.id, sport, _ON, db)

        scale = getattr(zones, kind)
        assert scale is not None
        assert scale.method == method
        assert scale.edges == pytest.approx(expected)

    def test_an_unknown_anchor_gives_no_zones_for_that_kind_only(self, db, user):
        make_threshold(db, user.id, metric="ftp", sport="bike", value=250)
        make_zone_set(db, user.id, sport="bike")

        zones = service.zones_in_force(user.id, "bike", _ON, db)

        assert zones.heart_rate is None
        assert zones.power is not None
        assert zones.power.method == _METHOD.PERCENT_FTP

    def test_a_method_whose_anchor_is_unknown_never_falls_back_to_the_default_or_another_method(self, db, user):
        make_threshold(db, user.id, metric="max_hr", value=190)
        make_zone_set(db, user.id, sport="run", method="percent_threshold_hr", edges_percent=[85, 95])

        assert service.zones_in_force(user.id, "run", _ON, db).heart_rate is None

    @pytest.mark.parametrize("resting", [100, 120])
    def test_a_reserve_that_is_not_positive_gives_no_zones(self, db, user, resting):
        make_threshold(db, user.id, metric="max_hr", value=100)
        make_threshold(db, user.id, metric="resting_hr", value=resting)
        make_zone_set(db, user.id, method="percent_hrr", edges_percent=[60, 70])

        assert service.zones_in_force(user.id, "run", _ON, db).heart_rate is None

    def test_only_the_anchors_the_methods_in_force_need_are_looked_up(self, db, user, monkeypatch):
        make_zone_set(db, user.id, sport="swim", method="percent_threshold_hr", edges_percent=[85, 95])
        asked: list[tuple[str, str | None]] = []
        real = service.training_thresholds_integration.effective_threshold

        def spy(user_id, metric, sport, on_date, db_):
            asked.append((metric.value, sport))
            return real(user_id, metric, sport, on_date, db_)

        monkeypatch.setattr(service.training_thresholds_integration, "effective_threshold", spy)

        service.zones_in_force(user.id, "swim", _ON, db)

        assert asked == [("threshold_hr", "swim")]

    def test_without_a_setting_the_heart_rate_default_is_a_share_of_the_max_heart_rate(self, db, user):
        make_threshold(db, user.id, metric="max_hr", value=190)

        zones = service.zones_in_force(user.id, "run", _ON, db)

        assert zones.heart_rate is not None
        assert zones.heart_rate.method == _METHOD.PERCENT_MAX_HR
        assert zones.heart_rate.edges == (114.0, 133.0, 152.0, 171.0)

    def test_without_a_setting_or_a_max_heart_rate_the_default_uses_the_220_minus_age_estimate(self, db):
        member = make_user(db, timezone="UTC", birthdate=date(1990, 6, 15))

        zones = service.zones_in_force(member.id, "run", date(2024, 6, 15), db)  # 34 years old: 186

        assert zones.heart_rate is not None
        assert zones.heart_rate.edges == pytest.approx((111.6, 130.2, 148.8, 167.4))

    def test_without_a_setting_the_run_pace_and_stryd_power_defaults_apply_with_a_threshold_pace_and_an_ftp(
        self, db, user
    ):
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=300)
        make_threshold(db, user.id, metric="ftp", sport="run", value=200)

        zones = service.zones_in_force(user.id, "run", _ON, db)

        assert zones.pace is not None
        assert zones.pace.method == _METHOD.PERCENT_THRESHOLD_PACE
        assert zones.pace.edges == pytest.approx(tuple(100_000 / (300 * edge) for edge in (129, 113, 105, 100, 96, 89)))
        assert zones.power is not None
        assert zones.power.method == _METHOD.PERCENT_FTP
        assert zones.power.edges == pytest.approx((160.0, 180.0, 200.0, 230.0))

    def test_a_saved_power_set_gives_run_power_zones_from_the_run_ftp(self, db, user):
        make_threshold(db, user.id, metric="ftp", sport="run", value=200)
        make_zone_set(db, user.id, kind="power", sport=None, method="percent_ftp", edges_percent=[80, 100])

        power = service.zones_in_force(user.id, "run", _ON, db).power

        assert power is not None
        assert power.edges == pytest.approx((160.0, 200.0))

    def test_without_a_setting_the_bike_power_default_applies_with_an_ftp_and_there_is_no_pace_default(self, db, user):
        make_threshold(db, user.id, metric="ftp", sport="bike", value=200)

        zones = service.zones_in_force(user.id, "bike", _ON, db)

        assert zones.power is not None
        assert zones.power.method == _METHOD.PERCENT_FTP
        assert zones.power.edges == pytest.approx((112.0, 152.0, 182.0, 212.0, 242.0, 302.0))
        assert zones.pace is None

    @pytest.mark.parametrize("sport", ["walk", "rowing"])
    def test_a_sport_without_a_default_has_heart_rate_zones_only(self, db, user, sport):
        make_threshold(db, user.id, metric="max_hr", value=190)

        zones = service.zones_in_force(user.id, sport, _ON, db)

        assert zones.heart_rate is not None
        assert (zones.power, zones.pace) == (None, None)

    def test_swim_pace_has_no_zones_without_a_set_and_has_them_with_one(self, db, user):
        make_threshold(db, user.id, metric="css", sport="swim", value=100)

        assert service.zones_in_force(user.id, "swim", _ON, db).pace is None

        make_zone_set(db, user.id, kind="pace", sport="swim", method="percent_css", edges_percent=[120, 100])

        pace = service.zones_in_force(user.id, "swim", _ON, db).pace
        assert pace is not None
        assert pace.method == _METHOD.PERCENT_CSS

    def test_without_a_sport_there_are_no_pace_or_power_zones(self, db, user):
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=300)
        make_threshold(db, user.id, metric="ftp", sport="run", value=200)

        zones = service.zones_in_force(user.id, None, _ON, db)

        assert (zones.pace, zones.power) == (None, None)

    def test_the_set_for_all_sports_applies_to_a_sport_without_its_own(self, db, user):
        make_threshold(db, user.id, metric="max_hr", value=200)
        make_zone_set(db, user.id, edges_percent=[50, 60])

        zones = service.zones_in_force(user.id, "run", _ON, db)

        assert zones.heart_rate is not None
        assert zones.heart_rate.edges == (100.0, 120.0)

    def test_the_zones_follow_the_threshold_in_force_on_the_day(self, db, user):
        make_threshold(db, user.id, metric="max_hr", value=180, effective_from=date(2024, 1, 1))
        make_threshold(db, user.id, metric="max_hr", value=200, effective_from=date(2025, 1, 1))

        before = service.zones_in_force(user.id, "run", date(2024, 6, 1), db).heart_rate
        after = service.zones_in_force(user.id, "run", date(2025, 6, 1), db).heart_rate

        assert before is not None and after is not None
        assert (before.edges[0], after.edges[0]) == (108.0, 120.0)

    def test_another_users_set_and_thresholds_do_not_count(self, db, user, other):
        make_threshold(db, other.id, metric="max_hr", value=200)
        make_zone_set(db, other.id, edges_percent=[50, 60])

        assert service.zones_in_force(user.id, "run", _ON, db).heart_rate is None


class TestEffectiveZones:
    def test_a_default_reports_itself_with_no_set(self, db, user):
        make_threshold(db, user.id, metric="max_hr", value=190)

        read = service.effective_zones(user.id, "run", _ON, db)

        assert read.date == _ON and read.sport == "run"
        assert read.heart_rate is not None
        assert (read.heart_rate.is_default, read.heart_rate.zone_set_id) == (True, None)
        assert read.heart_rate.method == _METHOD.PERCENT_MAX_HR
        assert read.heart_rate.edges_percent == [60, 70, 80, 90]
        assert read.heart_rate.edges == [114.0, 133.0, 152.0, 171.0]

    def test_a_saved_set_reports_its_id_and_is_not_a_default(self, db, user):
        make_threshold(db, user.id, metric="max_hr", value=200)
        saved = make_zone_set(db, user.id, sport="run", edges_percent=[50, 60])

        read = service.effective_zones(user.id, "run", _ON, db)

        assert read.heart_rate is not None
        assert (read.heart_rate.is_default, read.heart_rate.zone_set_id) == (False, saved.id)
        assert read.heart_rate.edges == [100.0, 120.0]

    def test_an_unknown_anchor_keeps_the_entry_with_no_edges(self, db, user):
        read = service.effective_zones(user.id, "run", _ON, db)

        assert read.heart_rate is not None
        assert (read.heart_rate.is_default, read.heart_rate.edges) == (True, None)
        assert read.pace is not None and read.pace.edges is None
        assert read.power is not None and read.power.edges is None

    def test_an_unknown_ftp_keeps_the_cycling_power_entry_with_no_edges(self, db, user):
        read = service.effective_zones(user.id, "bike", _ON, db)

        assert read.power is not None and read.power.edges is None

    def test_power_for_cycling_is_the_coggan_default(self, db, user):
        make_threshold(db, user.id, metric="ftp", sport="bike", value=250)

        read = service.effective_zones(user.id, "bike", _ON, db)

        assert read.power is not None
        assert (read.power.is_default, read.power.edges_percent) == (True, [56, 76, 91, 106, 121, 151])
        assert read.pace is None

    def test_power_without_a_sport_is_none_without_a_set_and_has_no_edges_with_one(self, db, user):
        make_threshold(db, user.id, metric="ftp", sport="bike", value=250)

        assert service.effective_zones(user.id, None, _ON, db).power is None

        make_zone_set(db, user.id, kind="power", sport=None, method="percent_ftp", edges_percent=[80, 100])

        power = service.effective_zones(user.id, None, _ON, db).power
        assert power is not None
        assert (power.is_default, power.edges) == (False, None)

    def test_pace_without_a_sport_is_none(self, db, user):
        assert service.effective_zones(user.id, None, _ON, db).pace is None

    def test_swim_pace_is_none_without_a_set_and_present_with_one(self, db, user):
        assert service.effective_zones(user.id, "swim", _ON, db).pace is None

        make_zone_set(db, user.id, kind="pace", sport="swim", method="percent_css", edges_percent=[120, 100])

        pace = service.effective_zones(user.id, "swim", _ON, db).pace
        assert pace is not None
        assert (pace.method, pace.is_default, pace.edges) == (_METHOD.PERCENT_CSS, False, None)

    def test_the_day_defaults_to_the_users_today(self, db, user):
        read = service.effective_zones(user.id, None, None, db)

        assert abs(read.date - datetime.now(UTC).date()) <= timedelta(days=1)

    def test_a_future_date_is_refused(self, db, user):
        with pytest.raises(core_exceptions.InvalidInputError):
            service.effective_zones(user.id, None, _tomorrow(), db)

    def test_the_effective_zones_agree_with_the_zones_in_force(self, db, user):
        make_threshold(db, user.id, metric="max_hr", value=190)
        make_threshold(db, user.id, metric="threshold_pace", sport="run", value=300)

        read = service.effective_zones(user.id, "run", _ON, db)
        in_force = service.zones_in_force(user.id, "run", _ON, db)

        assert in_force.heart_rate is not None and read.heart_rate is not None
        assert read.heart_rate.edges == list(in_force.heart_rate.edges)
        assert in_force.pace is not None and read.pace is not None
        assert read.pace.edges == list(in_force.pace.edges)


class TestWrites:
    def _owner(self, committed_sessions):
        with committed_sessions() as db:
            created = make_user(db, timezone="UTC")
            db.commit()
        return created

    def _create(self, committed_sessions, owner, **values):
        body = {"kind": "heart_rate", "sport": None, "method": "percent_max_hr", "edges_percent": [60, 70, 80, 90]}
        with committed_sessions() as db:
            return service.create_zone_set(
                owner.id, schema.TrainingZoneSetCreate.model_validate({**body, **values}), db
            )

    def test_a_created_set_is_committed(self, committed_sessions):
        owner = self._owner(committed_sessions)

        created = self._create(committed_sessions, owner)

        with committed_sessions() as db:
            assert service.get_zone_set(owner.id, created.id, db) == created

    def test_a_second_set_of_the_same_kind_and_sport_is_a_conflict(self, committed_sessions):
        owner = self._owner(committed_sessions)
        self._create(committed_sessions, owner)

        with pytest.raises(core_exceptions.ConflictError):
            self._create(committed_sessions, owner, edges_percent=[50, 60])

    def test_the_list_is_a_page_filtered_by_kind(self, committed_sessions):
        owner = self._owner(committed_sessions)
        self._create(committed_sessions, owner)
        power = self._create(committed_sessions, owner, kind="power", method="percent_ftp", edges_percent=[56, 76])

        with committed_sessions() as db:
            everything = service.list_zone_sets(owner.id, core_pagination.PageParams(1, 25), db)
            filtered = service.list_zone_sets(owner.id, core_pagination.PageParams(1, 25), db, _KIND.POWER)

        assert everything.total == 2
        assert [item.id for item in filtered.items] == [power.id] and filtered.total == 1

    def test_a_replace_saves_the_method_and_edges_and_bumps_the_version(self, committed_sessions):
        owner = self._owner(committed_sessions)
        created = self._create(committed_sessions, owner)

        with committed_sessions() as db:
            replaced = service.replace_zone_set(
                owner.id,
                created.id,
                schema.TrainingZoneSetReplace(method="percent_hrr", edges_percent=[50, 60, 70]),
                db,
                if_match='"1"',
            )

        assert (replaced.method, replaced.edges_percent, replaced.version) == ("percent_hrr", [50, 60, 70], 2)

    def test_a_replace_is_validated_against_the_stored_kind_and_sport(self, committed_sessions):
        owner = self._owner(committed_sessions)
        created = self._create(committed_sessions, owner)

        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError):
            service.replace_zone_set(
                owner.id,
                created.id,
                schema.TrainingZoneSetReplace(method="percent_threshold_pace", edges_percent=[120, 100]),
                db,
                if_match='"1"',
            )
        with committed_sessions() as db:
            assert service.get_zone_set(owner.id, created.id, db).version == 1

    def test_a_replace_with_edges_the_method_does_not_allow_is_refused(self, committed_sessions):
        owner = self._owner(committed_sessions)
        created = self._create(committed_sessions, owner)

        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError):
            service.replace_zone_set(
                owner.id,
                created.id,
                schema.TrainingZoneSetReplace(method="percent_max_hr", edges_percent=[60, 120]),
                db,
                if_match='"1"',
            )

    def test_a_replace_that_a_stored_sport_does_not_allow_is_refused(self, committed_sessions):
        owner = self._owner(committed_sessions)
        created = self._create(
            committed_sessions,
            owner,
            kind="pace",
            sport="run",
            method="percent_threshold_pace",
            edges_percent=[120, 100],
        )

        with committed_sessions() as db, pytest.raises(core_exceptions.InvalidInputError):
            service.replace_zone_set(
                owner.id,
                created.id,
                schema.TrainingZoneSetReplace(method="percent_css", edges_percent=[120, 100]),
                db,
                if_match='"1"',
            )

    def test_a_stale_replace_is_refused_before_the_body_is_validated(self, committed_sessions):
        owner = self._owner(committed_sessions)
        created = self._create(committed_sessions, owner)

        with committed_sessions() as db, pytest.raises(core_exceptions.PreconditionFailedError):
            service.replace_zone_set(
                owner.id,
                created.id,
                schema.TrainingZoneSetReplace(method="percent_threshold_pace", edges_percent=[120, 100]),
                db,
                if_match='"7"',
            )

    def test_a_stale_replace_leaves_the_set_unchanged(self, committed_sessions):
        owner = self._owner(committed_sessions)
        created = self._create(committed_sessions, owner)

        with committed_sessions() as db, pytest.raises(core_exceptions.PreconditionFailedError):
            service.replace_zone_set(
                owner.id,
                created.id,
                schema.TrainingZoneSetReplace(method="percent_hrr", edges_percent=[50, 60]),
                db,
                if_match='"7"',
            )
        with committed_sessions() as db:
            assert service.get_zone_set(owner.id, created.id, db) == created

    def test_a_replace_of_a_missing_set_is_not_found(self, committed_sessions):
        owner = self._owner(committed_sessions)

        with committed_sessions() as db, pytest.raises(core_exceptions.NotFoundError):
            service.replace_zone_set(
                owner.id,
                uuid.uuid4(),
                schema.TrainingZoneSetReplace(method="percent_hrr", edges_percent=[50, 60]),
                db,
                if_match='"1"',
            )

    def test_a_set_survives_a_stale_delete_and_goes_with_a_good_one(self, committed_sessions):
        owner = self._owner(committed_sessions)
        created = self._create(committed_sessions, owner)

        with committed_sessions() as db, pytest.raises(core_exceptions.PreconditionFailedError):
            service.delete_zone_set(owner.id, created.id, db, if_match='"7"')
        with committed_sessions() as db:
            assert service.list_zone_sets(owner.id, core_pagination.PageParams(1, 25), db).total == 1
            service.delete_zone_set(owner.id, created.id, db, if_match='"1"')
        with committed_sessions() as db, pytest.raises(core_exceptions.NotFoundError):
            service.get_zone_set(owner.id, created.id, db)
