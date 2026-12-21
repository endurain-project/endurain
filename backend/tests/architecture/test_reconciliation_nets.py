"""The reconciliation-net invariant, enforced across every module.

A durable subscriber that derives state must either ship a scheduled backfill
re-deriving what the create path missed, or say in writing why it does not need
one. This lived in ``tests/activities/test_subscriber_registry.py`` and checked
exactly one module, because the ``DurableSubscriberNet`` type it asserts on lived
in the activities module: followers registered two durable handlers with no net,
no exemption and nothing to catch it. The type now belongs to
:mod:`jasil.jobs.reconciliation`, so the invariant is stated once here and every
module in ``_MODULE_NETS`` is held to it.

Module-specific consequences of a net (what a profile bulk-restore must heal, for
instance) stay in that module's own test; this file only asserts the invariant
every module shares.

A module whose subscribers are bus-only — no durable counterpart to fall back on —
derives state with no guaranteed delivery at all, so each of its subscriptions must
state in ``_BUS_ONLY_EXEMPTIONS`` why it needs no net. The test fails on a
subscription that is not registered and on an entry no subscription uses any more.
"""

from dataclasses import dataclass
from unittest.mock import MagicMock, patch

import pytest
from jasil.jobs.reconciliation import DurableSubscriberNet
from jasil.jobs.registry import JobHandlerRegistry

import core.scheduler as core_scheduler
import module_registry as runtime_module_registry
import modules.auth.authentication.events as authentication_events


@dataclass(frozen=True)
class _ModuleNets:
    """A module's durable-subscriber registration and its declared nets.

    Attributes:
        name: The module name, used in assertion messages.
        register: Registers every durable handler the module owns.
        nets: The module's declared reconciliation nets.
        recurring_jobs: The module's scheduled work, or ``None`` when it declares
            none (valid only when no net has a backfill).
    """

    name: str
    register: object
    nets: tuple[DurableSubscriberNet, ...]
    recurring_jobs: object | None


_MODULE_NETS = tuple(
    _ModuleNets(
        name=module.name,
        register=module.register_durable,
        nets=module.nets,
        recurring_jobs=module.recurring_jobs,
    )
    for module in runtime_module_registry.MODULES
    if module.register_durable is not None
)

_MODULE_IDS = [module.name for module in _MODULE_NETS]


def _registered_ids(module: _ModuleNets) -> frozenset[str]:
    """Return the durable subscriber ids a module registers."""
    registry = JobHandlerRegistry()
    module.register(registry)
    return registry.subscriber_ids()


def _scheduled_functions(recurring_jobs) -> set[object]:
    """Return every callable a module's scheduled work would register, including those a lock wrapper runs."""
    scheduled: set[object] = set()
    fake_scheduler = MagicMock()
    fake_scheduler.running = True  # skip scheduler.start()

    def record(func, *args, **kwargs):
        scheduled.add(func)
        scheduled.update(kwargs.get("args") or ())

    fake_scheduler.add_job.side_effect = record
    with patch.object(core_scheduler, "scheduler", fake_scheduler):
        core_scheduler.start_scheduler(recurring_jobs())
    return scheduled


@pytest.mark.parametrize("module", _MODULE_NETS, ids=_MODULE_IDS)
class TestReconciliationNetInvariant:
    """Every durable subscriber declares a net or a documented exemption."""

    def test_every_registered_subscriber_is_declared(self, module: _ModuleNets):
        """Registering a durable handler without declaring its net fails here."""
        declared = {net.subscriber_id for net in module.nets}
        assert _registered_ids(module) == declared, module.name

    def test_each_net_declares_a_backfill_xor_an_exemption(self, module: _ModuleNets):
        """A net is either a backfill or a stated reason there is none."""
        for net in module.nets:
            has_backfill = net.backfill is not None
            has_reason = bool(net.exempt_reason)
            assert has_backfill != has_reason, f"{module.name}: {net.subscriber_id}"

    def test_declared_backfills_are_scheduled(self, module: _ModuleNets):
        """A declared-but-unscheduled backfill is a silent, undetectable net."""
        with_backfill = [net for net in module.nets if net.backfill]
        if not with_backfill:
            return
        assert module.recurring_jobs is not None, (
            f"{module.name} declares a reconciliation backfill but no scheduled_jobs to run it"
        )
        scheduled = _scheduled_functions(module.recurring_jobs)
        for net in with_backfill:
            assert net.backfill in scheduled, f"{module.name}: {net.subscriber_id}"


class _RecordingBus:
    """An event bus that records the subscriptions a module registers, so the test can enumerate them."""

    def __init__(self) -> None:
        self.subscriptions: list[tuple[str, object]] = []

    def subscribe(self, event_type: str, handler: object) -> None:
        self.subscriptions.append((event_type, handler))


_BUS_ONLY = tuple(
    module
    for module in runtime_module_registry.MODULES
    if module.register_bus is not None and module.register_durable is None
)


#: The bus-only subscriptions and the written reason each needs no reconciliation net, as
#: ``{module name: {event type: reason}}`` — the same register shape as the broad-except counts in
#: ``test_broad_except.py``. A bus-only subscriber derives state with no durable delivery to fall back
#: on, so the reason must be stated here; the test fails on a subscription that is not registered and
#: on an entry no subscription uses any more.
_BUS_ONLY_EXEMPTIONS: dict[str, dict[str, str]] = {
    "authentication": {
        authentication_events.API_KEY_USED: (
            "last_used_at is advisory: a dropped event leaves it stale until the key's next use, which "
            "records it again — the best-effort event for this write is the pattern "
            "docs/developer-guide/auth-boundary.md sanctions. A durable counterpart would stage an outbox "
            "row on every API-key request, which an advisory write must not do, and no backfill can "
            "re-derive when a key was last used."
        ),
    },
}


@pytest.mark.parametrize("module", _BUS_ONLY, ids=[module.name for module in _BUS_ONLY])
class TestBusOnlySubscriptions:
    """A bus-only subscription has no durable fallback, so its exemption must be written down."""

    def test_every_subscription_has_a_stated_reason(self, module) -> None:
        """Registering a bus-only subscription without a registered reason fails here."""
        bus = _RecordingBus()
        module.register_bus(bus)
        subscribed = {event_type for event_type, _handler in bus.subscriptions}

        assert subscribed == set(_BUS_ONLY_EXEMPTIONS.get(module.name, {})), module.name

    def test_the_stated_reasons_are_non_empty(self, module) -> None:
        assert all(_BUS_ONLY_EXEMPTIONS.get(module.name, {}).values()), module.name
