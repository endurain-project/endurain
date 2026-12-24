"""Data migration entry points of the activities."""

import html

from sqlalchemy.orm import Session

import core.pagination as core_pagination
import core.sanitization as core_sanitization
import modules.activities.activity.crud as activity_crud


def _as_written(stored: str) -> str | None:
    """Return a stored text with its escaped characters given back.

    Args:
        stored: The stored text.

    Returns:
        The text, or ``None`` when there is nothing to give back or when cleaning would change more than the escapes,
        as it does to a text stored before texts were sanitized: what it would drop is the user's.
    """
    text = core_sanitization.sanitize_markdown(stored)
    if text is None or text == stored or html.unescape(text) != html.unescape(stored):
        return None
    return text


def rewrite_escaped_text(db: Session) -> int:
    """Give the descriptions and private notes stored as escaped HTML their characters back.

    Each page is committed on its own, and a text given its characters back is not changed again, so a run after one
    that stopped takes up what is left.

    Args:
        db: Database session.

    Returns:
        How many activities were rewritten.
    """
    rewritten = 0
    batch_size = core_pagination.DEFAULT_MAINTENANCE_BATCH_SIZE
    for page in core_pagination.iter_keyset_pages(
        lambda after_id: activity_crud.list_escaped_texts(db, after_id=after_id, limit=batch_size),
        lambda row: row[0],
        page_size=batch_size,
    ):
        for activity_id, description, private_notes in page:
            texts = {
                name: (stored, text)
                for name, stored in (("description", description), ("private_notes", private_notes))
                if stored is not None and (text := _as_written(stored)) is not None
            }
            if texts and activity_crud.rewrite_text(activity_id, texts, db):
                rewritten += 1
        db.commit()
    return rewritten
