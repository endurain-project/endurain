"""Types of the users module that other modules receive."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AccountLimits:
    """The limits that apply to an account: its own values, else the server defaults.

    Attributes:
        activity_detail_days: How many days back the detail of the account's activities is served; ``None`` for no
            limit.
        health_detail_days: How many days back the account's health data is served; ``None`` for no limit.
        media_quota_bytes: How many bytes the account's activity media may take; ``None`` for no limit.
        bulk_import_allowed: Whether the account may import history in bulk.
    """

    activity_detail_days: int | None
    health_detail_days: int | None
    media_quota_bytes: int | None
    bulk_import_allowed: bool
