"""Aerobic decoupling maths."""

import pytest

import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.decoupling as decoupling
import modules.activities.activity_streams.effort as effort

_WARM_UP = decoupling.WARM_UP_SECONDS
_LEAST = decoupling.MIN_SECONDS
_HALF = _LEAST // 2
_OUTPUT = decoupling.DecouplingOutput


def _samples(offsets: list[int] | None = None, **channels) -> activity_streams_contracts.ParsedSamples:
    """Return samples one second apart, or at the given seconds."""
    seconds = offsets or list(range(len(next(values for values in channels.values() if values is not None))))
    return activity_streams_contracts.ParsedSamples(offsets_ms=[s * 1000 for s in seconds], **channels)


def _halves(warm_up: float, first: float, second: float, half: int = _HALF) -> list[float]:
    """Return a channel with one value in the warm-up and one in each half; the last sample holds no time."""
    return [warm_up] * _WARM_UP + [first] * half + [second] * (half + 1)


def _ride(power: list[float | None], heart_rate: list[float | None]) -> float | None:
    return decoupling.decoupling_percent(_samples(power=power, heart_rate=heart_rate), _OUTPUT.POWER, on_foot=False)


class TestOutput:
    def test_power_is_the_output_when_there_is_any(self):
        samples = _samples(power=[0.0, 200.0], speed=[3.0, 3.0])

        assert decoupling.output_of(samples, is_run=True) is _OUTPUT.POWER
        assert decoupling.output_of(samples, is_run=False) is _OUTPUT.POWER

    @pytest.mark.parametrize("power", [None, [0.0, 0.0], [None, None]])
    def test_a_run_without_power_uses_the_speed(self, power):
        assert decoupling.output_of(_samples(power=power, speed=[3.0, 3.0]), is_run=True) is _OUTPUT.SPEED

    def test_another_sport_without_power_has_no_output(self):
        assert decoupling.output_of(_samples(speed=[8.0, 8.0]), is_run=False) is None

    def test_a_run_without_power_or_speed_has_no_output(self):
        assert decoupling.output_of(_samples(heart_rate=[150.0, 150.0]), is_run=True) is None


