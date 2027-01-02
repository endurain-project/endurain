"""Internal activity-thumbnail contract: the outcome of a render request.

Separate from :mod:`schema` (which the thumbnail package has none of) for the reason
:mod:`modules.activities.activity.contracts` states: this is an **inter-module
interface**, not an HTTP shape. The render subscribers need to tell "a new image
was stored" apart from "nothing was rendered", because only the former means the
browser's cached map is now wrong and the owner should be told to look again.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class GenerateOutcome:
    """What generating an activity's thumbnail did.

    Attributes:
        key: The activity's storage key, when it has one after the call — freshly
            stored or already there — ``None`` when nothing is stored.
        stored: Whether this call stored a *new* render. ``True`` only when the
            route was drawn and the blob written; ``False`` when an existing key was
            kept, the activity has too few waypoints, or the render was skipped.
    """

    key: str | None
    stored: bool
