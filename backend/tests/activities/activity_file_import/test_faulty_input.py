"""Minor faults in a file cost only the faulty value, and bad values do not become metrics."""

from datetime import UTC, datetime, timedelta

import pytest

import core.exceptions as core_exceptions
import modules.activities.activity_file_import.fit_decoder as fit_decoder
import modules.activities.activity_file_import.gpx_decoder as gpx_decoder
import modules.activities.activity_file_import.recording as recording
import modules.activities.activity_file_import.tcx_decoder as tcx_decoder
from modules.activities.activity.constants import ActivityType
from tests.activities.activity_file_import import fit_files
from tests.activities.activity_file_import.assembled import assemble_recording, make_recording, session

_T0 = datetime(2026, 6, 20, 10, 0, tzinfo=UTC)


def _at(second: float) -> datetime:
    return _T0 + timedelta(seconds=second)


def _tcx(tmp_path, *activities: str):
    path = tmp_path / "a.tcx"
    path.write_text(
        '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">'
        f"<Activities>{''.join(activities)}</Activities></TrainingCenterDatabase>"
    )
    return tcx_decoder.decode_tcx(str(path))


def _activity(identifier: str, seconds: range | tuple = (), notes: str = "") -> str:
    points = "".join(f"<Trackpoint><Time>{_at(s):%Y-%m-%dT%H:%M:%SZ}</Time></Trackpoint>" for s in seconds)
    track = f'<Lap StartTime="{identifier}"><Track>{points}</Track></Lap>' if points else ""
    return f'<Activity Sport="Running"><Id>{identifier}</Id>{track}{notes}</Activity>'


class TestTcxStructure:
    @pytest.mark.parametrize("identifier", ["2026-06-20T02:00:00Z", "2026-06-20T10:00:04Z"])
    def test_an_id_that_does_not_lead_into_the_trackpoints_is_not_the_start(self, tmp_path, identifier):
        decoded = _tcx(tmp_path, _activity(identifier, range(10)))

        assert decoded.sessions[0].start_time == _T0

    def test_an_id_just_before_the_first_trackpoint_is_the_start(self, tmp_path):
        decoded = _tcx(tmp_path, _activity("2026-06-20T09:59:58Z", range(10)))

        assert decoded.sessions[0].start_time == _at(-2)

    def test_an_activity_without_trackpoints_is_skipped(self, tmp_path):
        decoded = _tcx(tmp_path, _activity("2026-06-20T09:00:00Z"), _activity("2026-06-20T10:00:00Z", range(10)))

        assert len(decoded.sessions) == 1

    def test_a_file_with_no_trackpoint_at_all_is_refused(self, tmp_path):
        with pytest.raises(core_exceptions.InvalidInputError, match="no activity start or end time"):
            _tcx(tmp_path, _activity("2026-06-20T09:00:00Z"))


class TestLongText:
    def test_long_notes_names_and_creators_are_cut_to_what_an_activity_holds(self):
        recorded = make_recording(
            session([{"time": _at(0)}, {"time": _at(10)}]),
            fmt="tcx",
            description="d" * 3000,
            name="n" * 300,
            product="p" * 300,
        )

        (payload,) = assemble_recording(recorded)

        activity = payload.activity
        assert (len(activity.description), len(activity.name), len(activity.tracker_model)) == (2500, 250, 250)


class TestZeroDeviceSpeed:
    def test_a_speed_that_is_always_zero_is_derived_from_the_positions(self):
        rows = [{"time": _at(i), "lat": 41.0 + i * 3 / 111_195, "lon": 10.0, "speed": 0.0} for i in range(101)]

        (payload,) = assemble_recording(make_recording(session(rows), fmt="gpx"))

        assert payload.activity.distance == pytest.approx(300, abs=3)
        assert payload.activity.max_speed == pytest.approx(3, abs=0.1)

    def test_a_device_summary_speed_of_zero_is_missing_and_computed_from_the_samples(self):
        rows = [{"time": _at(i), "lat": 41.0 + i * 3 / 111_195, "lon": 10.0} for i in range(101)]
        summary = recording.DeviceSummary(avg_speed=0.0, max_speed=0.0)

        (payload,) = assemble_recording(make_recording(session(rows, summary=summary), fmt="fit"))

        assert payload.activity.average_speed == pytest.approx(3, abs=0.1)
        assert payload.activity.max_speed == pytest.approx(3, abs=0.1)

    def test_a_device_timer_of_zero_is_missing_and_computed_from_the_samples(self):
        rows = [{"time": _at(i), "lat": 41.0 + i * 3 / 111_195, "lon": 10.0} for i in range(101)]
        summary = recording.DeviceSummary(total_timer_time=0.0, total_elapsed_time=0.0)

        (payload,) = assemble_recording(make_recording(session(rows, summary=summary), fmt="fit"))

        assert payload.activity.total_timer_time == pytest.approx(100, abs=1)
        assert payload.activity.pace == pytest.approx(1 / 3, abs=0.01)


