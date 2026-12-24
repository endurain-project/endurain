"""Add the retention of the event log and of the job history to the server settings

``event_log_retention_days`` and ``jobs_retention_days`` replace the ``EVENT_LOG_RETENTION_DAYS`` and
``JOBS_RETENTION_DAYS`` environment variables (0 keeps everything). The upgrade stores the value of each variable that
is set in the environment, or in the ``.env`` file, of the process that migrates; the other gets 90 days, the
variables' default. Nothing reads the variables afterwards.

A value v0.22 refused at startup stops the upgrade before the schema changes. A negative value kept everything, so it
is stored as 0.

The downgrade drops both columns: v0.22 reads the variables again, or keeps 90 days where they are gone.

Revision ID: 3c7a5e9d1b48
Revises: 6d1e9a4c7f25
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# revision identifiers, used by Alembic.
revision: str = "3c7a5e9d1b48"
down_revision: str | None = "6d1e9a4c7f25"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


class _RetentionVariables(BaseSettings):
    """The two variables, read from the sources and with the limits v0.22 read them with."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore")

    EVENT_LOG_RETENTION_DAYS: int = Field(default=90, le=36500)
    JOBS_RETENTION_DAYS: int = Field(default=90, le=36500)


def upgrade() -> None:
    """Add the two settings and store what the environment sets."""
    variables = _RetentionVariables()
    op.add_column(
        "server_settings",
        sa.Column(
            "event_log_retention_days",
            sa.Integer(),
            server_default=sa.text("90"),
            nullable=False,
            comment="Days after which event log records are pruned (0 - never)",
        ),
    )
    op.add_column(
        "server_settings",
        sa.Column(
            "jobs_retention_days",
            sa.Integer(),
            server_default=sa.text("90"),
            nullable=False,
            comment="Days after which finished job records and failed bulk-import files are deleted (0 - never)",
        ),
    )
    op.create_check_constraint(
        "event_log_retention_days_check", "server_settings", "event_log_retention_days BETWEEN 0 AND 36500"
    )
    op.create_check_constraint(
        "jobs_retention_days_check", "server_settings", "jobs_retention_days BETWEEN 0 AND 36500"
    )
    op.execute(
        sa.text(
            "UPDATE server_settings SET event_log_retention_days = :event_log_days, jobs_retention_days = :jobs_days"
        ).bindparams(
            event_log_days=max(variables.EVENT_LOG_RETENTION_DAYS, 0),
            jobs_days=max(variables.JOBS_RETENTION_DAYS, 0),
        )
    )


def downgrade() -> None:
    """Drop the two settings; each constraint goes with its column."""
    op.drop_column("server_settings", "jobs_retention_days")
    op.drop_column("server_settings", "event_log_retention_days")
