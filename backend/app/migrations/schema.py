"""Migration schema definitions."""

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
)


class Migration(BaseModel):
    """Base schema for migration data.

    Attributes:
        name: Name of the migration.
        description: Description of the migration.
        executed: Whether the migration has been executed.
    """

    name: StrictStr = Field(
        ...,
        description="Migration name",
    )
    description: StrictStr = Field(
        ...,
        description="Migration description",
    )
    executed: StrictBool = Field(
        default=False,
        description="Whether the migration was executed",
    )

    model_config = ConfigDict(
        from_attributes=True,
        extra="forbid",
        validate_assignment=True,
    )


class MigrationRead(Migration):
    """Schema for reading a migration record.

    Attributes:
        id: Unique migration identifier.
    """

    id: StrictInt = Field(
        ...,
        description="Unique migration ID",
    )


class UpgradeStatus(BaseModel):
    """How far the upgrade of the stored data to this release is; the API is refused while it runs.

    Attributes:
        in_progress: Whether the upgrade runs.
        step: The data migration walk it is at, an open set (``activity_reprocess`` recomputes every activity, then
            ``activity_merge`` merges the activities of one effort stored apart). ``None`` once it is done.
        remaining: What the step has left, in the step's own unit (activities, users). ``None`` once it is done.
    """

    in_progress: StrictBool = Field(..., description="Whether the upgrade runs")
    step: StrictStr | None = Field(..., description="The data migration the upgrade is at; an open set")
    remaining: StrictInt | None = Field(..., description="What the step has left, in its own unit", ge=0)

    model_config = ConfigDict(extra="forbid")
