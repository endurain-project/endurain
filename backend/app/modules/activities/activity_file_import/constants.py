"""Constants of the activity file decoders and encoders."""

from enum import StrEnum


class ExportFormat(StrEnum):
    """A file format a stored activity is written as.

    Attributes:
        GPX: GPX 1.1, which holds positioned samples only.
        TCX: TCX v2, which holds laps and samples with or without a position.
    """

    GPX = "gpx"
    TCX = "tcx"
