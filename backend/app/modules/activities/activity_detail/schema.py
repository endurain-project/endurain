"""Pydantic schema for the combined activity detail."""

from pydantic import BaseModel, Field

import modules.activities.activity.schema as activity_schema
import modules.activities.activity_best_efforts.schema as activity_best_efforts_schema
import modules.activities.activity_climbs.schema as activity_climbs_schema
import modules.activities.activity_laps.schema as activity_laps_schema
import modules.activities.activity_lengths.schema as activity_lengths_schema
import modules.activities.activity_sets.schema as activity_sets_schema
import modules.activities.activity_workout_steps.schema as activity_workout_steps_schema
import modules.users.users.schema as users_schema


class _ActivityDetailBase(BaseModel):
    """An activity together with the first page of each child collection the detail view shows.

    Each collection is the page envelope its own route returns, so a client that finds a ``next`` page
    continues with that route. A collection hidden from the viewer, or one the activity has none of,
    is an empty page.

    Attributes:
        activity: The activity, masked as the viewer may see it. Its ``media`` is filled for its owner
            only, as in the list responses.
        laps: The activity's laps.
        lengths: The pool lengths of a lap swim.
        sets: The activity's performed workout sets.
        climbs: The climbs of a climbing activity.
        workout_steps: The activity's planned workout steps.
        legs: The legs of a multisport activity as list rows, earliest start first; an empty page for
            any other activity.
        original_file_format: The format of the activity's retained original file (``fit``, ``gpx`` or
            ``tcx``), for its owner only and not while the detail is locked.
        detail_locked: Whether the activity is older than the days its owner's account sees in detail, so its streams,
            laps, lengths, sets, climbs, steps and files are not served.
    """

    activity: activity_schema.ActivityRead = Field(
        ...,
        description="The activity, masked as the viewer may see it; its `media` is filled for its owner only",
    )
    laps: activity_laps_schema.ActivityLapsPage = Field(..., description="The first page of the activity's laps")
    lengths: activity_lengths_schema.ActivityLengthsPage = Field(
        ..., description="The first page of the pool lengths of a lap swim"
    )
    sets: activity_sets_schema.ActivitySetsPage = Field(
        ..., description="The first page of the activity's performed workout sets"
    )
    climbs: activity_climbs_schema.ActivityClimbsPage = Field(
        ..., description="The first page of the climbs of a climbing activity"
    )
    workout_steps: activity_workout_steps_schema.ActivityWorkoutStepsPage = Field(
        ..., description="The first page of the activity's planned workout steps"
    )
    legs: activity_schema.ActivityPage = Field(
        ...,
        description=(
            "The legs of a multisport activity as list rows, earliest start first; an empty page for any other activity"
        ),
    )
    original_file_format: str | None = Field(
        default=None,
        description=(
            "The format of the activity's retained original file, `fit`, `gpx` or `tcx`, for its owner; `null` when "
            "it has none or `detail_locked` is true, and for anyone else"
        ),
    )
    detail_locked: bool = Field(
        ...,
        description=(
            "Whether the activity is older than the days its owner's account sees in detail, so its streams, laps, "
            "pool lengths, workout sets, climbs and workout steps are served empty and its files are refused"
        ),
    )


class ActivityDetailRead(_ActivityDetailBase):
    """An activity with the first page of each child collection, as a signed-in viewer reads it.

    A collection hidden from the viewer, or one the activity has none of, is an empty page; a ``next`` page
    continues with the collection's own route.

    Attributes:
        best_efforts: The activity's best efforts and the records it took a place in. Signed-in users only.
        owner: The activity owner's public profile, the projection ``GET /users/{user_id}`` returns.
            ``null`` for an owner who is inactive or awaiting approval.
        detail_days: How many days back the owner's account sees detail, for the owner of a locked activity only, as
            it bounds a start time the owner may hide.
    """

    best_efforts: activity_best_efforts_schema.ActivityBestEffortsPage = Field(
        ..., description="The first page of the activity's best efforts"
    )
    owner: users_schema.UserPublicRead | None
    detail_days: int | None = Field(
        ...,
        description=(
            "How many days back your account sees activity detail, on your own activity with `detail_locked` true; "
            "`null` otherwise"
        ),
    )


class PublicActivityDetailRead(_ActivityDetailBase):
    """A shared activity with the first page of each child collection, as an anonymous viewer reads it.

    A collection the owner hides, or one the activity has none of, is an empty page; a ``next`` page continues
    with the collection's own public route.

    Attributes:
        owner: The owner's name and photo. ``null`` when the server does not share user info publicly,
            and for an owner who is inactive or awaiting approval.
    """

    owner: users_schema.UserSharedLinkRead | None
