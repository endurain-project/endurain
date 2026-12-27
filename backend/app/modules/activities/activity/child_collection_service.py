"""One paginated read of an activity's child collection, defined once.

Laps, sets and workout steps are the same read three times over: resolve the parent through
the shared :mod:`~modules.activities.activity.child_access_service` gate, apply the child's
hide flag and its owner's detail window, page the rows, count them, mask them for a non-owner, and wrap
the two in the page envelope — with an unreadable parent answering the same ``NotFoundError`` as a missing one, so the
endpoint cannot be used to probe which activities exist.

A divergence between copies would be in the part that decides what a non-owner
may see, so a child package declares only *what* it is — its hide flag if it has one, its two
CRUD calls, its page type and, when its rows repeat data the parent hides field by
field, its mask — and this owns *how* the read runs.
"""

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel
from sqlalchemy.orm import Session

import core.exceptions as core_exceptions
import core.logger as core_logger
import modules.activities.activity.child_access_service as activity_child_access_service
import modules.activities.activity.detail_window_service as activity_detail_window_service
import modules.activities.activity.schema as activity_schema

logger = core_logger.get_logger(__name__)


class FetchChildPage[ItemT](Protocol):
    """Read one page of a child collection's rows for an activity."""

    def __call__(self, activity_id: uuid.UUID, db: Session, *, page_number: int, num_records: int) -> list[ItemT]:
        """Return one page of rows.

        Args:
            activity_id: ID of the parent activity.
            db: Database session.
            page_number: 1-based page number.
            num_records: Page size.

        Returns:
            The rows of the page.
        """
        ...


def _hidden_fields(
    fields_by_hide_flag: Mapping[str, tuple[str, ...]], activity: activity_schema.ActivityRead
) -> list[str]:
    """Return the row fields the parent's set ``hide_*`` flags cover.

    Args:
        fields_by_hide_flag: The row fields each flag covers.
        activity: The parent activity, carrying its ``hide_*`` flags.

    Returns:
        The names of the fields to clear.
    """
    return [column for flag, columns in fields_by_hide_flag.items() if getattr(activity, flag) for column in columns]


def _without[ItemT: BaseModel](item: ItemT, hidden: list[str]) -> ItemT:
    """Return a row with some of its fields cleared.

    Args:
        item: The row.
        hidden: The names of the fields to clear.

    Returns:
        A cleared copy, or the row itself when there is nothing to clear.
    """
    return item.model_copy(update=dict.fromkeys(hidden)) if hidden else item