class TestPower:
    def test_a_heart_rate_that_does_not_move_at_the_same_power_is_no_decoupling(self):
        assert _ride(_halves(200, 200, 200), _halves(140, 140, 140)) == pytest.approx(0.0)

    def test_a_heart_rate_that_rises_at_the_same_power_is_the_share_of_efficiency_lost(self):
        # 200/140 in the first half and 200/147 in the second: 1 - 140/147.
        assert _ride(_halves(200, 200, 200), _halves(140, 140, 147)) == pytest.approx(4.76, abs=0.02)

    def test_a_power_that_falls_at_the_same_heart_rate_is_the_share_lost(self):
        assert _ride(_halves(200, 200, 190), _halves(140, 140, 140)) == pytest.approx(5.0, abs=0.02)

    def test_a_heart_rate_that_falls_gives_a_negative_value(self):
        assert _ride(_halves(200, 200, 200), _halves(140, 147, 140)) == pytest.approx(-5.0, abs=0.02)

    def test_the_warm_up_counts_for_nothing(self):
        assert _ride(_halves(90, 200, 200), _halves(100, 140, 140)) == pytest.approx(0.0)

    def test_there_is_none_with_less_than_the_least_time_after_the_warm_up(self):
        seconds = _WARM_UP + _LEAST

        # The last sample holds no time.
        assert _ride([200.0] * (seconds + 1), [140.0] * (seconds + 1)) is not None
        assert _ride([200.0] * seconds, [140.0] * seconds) is None

    def test_a_pause_adds_no_more_than_the_threshold(self):
        count = _WARM_UP + _LEAST - 100
        offsets = [*range(count), *range(count + 5000, count + 5050)]
        samples = _samples(offsets, power=[200.0] * len(offsets), heart_rate=[140.0] * len(offsets))

        assert decoupling.decoupling_percent(samples, _OUTPUT.POWER, on_foot=False) is None

    def test_a_pause_moves_no_time_from_one_half_to_the_other(self):
        power, heart_rate = _halves(200, 200, 200), _halves(140, 140, 147)
        # The pause's 15 s of threshold fall in the second half, a small share of it.
        offsets = [second + (3000 if second >= len(power) - 600 else 0) for second in range(len(power))]
        samples = _samples(offsets, power=power, heart_rate=heart_rate)

        assert decoupling.decoupling_percent(samples, _OUTPUT.POWER, on_foot=False) == pytest.approx(4.76, abs=0.05)

    def test_an_uneven_effort_has_none(self):
        count = _WARM_UP + _LEAST + 1
        uneven = [300.0 if (second // 120) % 2 else 100.0 for second in range(count)]
        nearly_even = [220.0 if (second // 120) % 2 else 180.0 for second in range(count)]

        assert _ride(uneven, [140.0] * count) is None
        assert _ride(nearly_even, [140.0] * count) is not None

    def test_coasting_counts_as_zero_power(self):
        count = _WARM_UP + _LEAST + 1
        # Ten seconds of coasting a minute through the second half take a sixth of its power away.
        power = [0.0 if second >= _WARM_UP + _HALF and second % 60 < 10 else 200.0 for second in range(count)]

        assert _ride(power, [140.0] * count) > 10

    def test_there_is_none_when_the_power_stops_with_the_warm_up(self):
        assert _ride(_halves(200, 0, 0), _halves(140, 140, 140)) is None

    def test_time_without_a_power_or_a_heart_rate_does_not_count(self):
        count = _WARM_UP + _LEAST + 1

        assert _ride([None if second < 60 else 200.0 for second in range(count)], [140.0] * count) is None
        assert _ride([200.0] * count, [0.0 if second < 60 else 140.0 for second in range(count)]) is None

    def test_a_recording_every_five_seconds_agrees_with_one_every_second(self):
        power, heart_rate = _halves(200, 200, 195), _halves(140, 140, 147)
        offsets = list(range(0, len(power), 5))
        sparse = _samples(offsets, power=power[::5], heart_rate=heart_rate[::5])

        assert decoupling.decoupling_percent(sparse, _OUTPUT.POWER, on_foot=False) == pytest.approx(
            _ride(power, heart_rate), abs=0.1
        )

    def test_there_is_none_without_a_heart_rate(self):
        count = _WARM_UP + _LEAST + 1

        assert decoupling.decoupling_percent(_samples(power=[200.0] * count), _OUTPUT.POWER, on_foot=False) is None

    def test_there_is_none_when_the_heart_rate_is_refused_as_covering_too_little(self):
        count = 3 * (_WARM_UP + _LEAST)
        heart_rate = [140.0 if second <= _WARM_UP + _LEAST else 0.0 for second in range(count)]

        assert _ride([200.0] * count, heart_rate) is None

    @pytest.mark.parametrize("output", list(_OUTPUT))
    def test_there_is_none_without_the_output(self, output):
        samples = _samples(heart_rate=_halves(140, 140, 140))

        assert decoupling.decoupling_percent(samples, output, on_foot=True) is None

    def test_there_is_none_without_samples(self):
        samples = activity_streams_contracts.ParsedSamples(offsets_ms=[], power=[], heart_rate=[])

        assert decoupling.decoupling_percent(samples, _OUTPUT.POWER, on_foot=False) is None


class TestSpeed:
    def _run(self, speed: list[float], heart_rate: list[float], slope: list[float] | None = None) -> float | None:
        distance = [0.0]
        for value in speed[:-1]:
            distance.append(distance[-1] + value)
        elevation = None
        if slope is not None:
            elevation = [0.0]
            for value, grade in zip(speed[:-1], slope[:-1], strict=True):
                elevation.append(elevation[-1] + value * grade)
        samples = _samples(speed=speed, heart_rate=heart_rate, distance=distance, elevation=elevation)
        return decoupling.decoupling_percent(samples, _OUTPUT.SPEED, on_foot=True)

    def test_a_heart_rate_that_rises_at_the_same_speed_is_the_share_of_efficiency_lost(self):
        assert self._run(_halves(3, 3, 3), _halves(140, 140, 147)) == pytest.approx(4.76, abs=0.02)

    def test_a_climb_run_slower_at_the_same_cost_is_no_decoupling(self):
        speed = _halves(3, 3, 3 / effort.minetti_ratio(0.02))
        value = self._run(speed, _halves(140, 140, 140), _halves(0, 0, 0.02))

        assert value == pytest.approx(0.0, abs=0.3)

    def test_standing_still_counts_neither_its_time_nor_its_heart_rate(self):
        standing = 600
        speed, heart_rate = _halves(3, 3, 3), _halves(140, 140, 140)
        at = _WARM_UP + 60

        value = self._run(
            speed[:at] + [0.0] * standing + speed[at:], heart_rate[:at] + [125.0] * standing + heart_rate[at:]
        )

        assert value == pytest.approx(0.0, abs=0.02)
