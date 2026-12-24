"""Typed callbacks the gears namespace asks composition to install.

Gears sits below the activities module, so it states the questions it needs answered
and ``app/module_registry.py`` installs the answers.
"""

import uuid
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

import modules.gears.contracts as gears_contracts
import modules.gears.gear.schema as gears_schema

#: ``(gear_ids, user_id, db)`` -> the usage a user recorded against each gear, every id present.
GearUsageReader = Callable[[Collection[uuid.UUID], uuid.UUID, Session], dict[uuid.UUID, gears_contracts.UsageTotals]]

#: ``(gear_id, user_id, windows, db)`` -> the usage per window key, every key present.
GearUsageByWindowReader = Callable[
    [uuid.UUID, uuid.UUID, Sequence[gears_contracts.UsageWindow], Session], dict[uuid.UUID, gears_contracts.UsageTotals]
]

#: ``(gear_ids, user_id, db)`` -> the summed purchase value of each gear's components, every id present.
ComponentsCostReader = Callable[[Collection[uuid.UUID], uuid.UUID, Session], dict[uuid.UUID, float]]

#: ``(gear_id, user_id, gear_type, db)`` -> how many of a gear's components are not valid for a gear type.
ComponentsOutsideTypeCounter = Callable[[uuid.UUID, uuid.UUID, gears_schema.GearType, Session], int]

#: ``(gear_id, user_id, gear_type, same_type_gear_ids, db)`` -> how many of the user's holders of a gear (activities, or
#: default gear assignments) would not take it as a gear type: their activity type does not take the gear type, or they
#: already hold another of the user's gears of that type.
GearTypeRefusalCounter = Callable[[uuid.UUID, uuid.UUID, gears_schema.GearType, Collection[uuid.UUID], Session], int]

#: ``(gear_id, user_id, limit, db)`` -> stages unassigning the gear from up to ``limit`` of the user's activities
#: and returns how many it touched; fewer than ``limit`` means none are left.
ActivitiesGearClearer = Callable[[uuid.UUID, uuid.UUID, int, Session], int]

#: ``(gear_id, user_id, db)`` -> whether an activity of the user carries the gear.
GearOnActivitiesReader = Callable[[uuid.UUID, uuid.UUID, Session], bool]

#: ``(gear_ids, user_id, db)`` -> stages unassigning the gears from the user's default gear settings.
DefaultGearClearer = Callable[[Collection[uuid.UUID], uuid.UUID, Session], None]

#: ``(gear_ids, user_id, db)`` -> stages a deletion record for every component of the gears, which deleting the
#: gears cascades away.
ComponentDeletionsRecorder = Callable[[Collection[uuid.UUID], uuid.UUID, Session], None]


@dataclass(frozen=True, kw_only=True)
class GearReaders:
    """The answers composition installs for the gears namespace.

    Attributes:
        usage: Totals the usage a user recorded against each of a set of gears.
        usage_by_window: Totals a gear's usage per date window.
        components_cost: Sums the purchase value of the components of each of a set of gears.
        count_components_outside_type: Counts a gear's components whose type is not valid for a gear type.
        count_activities_refusing_type: Counts the activities holding a gear that would not take it as a gear type.
        count_default_gear_refusing_type: Counts the default gear assignments of a gear that would not take it as a
            gear type.
        clear_activities_gear: Stages unassigning a gear from a batch of the activities that carry it.
        is_gear_on_activities: Tells whether an activity carries a gear.
        clear_default_gear: Stages unassigning gears from the user's default gear settings.
        record_component_deletions: Stages a deletion record for every component of gears about to be deleted.
    """

    usage: GearUsageReader
    usage_by_window: GearUsageByWindowReader
    components_cost: ComponentsCostReader
    count_components_outside_type: ComponentsOutsideTypeCounter
    count_activities_refusing_type: GearTypeRefusalCounter
    count_default_gear_refusing_type: GearTypeRefusalCounter
    clear_activities_gear: ActivitiesGearClearer
    is_gear_on_activities: GearOnActivitiesReader
    clear_default_gear: DefaultGearClearer
    record_component_deletions: ComponentDeletionsRecorder
