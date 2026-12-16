"""The data shapes the activity file surface accepts from its callers."""

from collections.abc import Sequence
from dataclasses import dataclass

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_laps.schema as activity_laps_schema
import modules.activities.activity_streams.contracts as activity_streams_contracts


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredSession:
    """A stored activity to write as one session of a file: a whole activity, or one leg of a multisport one.

    Attributes:
        activity: The activity, unmasked.
        samples: Its samples, ``None`` when it has none.
        laps: Its laps, in recorded order.
    """

    activity: activity_schema.ActivityRead
    samples: activity_streams_contracts.ParsedSamples | None
    laps: Sequence[activity_laps_schema.ActivityLapsRead]