class TestSparseStandingStill:
    def test_jitter_at_a_stop_sampled_every_30_seconds_is_not_moving(self):
        rows = [{"time": _at(i * 30), "lat": 41.0 + (i % 2) * 5 / 111_195, "lon": 10.0} for i in range(21)]

        (payload,) = assemble_recording(make_recording(session(rows), fmt="gpx"))

        assert payload.activity.distance == 0


class TestExcludedValuesKeepTheirTime:
    def test_a_cadence_of_zero_gives_its_time_to_no_other_sample(self):
        cadence = [60] * 9 + [120] + [0] * 20 + [60] * 10
        rows = [{"time": _at(i), "cadence": value} for i, value in enumerate(cadence)]

        (payload,) = assemble_recording(make_recording(session(rows, sport="cycling")))

        assert payload.activity.average_cad == 63


class TestTheLastSampleOfALap:
    def test_it_holds_until_the_next_laps_first_sample(self):
        rows = [{"time": _at(s), "heart_rate": hr} for s, hr in ((0, 100), (10, 200), (20, 150), (30, 150))]
        laps = (
            recording.Lap(start_time=_at(0), total_elapsed_time=20),
            recording.Lap(start_time=_at(20), total_elapsed_time=10),
        )

        (payload,) = assemble_recording(make_recording(session(rows, laps=laps)))

        assert payload.components["laps"][0]["avg_heart_rate"] == 150

    @pytest.mark.parametrize("sport", ["cycling", "running"])
    def test_a_device_lap_power_or_cadence_of_zero_is_missing_and_computed_from_the_samples(self, sport):
        rows = [{"time": _at(s), "power": 200, "cadence": 80} for s in range(61)]
        laps = (
            recording.Lap(
                start_time=_at(0),
                total_elapsed_time=60,
                avg_power=0,
                max_power=0,
                normalized_power=0,
                avg_cadence=0,
                max_cadence=0,
            ),
        )

        (payload,) = assemble_recording(make_recording(session(rows, sport=sport, laps=laps)))

        lap = payload.components["laps"][0]
        cadence = 160 if sport == "running" else 80
        assert (lap["avg_power"], lap["max_power"], lap["normalized_power"]) == (200, 200, 200)
        assert (lap["avg_cadence"], lap["max_cadence"]) == (cadence, cadence)


class TestImpossibleAltitude:
    @pytest.mark.parametrize("bad", ["-32768", "1e308"])
    def test_it_adds_no_climbing(self, tmp_path, bad):
        points = "".join(
            f"<Trackpoint><Time>{_at(i):%Y-%m-%dT%H:%M:%SZ}</Time>"
            f"<AltitudeMeters>{bad if i == 50 else 100}</AltitudeMeters></Trackpoint>"
            for i in range(101)
        )
        decoded = _tcx(
            tmp_path,
            '<Activity Sport="Running"><Id>2026-06-20T10:00:00Z</Id>'
            f'<Lap StartTime="2026-06-20T10:00:00Z"><Track>{points}</Track></Lap></Activity>',
        )

        (payload,) = assemble_recording(decoded)

        assert (payload.activity.elevation_gain, payload.activity.elevation_loss) == (0, 0)


class TestAutomaticLapLimit:
    def test_a_file_that_would_cut_more_laps_than_a_file_may_hold_is_refused(self, monkeypatch):
        monkeypatch.setattr(recording, "MAX_LAPS_PER_FILE", 3)
        rows = [{"time": _at(i), "distance": i * 600.0} for i in range(11)]

        with pytest.raises(core_exceptions.InvalidInputError, match="more than 3 laps"):
            assemble_recording(make_recording(session(rows)))


