"""Whether a process would start with the environment this one runs in, for a deploy pipeline to ask before a rollout.

Runs the validations startup runs, and the ones ``docker/start.sh`` makes before it, and reports every problem it finds
instead of stopping at the first. It starts nothing, writes no file and connects to nothing unless asked to. The data
directories are not checked, because a pipeline does not mount the volumes of the deployment.

The application modules are imported lazily: importing them reads the configuration, which fails when it is invalid.
"""

import os
import sys
from collections.abc import Callable, Mapping

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
lazy import jasil.container as platform_container
lazy import jasil.providers as platform_providers
lazy import jasil.settings as jasil_settings

lazy import core.config as core_config
lazy import core.database as core_database
lazy import core.platform_settings as core_platform_settings

_ROLES = ("api", "worker", "scheduler", "migrate")

#: What ``docker/start.sh`` prints for a proxy it is not told to trust.
PROXY_PROBLEM = (
    "BEHIND_PROXY=true requires TRUSTED_PROXIES, and no usable entry was found. "
    "Set it to your reverse proxy address, CIDR, or hostname."
)


def role_problems(env: Mapping[str, str]) -> list[str]:
    """Apply the rules ``docker/start.sh`` applies to the process role before it starts one.

    Args:
        env: The environment to read.

    Returns:
        The problems, in the words of the script.
    """
    role = env.get("APP_ROLE") or "api"
    if role not in _ROLES:
        return [f"Invalid APP_ROLE '{role}'. Supported roles: {', '.join(_ROLES)}."]
    if role != "api" or env.get("BEHIND_PROXY") != "true" or env.get("FORWARDED_ALLOW_IPS"):
        return []
    trusted = any(entry.strip() for entry in env.get("TRUSTED_PROXIES", "").split(","))
    return [] if trusted else [PROXY_PROBLEM]


def settings_problems(error: ValidationError) -> list[str]:
    """Word a refused configuration as one message per problem, led by its variable when it is about a single one.

    Args:
        error: What building the settings raised.

    Returns:
        The messages, without the refused values, which may be secret.
    """
    return [
        ": ".join([*(str(part) for part in problem["loc"]), problem["msg"].removeprefix("Value error, ")])
        for problem in error.errors(include_url=False, include_input=False)
    ]


def _platform_settings() -> jasil_settings.JasilSettings:
    """Build the platform's settings, which refuses the job and audit values the platform cannot honour."""
    # The areas and modules the composition root supplies come from code, not from the configuration.
    return core_platform_settings.build_jasil_settings(
        core_config.settings, plain_areas=frozenset(), isolation_preload=()
    )


def _startup_problems() -> list[str]:
    """Run the startup validations that connect to nothing, each on its own so that one does not hide another."""
    checks: list[Callable[[], object]] = [
        core_config.check_deprecated_env_vars,
        core_config.check_required_env_vars,
        # Reads the database variables; the engine it creates connects on first use.
        lambda: core_database.engine,
        _platform_settings,
    ]
    role = os.environ.get("APP_ROLE")
    if role == "worker":
        checks.append(core_config.check_worker_role)
    elif role == "scheduler":
        checks.append(core_config.check_scheduler_role)
    problems = []
    for check in checks:
        try:
            check()
        except (OSError, RuntimeError, ValueError) as err:
            problems.append(str(err))
    core_config.warn_imported_env_vars()
    core_config.warn_unsafe_settings()
    return problems


def _connection_problems() -> list[str]:
    """Connect to PostgreSQL, Redis and the S3 storage the configuration names.

    Returns:
        A problem for PostgreSQL and one for the first of Redis and S3 that does not answer.
    """
    problems = []
    try:
        with core_database.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except DBAPIError as err:
        problems.append(f"PostgreSQL did not answer: {err.orig}")
    finally:
        core_database.engine.dispose()
    try:
        # Connects to Redis, as startup does.
        platform = platform_container.build_platform(_platform_settings())
    except (ImportError, RuntimeError, ValueError) as err:
        return [*problems, str(err)]
    try:
        if core_config.settings.resolved_storage_uri.startswith("s3://"):
            platform.storage.check_writable()
    except platform_providers.StorageBackendUnavailableError as err:
        problems.append(f"The S3 storage check failed: {err}")
    finally:
        platform.close()
    return problems


def check_config(*, connect: bool) -> int:
    """Check the configuration of this process and print the outcome.

    Args:
        connect: Also check that PostgreSQL, Redis and the S3 storage answer, once the configuration itself is valid.
            The S3 check writes an empty object under the configured prefix and deletes it.

    Returns:
        The process exit code: 0 when a process would start, 1 otherwise.
    """
    problems = role_problems(os.environ)
    try:
        _ = core_config.settings
    except ValidationError as err:
        problems += settings_problems(err)
    else:
        problems += _startup_problems()
        if connect and not problems:
            problems += _connection_problems()
    if problems:
        sys.stderr.write("The configuration is not valid:\n" + "".join(f"- {problem}\n" for problem in problems))
        return 1
    sys.stdout.write("The configuration is valid" + (" and its services answer.\n" if connect else ".\n"))
    return 0
