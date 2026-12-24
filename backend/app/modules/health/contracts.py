"""What the record packages answer another module that stores or takes back many days at once."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class FilledRecords:
    """What filling a data source's days did.

    Attributes:
        created: The records created, for the days the source had none.
        updated: The records that gained a value they lacked.
        changed_days: The days of both.
        unchanged: How many days lacked nothing.
    """

    created: Sequence[uuid.UUID]
    updated: Sequence[uuid.UUID]
    changed_days: Sequence[date]
    unchanged: int


@dataclass(frozen=True)
class StoredRecord:
    """A stored record of a day.

    Attributes:
        id: The record.
        date: Its day.
        changed: Whether it was changed since it was created.
    """

    id: uuid.UUID
    date: date
    changed: bool
