"""Typed request parameters of the activity file downloads."""

from typing import Annotated

from fastapi import Query

import modules.activities.activity_file_import.constants as activity_file_import_constants

#: The ``format`` query parameter: the file format the activity is written as.
ExportFormatQuery = Annotated[
    activity_file_import_constants.ExportFormat,
    Query(alias="format", description="The file format to write the activity as: `gpx` or `tcx`."),
]
