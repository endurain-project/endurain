"""Tests that a stretch cut out of a session carries the values of the stretch and nothing else.

A trim names the samples between two instants and everything the session holds that falls inside them. The values of
the stretch are then read from what is kept: the totals of the whole recording no longer describe it, nor do those of a
lap it cuts into, so what cannot be read from the kept samples is left out rather than reported as the stretch's.
"""

from datetime import UTC, datetime, timedelta

import modules.activities.activity_file_import.recording as activity_file_import_recording
import modules.activities.activity_file_import.trim as activity_file_import_trim

_START = datetime(2026, 6, 20, 8, 0, 0, tzinfo=UTC)


def _session(**overrides: object) -> activity_file_import_recording.Session:
    samples = activity_file_import_recording.Samples(
        time=tuple(_START + timedelta(seconds=second) for second in range(0, 60, 10)),
        lat=(38.7, 38.7001, 38.7002, 38.7003, 38.7004, 38.7005),
        lon=(-9.1, -9.1001, -9.1002, -9.1003, -9.1004, -9.1005),
        altitude=(10.0, 11.0, 12.0, 13.0, 14.0, 15.0),
        distance=(100.0, 180.0, 260.0, 340.0, 420.0, 500.0),
        speed=(3.0, 3.0, 3.0, 3.0, 3.0, 3.0),
        heart_rate=(140, 142, 145, 150, 155, 160),
        cadence=(170.0, 170.0, 170.0, 170.0, 170.0, 170.0),
        power=(200, 200, 200, 200, 200, 200),
    )
    values: dict[str, object] = {
        "sport": "run",
        "start_time": _START,
        "samples": samples,
        "summary": activity_file_import_recording.DeviceSummary(
            distance=500.0, calories=90, total_cycles=1200, avg_heart_rate=99, max_heart_rate=99, workout_rpe=4
        ),
    }
    values.update(overrides)
    return activity_file_import_recording.Session(**values)


def _lap(start_offset: int, elapsed: float | None, **fields: object) -> activity_file_import_recording.Lap:
    return activity_file_import_recording.Lap(
        start_time=_START + timedelta(seconds=start_offset),
        total_elapsed_time=elapsed,
        total_timer_time=elapsed,
        total_distance=250.0,
        total_calories=40,
        avg_heart_rate=150,
        start_position_lat=38.7,
        **fields,
    )


class TestTrimSession:
    def test_the_window_keeps_the_samples_between_its_bounds_and_moves_the_start_to_the_first(self):
        session = _session()

        trimmed = activity_file_import_trim.trim_session(session, _START + timedelta(seconds=20), None)

        assert trimmed is not None
        assert trimmed.start_time == _START + timedelta(seconds=20)
        assert len(trimmed.samples) == 4
        assert trimmed.samples.time[-1] == session.samples.time[-1]

    def test_the_distance_counts_from_the_first_kept_sample(self):
        session = _session()

        trimmed = activity_file_import_trim.trim_session(session, _START + timedelta(seconds=20), None)

        # The device's counter ran on from the trimmed-away stretch; the assembly reads the last distance as the
        # session's distance, so it would store the whole recording's 500 m for a stretch of 260 m.
        assert trimmed is not None
        assert trimmed.samples.distance == (0.0, 80.0, 160.0, 240.0)

    def test_the_summary_keeps_only_what_no_sample_speaks_for(self):
        session = _session()

        trimmed = activity_file_import_trim.trim_session(session, _START + timedelta(seconds=20), None)

        assert trimmed is not None
        # The device's calories and cycle count are on no sample channel, so the stretch ends without them rather than
        # reporting the whole recording's; the athlete's own rating is the athlete's, whatever the stretch.
        assert trimmed.summary.calories is None
        assert trimmed.summary.total_cycles is None
        assert trimmed.summary.distance is None
        assert trimmed.summary.avg_heart_rate is None
        assert trimmed.summary.workout_rpe == 4

    def test_a_lap_the_window_leaves_whole_keeps_what_the_device_wrote_for_it(self):
        session = _session(laps=(_lap(20, 10.0),))

        trimmed = activity_file_import_trim.trim_session(session, _START + timedelta(seconds=20), None)

        assert trimmed is not None
        assert trimmed.laps[0].total_distance == 250.0
        assert trimmed.laps[0].avg_heart_rate == 150

    def test_a_lap_the_window_cuts_into_keeps_its_start_and_elapsed_time_and_learns_the_rest_from_the_samples(self):
        session = _session(laps=(_lap(0, 30.0),))

        trimmed = activity_file_import_trim.trim_session(session, _START + timedelta(seconds=10), None)

        assert trimmed is not None
        lap = trimmed.laps[0]
        assert lap.start_time == _START + timedelta(seconds=10)
        assert lap.total_elapsed_time == 20.0
        assert lap.total_distance is None
        assert lap.avg_heart_rate is None
        # Nothing computes a lap's energy from samples, so a cut lap ends without it rather than with the whole lap's.
        assert lap.total_calories is None
        assert lap.start_position_lat is None

    def test_a_lap_wholly_before_the_window_goes(self):
        session = _session(laps=(_lap(0, 10.0), _lap(30, 10.0)))

        trimmed = activity_file_import_trim.trim_session(session, _START + timedelta(seconds=20), None)

        assert trimmed is not None
        assert [lap.start_time for lap in trimmed.laps] == [_START + timedelta(seconds=30)]

    def test_the_pauses_that_explain_a_kept_stay_are_kept_whole(self):
        pauses = (
            activity_file_import_recording.Pause(start=_START, end=_START + timedelta(seconds=5)),
            activity_file_import_recording.Pause(
                start=_START + timedelta(seconds=25), end=_START + timedelta(seconds=30)
            ),
        )
        session = _session(pauses=pauses)

        trimmed = activity_file_import_trim.trim_session(session, _START + timedelta(seconds=20), None)

        assert trimmed is not None
        assert trimmed.pauses == (pauses[1],)

    def test_a_window_that_keeps_no_sample_keeps_no_session(self):
        session = _session()

        assert activity_file_import_trim.trim_session(session, _START + timedelta(seconds=61), None) is None

    def test_the_laps_of_a_cut_session_no_longer_speak_for_the_session(self):
        session = _session(laps=(_lap(0, 30.0), _lap(30, 30.0)))

        trimmed = activity_file_import_trim.trim_session(session, _START + timedelta(seconds=10), None)

        # The stretch begins inside the first lap, so its totals are read from its samples rather than from the laps.
        assert trimmed is not None
        assert not trimmed.laps_add_up
