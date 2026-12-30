"""Package-owned internal data shapes for activity lengths."""

import modules.activities.activity_lengths.schema as activity_lengths_schema


class ActivityLengthsCreate(activity_lengths_schema.ActivityLengthsBase):
    """A parsed or archived pool length to persist; the parent id is passed to the store."""
