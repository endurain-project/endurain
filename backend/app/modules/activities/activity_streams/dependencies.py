"""Typed request parameters for the activity stream routers."""

from typing import Annotated, Final

from fastapi import Query

#: The most samples a client wants back; the activity's samples are averaged into that many equal-time buckets.
MaxPoints = Annotated[
    int | None,
    Query(
        ge=2,
        le=10000,
        description=(
            "The most samples to return. A longer activity is averaged over this many equal-time buckets; "
            "omitted, every sample is returned"
        ),
    ),
]

#: The most samples the public route returns when the caller does not say: it is unauthenticated, so an omitted
#: ``max_points`` does not stream every sample of a long activity.
PUBLIC_DEFAULT_MAX_POINTS: Final = 2000

#: The public route's ``max_points``, with a default instead of every sample.
PublicMaxPoints = Annotated[
    int,
    Query(
        ge=2,
        le=10000,
        description=(
            "The most samples to return. A longer activity is averaged over this many equal-time buckets; "
            f"omitted, {PUBLIC_DEFAULT_MAX_POINTS}"
        ),
    ),
]
