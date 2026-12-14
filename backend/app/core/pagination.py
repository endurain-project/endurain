"""The one paginated-list envelope every module returns.

A list endpoint returns this instead of a bare array, so a client can render
"showing 25 of 340" and decide whether a next page exists from the response it
already has. The alternative — a bare array plus a separate ``/count`` call —
costs two round trips, makes the client repeat its filters, and lets the count
disagree with the list it describes.

It is generic and lives in ``core`` rather than being redefined per module
because the shape is not a fact about any one domain, and two modules inventing
slightly different envelopes is exactly the drift a shared type prevents. Each
module aliases it for its own item type (e.g. ``ActivityPage = Page[Activity]``),
which keeps the call sites readable and gives the generated OpenAPI client a
concrete component per resource.
"""

import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Self

from fastapi import Depends, Query
from pydantic import BaseModel

import core.cryptography as core_cryptography
import core.exceptions as core_exceptions

#: Default page size for a *browse* list (activities, followers) when the request
#: omits pagination. Declared here so the routers stop each keeping a private
#: copy of the same two numbers.
DEFAULT_NUM_RECORDS = 25

#: Hard cap on the client-requested page size, bounding query and serialization
#: cost per request (defense against resource exhaustion).
MAX_NUM_RECORDS = 200

#: Hard cap on the client-requested page number, so a request cannot ask the database for an arbitrarily
#: deep ``OFFSET`` (defense against resource exhaustion).
MAX_PAGE_NUMBER = 100000

#: Default page size for an activity's *child* collections (laps, sets, workout
#: steps). Unlike a browse list these are "everything hanging off one parent",
#: which a client almost always wants in full, so the default is the cap rather
#: than a small window — the parameter exists to bound the response, not to make
#: the common read a multi-page walk.
DEFAULT_CHILD_NUM_RECORDS = MAX_NUM_RECORDS

#: Rows per database-only maintenance scan. These passes batch-load records and
#: process them in memory without performing one external request per row.
DEFAULT_MAINTENANCE_BATCH_SIZE = 500

#: Rows per maintenance scan whose consumer performs external I/O for each row,
#: such as reverse geocoding.
DEFAULT_EXTERNAL_IO_BATCH_SIZE = 200


def page_offset(page_number: int, num_records: int) -> int:
    """Return the number of rows before a 1-based page.

    Args:
        page_number: 1-based page number.
        num_records: Page size.

    Returns:
        The ``OFFSET`` of the page.
    """
    return (page_number - 1) * num_records


@dataclass(frozen=True)
class PageParams:
    """A request's resolved paging window.

    Attributes:
        page_number: 1-based page number.
        num_records: Page size.
    """

    page_number: int
    num_records: int

    @property
    def offset(self) -> int:
        """Return the number of rows before this page.

        Returns:
            The ``OFFSET`` of the page.
        """
        return page_offset(self.page_number, self.num_records)


def list_page_params(
    page_number: Annotated[int | None, Query(ge=1, le=MAX_PAGE_NUMBER)] = None,
    num_records: Annotated[int | None, Query(ge=1, le=MAX_NUM_RECORDS)] = None,
) -> PageParams:
    """Resolve the paging window for a browse-list route.

    The browse-list counterpart of :func:`child_page_params`: same bounds, but an
    omitted size means the small default window rather than the cap.

    Args:
        page_number: Requested 1-based page, or None when omitted.
        num_records: Requested page size, or None when omitted.

    Returns:
        The resolved window.

    Raises:
        None.
    """
    return PageParams(page_number or 1, num_records or DEFAULT_NUM_RECORDS)


def child_page_params(
    page_number: Annotated[int | None, Query(ge=1, le=MAX_PAGE_NUMBER)] = None,
    num_records: Annotated[int | None, Query(ge=1, le=MAX_NUM_RECORDS)] = None,
) -> PageParams:
    """Resolve the paging window for a child-collection route.

    A FastAPI dependency rather than two parameters per handler: the bounds and
    the "omitted means the default" rule were repeated verbatim in every child
    router, which is how one of them ends up with a different cap.

    Args:
        page_number: Requested 1-based page, or None when omitted.
        num_records: Requested page size, or None when omitted.

    Returns:
        The resolved window.

    Raises:
        None.
    """
    return PageParams(page_number or 1, num_records or DEFAULT_CHILD_NUM_RECORDS)


#: A browse-list route's paging window, declared as ``page: core_pagination.ListPage``.
ListPage = Annotated[PageParams, Depends(list_page_params)]

#: A child-collection route's paging window, declared as ``page: core_pagination.ChildPage``.
ChildPage = Annotated[PageParams, Depends(child_page_params)]


