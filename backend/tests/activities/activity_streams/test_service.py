"""Who reads an activity's streams and what each viewer gets of them, on the real database."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity_streams.constants as stream_constants
import modules.activities.activity_streams.decoupling as decoupling
import modules.activities.activity_streams.schema as streams_schema
import modules.activities.activity_streams.service as streams_service
import modules.training.training_thresholds.constants as training_thresholds_constants
from tests._factories.activities import make_activity, make_samples, set_activity_trim_window
from tests._factories.followers import make_follow
from tests._factories.server_settings import edit_server_settings
from tests._factories.training import make_detected_threshold, make_threshold, make_zone_set
from tests._factories.users import make_user

_VISIBILITY = activity_constants.ActivityVisibility
_ACTIVITY_TYPE = activity_constants.ActivityType
_TYPE = stream_constants.ActivityStreamType
_OFFSETS = [0, 1000, 2000, 3000, 4000, 5000]
_HR = [100.0, 130.0, 150.0, 170.0, 190.0, 190.0]

#: Each stored channel, its values, and the parent flag that withholds it (``None``: no flag covers it).
_CHANNELS: dict[str, tuple[list[float], str | None]] = {
    "latitude": ([38.0, 38.5, 39.0, 39.5, 40.0, 40.5], "hide_map"),
    "longitude": ([-9.0, -9.5, -10.0, -10.5, -11.0, -11.5], "hide_map"),
    "elevation": ([40.0, 41.0, 42.0, 43.0, 44.0, 45.0], "hide_elevation"),
    "heart_rate": (_HR, "hide_hr"),
    "power": ([250.0, 251.0, 252.0, 253.0, 254.0, 255.0], "hide_power"),
    "cadence": ([85.0, 86.0, 87.0, 88.0, 89.0, 90.0], "hide_cadence"),
    "speed": ([4.0, 2.0, 0.0, 5.0, 8.0, 4.0], "hide_speed"),
    "distance": ([0.0, 4.0, 6.0, 6.0, 11.0, 19.0], "hide_speed"),
    "temperature": ([21.5, 21.5, 21.5, 21.5, 21.5, 21.5], None),
}
_PACE = [0.25, 0.5, None, 0.2, 0.125, 0.25]
_ZONE_1 = streams_schema.ZoneTime(zone=1, low=None, high=120.0, time_seconds=1, percent=20.0)


@pytest.fixture
def owner(db):
    user = make_user(db)
    make_threshold(db, user.id, value=200)
    return user


@pytest.fixture
def follower(db, owner):
    user = make_user(db)
    make_follow(db, user.id, owner.id, accepted=True)
    return user


def _shared(db, owner, visibility=_VISIBILITY.FOLLOWERS, **flags):
    activity = make_activity(db, owner.id, visibility=visibility, total_timer_time=100.0, **flags)
    make_samples(db, activity, _OFFSETS, **{name: values for name, (values, _) in _CHANNELS.items()})
    return activity


def _channels(streams) -> dict[str, list[float | None] | None]:
    """The channels of a response, by name."""
    return streams.model_dump(
        exclude={"detail_locked", "offsets_ms", "heart_rate_zones", "power_zones", "pace_zones", "decoupling_percent"}
    )


def _withheld(streams) -> set[str]:
    return {name for name, values in _channels(streams).items() if values is None}


def _zone_seconds(breakdown: streams_schema.ZoneBreakdown) -> float:
    return sum(zone.time_seconds for zone in breakdown.zones)


class TestAuthenticated:
    def test_the_owner_reads_every_channel_whatever_the_flags_say(self, db, owner):
        flags = {flag: True for _, flag in _CHANNELS.values() if flag} | {"hide_pace": True, "hide_start_time": True}
        activity = _shared(db, owner, _VISIBILITY.PRIVATE, **flags)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert streams.offsets_ms == _OFFSETS
        assert _channels(streams) == {name: values for name, (values, _) in _CHANNELS.items()} | {"pace": _PACE}
        assert streams.heart_rate_zones is not None

    def test_pace_is_derived_from_speed_and_none_where_the_speed_is_not_above_zero(self, db, owner):
        activity = _shared(db, owner)

        assert streams_service.get_activity_streams(activity.id, owner.id, db).pace == _PACE

    @pytest.mark.parametrize(
        ("flag", "withheld"),
        [
            ("hide_map", {"latitude", "longitude"}),
            ("hide_elevation", {"elevation"}),
            ("hide_hr", {"heart_rate"}),
            ("hide_power", {"power"}),
            ("hide_cadence", {"cadence"}),
            ("hide_speed", {"speed", "pace", "distance"}),
            ("hide_pace", {"speed", "pace", "distance"}),
        ],
    )
    def test_a_flag_nulls_its_channels_for_a_follower_and_leaves_the_others(self, db, owner, follower, flag, withheld):
        activity = _shared(db, owner, **{flag: True})

        streams = streams_service.get_activity_streams(activity.id, follower.id, db)

        assert _withheld(streams) == withheld
        assert streams.offsets_ms == _OFFSETS

    @pytest.mark.parametrize("flag", ["hide_speed", "hide_pace"])
    def test_hiding_the_speed_or_the_pace_hides_both_because_each_gives_the_other_away(self, db, owner, follower, flag):
        activity = _shared(db, owner, **{flag: True})

        streams = streams_service.get_activity_streams(activity.id, follower.id, db)

        assert (streams.speed, streams.pace) == (None, None)

    @pytest.mark.parametrize("flag", ["hide_speed", "hide_pace"])
    def test_hiding_the_speed_or_the_pace_hides_the_distance_because_distance_over_time_is_speed(
        self, db, owner, follower, flag
    ):
        activity = _shared(db, owner, **{flag: True})

        assert streams_service.get_activity_streams(activity.id, follower.id, db).distance is None

    @pytest.mark.parametrize("flag", ["hide_speed", "hide_pace"])
    def test_the_owner_reads_both_whichever_of_the_speed_and_the_pace_is_hidden(self, db, owner, flag):
        activity = _shared(db, owner, **{flag: True})

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert (streams.speed, streams.pace) == (_CHANNELS["speed"][0], _PACE)

    def test_a_follower_reads_every_channel_when_no_flag_is_set(self, db, owner, follower):
        activity = _shared(db, owner)

        assert _withheld(streams_service.get_activity_streams(activity.id, follower.id, db)) == set()

    def test_temperature_has_no_flag_of_its_own(self, db, owner, follower):
        flags = {flag: True for _, flag in _CHANNELS.values() if flag} | {"hide_pace": True}
        activity = _shared(db, owner, **flags)

        streams = streams_service.get_activity_streams(activity.id, follower.id, db)

        assert {name for name, values in _channels(streams).items() if values is not None} == {"temperature"}

    def test_every_served_channel_has_a_rule_and_an_unlisted_one_is_withheld(self):
        class Unflagged:
            hide_map = hide_elevation = hide_hr = hide_power = hide_cadence = hide_speed = hide_pace = False

        assert set(streams_service._SERVED_CHANNELS) == set(streams_service._CHANNEL_HIDE_FLAGS)
        assert streams_service._is_channel_hidden(Unflagged(), "unlisted")
        assert not streams_service._is_channel_hidden(Unflagged(), "temperature")

    def test_hide_start_time_strips_nothing_because_the_offsets_count_from_the_start(self, db, owner, follower):
        activity = _shared(db, owner, hide_start_time=True)

        streams = streams_service.get_activity_streams(activity.id, follower.id, db)

        assert streams.offsets_ms == _OFFSETS
        assert streams.heart_rate == _HR

    def test_a_stranger_and_a_missing_activity_are_not_found_with_the_same_message(self, db, owner):
        activity = _shared(db, owner)
        stranger = make_user(db)

        with pytest.raises(core_exceptions.NotFoundError) as refused:
            streams_service.get_activity_streams(activity.id, stranger.id, db)
        with pytest.raises(core_exceptions.NotFoundError) as missing:
            streams_service.get_activity_streams(uuid.uuid4(), stranger.id, db)

        assert str(refused.value) == str(missing.value)

    def test_an_activity_without_samples_has_an_empty_timeline_and_no_channels(self, db, owner):
        activity = make_activity(db, owner.id)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert (streams.detail_locked, streams.offsets_ms) == (False, [])
        assert set(streams.model_dump(exclude={"detail_locked", "offsets_ms"}).values()) == {None}


class TestDownsampling:
    def test_max_points_averages_the_samples_into_that_many_buckets(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db, max_points=2)

        # Span 0..5000 in two buckets of 2500 ms: samples 0-2 and 3-5.
        assert streams.offsets_ms == [1000, 4000]
        assert streams.heart_rate == [pytest.approx(126.6667, abs=1e-3), pytest.approx(183.3333, abs=1e-3)]
        assert streams.speed == [pytest.approx(2.0), pytest.approx(5.6667, abs=1e-3)]

    def test_the_pace_of_a_bucket_comes_from_its_mean_speed(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db, max_points=2)

        assert streams.pace == [pytest.approx(0.5), pytest.approx(1 / 5.6667, abs=1e-3)]

    def test_a_bound_of_at_least_the_sample_count_returns_every_sample(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        assert streams_service.get_activity_streams(activity.id, owner.id, db, max_points=6).offsets_ms == _OFFSETS

    def test_the_zones_count_every_sample_whatever_the_bound(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        whole = streams_service.get_activity_streams(activity.id, owner.id, db)
        reduced = streams_service.get_activity_streams(activity.id, owner.id, db, max_points=2)

        assert reduced.heart_rate_zones == whole.heart_rate_zones
        assert reduced.heart_rate_zones is not None
        assert reduced.heart_rate_zones.zones[0] == _ZONE_1

    def test_a_hidden_channel_stays_null_when_downsampled(self, db, owner, follower):
        activity = _shared(db, owner, hide_map=True)

        streams = streams_service.get_activity_streams(activity.id, follower.id, db, max_points=2)

        assert (streams.latitude, streams.longitude) == (None, None)
        assert streams.heart_rate is not None


class TestHeartRateZones:
    def test_the_owner_gets_the_zone_breakdown_from_their_max_heart_rate(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert streams.heart_rate_zones is not None
        assert streams.heart_rate_zones.zones[0] == _ZONE_1

    def test_the_max_heart_rate_follows_the_birthdate_when_none_is_entered(self, db):
        user = make_user(db, birthdate=date(1990, 1, 1))
        activity = _shared(db, user, _VISIBILITY.PRIVATE)

        streams = streams_service.get_activity_streams(activity.id, user.id, db)

        assert streams.heart_rate_zones is not None
        assert streams.heart_rate_zones.zones[-1].low is not None

    def test_an_owner_without_a_max_heart_rate_or_birthdate_gets_no_zones(self, db):
        user = make_user(db, birthdate=None)
        activity = _shared(db, user, _VISIBILITY.PRIVATE)

        assert streams_service.get_activity_streams(activity.id, user.id, db).heart_rate_zones is None

    def test_a_sport_specific_max_heart_rate_wins_over_the_all_sports_one_for_an_activity_of_that_sport(self, db):
        user = make_user(db)
        make_threshold(db, user.id, value=200)
        make_threshold(db, user.id, sport="run", value=180)
        run = _shared(db, user, _VISIBILITY.PRIVATE)
        ride = make_activity(db, user.id, activity_type=activity_constants.ActivityType.RIDE.stored)
        make_samples(db, ride, _OFFSETS, heart_rate=_HR)

        run_zones = streams_service.get_activity_streams(run.id, user.id, db).heart_rate_zones
        ride_zones = streams_service.get_activity_streams(ride.id, user.id, db).heart_rate_zones

        assert run_zones is not None
        assert ride_zones is not None
        assert run_zones.zones[-1].low == 162.0
        assert ride_zones.zones[-1].low == 180.0

    def test_an_older_activity_uses_the_older_max_heart_rate_when_two_dated_values_exist(self, db):
        user = make_user(db)
        make_threshold(db, user.id, value=200, effective_from=date(2023, 1, 1))
        make_threshold(db, user.id, value=180, effective_from=date(2025, 1, 1))
        older = _shared(db, user, _VISIBILITY.PRIVATE, start_time=datetime(2024, 6, 1, 8, tzinfo=UTC))
        newer = _shared(db, user, _VISIBILITY.PRIVATE, start_time=datetime(2025, 6, 1, 8, tzinfo=UTC))

        older_zones = streams_service.get_activity_streams(older.id, user.id, db).heart_rate_zones
        newer_zones = streams_service.get_activity_streams(newer.id, user.id, db).heart_rate_zones

        assert older_zones is not None
        assert newer_zones is not None
        assert older_zones.zones[-1].low == 180.0
        assert newer_zones.zones[-1].low == 162.0

    def test_a_detected_max_heart_rate_is_aged_to_the_activitys_day_and_keeps_its_fraction(self, db):
        user = make_user(db)
        make_detected_threshold(
            db,
            user.id,
            metric=training_thresholds_constants.ThresholdMetric.MAX_HR,
            sport=None,
            value=204,
            effective_from=date(2015, 3, 10),
        )
        activity = _shared(db, user, _VISIBILITY.PRIVATE, start_time=datetime(2025, 3, 10, 8, tzinfo=UTC))

        zones = streams_service.get_activity_streams(activity.id, user.id, db).heart_rate_zones

        # 204 bpm is worth 196.5 ten years on: 80% is 157.2, and would be 156.8 of 196.
        assert zones is not None
        assert zones.zones[3].low == pytest.approx(157.2, abs=0.05)
        assert zones.zones[3].high == pytest.approx(176.8, abs=0.05)

    def test_the_estimated_max_heart_rate_uses_the_age_on_the_activitys_day(self, db):
        user = make_user(db, birthdate=date(1990, 1, 1))
        today = _shared(db, user, _VISIBILITY.PRIVATE, start_time=datetime(2025, 3, 10, 8, tzinfo=UTC))
        two_years_earlier = _shared(db, user, _VISIBILITY.PRIVATE, start_time=datetime(2023, 3, 10, 8, tzinfo=UTC))

        zones_today = streams_service.get_activity_streams(today.id, user.id, db).heart_rate_zones
        zones_earlier = streams_service.get_activity_streams(two_years_earlier.id, user.id, db).heart_rate_zones

        assert zones_today is not None
        assert zones_earlier is not None
        assert zones_today.zones[-1].low == 166.5  # 220 - 35 = 185
        assert zones_earlier.zones[-1].low == 168.3  # 220 - 33 = 187, two bpm higher

    def test_the_activitys_day_is_read_in_the_zone_it_was_recorded_in(self, db):
        user = make_user(db, birthdate=date(1990, 3, 11))
        # 23:30 UTC on 10 March is already 11 March in Tokyo: the athlete's 35th birthday.
        activity = _shared(
            db, user, _VISIBILITY.PRIVATE, start_time=datetime(2025, 3, 10, 23, 30, tzinfo=UTC), timezone="Asia/Tokyo"
        )

        zones = streams_service.get_activity_streams(activity.id, user.id, db).heart_rate_zones

        assert zones is not None
        assert zones.zones[-1].low == 166.5  # 220 - 35 on the local day, not 220 - 34

    def test_an_activity_without_a_heart_rate_has_no_zones(self, db, owner):
        activity = make_activity(db, owner.id)
        make_samples(db, activity, _OFFSETS, power=[1.0] * 6)

        assert streams_service.get_activity_streams(activity.id, owner.id, db).heart_rate_zones is None

    def test_a_follower_gets_the_zones_of_the_owners_max_heart_rate_when_the_start_time_is_hidden(
        self, db, owner, follower
    ):
        activity = _shared(db, owner, hide_start_time=True)

        streams = streams_service.get_activity_streams(activity.id, follower.id, db)

        assert streams.heart_rate_zones is not None
        assert streams.heart_rate_zones.zones[0] == _ZONE_1.model_copy(update={"high": None})

    def test_the_owner_gets_the_bounds_of_every_zone_but_the_open_ends(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        zones = streams_service.get_activity_streams(activity.id, owner.id, db).heart_rate_zones

        assert zones is not None
        assert [(z.low, z.high) for z in zones.zones] == [
            (None, 120.0),
            (120.0, 140.0),
            (140.0, 160.0),
            (160.0, 180.0),
            (180.0, None),
        ]

    def test_a_follower_gets_the_time_in_each_zone_without_any_bound(self, db, owner, follower):
        activity = _shared(db, owner)

        seen = streams_service.get_activity_streams(activity.id, follower.id, db).heart_rate_zones
        own = streams_service.get_activity_streams(activity.id, owner.id, db).heart_rate_zones

        assert seen is not None
        assert own is not None
        assert seen.method == own.method
        assert all(zone.low is None and zone.high is None for zone in seen.zones)
        assert [(z.zone, z.time_seconds, z.percent) for z in seen.zones] == [
            (z.zone, z.time_seconds, z.percent) for z in own.zones
        ]

    def test_hiding_the_heart_rate_hides_its_zones_from_a_follower_and_not_from_the_owner(self, db, owner, follower):
        activity = _shared(db, owner, hide_hr=True)

        assert streams_service.get_activity_streams(activity.id, follower.id, db).heart_rate_zones is None
        assert streams_service.get_activity_streams(activity.id, owner.id, db).heart_rate_zones is not None


_ZONE_FIELDS = ("heart_rate_zones", "power_zones", "pace_zones")


def _zone_fields(streams) -> dict[str, streams_schema.ZoneBreakdown | None]:
    """The three zone breakdowns of a response, by field name."""
    return {name: getattr(streams, name) for name in _ZONE_FIELDS}


def _seconds(breakdown: streams_schema.ZoneBreakdown) -> list[int]:
    return [zone.time_seconds for zone in breakdown.zones]


@pytest.fixture
def athlete(db):
    """A user with a max heart rate for all sports, an FTP for cycling and running and a threshold pace for running."""
    user = make_user(db)
    make_threshold(db, user.id, value=200)
    make_threshold(db, user.id, metric="ftp", sport="bike", value=250)
    make_threshold(db, user.id, metric="ftp", sport="run", value=250)
    make_threshold(db, user.id, metric="threshold_pace", sport="run", value=300)
    return user


def _ride(db, user):
    """A ride with every channel, for the zones that default for cycling."""
    ride = make_activity(db, user.id, activity_type=activity_constants.ActivityType.RIDE.stored)
    make_samples(db, ride, _OFFSETS, **{name: values for name, (values, _) in _CHANNELS.items()})
    return ride


class TestHeartRateZoneSettings:
    def test_a_saved_set_replaces_the_default_heart_rate_zones(self, db, owner):
        make_threshold(db, owner.id, metric="threshold_hr", value=170)
        make_zone_set(db, owner.id, method="percent_threshold_hr", edges_percent=[85, 90, 95, 100])
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        zones = streams_service.get_activity_streams(activity.id, owner.id, db).heart_rate_zones

        assert zones is not None
        assert zones.method == "percent_threshold_hr"
        assert [(zone.low, zone.high) for zone in zones.zones] == [
            (None, 144.5),
            (144.5, 153.0),
            (153.0, 161.5),
            (161.5, 170.0),
            (170.0, None),
        ]
        # 100 and 130 bpm sit in zone 1, 150 in zone 2, and 170 (on the last edge) and 190 in zone 5; the last sample
        # holds no time.
        assert _seconds(zones) == [2, 1, 0, 0, 2]

    def test_the_default_zones_are_the_percent_max_hr_ones(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        zones = streams_service.get_activity_streams(activity.id, owner.id, db).heart_rate_zones

        assert zones is not None
        assert zones.method == "percent_max_hr"
        assert [zone.zone for zone in zones.zones] == [1, 2, 3, 4, 5]
        assert [zone.low for zone in zones.zones] == [None, 120.0, 140.0, 160.0, 180.0]
        assert [zone.high for zone in zones.zones] == [120.0, 140.0, 160.0, 180.0, None]

    def test_a_set_for_the_sport_wins_over_the_set_for_all_sports(self, db, owner):
        make_threshold(db, owner.id, metric="threshold_hr", value=170)
        make_zone_set(db, owner.id, method="percent_threshold_hr", edges_percent=[85, 90, 95, 100])
        make_zone_set(db, owner.id, sport="run")
        run = _shared(db, owner, _VISIBILITY.PRIVATE)
        ride = make_activity(db, owner.id, activity_type=activity_constants.ActivityType.RIDE.stored)
        make_samples(db, ride, _OFFSETS, heart_rate=_HR)

        run_zones = streams_service.get_activity_streams(run.id, owner.id, db).heart_rate_zones
        ride_zones = streams_service.get_activity_streams(ride.id, owner.id, db).heart_rate_zones

        assert run_zones is not None
        assert ride_zones is not None
        # The run set is 55, 65, 75 and 85 percent of the max heart rate of 200.
        assert (run_zones.method, [zone.low for zone in run_zones.zones]) == (
            "percent_max_hr",
            [None, 110.0, 130.0, 150.0, 170.0],
        )
        assert ride_zones.method == "percent_threshold_hr"

    def test_a_method_whose_anchor_is_unknown_gives_no_zones_and_does_not_fall_back(self, db, owner):
        make_zone_set(db, owner.id, method="percent_threshold_hr", edges_percent=[85, 90, 95, 100])
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        assert streams_service.get_activity_streams(activity.id, owner.id, db).heart_rate_zones is None


class TestPowerAndPaceZones:
    def test_a_ride_gets_the_default_power_zones_with_an_ftp_for_cycling(self, db, athlete):
        ride = _ride(db, athlete)

        zones = streams_service.get_activity_streams(ride.id, athlete.id, db).power_zones

        assert zones is not None
        assert zones.method == "percent_ftp"
        assert [zone.low for zone in zones.zones] == [None, 140.0, 190.0, 227.5, 265.0, 302.5, 377.5]
        assert [zone.high for zone in zones.zones] == [140.0, 190.0, 227.5, 265.0, 302.5, 377.5, None]
        # Every sample is between 250 and 255 W: Coggan's level 4, zone 4, for the five seconds they hold.
        assert _seconds(zones) == [0, 0, 0, 5, 0, 0, 0]

    def test_zero_power_counts_in_zone_1(self, db, athlete):
        activity = make_activity(db, athlete.id, activity_type=activity_constants.ActivityType.RIDE.stored)
        make_samples(db, activity, _OFFSETS, power=[0.0, 0.0, 0.0, 250.0, 250.0, 250.0])

        zones = streams_service.get_activity_streams(activity.id, athlete.id, db).power_zones

        assert zones is not None
        assert _seconds(zones) == [3, 0, 0, 2, 0, 0, 0]
        assert [zone.percent for zone in zones.zones] == [60.0, 0.0, 0.0, 40.0, 0.0, 0.0, 0.0]

    def test_power_zones_are_absent_without_an_ftp_for_the_sport(self, db, owner):
        ride = _ride(db, owner)

        assert streams_service.get_activity_streams(ride.id, owner.id, db).power_zones is None

    def test_a_run_with_power_and_a_run_ftp_gets_the_stryd_power_zones_without_a_set(self, db, athlete):
        run = _shared(db, athlete, _VISIBILITY.PRIVATE)

        zones = streams_service.get_activity_streams(run.id, athlete.id, db).power_zones

        assert zones is not None
        assert zones.method == "percent_ftp"
        assert [zone.low for zone in zones.zones] == [None, 200.0, 225.0, 250.0, 287.5]
        assert len(zones.zones) == 5
        # Every sample is between 250 and 255 W, at the FTP of 250: Stryd's interval zone, zone 4.
        assert _seconds(zones) == [0, 0, 0, 5, 0]

    @pytest.mark.parametrize("sport", [None, "run"])
    def test_a_saved_power_set_gives_a_run_power_zones_from_the_run_ftp(self, db, athlete, sport):
        make_zone_set(db, athlete.id, kind="power", sport=sport, method="percent_ftp", edges_percent=[80, 100])
        run = _shared(db, athlete, _VISIBILITY.PRIVATE)

        zones = streams_service.get_activity_streams(run.id, athlete.id, db).power_zones

        assert zones is not None
        assert zones.method == "percent_ftp"
        assert [zone.low for zone in zones.zones] == [None, 200.0, 250.0]
        # Every sample is between 250 and 255 W, at or above the FTP of 250: the top zone for the five seconds.
        assert _seconds(zones) == [0, 0, 5]

    def test_a_ride_with_speed_gets_no_pace_zones(self, db, athlete):
        ride = _ride(db, athlete)

        assert streams_service.get_activity_streams(ride.id, athlete.id, db).pace_zones is None

    def test_run_pace_zones_appear_with_a_threshold_pace_and_ascend_in_metres_per_second(self, db, athlete):
        activity = _shared(db, athlete, _VISIBILITY.PRIVATE)

        zones = streams_service.get_activity_streams(activity.id, athlete.id, db).pace_zones

        assert zones is not None
        assert zones.method == "percent_threshold_pace"
        assert len(zones.zones) == 7
        assert zones.zones[0].low is None
        assert zones.zones[-1].high is None
        edges = [zone.high for zone in zones.zones[:-1]]
        assert edges == sorted(edges)
        # 129 percent of a 300 s/km pace is 387 s/km, 2.584 m/s; 89 percent is 267 s/km, 3.745 m/s.
        assert edges[0] == pytest.approx(1000 / 387)
        assert edges[-1] == pytest.approx(1000 / 267)
        assert [zone.low for zone in zones.zones[1:]] == edges
        # 2 m/s is in zone 1; 4, 5 and 8 m/s are in zone 7; the standstill holds its second out of the count.
        assert _seconds(zones) == [1, 0, 0, 0, 0, 0, 3]

    def test_pace_zones_are_absent_without_a_threshold_pace_for_the_sport(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        assert streams_service.get_activity_streams(activity.id, owner.id, db).pace_zones is None

    def test_swim_pace_zones_are_absent_without_a_swim_set_and_present_with_one(self, db, owner):
        make_threshold(db, owner.id, metric="css", sport="swim", value=100)
        swim = make_activity(db, owner.id, activity_type=activity_constants.ActivityType.LAP_SWIMMING.stored)
        make_samples(db, swim, _OFFSETS, speed=[4.0, 2.0, 0.0, 5.0, 8.0, 4.0])

        assert streams_service.get_activity_streams(swim.id, owner.id, db).pace_zones is None

        make_zone_set(db, owner.id, kind="pace", sport="swim", method="percent_css", edges_percent=[115, 105, 95])

        zones = streams_service.get_activity_streams(swim.id, owner.id, db).pace_zones

        assert zones is not None
        assert zones.method == "percent_css"
        assert [zone.low for zone in zones.zones[1:]] == pytest.approx([10000 / 11500, 10000 / 10500, 10000 / 9500])
        assert zones.zones[0].low is None
        assert _seconds(zones) == [0, 0, 0, 4]

    def test_an_activity_with_none_of_the_three_channels_looks_up_no_zones(self, db, owner, monkeypatch):
        def refuse(*args, **kwargs):
            raise AssertionError("the zones in force were looked up")

        monkeypatch.setattr(streams_service.training_zones_integration, "zones_in_force", refuse)
        activity = make_activity(db, owner.id)
        make_samples(db, activity, _OFFSETS, cadence=[85.0] * 6)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert _zone_fields(streams) == {name: None for name in _ZONE_FIELDS}

    def test_a_hidden_channel_is_not_binned_so_its_lookup_is_skipped_when_it_is_the_only_one(
        self, db, owner, follower, monkeypatch
    ):
        def refuse(*args, **kwargs):
            raise AssertionError("the zones in force were looked up")

        monkeypatch.setattr(streams_service.training_zones_integration, "zones_in_force", refuse)
        activity = make_activity(db, owner.id, visibility=_VISIBILITY.FOLLOWERS, hide_hr=True)
        make_samples(db, activity, _OFFSETS, heart_rate=_HR)

        streams = streams_service.get_activity_streams(activity.id, follower.id, db)

        assert streams.heart_rate_zones is None

    def test_the_zones_count_every_sample_whatever_the_bound(self, db, athlete):
        activity = _shared(db, athlete, _VISIBILITY.PRIVATE)

        whole = streams_service.get_activity_streams(activity.id, athlete.id, db)
        reduced = streams_service.get_activity_streams(activity.id, athlete.id, db, max_points=2)

        assert _zone_fields(reduced) == _zone_fields(whole)
        assert all(zones is not None for zones in _zone_fields(reduced).values())


class TestHiddenZones:
    @pytest.mark.parametrize(
        ("flag", "withheld"),
        [
            ("hide_hr", {"heart_rate_zones"}),
            ("hide_power", {"power_zones"}),
            ("hide_pace", {"pace_zones"}),
            ("hide_speed", {"pace_zones"}),
        ],
    )
    def test_a_hidden_channel_gives_a_follower_no_zones_of_its_own_and_the_owner_all_of_them(
        self, db, athlete, follower, flag, withheld
    ):
        make_follow(db, follower.id, athlete.id, accepted=True)
        activity = _shared(db, athlete, **{flag: True})

        as_follower = streams_service.get_activity_streams(activity.id, follower.id, db)
        as_owner = streams_service.get_activity_streams(activity.id, athlete.id, db)

        assert {name for name, zones in _zone_fields(as_follower).items() if zones is None} == withheld
        assert all(zones is not None for zones in _zone_fields(as_owner).values())

    def test_a_public_reader_gets_no_zones_of_a_hidden_channel(self, db, athlete):
        edit_server_settings(db, public_shareable_links=True)
        activity = _shared(db, athlete, _VISIBILITY.PUBLIC, hide_hr=True, hide_power=True)

        streams = streams_service.get_public_activity_streams(activity.id, db)

        assert {name for name, zones in _zone_fields(streams).items() if zones is None} == {
            "heart_rate_zones",
            "power_zones",
        }

    @pytest.mark.parametrize("flag", ["hide_pace", "hide_speed"])
    def test_a_public_reader_gets_no_pace_zones_when_the_pace_or_the_speed_is_hidden(self, db, athlete, flag):
        edit_server_settings(db, public_shareable_links=True)
        activity = _shared(db, athlete, _VISIBILITY.PUBLIC, **{flag: True})

        streams = streams_service.get_public_activity_streams(activity.id, db)

        assert streams.pace_zones is None
        assert streams.heart_rate_zones is not None
        assert streams.power_zones is not None


def _long(db, owner, activity_type=_ACTIVITY_TYPE.RIDE, visibility=_VISIBILITY.FOLLOWERS, without=(), **flags):
    """An hour and a half at a steady output, with a heart rate 5 % higher over its second half."""
    warm_up, half = decoupling.WARM_UP_SECONDS, 40 * 60
    count = warm_up + 2 * half + 1
    channels = {
        "heart_rate": [140.0] * (warm_up + half) + [147.0] * (half + 1),
        "power": [200.0] * count,
        "speed": [3.0] * count,
        "distance": [3.0 * second for second in range(count)],
        "elevation": [50.0] * count,
    }
    activity = make_activity(db, owner.id, activity_type=activity_type.stored, visibility=visibility, **flags)
    make_samples(
        db,
        activity,
        [second * 1000 for second in range(count)],
        **{name: values for name, values in channels.items() if name not in without},
    )
    return activity


class TestDecoupling:
    @pytest.mark.parametrize(
        ("activity_type", "without"),
        [(_ACTIVITY_TYPE.RIDE, ()), (_ACTIVITY_TYPE.RUN, ()), (_ACTIVITY_TYPE.RUN, ("power",))],
    )
    def test_a_long_steady_effort_has_the_share_of_efficiency_it_lost(
        self, db, owner, follower, activity_type, without
    ):
        activity = _long(db, owner, activity_type, without=without)

        for reader in (owner, follower):
            streams = streams_service.get_activity_streams(activity.id, reader.id, db)
            assert streams.decoupling_percent == pytest.approx(4.76, abs=0.02)
            assert streams.decoupling_percent == round(streams.decoupling_percent, 2)

    @pytest.mark.parametrize(
        ("activity_type", "without"),
        [
            (_ACTIVITY_TYPE.RIDE, ("power",)),
            (_ACTIVITY_TYPE.WALK, ("power",)),
            (_ACTIVITY_TYPE.RIDE, ("heart_rate",)),
        ],
    )
    def test_there_is_none_without_an_output_to_compare_or_a_heart_rate(self, db, owner, activity_type, without):
        activity = _long(db, owner, activity_type, without=without)

        assert streams_service.get_activity_streams(activity.id, owner.id, db).decoupling_percent is None

    def test_a_short_activity_has_none(self, db, owner):
        activity = _shared(db, owner)

        assert streams_service.get_activity_streams(activity.id, owner.id, db).decoupling_percent is None

    def test_it_counts_every_sample_whatever_the_bound(self, db, owner):
        activity = _long(db, owner)

        whole = streams_service.get_activity_streams(activity.id, owner.id, db)
        reduced = streams_service.get_activity_streams(activity.id, owner.id, db, max_points=2)

        assert reduced.decoupling_percent == whole.decoupling_percent

    @pytest.mark.parametrize(
        ("without", "flag", "hidden"),
        [
            ((), "hide_hr", True),
            ((), "hide_power", True),
            ((), "hide_speed", False),
            ((), "hide_elevation", False),
            (("power",), "hide_hr", True),
            (("power",), "hide_speed", True),
            (("power",), "hide_pace", True),
            (("power",), "hide_elevation", True),
            (("power",), "hide_power", False),
        ],
    )
    def test_hiding_a_channel_it_is_made_from_hides_it_from_everyone_but_the_owner(
        self, db, owner, follower, without, flag, hidden
    ):
        edit_server_settings(db, public_shareable_links=True)
        activity = _long(db, owner, _ACTIVITY_TYPE.RUN, _VISIBILITY.PUBLIC, without, **{flag: True})

        as_owner = streams_service.get_activity_streams(activity.id, owner.id, db)
        as_follower = streams_service.get_activity_streams(activity.id, follower.id, db)
        as_public = streams_service.get_public_activity_streams(activity.id, db)

        assert as_owner.decoupling_percent is not None
        assert (as_follower.decoupling_percent is None) is hidden
        assert (as_public.decoupling_percent is None) is hidden

    def test_a_locked_activity_has_none(self, db):
        user = make_user(db, activity_detail_days=30)
        start = datetime.now(UTC) - timedelta(days=40)
        locked = _long(db, user, start_time=start, end_time=start + timedelta(hours=2))

        streams = streams_service.get_activity_streams(locked.id, user.id, db)

        assert (streams.detail_locked, streams.decoupling_percent) == (True, None)


class TestTrimmed:
    """What a trim window does to every read of an activity's samples."""

    @staticmethod
    def _trimmed(db, owner, start_ms, end_ms, **flags):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE, **flags)
        set_activity_trim_window(db, activity.id, start_ms, end_ms)
        return activity

    def test_only_the_window_is_served_and_its_offsets_count_from_the_first_kept_sample(self, db, owner):
        activity = self._trimmed(db, owner, 1000, 3000)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert streams.offsets_ms == [0, 1000, 2000]
        assert streams.heart_rate == [130.0, 150.0, 170.0]
        assert streams.latitude == [38.5, 39.0, 39.5]

    def test_an_untrimmed_activity_serves_every_sample(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PRIVATE)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert streams.offsets_ms == _OFFSETS

    def test_the_heart_rate_zones_are_the_kept_samples_own(self, db, owner):
        whole = streams_service.get_activity_streams(_shared(db, owner, _VISIBILITY.PRIVATE).id, owner.id, db)
        activity = self._trimmed(db, owner, 3000, 5000)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert streams.heart_rate_zones is not None and whole.heart_rate_zones is not None
        assert _zone_seconds(streams.heart_rate_zones) < _zone_seconds(whole.heart_rate_zones)
        assert sum(zone.percent for zone in streams.heart_rate_zones.zones) == pytest.approx(100.0)

    def test_the_window_is_applied_before_downsampling(self, db, owner):
        whole = streams_service.get_activity_streams(
            _shared(db, owner, _VISIBILITY.PRIVATE).id, owner.id, db, max_points=2
        )
        activity = self._trimmed(db, owner, 1000, 3000)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db, max_points=2)

        # Only the window's three samples are averaged into two buckets, so the served series stays inside it.
        # Applied after downsampling, the buckets would still span every sample of the recording.
        assert (streams.offsets_ms, streams.heart_rate) == ([0, 1500], [130.0, 160.0])
        assert whole.offsets_ms == [1000, 4000]
        assert whole.heart_rate == [pytest.approx(380 / 3), pytest.approx(550 / 3)]

    def test_a_window_that_keeps_nothing_serves_an_empty_timeline(self, db, owner):
        activity = self._trimmed(db, owner, 20_000, 30_000)

        streams = streams_service.get_activity_streams(activity.id, owner.id, db)

        assert streams.offsets_ms == []
        assert streams.heart_rate is None
        assert streams.heart_rate_zones is None

    def test_a_public_reader_of_a_hidden_channel_still_gets_the_trimmed_timeline(self, db, owner):
        edit_server_settings(db, public_shareable_links=True)
        activity = _shared(db, owner, _VISIBILITY.PUBLIC, hide_hr=True)
        set_activity_trim_window(db, activity.id, 1000, 3000)

        streams = streams_service.get_public_activity_streams(activity.id, db)

        assert streams.offsets_ms == [0, 1000, 2000]
        assert streams.heart_rate is None


