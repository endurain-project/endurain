"""ORM↔schema transformation for activity streams.

The counterpart of :mod:`modules.activities.activity.serializers`, and named to
match: ``crud`` calls the transformation at its edges so ORM rows never leave the
persistence layer. Visibility masking is an access decision and lives in
:mod:`modules.activities.activity_streams.service`.
"""

import modules.activities.activity_streams.constants as activity_streams_constants
import modules.activities.activity_streams.contracts as activity_streams_contracts
import modules.activities.activity_streams.models as activity_streams_models


def to_parsed_samples(
    samples: activity_streams_models.ActivitySamples,
) -> activity_streams_contracts.ParsedSamples:
    """Transform a samples row to its contract.

    Args:
        samples: The samples ORM instance.

    Returns:
        The samples with their arrays copied out of the row.
    """
    return activity_streams_contracts.ParsedSamples(
        offsets_ms=list(samples.offsets_ms),
        **{name: getattr(samples, name) for name in activity_streams_constants.SAMPLE_CHANNELS},
    )


def to_activity_peaks(peaks: activity_streams_models.ActivityPeaks) -> activity_streams_contracts.ActivityPeaks:
    """Transform a peaks row to its contract.

    Args:
        peaks: The peaks ORM instance.

    Returns:
        The peaks.
    """
    return activity_streams_contracts.ActivityPeaks(
        heart_rate_5s=peaks.heart_rate_5s,
        heart_rate_20m=peaks.heart_rate_20m,
        heart_rate_60m=peaks.heart_rate_60m,
        power_20m=peaks.power_20m,
        normalized_power_60m=peaks.normalized_power_60m,
        speed_45m=peaks.speed_45m,
    )