class Page[ItemT](BaseModel):
    """One page of results plus everything needed to paginate.

    Attributes:
        items: The records on this page.
        total: Total matching records across all pages, carrying the same filters
            and the same access scoping as ``items``.
        page: The 1-based page number these items came from.
        num_records: The page size used.
        next: The next page number, or ``None`` when this is the last page.
    """

    items: list[ItemT]
    total: int
    page: int
    num_records: int
    next: int | None = None

    @classmethod
    def build(
        cls,
        items: list[ItemT] | None,
        total: int,
        page: int,
        num_records: int,
    ) -> Self:
        """Assemble a page, deriving ``next`` from the totals.

        Deriving ``next`` server-side is what stops every client reimplementing
        the same page arithmetic (and getting the final page wrong).

        Args:
            items: The records on this page (``None`` is treated as empty, so a
                CRUD layer that returns ``None`` for "no rows" needs no special
                casing at the call site).
            total: Total matching records across all pages.
            page: The 1-based page number.
            num_records: The page size.

        Returns:
            The populated page envelope.
        """
        rows = items or []
        return cls(
            items=rows,
            total=total,
            page=page,
            num_records=num_records,
            next=page + 1 if page * num_records < total else None,
        )


# --- Keyset pagination -------------------------------------------------------
#
# Offset pagination is wrong for any list that grows at the head. Between a
# client's page 1 and page 2, a newly inserted row shifts every later row down
# one, so the client sees the boundary row twice and never sees whatever it
# displaced. The following feed receives inserts continuously, which makes that
# the normal case rather than a race. A keyset cursor names the last row seen
# instead of counting how many to discard, so concurrent inserts cannot shift
# the window. It also drops the ``COUNT(*)`` and the ``OFFSET n`` scan.

# Separates the two cursor components. An ISO-8601 timestamp cannot contain it, and
# the id is everything after the last one, so no escaping is needed.
_CURSOR_SEPARATOR = "|"


class CursorPage[ItemT](BaseModel):
    """One keyset-paginated slice plus the cursor for the next one.

    Deliberately carries no ``total``: producing one costs a second aggregate
    query over the whole filtered set on every request, and for a feed it is
    stale before the client renders it.

    Attributes:
        items: The records in this slice, newest first.
        num_records: The page size used.
        next_cursor: Opaque cursor for the following slice, or ``None`` when the
            end has been reached.
    """

    items: list[ItemT]
    num_records: int
    next_cursor: str | None = None


def encode_cursor(sort_value: datetime, tiebreak_id: uuid.UUID) -> str:
    """Encode a keyset position into an opaque cursor.

    The cursor is ``{sort_value}|{id}`` encrypted with the server key. It is encrypted, not merely
    encoded, because the sort value can be one the caller must not see (a feed entry whose start time
    its owner hid). It need not be signed against forgery: the rows a caller may see are derived from
    their own identity on every request, so a forged cursor only moves the window inside a result set
    they were already entitled to.

    Args:
        sort_value: The sort column of the last row in the slice.
        tiebreak_id: That row's id, disambiguating equal sort values.

    Returns:
        The encoded cursor.
    """
    raw = f"{sort_value.isoformat()}{_CURSOR_SEPARATOR}{tiebreak_id!s}"
    return core_cryptography.encrypt_token_fernet(raw)


def decode_uuid_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """Decode an opaque cursor whose id is a UUID back into a keyset position.

    Args:
        cursor: A cursor previously produced by :func:`encode_cursor`.

    Returns:
        The ``(sort_value, id)`` pair the cursor encodes.

    Raises:
        InvalidInputError: When the cursor is not one this server issued.
    """
    try:
        raw = core_cryptography.decrypt_token_fernet(cursor)
        sort_value, separator, tiebreak_id = (raw or "").rpartition(_CURSOR_SEPARATOR)
        if not separator or not tiebreak_id:
            raise ValueError("The cursor has no id")
        return datetime.fromisoformat(sort_value), uuid.UUID(tiebreak_id)
    except (ValueError, core_exceptions.UndecryptableError) as err:
        raise core_exceptions.InvalidInputError("Invalid pagination cursor") from err


def iter_keyset_pages[T, K](
    fetch_page: Callable[[K | None], Sequence[T]], key: Callable[[T], K], *, page_size: int | None = None
) -> Iterator[Sequence[T]]:
    """Yield the pages of a keyset scan until a fetch returns no rows.

    The helper holds no session or transaction: ``fetch_page`` opens and closes whatever it needs for each
    page, and the caller decides what happens between pages. The next page is fetched only when the caller
    asks for it, so leaving the loop early reads nothing more.

    Args:
        fetch_page: Reads the page after the given key (None for the first page), ordered by key.
        key: The key of a row, as ``fetch_page`` orders and filters by it.
        page_size: The limit ``fetch_page`` applies. A page shorter than it is the last one, so no further
            fetch is made; None fetches until a page comes back empty.

    Yields:
        Each non-empty page, in key order.
    """
    after: K | None = None
    while page := fetch_page(after):
        yield page
        if page_size is not None and len(page) < page_size:
            return
        after = key(page[-1])