def test_a_single_activity_typed_multisport_is_not_a_multisport_without_legs():
    rows = [{"time": _at(0)}, {"time": _at(10)}]

    (payload,) = assemble_recording(make_recording(session(rows, sport="multisport"), fmt="gpx"))

    assert payload.activity.activity_type == ActivityType.WORKOUT


class TestFitSessionsStartingTogether:
    @staticmethod
    def _decode(tmp_path, *elapsed: int):
        sessions = [
            fit_files.message("session", index, timestamp=_at(60), start_time=_T0, total_elapsed_time=seconds, sport=1)
            for index, seconds in enumerate(elapsed)
        ]
        path = tmp_path / "a.fit"
        path.write_bytes(fit_files.fit_file(*sessions))
        return fit_decoder.decode_fit(str(path))

    def test_a_session_of_no_duration_beside_another_is_dropped(self, tmp_path):
        decoded = self._decode(tmp_path, 0, 60)

        assert [s.summary.total_elapsed_time for s in decoded.sessions] == [60]

    def test_two_sessions_with_a_duration_are_still_refused(self, tmp_path):
        with pytest.raises(core_exceptions.InvalidInputError, match="start at the same time"):
            self._decode(tmp_path, 30, 60)


class TestImplausibleNumbers:
    """A number no device can record costs only that value; it never fails the file or reaches a metric."""

    @staticmethod
    def _fit_second(moment: datetime) -> int:
        return int((moment - fit_files._FIT_EPOCH).total_seconds())

    def test_a_fit_file_with_infinite_or_huge_values_keeps_the_rest(self, tmp_path):
        records = [
            fit_files.raw_message(
                20,
                [(253, 0x86, self._fit_second(_at(second))), (3, 0x88, float("inf")), (7, 0x84, 200)],
                local_type=1,
                with_definition=second == 0,
            )
            for second in range(60)
        ]
        session = fit_files.raw_message(
            18,
            [
                (253, 0x86, self._fit_second(_at(60))),
                (2, 0x86, self._fit_second(_T0)),
                (7, 0x89, 1e300),
                (11, 0x8F, 2**63),
                (5, 0x00, 1),
            ],
            local_type=2,
        )
        path = tmp_path / "a.fit"
        path.write_bytes(fit_files.fit_file(*records, session))

        decoded = fit_decoder.decode_fit(str(path))
        (payload,) = assemble_recording(decoded)

        (decoded_session,) = decoded.sessions
        assert set(decoded_session.samples.heart_rate) == {None}
        assert (decoded_session.summary.total_elapsed_time, decoded_session.summary.calories) == (None, None)
        assert payload.activity.total_elapsed_time == 59
        assert payload.activity.calories is None
        assert payload.activity.average_power == 200

    def test_a_tcx_file_with_huge_lap_and_trackpoint_values_keeps_the_rest(self, tmp_path):
        points = "".join(
            f"<Trackpoint><Time>{_at(i):%Y-%m-%dT%H:%M:%SZ}</Time>"
            f"<DistanceMeters>{'1e300' if i == 30 else i * 3}</DistanceMeters></Trackpoint>"
            for i in range(61)
        )
        lap = (
            '<Lap StartTime="2026-06-20T10:00:00Z"><TotalTimeSeconds>1e300</TotalTimeSeconds>'
            "<DistanceMeters>-5</DistanceMeters><Calories>1e300</Calories>"
            f"<AverageHeartRateBpm><Value>1e300</Value></AverageHeartRateBpm><Track>{points}</Track></Lap>"
        )
        decoded = _tcx(tmp_path, f'<Activity Sport="Running"><Id>2026-06-20T10:00:00Z</Id>{lap}</Activity>')

        (payload,) = assemble_recording(decoded)

        activity = payload.activity
        assert (activity.distance, activity.calories, activity.average_hr) == (180, None, None)
        assert activity.total_elapsed_time == 60

    def test_a_gpx_file_with_huge_calories_has_no_calories(self, tmp_path):
        points = "".join(
            f"<trkpt lat='41.0' lon='{10 + i / 100_000}'><time>{_at(i):%Y-%m-%dT%H:%M:%SZ}</time></trkpt>"
            for i in range(10)
        )
        path = tmp_path / "a.gpx"
        path.write_text(
            f"<gpx creator='t'><trk><extensions><Calories>1e300</Calories></extensions>"
            f"<trkseg>{points}</trkseg></trk></gpx>"
        )

        (payload,) = assemble_recording(gpx_decoder.decode_gpx(str(path)))

        assert payload.activity.calories is None
