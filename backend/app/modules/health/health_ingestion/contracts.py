"""What a health provider hands over, and what it registers."""

import uuid
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date

import core.sync_range as core_sync_range
import modules.health.contracts as health_contracts
import modules.health.health_sleep.contracts as health_sleep_contracts
import modules.health.health_steps.contracts as health_steps_contracts
import modules.health.health_water.contracts as health_water_contracts
import modules.health.health_weight.contracts as health_weight_contracts


@dataclass(frozen=True)
class HealthBatch:
    """Health records of one data source, each with its ``date`` and the fields the source reports.

    A field left unset keeps the value the source's stored record of that day has.

    Attributes:
        sleep: The nights.
        steps: The daily steps.
        weight: The weigh-ins, one per day.
        water: The daily water.
    """

    sleep: Sequence[health_sleep_contracts.HealthSleepImport] = ()
    steps: Sequence[health_steps_contracts.HealthStepsImport] = ()
    weight: Sequence[health_weight_contracts.HealthWeightImport] = ()
    water: Sequence[health_water_contracts.HealthWaterImport] = ()

    def is_empty(self) -> bool:
        """Return whether the batch holds no record.

        Returns:
            ``True`` without a record of any kind.
        """
        return not (self.sleep or self.steps or self.weight or self.water)


@dataclass(frozen=True)
class StoredBatch:
    """What storing a batch did, per kind of record.

    Attributes:
        sleep: The nights.
        steps: The daily steps.
        weight: The weigh-ins.
        water: The daily water.
    """

    sleep: health_contracts.StoredDays
    steps: health_contracts.StoredDays
    weight: health_contracts.StoredDays
    water: health_contracts.StoredDays


class HealthAccountUnavailableError(Exception):
    """The user's account at the provider is not linked, or the provider rejected it."""


#: Fetches an open account's health data for a few whole days, both ends inclusive, and yields it in batches, each as
#: soon as it is fetched and mapped: a batch is stored before the next one is asked for, so a later failure costs only
#: what was not fetched yet.
FetchWindow = Callable[[date, date], Iterable[HealthBatch]]

#: Opens a user's account for one pass of a sync and closes it after. It holds no database session while it calls the
#: provider and raises ``HealthAccountUnavailableError`` when the account is not linked or is rejected, on opening or
#: later. A rate limit is raised as ``TooManyRequestsError`` with ``retry_at``.
OpenAccount = Callable[[uuid.UUID], AbstractContextManager[FetchWindow]]

#: The ids of users who have linked this provider, ascending, those greater than ``after_id``, at most ``limit``.
LinkedUserIds = Callable[[uuid.UUID | None, int], list[uuid.UUID]]


@dataclass(frozen=True)
class HealthProvider:
    """A service health data is synced from.

    Attributes:
        name: The provider's name, which its data source and its records carry.
        open_account: Opens one user's account and gives what fetches a window of days from it.
        linked_user_ids: Pages through the users who linked this provider.
        window: How many days one fetch may cover: the strictest limit among the provider's calls and link methods.
        recent_days: How many days, today included, the scheduled pull reads.
    """

    name: str
    open_account: OpenAccount
    linked_user_ids: LinkedUserIds
    window: core_sync_range.WindowLimit
    recent_days: int