@dataclass(frozen=True)
class ChildCollection[ItemT: BaseModel, PageT: activity_schema.ActivityChildPage[Any]]:
    """A child collection's identity: what to read, and what guards it.

    Attributes:
        name: The resource in log messages (e.g. ``"laps"``).
        hide_attr: The parent activity's boolean ``hide_*`` flag guarding this
            child against a non-owner; ``None`` when no flag hides the whole collection, so only the access gate,
            the detail limit and the field masks apply.
        fetch: Read one page of rows for an activity.
        count: Count an activity's rows.
        build: Wrap rows plus the total in the package's own page envelope.
        fields_by_hide_flag: The row fields each of the parent's other ``hide_*`` flags
            withholds from a non-owner, cleared when the flag is set; empty when the rows
            carry nothing those flags cover.
        row_fields_by_hide_flag: The same map for one row, for fields whose meaning depends on the
            row; ``None`` when every row's fields mean the same.
    """

    name: str
    hide_attr: str | None
    fetch: FetchChildPage[ItemT]
    count: Callable[[uuid.UUID, Session], int]
    build: Callable[[list[ItemT], int, int, int], PageT]
    fields_by_hide_flag: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    row_fields_by_hide_flag: Callable[[ItemT], Mapping[str, tuple[str, ...]]] | None = None

    def _empty(self, page_number: int, num_records: int) -> PageT:
        """Return the empty page — the answer to both "none" and "not allowed".

        Args:
            page_number: 1-based page number.
            num_records: Page size.

        Returns:
            The empty page.
        """
        return self.build([], 0, page_number, num_records)

    def _mask(self, items: list[ItemT], activity: activity_schema.ActivityRead) -> list[ItemT]:
        """Clear what the parent's ``hide_*`` flags withhold from a viewer who is not the owner.

        Args:
            items: The rows about to be served.
            activity: The parent activity, carrying its ``hide_*`` flags.

        Returns:
            The rows, with every field a set flag covers cleared.
        """
        hidden = _hidden_fields(self.fields_by_hide_flag, activity)
        if self.row_fields_by_hide_flag is None:
            return [_without(item, hidden) for item in items]
        return [
            _without(item, [*hidden, *_hidden_fields(self.row_fields_by_hide_flag(item), activity)]) for item in items
        ]

    def _page(
        self,
        activity: activity_schema.ActivityRead,
        requester_user_id: uuid.UUID | None,
        page_number: int,
        num_records: int,
        db: Session,
    ) -> PageT:
        """Read one page and its total, masked for a viewer who is not the owner.

        Args:
            activity: The parent activity, as the viewer is allowed to see it.
            requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
            page_number: 1-based page number.
            num_records: Page size.
            db: Database session.

        Returns:
            The page and its total.
        """
        items = self.fetch(activity.id, db, page_number=page_number, num_records=num_records)
        if requester_user_id != activity.user_id:
            items = self._mask(items, activity)
        return self.build(items, self.count(activity.id, db), page_number, num_records)

    def list_for_requester(
        self,
        activity_id: uuid.UUID,
        requester_user_id: uuid.UUID,
        db: Session,
        *,
        page_number: int,
        num_records: int,
    ) -> PageT:
        """Return one page for an authenticated caller.

        Args:
            activity_id: The parent activity.
            requester_user_id: The authenticated caller.
            db: Database session.
            page_number: 1-based page number.
            num_records: Page size.

        Returns:
            The page envelope, empty when the activity hides this child from the caller or its detail is locked.

        Raises:
            NotFoundError: When the activity does not exist or is not visible to the caller, indistinguishable on
                purpose so the endpoint cannot be used to probe which activities exist.
        """
        activity = activity_child_access_service.resolve_readable_parent(activity_id, requester_user_id, db)
        if activity is None:
            raise core_exceptions.NotFoundError("Activity not found")
        detail_locked = activity_detail_window_service.get_locked_detail_days(activity.id, db) is not None
        return self.list_for_activity(
            activity,
            requester_user_id,
            db,
            detail_locked=detail_locked,
            page_number=page_number,
            num_records=num_records,
        )

    def list_for_activity(
        self,
        activity: activity_schema.ActivityRead,
        requester_user_id: uuid.UUID | None,
        db: Session,
        *,
        detail_locked: bool,
        page_number: int,
        num_records: int,
    ) -> PageT:
        """Return one page for an activity the caller has already resolved.

        The caller has already established that the viewer may see ``activity`` (as
        the viewer sees it, so its ``hide_*`` flags are present), so this only
        applies the child's own flag, the detail window and field masking, and runs no lookup of the parent.

        Args:
            activity: The parent activity, as the viewer is allowed to see it.
            requester_user_id: The authenticated viewer, or ``None`` for an anonymous one.
            db: Database session.
            detail_locked: Whether the activity is outside its owner's detail window.
            page_number: 1-based page number.
            num_records: Page size.

        Returns:
            The page envelope, empty when the child is hidden from this viewer or locked. A locked page says so
            only when the activity has rows, and never of a child that is hidden.
        """
        if self.hide_attr is not None and activity_child_access_service.is_hidden_from(
            activity, requester_user_id, hide_attr=self.hide_attr
        ):
            logger.debug(
                "Withheld an activity child; answering with an empty page",
                extra=core_logger.context(activity_id=activity.id, child=self.name),
            )
            return self._empty(page_number, num_records)
        if detail_locked:
            has_rows = self.count(activity.id, db) > 0
            return self._empty(page_number, num_records).model_copy(update={"detail_locked": has_rows})
        return self._page(activity, requester_user_id, page_number, num_records, db)

    def list_public(
        self,
        activity_id: uuid.UUID,
        db: Session,
        *,
        page_number: int,
        num_records: int,
    ) -> PageT:
        """Return one page for an anonymous caller.

        Args:
            activity_id: The parent activity.
            db: Database session.
            page_number: 1-based page number.
            num_records: Page size.

        Returns:
            The page envelope, empty when the activity hides this child or its detail is locked.

        Raises:
            NotFoundError: When the activity does not exist or is not publicly shareable, indistinguishable on
                purpose since the route is unauthenticated.
        """
        activity = activity_child_access_service.resolve_public_parent(activity_id, db)
        if activity is None:
            raise core_exceptions.NotFoundError("Activity not found")
        detail_locked = activity_detail_window_service.get_locked_detail_days(activity.id, db) is not None
        return self.list_for_activity(
            activity, None, db, detail_locked=detail_locked, page_number=page_number, num_records=num_records
        )
