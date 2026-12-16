"""Constants of the activity file downloads."""

from enum import StrEnum


class FileFormat(StrEnum):
    """The format of a downloaded activity file, its extension.

    Attributes:
        FIT: A FIT file, only ever an original.
        GPX: A GPX file, an original or written from the stored activity.
        TCX: A TCX file, an original or written from the stored activity.
    """

    FIT = "fit"
    GPX = "gpx"
    TCX = "tcx"


#: The media type each downloaded file format is sent as, by format.
MEDIA_TYPES: dict[FileFormat, str] = {
    FileFormat.FIT: "application/vnd.ant.fit",
    FileFormat.GPX: "application/gpx+xml",
    FileFormat.TCX: "application/vnd.garmin.tcx+xml",
}
