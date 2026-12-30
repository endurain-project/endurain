"""Aerobic decoupling of an activity's samples.

Pure computation over parsed samples: no session, no ORM, no other module. It compares the output per heartbeat of the
two halves of a long, steady effort, as Friel describes: the share of it lost in the second half tells how much the
heart rate rose for the same output.
"""

from enum import StrEnum

import numpy as np

import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.effort as activity_streams_effort
import modules.activities.computation as activities_computation

#: The seconds left out at the start, where the heart rate is still rising to the effort. Chosen value.
WARM_UP_SECONDS = 10 * 60
#: The least seconds after the warm-up: a shorter effort says little about endurance. Chosen value.
MIN_SECONDS = 60 * 60
#: How far above its mean the normalized output may be: beyond it the effort is too uneven for its halves to compare.
#: There is no published limit. Chosen value.
MAX_VARIABILITY = 1.10


class DecouplingOutput(StrEnum):
    """What the heart rate is compared with.

    Attributes:
        POWER: The power.
        SPEED: The speed adjusted for the grade.
    """

    POWER = "power"
    SPEED = "speed"


def output_of(samples: activity_streams_contracts.ParsedSamples, *, is_run: bool) -> DecouplingOutput | None:
    """Return which output of an activity its heart rate is compared with.

    Args:
        samples: The activity's samples.
        is_run: Whether the activity is a run. The speed of another sport depends on more than the effort, such as the
            wind on a ride.

    Returns:
        The power when there is any, else the speed of a run; ``None`` with neither.
    """
    if samples.power is not None and any(samples.power):
        return DecouplingOutput.POWER
    return DecouplingOutput.SPEED if is_run and samples.speed is not None else None


def _output_values(samples: activity_streams_contracts.ParsedSamples, output: DecouplingOutput) -> np.ndarray | None:
    """Return the output at each sample, ``NaN`` where it has none or, for a speed, where the athlete stands still."""
    if output is DecouplingOutput.POWER:
        return None if samples.power is None else activity_streams_effort.channel(samples.power)
    graded = activity_streams_effort.graded_speeds(samples)
    if samples.speed is None or graded is None:
        return None
    moving = activity_streams_effort.channel(samples.speed) >= activities_computation.MOVING_SPEED_MINIMUM
    return np.where(moving, graded, np.nan)


def _efficiency(output: np.ndarray, heart_rate: np.ndarray) -> float:
    """Return the normalized output per heartbeat a minute."""
    return activity_streams_effort.normalized_mean(output) / float(heart_rate.mean())


def decoupling_percent(
    samples: activity_streams_contracts.ParsedSamples, output: DecouplingOutput, *, on_foot: bool
) -> float | None:
    """Return how much of its output per heartbeat an effort lost from its first half to its second, in percent.

    The heart rate is cleaned of the sensor's faults first. Only the time with both a heart rate and an output counts,
    so a pause belongs to neither half. The first ``WARM_UP_SECONDS`` are left out and the rest is cut in two.

    Args:
        samples: The activity's samples.
        output: What the heart rate is compared with, from :func:`output_of`.
        on_foot: Whether the athlete runs or walks.

    Returns:
        The percentage, negative when the second half gave more per heartbeat; ``None`` when the output is absent, the
        heart rate is absent or refused, less than ``MIN_SECONDS`` remain after the warm-up or the effort is too uneven.
    """
    least = WARM_UP_SECONDS + MIN_SECONDS
    # The time that counts is never longer than the recording, so a short one is not worth cleaning.
    if not samples.offsets_ms or samples.offsets_ms[-1] - samples.offsets_ms[0] <= (least - 1) * 1000:
        return None
    values = _output_values(samples, output)
    cleaned = activity_streams_effort.with_usable_heart_rate(samples, on_foot)
    if values is None or cleaned is None or cleaned.heart_rate is None:
        return None
    index, heart_rates, held = activities_computation.held_samples(
        cleaned.offsets_ms, cleaned.heart_rate, zero_counts=False
    )
    outputs = values[index]
    both = ~np.isnan(outputs)
    output_clock = activity_streams_effort.per_second(outputs[both], held[both])[WARM_UP_SECONDS:]
    heart_rate_clock = activity_streams_effort.per_second(heart_rates[both], held[both])[WARM_UP_SECONDS:]
    if len(output_clock) < MIN_SECONDS:
        return None
    if activity_streams_effort.normalized_mean(output_clock) > MAX_VARIABILITY * float(output_clock.mean()):
        return None
    half = len(output_clock) // 2
    first = _efficiency(output_clock[:half], heart_rate_clock[:half])
    second = _efficiency(output_clock[half:], heart_rate_clock[half:])
    return (first - second) / first * 100 if first > 0 else None
