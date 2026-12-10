"""Typed callbacks the followers namespace asks composition to install.

Followers sits below the activities and notifications modules, so it states the clean-ups it needs
and ``app/module_registry.py`` installs the answers.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

#: ``(blocker_id, blocked_id, db)`` -> stages deleting what the two users left on each other's records.
BlockCleaner = Callable[[uuid.UUID, uuid.UUID, Session], None]


@dataclass(frozen=True, kw_only=True)
class BlockCleaners:
    """The clean-ups composition installs for a new block.

    Attributes:
        interactions: Stages deleting the likes and comments between the two users, both directions.
        interaction_notifications: Stages deleting the likes and comment notifications each received from the other.
    """

    interactions: BlockCleaner
    interaction_notifications: BlockCleaner