class TestPublic:
    @pytest.fixture(autouse=True)
    def _links_on(self, db):
        edit_server_settings(db, public_shareable_links=True)

    def test_a_public_activity_serves_the_channels_its_flags_leave_visible(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PUBLIC, hide_map=True, hide_start_time=True)

        streams = streams_service.get_public_activity_streams(activity.id, db)

        assert streams.offsets_ms == _OFFSETS
        assert _withheld(streams) == {"latitude", "longitude"}

    def test_a_public_reader_gets_the_zones_of_the_owners_activity_day_when_the_start_time_and_zone_are_hidden(
        self, db
    ):
        user = make_user(db, birthdate=date(1990, 3, 11))
        # 23:30 UTC on 10 March is 11 March in Tokyo: the owner's 35th birthday, so 220 - 35 = 185 and zone 5 starts
        # at 166.5 bpm. Read on 10 March, the max would be 186 and zone 5 would start at 167.4 bpm.
        activity = make_activity(
            db,
            user.id,
            visibility=_VISIBILITY.PUBLIC,
            total_timer_time=100.0,
            hide_start_time=True,
            hide_location=True,
            start_time=datetime(2025, 3, 10, 23, 30, tzinfo=UTC),
            end_time=datetime(2025, 3, 11, 0, 30, tzinfo=UTC),
            timezone="Asia/Tokyo",
        )
        make_samples(db, activity, [0, 1000, 2000], heart_rate=[100.0, 167.0, 167.0])

        zones = streams_service.get_public_activity_streams(activity.id, db).heart_rate_zones

        # The bounds are withheld, but the time in each zone still shows the day: 167 bpm is zone 5 only on 11 March.
        assert zones is not None
        assert [zone.time_seconds for zone in zones.zones] == [1, 0, 0, 0, 1]
        assert all(zone.low is None and zone.high is None for zone in zones.zones)

    def test_a_public_reader_gets_the_zones_without_bounds_when_the_start_time_is_hidden(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PUBLIC, hide_start_time=True)

        streams = streams_service.get_public_activity_streams(activity.id, db)

        assert streams.heart_rate_zones is not None
        assert streams.heart_rate_zones.zones[0] == _ZONE_1.model_copy(update={"high": None})

    def test_a_public_reader_is_never_the_owner_whoever_the_activity_belongs_to(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PUBLIC, hide_hr=True)

        streams = streams_service.get_public_activity_streams(activity.id, db, max_points=3)

        assert (streams.heart_rate, streams.heart_rate_zones) == (None, None)
        assert len(streams.offsets_ms) == 3

    @pytest.mark.parametrize("visibility", [_VISIBILITY.FOLLOWERS, _VISIBILITY.PRIVATE])
    def test_an_activity_that_is_not_public_is_not_found(self, db, owner, visibility):
        activity = _shared(db, owner, visibility)

        with pytest.raises(core_exceptions.NotFoundError):
            streams_service.get_public_activity_streams(activity.id, db)

    def test_an_unknown_activity_is_not_found(self, db):
        with pytest.raises(core_exceptions.NotFoundError):
            streams_service.get_public_activity_streams(uuid.uuid4(), db)

    def test_turning_public_links_off_serves_nothing(self, db, owner):
        activity = _shared(db, owner, _VISIBILITY.PUBLIC)
        edit_server_settings(db, public_shareable_links=False)

        with pytest.raises(core_exceptions.NotFoundError):
            streams_service.get_public_activity_streams(activity.id, db)
