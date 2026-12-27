"""Activity best efforts sub-module: the records of each sport, and the best efforts of an activity.

It owns no table: the efforts are stored with an activity's samples and the longest distance and most elevation gain
are values of the activity itself. This package says which of them are records and who sees what of them.

This package exports nothing from ``__init__``; other modules use it only through
``integration_service`` (see ``tests/architecture``).
"""
