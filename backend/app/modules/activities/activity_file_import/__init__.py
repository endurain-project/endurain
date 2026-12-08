"""Turns activity file bytes into the canonical parsed contract.

``.gpx`` / ``.tcx`` / ``.fit`` in, ``ParsedFile`` out, in three steps: a decoder (``gpx_decoder``, ``tcx_decoder``,
``fit_decoder``) reads the file into a format-agnostic ``Recording``, ``cleaning`` drops the samples no athlete could
have recorded, and ``assembly`` builds the ``ParsedActivity`` of each session from the cleaned recording.
``parser_registry`` maps a file extension to that chain. ``gpx_encoder`` and ``tcx_encoder`` write a recording back out,
and ``stored_recording`` builds the recording of a stored activity from the values its caller read.
Pure by contract: no database, no privacy settings, no gear lookup, no provider client, no HTTP, which is what makes a
parser testable with bytes alone. The domain context a parsed activity needs (owner privacy defaults, gear, provider
ids) is re-attached afterwards by ``activity_ingestion.enrichment_service``, and the ``activity-file-import-purity``
import-linter contract keeps it that way.

Callers outside this package use :mod:`integration_service` (``parse``, ``auto_lap_distance_km``,
``encode_stored_activity``), with :mod:`contracts` and :mod:`constants`; the decoder, cleaning, assembly, encoder and
registry modules are private to it. Importing this package does not pull in a parser.
"""
