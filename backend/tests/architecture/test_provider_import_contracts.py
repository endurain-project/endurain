"""Every module that registers an activity or health provider is named wherever ``.importlinter`` names the providers.

import-linter matches exact module names, so the contracts that keep activities, health, the file parsers and the
profile archive from importing a provider (and a provider from importing the users ORM) list each provider module by
name. A new provider module left out of one of those lists escapes that rule without any error. The providers are found
from the code, as the modules that call ``register_activity_provider`` or ``register_health_provider`` on the surface
that owns it, and a contract field that names some of them must name all of them.
"""

import ast
import configparser
import functools
import pathlib

import pytest

_BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[2]
_MODULES_ROOT = _BACKEND_ROOT / "app" / "modules"
_IMPORTLINTER = _BACKEND_ROOT / ".importlinter"
#: The surfaces a provider registers with, and the function it calls on each.
_REGISTRIES = {
    "modules.activities.activity_ingestion.integration_service": "register_activity_provider",
    "modules.health.health_ingestion.integration_service": "register_health_provider",
}
_CONTRACT_PREFIX = "importlinter:contract:"
_MODULE_LIST_KEYS = ("source_modules", "forbidden_modules")

#: The contract fields that name the providers today, so the rule below cannot pass by finding none.
_KNOWN_PROVIDER_LISTS = {
    ("activities-provider-agnostic", "forbidden_modules"),
    ("activity-file-import-purity", "forbidden_modules"),
    ("health-provider-agnostic", "forbidden_modules"),
    ("providers-no-users-orm", "source_modules"),
    ("users-profile-owns-no-sections", "forbidden_modules"),
}
_CURRENT_PROVIDERS = {"modules.integrations.strava", "modules.integrations.garmin"}


def _registry_callees(tree: ast.Module) -> set[str]:
    """Return every spelling under which this file can call a registry's register function."""
    callees: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            callees |= {
                f"{alias.asname or alias.name}.{_REGISTRIES[alias.name]}"
                for alias in node.names
                if alias.name in _REGISTRIES
            }
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            for alias in node.names:
                register = _REGISTRIES.get(f"{node.module}.{alias.name}")
                if register is not None:
                    callees.add(f"{alias.asname or alias.name}.{register}")
                elif _REGISTRIES.get(node.module) == alias.name:
                    callees.add(alias.asname or alias.name)
    return callees


def _registers_a_provider(tree: ast.Module) -> bool:
    """Return whether the file calls a registry's register function."""
    callees = _registry_callees(tree)
    return any(isinstance(node, ast.Call) and ast.unparse(node.func) in callees for node in ast.walk(tree))


@functools.cache
def _provider_modules() -> frozenset[str]:
    """Return the packages (``modules.integrations.<name>``) with a file that registers a provider."""
    return frozenset(
        ".".join(("modules", *path.relative_to(_MODULES_ROOT).parent.parts))
        for path in _MODULES_ROOT.rglob("*.py")
        if _registers_a_provider(ast.parse(path.read_text(encoding="utf-8")))
    )


def _contract_module_lists() -> dict[tuple[str, str], set[str]]:
    """Return each contract's ``source_modules`` and ``forbidden_modules``, keyed by (contract id, key)."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(_IMPORTLINTER.read_text(encoding="utf-8"))
    return {
        (section.removeprefix(_CONTRACT_PREFIX), key): set(parser[section][key].split())
        for section in parser.sections()
        if section.startswith(_CONTRACT_PREFIX)
        for key in _MODULE_LIST_KEYS
        if key in parser[section]
    }


def _gaps(lists: dict[tuple[str, str], set[str]], providers: set[str] | frozenset[str]) -> dict[str, list[str]]:
    """Return, per ``contract.key`` that names some providers but not all, the providers it leaves out."""
    return {
        f"{contract}.{key}": sorted(providers - listed)
        for (contract, key), listed in lists.items()
        if listed & providers and not providers <= listed
    }


def test_the_providers_are_found_from_their_registration() -> None:
    """The scan finds the modules known to register a provider."""
    assert _provider_modules() >= _CURRENT_PROVIDERS


@pytest.mark.parametrize(
    "source",
    [
        (
            "import modules.activities.activity_ingestion.integration_service as ingestion\n"
            "ingestion.register_activity_provider('x', f, g, w)\n"
        ),
        (
            "from modules.activities.activity_ingestion import integration_service\n"
            "integration_service.register_activity_provider('x', f, g, w)\n"
        ),
        (
            "from modules.activities.activity_ingestion.integration_service import register_activity_provider\n"
            "register_activity_provider('x', f, g, w)\n"
        ),
        (
            "import modules.activities.activity_ingestion.integration_service\n"
            "modules.activities.activity_ingestion.integration_service.register_activity_provider('x', f, g, w)\n"
        ),
        (
            "import modules.health.health_ingestion.integration_service as health_ingestion\n"
            "health_ingestion.register_health_provider(provider)\n"
        ),
    ],
)
def test_a_call_of_a_registry_counts_as_a_registration(source: str) -> None:
    """Each way of importing the registry and calling its register function is detected."""
    assert _registers_a_provider(ast.parse(source))


@pytest.mark.parametrize(
    "source",
    [
        "def register_activity_provider() -> None:\n    pass\n",
        (
            "import modules.integrations.strava.integration_service as strava_integration\n"
            "strava_integration.register_activity_provider()\n"
        ),
        (
            "import modules.activities.activity_ingestion.integration_service as ingestion\n"
            "ingestion.run_provider_window([], f, provider='x')\n"
        ),
    ],
)
def test_a_function_of_the_same_name_elsewhere_is_not_a_registration(source: str) -> None:
    """A same-named function, or another call on the registry, is not a registration."""
    assert not _registers_a_provider(ast.parse(source))


def test_the_contracts_that_name_the_providers_still_do() -> None:
    """The known contract fields still name every current provider."""
    lists = _contract_module_lists()
    missing = sorted(pair for pair in _KNOWN_PROVIDER_LISTS if not lists.get(pair, set()) >= _CURRENT_PROVIDERS)
    assert not missing, f"provider lists no longer name every current provider: {missing}"


def test_a_field_that_names_some_providers_but_not_all_is_a_gap() -> None:
    """A field naming only some providers is reported with the ones it leaves out."""
    lists = {
        ("c", "forbidden_modules"): {"modules.integrations.strava", "modules.other"},
        ("d", "forbidden_modules"): {"modules.other"},
    }
    providers = {"modules.integrations.strava", "modules.integrations.garmin"}
    assert _gaps(lists, providers) == {"c.forbidden_modules": ["modules.integrations.garmin"]}


def test_every_contract_that_names_a_provider_names_every_provider() -> None:
    """No contract field lists some providers while leaving another out."""
    gaps = _gaps(_contract_module_lists(), _provider_modules())
    assert not gaps, f"backend/.importlinter leaves providers out of a provider list; add them: {gaps}"
