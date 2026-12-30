"""Centralized file upload handling with security validation.

All file uploads in the backend MUST go through this module:

- :func:`read_validated_upload_sync` / :func:`save_validated_upload_sync` —
  validate an upload, then return its bytes or stream it to disk.
- :func:`validate_bytes_sync` / :func:`validate_local_file_sync` — validate
  bytes and files on disk.
- :func:`save_chunks_sync` — write a download to disk under its kind's cap.
- :func:`extract_validated_zip_sync` — zip-slip-safe extraction.
- :data:`file_validator` — single shared :class:`FileValidator` instance.

Every entry point blocks: the safeuploads synchronous validators refuse a
thread that runs an event loop, so they are called from synchronous FastAPI
routes (Starlette runs them on a threadpool worker), jobs and worker pools.

The unified pipeline gives every upload the same defenses:

- Filename security (Unicode, Windows reserved names, traversal)
  via :mod:`safeuploads`.
- MIME / magic-number / signature validation per content type.
- Configured size and decompression-bomb limits.
- Atomic ``.part``-then-rename writes with cleanup on failure.
- Structured audit logging with a per-request correlation ID.
"""

import contextlib
import functools
import gzip
import hashlib
import io
import lzma
import math
import os
import shutil
import struct
import tempfile
import zipfile
import zlib
from collections.abc import Callable, Generator, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import BinaryIO, ClassVar

from fastapi import UploadFile
from PIL import ExifTags, Image, ImageCms, ImageOps, UnidentifiedImageError
from safeuploads import (
    ErrorCode,
    FileSecurityConfig,
    FileValidator,
    SecurityLimits,
    SeekableFile,
    ValidationResult,
)
from safeuploads.exceptions import (
    CompressionSecurityError,
    ExtensionSecurityError,
    FilenameSecurityError,
    FileSecurityError,
    FileSignatureError,
    FileSizeError,
    FileValidationError,
    ImageDimensionError,
    MimeTypeError,
    UnicodeSecurityError,
    WindowsReservedNameError,
    ZipBombError,
)

import core.exceptions as core_exceptions
import core.logger as core_logger

logger = core_logger.get_logger(__name__)

# ---------------------------------------------------------------------------
# Module-level configuration and shared validator
# ---------------------------------------------------------------------------

# Activity files (.gpx/.tcx/.fit) and gzip-wrapped variants can be
# large multi-day .fit files. 200 MiB bounds an activity file and its gzip.
_MAX_ACTIVITY_BYTES = 200 * 1024 * 1024
_MAX_GZIP_BYTES = 200 * 1024 * 1024

_MAX_ZIP_BYTES = 500 * 1024 * 1024
_MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
_MAX_FILES_SAME_TYPE = 2000

#: Most entries a bulk-import archive may hold, all of one extension if need be. The upload validator, the
#: archive listing and the importer share the cap. The entries of the ZIPs an importer opens inside the archive count
#: towards it: a Garmin export holds a file per day and device besides one per activity.
MAX_ARCHIVE_MEMBERS = 100_000

#: A profile archive holds one original file per activity plus media and the data entries, so it may hold this many
#: entries, all of one extension if need be. The upload validator and the importer share the cap.
MAX_PROFILE_ARCHIVE_ENTRIES = 100_000

#: A profile archive's data is mostly the activity streams as JSON, so it may expand further than other archives.
#: The upload byte cap and the compression-ratio cap still apply, and the importer reads one entry at a time.
MAX_PROFILE_ARCHIVE_UNCOMPRESSED_BYTES = 8 * 1024 * 1024 * 1024

#: Seconds checking an archive of many entries (a profile or bulk-import archive) may take, per analysis pass and in
#: all. The library's defaults end the check of an archive well below the entry caps, so these leave room for that many
#: entries on a slow server.
_LARGE_ARCHIVE_ANALYSIS_SECONDS = 60.0
_LARGE_ARCHIVE_VALIDATION_SECONDS = 120.0

#: Default 20 MiB image cap from safeuploads is kept; explicitly stated here so it appears alongside the other
#: ceilings. The cap on one image, whether uploaded or read out of an archive.
MAX_IMAGE_BYTES = 20 * 1024 * 1024

# A compressed image can be tiny on disk and still decode to gigabytes, so the byte cap is not enough.
# 50 megapixels covers the 48 MP photos phones take.
_MAX_IMAGE_PIXELS = 50_000_000


#: The one image allow-list: every accepted extension with the media type it is stored and served as. The upload
#: validator, the route-level extension checks, the content-type maps and the signature sniffing all derive from it.
IMAGE_CONTENT_TYPES: Mapping[str, str] = MappingProxyType(
    {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }
)


def _is_webp(data: bytes) -> bool:
    """Return whether the bytes start with a WebP RIFF container header.

    Args:
        data: The leading bytes of a file.

    Returns:
        True when the header is ``RIFF....WEBP``.
    """
    return data[:4] == b"RIFF" and data[8:12] == b"WEBP"


class _SecurityConfig(FileSecurityConfig):
    """The library's settings, without the image formats the server cannot decode, such as HEIC."""

    ALLOWED_IMAGE_TYPES: ClassVar[Mapping[str, frozenset[str]]] = {
        media_type: extensions
        for media_type, extensions in FileSecurityConfig.ALLOWED_IMAGE_TYPES.items()
        if media_type in IMAGE_CONTENT_TYPES.values()
    }


def _build_security_config() -> FileSecurityConfig:
    """Build a :class:`FileSecurityConfig` with the Endurain-specific limits.

    Returns:
        Configured instance with Endurain-specific limits applied.
    """
    limits = SecurityLimits(
        max_image_size=MAX_IMAGE_BYTES,
        max_image_pixels=_MAX_IMAGE_PIXELS,
        max_zip_size=_MAX_ZIP_BYTES,
        max_activity_file_size=_MAX_ACTIVITY_BYTES,
        max_gzip_size=_MAX_GZIP_BYTES,
        max_uncompressed_size=_MAX_UNCOMPRESSED_BYTES,
        max_number_files_same_type=_MAX_FILES_SAME_TYPE,
        # Strava bulk exports store activities as ``.fit.gz`` entries inside the ZIP.
        allow_nested_archives=True,
        enable_audit_logging=True,
    )
    config = _SecurityConfig()
    config.limits = limits
    return config


#: Application-wide :class:`FileValidator`. Stateless w.r.t. uploads;
#: safe to share. Do **not** instantiate ``FileValidator`` elsewhere.
file_validator: FileValidator = FileValidator(config=_build_security_config())


def _build_profile_archive_config() -> FileSecurityConfig:
    """Build the limits of a profile export archive, which holds far more entries and data than other uploads.

    Returns:
        The shared limits with the profile archive's entry, uncompressed-size and checking-time caps.
    """
    config = _build_security_config()
    config.limits = replace(
        config.limits,
        max_zip_entries=MAX_PROFILE_ARCHIVE_ENTRIES,
        max_total_entries_recursive=MAX_PROFILE_ARCHIVE_ENTRIES,
        max_number_files_same_type=MAX_PROFILE_ARCHIVE_ENTRIES,
        max_uncompressed_size=MAX_PROFILE_ARCHIVE_UNCOMPRESSED_BYTES,
        zip_analysis_timeout=_LARGE_ARCHIVE_ANALYSIS_SECONDS,
        max_validation_time_seconds=_LARGE_ARCHIVE_VALIDATION_SECONDS,
    )
    return config


#: Validator for a profile export archive.
_profile_archive_validator: FileValidator = FileValidator(config=_build_profile_archive_config())


def _build_bulk_archive_config(nested_archive_patterns: tuple[str, ...] = ()) -> FileSecurityConfig:
    """Build the limits of a bulk-import archive, which holds one activity file per activity.

    Args:
        nested_archive_patterns: Which ZIPs inside the archive the importer opens (:func:`is_opened_archive`). Only
            their content is inspected, as nothing reads the others. None given means every ZIP inside is inspected.

    Returns:
        The shared limits with the entry and checking-time caps of a large archive; the byte caps stay the shared
        ones, so the archive may still unpack to at most 2 GiB.
    """
    config = _build_security_config()
    config.limits = replace(
        config.limits,
        max_zip_entries=MAX_ARCHIVE_MEMBERS,
        max_total_entries_recursive=MAX_ARCHIVE_MEMBERS,
        max_number_files_same_type=MAX_ARCHIVE_MEMBERS,
        zip_analysis_timeout=_LARGE_ARCHIVE_ANALYSIS_SECONDS,
        max_validation_time_seconds=_LARGE_ARCHIVE_VALIDATION_SECONDS,
        nested_archive_patterns=nested_archive_patterns or None,
    )
    return config


@functools.cache
def _bulk_archive_validator(nested_archive_patterns: tuple[str, ...] = ()) -> FileValidator:
    """Return the validator for a bulk-import archive, one per set of patterns the registered formats use.

    Args:
        nested_archive_patterns: Which ZIPs inside the archive the importer opens.

    Returns:
        The validator.
    """
    return FileValidator(config=_build_bulk_archive_config(nested_archive_patterns))


#: Structured audit logger backing the ``safeuploads.audit`` Python
#: logger. Records validation start/success/failure events with a
#: per-request correlation ID.
# ---------------------------------------------------------------------------
# Upload kinds and per-kind dispatch
# ---------------------------------------------------------------------------


class UploadKind(StrEnum):
    """Logical content-type of an upload."""

    IMAGE = "image"
    ZIP = "zip"
    BULK_ARCHIVE = "bulk_archive"
    PROFILE_ARCHIVE = "profile_archive"
    ACTIVITY = "activity"
    GZIP = "gzip"


def _validator_for(
    kind: UploadKind, nested_archive_patterns: tuple[str, ...] = ()
) -> Callable[[SeekableFile, str], ValidationResult]:
    """Return the safeuploads synchronous validator for a kind.

    Args:
        kind: The logical content type.
        nested_archive_patterns: For a bulk-import archive, which ZIPs inside it the importer opens.

    Returns:
        The validator.
    """
    if kind is UploadKind.IMAGE:
        return file_validator.validate_image_file_sync
    if kind is UploadKind.ZIP:
        return file_validator.validate_zip_file_sync
    if kind is UploadKind.BULK_ARCHIVE:
        return _bulk_archive_validator(nested_archive_patterns).validate_zip_file_sync
    if kind is UploadKind.PROFILE_ARCHIVE:
        return _profile_archive_validator.validate_zip_file_sync
    if kind is UploadKind.ACTIVITY:
        return file_validator.validate_activity_file_sync
    if kind is UploadKind.GZIP:
        return file_validator.validate_gzip_file_sync
    raise ValueError(f"Unsupported UploadKind: {kind!r}")


def max_bytes_for(kind: UploadKind) -> int:
    """Return the configured byte cap for a kind."""
    limits = file_validator.config.limits
    if kind is UploadKind.IMAGE:
        return limits.max_image_size
    if kind is UploadKind.ZIP:
        return limits.max_zip_size
    if kind is UploadKind.BULK_ARCHIVE:
        return _bulk_archive_validator().config.limits.max_zip_size
    if kind is UploadKind.PROFILE_ARCHIVE:
        return _profile_archive_validator.config.limits.max_zip_size
    if kind is UploadKind.ACTIVITY:
        return limits.max_activity_file_size
    if kind is UploadKind.GZIP:
        return limits.max_gzip_size
    raise ValueError(f"Unsupported UploadKind: {kind!r}")


# ---------------------------------------------------------------------------
# Exception mapping
# ---------------------------------------------------------------------------


def _to_domain_error(err: FileSecurityError) -> core_exceptions.DomainError:
    """Translate a safeuploads exception into a domain error.

    The safeuploads error code is not part of the response: the validators'
    own taxonomy is an implementation detail of this module, and the
    exception is logged with its type by the caller.

    Args:
        err: Safeuploads exception raised during validation.

    Returns:
        ``PayloadTooLargeError`` for a size violation,
        ``UnsupportedMediaTypeError`` for a file type the validators refuse,
        ``InvalidInputError`` for an empty file or other content the validators
        reject, ``ProcessingError`` otherwise.
    """
    if isinstance(err, FileSizeError) and err.error_code == ErrorCode.FILE_EMPTY:
        return core_exceptions.InvalidInputError(str(err))
    if isinstance(err, (FileSizeError, ImageDimensionError)):
        return core_exceptions.PayloadTooLargeError(str(err))
    if isinstance(err, (MimeTypeError, FileSignatureError, ExtensionSecurityError)):
        return core_exceptions.UnsupportedMediaTypeError(str(err))
    if isinstance(
        err,
        (
            FilenameSecurityError,
            WindowsReservedNameError,
            UnicodeSecurityError,
            ZipBombError,
            CompressionSecurityError,
            FileValidationError,
        ),
    ):
        return core_exceptions.InvalidInputError(str(err))
    return core_exceptions.ProcessingError(str(err))


# ---------------------------------------------------------------------------
# Validation-only entry point
# ---------------------------------------------------------------------------


def _validate_file(
    file: BinaryIO, filename: str, *, kind: UploadKind, nested_archive_patterns: tuple[str, ...] = ()
) -> str:
    """Validate a seekable binary file's content on the calling thread.

    The file is rewound to position 0 on success.

    Args:
        file: The content to validate.
        filename: Logical filename used for filename and extension checks.
        kind: Logical content type to validate against.
        nested_archive_patterns: For a bulk-import archive, which ZIPs inside it the importer opens.

    Returns:
        The sanitized filename.

    Raises:
        DomainError: 400/413/415/500 mapped from the underlying
            safeuploads exception (see :func:`_to_domain_error`).
    """
    try:
        return _validator_for(kind, nested_archive_patterns)(file, filename).filename
    except FileSecurityError as err:
        domain_error = _to_domain_error(err)
        if isinstance(domain_error, core_exceptions.ProcessingError):
            logger.warning("Upload validation failed", exc_info=err, extra=core_logger.context(kind=kind.value))
        else:
            # The client's file broke a rule; the boundary answers it, so it is not logged above DEBUG.
            logger.debug("Upload rejected", exc_info=err, extra=core_logger.context(kind=kind.value))
        raise domain_error from err


# ---------------------------------------------------------------------------
# XML activity files start with their declaration
# ---------------------------------------------------------------------------

_XML_ACTIVITY_EXTENSIONS = frozenset({".gpx", ".tcx"})
_UTF8_BOM = b"\xef\xbb\xbf"
_XML_DECLARATION = b"<?xml"
# No encoding attribute: a document without a declaration is UTF-8 unless a byte order mark says otherwise.
_XML_ADDED_DECLARATION = b'<?xml version="1.0"?>'
_XML_WHITESPACE = b" \t\r\n"


def _is_xml_activity(kind: UploadKind, filename: str) -> bool:
    """Whether a file of ``kind`` named ``filename`` is a GPX or TCX activity."""
    return kind is UploadKind.ACTIVITY and os.path.splitext(filename)[1].lower() in _XML_ACTIVITY_EXTENSIONS


def _xml_prefix_fix(file: BinaryIO) -> tuple[int, int, bytes] | None:
    """Find what to change so an XML activity file starts with its declaration.

    The validator sniffs an XML file as plain text unless it starts with its
    ``<?xml`` declaration, after an optional UTF-8 byte order mark, and the GPX
    and TCX parsers refuse a declaration that is not first. Whitespace in front
    of the declaration goes, and a document without one gets one in front of
    its first markup. Anything else, and a file over the activity byte cap that
    the validator rejects anyway, needs no change. The file is left at offset 0.

    Args:
        file: Seekable binary file opened for reading.

    Returns:
        ``(start, end, replacement)``: the byte range to replace and what to
        put there, or ``None`` when the file needs no change.
    """
    size = file.seek(0, os.SEEK_END)
    file.seek(0)
    if size > _MAX_ACTIVITY_BYTES:
        return None
    start = len(_UTF8_BOM) if file.read(len(_UTF8_BOM)) == _UTF8_BOM else 0
    file.seek(start)
    end = start
    while chunk := file.read(_STREAM_CHUNK_BYTES):
        rest = chunk.lstrip(_XML_WHITESPACE)
        end += len(chunk) - len(rest)
        if rest:
            break
    file.seek(end)
    # One byte past ``<?xml`` tells the declaration from a processing instruction such as ``<?xml-stylesheet``.
    head = file.read(len(_XML_DECLARATION) + 1)
    file.seek(0)
    if head[: len(_XML_DECLARATION)] == _XML_DECLARATION and head[len(_XML_DECLARATION) :] in _XML_WHITESPACE:
        return (start, end, b"") if end > start else None
    if head.startswith(b"<"):
        return start, end, _XML_ADDED_DECLARATION
    return None


def _apply_xml_prefix_fix(file: BinaryIO, fix: tuple[int, int, bytes]) -> None:
    """Replace the byte range :func:`_xml_prefix_fix` found, in place, and rewind.

    Args:
        file: Seekable binary file opened for reading and writing.
        fix: ``(start, end, replacement)`` from :func:`_xml_prefix_fix`.
    """
    start, end, replacement = fix
    # The rest of the file moves left or right, so it is copied aside and written back after the replacement.
    with tempfile.TemporaryFile() as rest:
        file.seek(end)
        shutil.copyfileobj(file, rest, _STREAM_CHUNK_BYTES)
        file.seek(start)
        file.write(replacement)
        rest.seek(0)
        shutil.copyfileobj(rest, file, _STREAM_CHUNK_BYTES)
    file.truncate()
    file.seek(0)
    logger.info("Activity file rewritten to start with its XML declaration")


def _validate_upload(file: UploadFile, *, kind: UploadKind, nested_archive_patterns: tuple[str, ...] = ()) -> None:
    """Validate an upload and replace its filename with the sanitized one.

    A GPX or TCX activity is first rewritten in the request's buffer to start
    with its XML declaration (see :func:`_xml_prefix_fix`).

    Args:
        file: Incoming :class:`fastapi.UploadFile`.
        kind: Logical content type to validate against.
        nested_archive_patterns: For a bulk-import archive, which ZIPs inside it the importer opens.

    Raises:
        DomainError: As :func:`_validate_file`.
    """
    if _is_xml_activity(kind, file.filename or "") and (fix := _xml_prefix_fix(file.file)) is not None:
        _apply_xml_prefix_fix(file.file, fix)
    file.filename = _validate_file(
        file.file, file.filename or "", kind=kind, nested_archive_patterns=nested_archive_patterns
    )


def validate_local_file_sync(
    path: str | os.PathLike[str],
    *,
    kind: UploadKind,
    filename: str | None = None,
) -> None:
    """Validate a file already on disk.

    Used for content that did not arrive as an upload, such as the inner payload
    after decompressing a ``.gz`` activity. A GPX or TCX activity is first
    rewritten in place to start with its XML declaration (see
    :func:`_xml_prefix_fix`), so call it only on the server's own working copy;
    a file that needs no change is only read.

    Args:
        path: Filesystem path of the file to validate.
        kind: Logical content type to validate against.
        filename: Optional logical filename used for filename and extension
            checks. Defaults to ``os.path.basename(path)``.

    Raises:
        DomainError: As :func:`_validate_file`.
    """
    actual_filename = filename or os.path.basename(os.fspath(path))
    if _is_xml_activity(kind, actual_filename):
        with open(path, "rb") as fh:
            fix = _xml_prefix_fix(fh)
        if fix is not None:
            with open(path, "r+b") as fh:
                _apply_xml_prefix_fix(fh, fix)
    with open(path, "rb") as fh:
        _validate_file(fh, actual_filename, kind=kind)


# ---------------------------------------------------------------------------
# Filename resolver (defense in depth — server-generated names only)
# ---------------------------------------------------------------------------


def _resolve_upload_path(upload_dir: str, filename: str) -> Path:
    """Resolve an upload filename inside the target directory.

    Args:
        upload_dir: Trusted upload directory.
        filename: Caller-provided filename.

    Returns:
        Resolved path inside the upload directory.

    Raises:
        DomainError: If the filename is empty or unsafe.
    """
    candidate_name = Path(filename)
    if not filename or candidate_name.is_absolute():
        raise core_exceptions.InvalidInputError("Invalid filename")
    if candidate_name.name != filename:
        raise core_exceptions.InvalidInputError("Invalid filename")

    if "\x00" in filename:
        raise core_exceptions.InvalidInputError("Invalid filename")

    upload_root = Path(upload_dir).resolve()
    file_path = (upload_root / filename).resolve()
    try:
        file_path.relative_to(upload_root)
    except ValueError as err:
        raise core_exceptions.InvalidInputError("Invalid filename") from err
    return file_path


# ---------------------------------------------------------------------------
# Streaming writer primitive
# ---------------------------------------------------------------------------

_STREAM_CHUNK_BYTES = 1024 * 1024


def _chunks_to_path_sync(chunks: Iterable[bytes], destination: Path, max_bytes: int) -> int:
    """Write chunks to ``destination``, holding one at a time in memory.

    Writes to a sibling ``.part`` file first and atomically renames
    on success. Removes the ``.part`` file on any failure path so
    the destination directory never accumulates orphaned bytes.

    Args:
        chunks: The content, in order; none is taken after the one that passes the cap.
        destination: Final path to write to.
        max_bytes: Hard cap on total bytes accepted.

    Returns:
        How many bytes were written.

    Raises:
        DomainError: 413 when the content exceeds ``max_bytes``.
        OSError: Re-raised after best-effort cleanup of ``.part``.
    """
    part = destination.with_suffix(destination.suffix + ".part")
    bytes_written = 0
    try:
        with open(part, "wb") as out:
            for chunk in chunks:
                bytes_written += len(chunk)
                if bytes_written > max_bytes:
                    raise core_exceptions.PayloadTooLargeError("Uploaded file exceeds maximum allowed size")
                out.write(chunk)
        os.replace(part, destination)
    except BaseException:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass
        raise
    return bytes_written


def _stream_to_path_sync(file: UploadFile, destination: Path, max_bytes: int) -> None:
    """Stream an UploadFile to ``destination`` in fixed-size chunks.

    Args:
        file: Incoming FastAPI UploadFile (synchronous file object).
        destination: Final path to write to.
        max_bytes: Hard cap on total bytes accepted.

    Raises:
        DomainError: 413 when the upload exceeds ``max_bytes``.
        OSError: As :func:`_chunks_to_path_sync`.
    """
    # The validators leave file.file at offset 0; rewind defensively.
    with contextlib.suppress(Exception):
        file.file.seek(0)
    _chunks_to_path_sync(iter(lambda: file.file.read(_STREAM_CHUNK_BYTES), b""), destination, max_bytes)


def save_chunks_sync(chunks: Iterable[bytes], destination: str | os.PathLike[str], *, kind: UploadKind) -> int:
    """Write content the server downloads to disk, stopping once it passes its kind's size cap.

    The content is not validated: pass the file to :func:`validate_local_file_sync` before reading it.

    Args:
        chunks: The content, in order, as it arrives.
        destination: A path the server chose.
        kind: Logical content type, which sets the size cap.

    Returns:
        How many bytes were written.

    Raises:
        DomainError: 413 when the content exceeds the cap; nothing is left on disk.
        OSError: When the file cannot be written.
    """
    return _chunks_to_path_sync(chunks, Path(destination), max_bytes_for(kind))


# ---------------------------------------------------------------------------
# Unified validated-write entry point
# ---------------------------------------------------------------------------


def _read_capped_sync(file: UploadFile, max_bytes: int) -> bytes:
    """Read an already-validated upload into memory, enforcing the size cap."""
    chunks: list[bytes] = []
    total = 0
    # The validators leave file.file at offset 0; rewind defensively.
    with contextlib.suppress(Exception):
        file.file.seek(0)
    while True:
        chunk = file.file.read(_STREAM_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise core_exceptions.PayloadTooLargeError("Uploaded file exceeds maximum allowed size")
        chunks.append(chunk)
    return b"".join(chunks)


def save_validated_upload_sync(
    file: UploadFile,
    *,
    kind: UploadKind,
    upload_dir: str,
    filename: str,
    nested_archive_patterns: tuple[str, ...] = (),
) -> str:
    """Validate an upload then stream it to ``upload_dir/filename``.

    This is the single sanctioned entry point for any route that needs to write
    an :class:`UploadFile` to disk. The write goes through a ``.part`` file that
    is renamed on success and is capped at the kind's size limit.

    Args:
        file: Incoming FastAPI UploadFile.
        kind: Logical content type, drives validator + size cap.
        upload_dir: Trusted destination directory.
        filename: **Server-generated** filename within ``upload_dir``. Must not
            contain path separators; verified by :func:`_resolve_upload_path`.
        nested_archive_patterns: For a bulk-import archive, which ZIPs inside it the importer opens
            (:func:`is_opened_archive`). The content of the others is not inspected, so nothing may read it.

    Returns:
        Absolute filesystem path of the saved file.

    Raises:
        DomainError: 400/413/415/500 depending on the failure mode.
    """
    # Validate first; safeuploads rewinds the stream on success.
    _validate_upload(file, kind=kind, nested_archive_patterns=nested_archive_patterns)

    try:
        os.makedirs(upload_dir, exist_ok=True)
        destination = _resolve_upload_path(upload_dir, filename)
        _stream_to_path_sync(file, destination, max_bytes_for(kind))
        return str(destination)
    except core_exceptions.DomainError:
        raise
    except Exception as err:
        logger.debug("Error in save_validated_upload_sync", exc_info=err)
        raise core_exceptions.ProcessingError("Failed to save file") from err


def read_validated_upload_sync(file: UploadFile, *, kind: UploadKind) -> bytes:
    """Validate an upload and return its bytes, without touching the filesystem.

    The read counterpart of :func:`save_validated_upload_sync`, for callers that
    hand the bytes to the platform ``StorageProvider`` (which may be object
    storage) rather than writing them to a local directory. The same safeuploads
    validator and size cap apply, so the only thing that differs is the
    destination.

    Args:
        file: Incoming FastAPI UploadFile.
        kind: Logical content type, drives validator + size cap.

    Returns:
        The validated file contents.

    Raises:
        DomainError: 400/413/415/500 depending on the failure mode.
    """
    _validate_upload(file, kind=kind)

    return _read_capped_sync(file, max_bytes_for(kind))


#: Magic-number prefixes of the image formats the upload validator accepts, with their media type.
_IMAGE_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)


def sniff_image_type(data: bytes) -> str | None:
    """Return the media type of image bytes from their magic number.

    Args:
        data: The image bytes.

    Returns:
        The media type, or None when the format is not recognised.
    """
    for signature, media_type in _IMAGE_SIGNATURES:
        if data.startswith(signature):
            return media_type
    if _is_webp(data):
        return "image/webp"
    return None


#: Image formats :func:`strip_image_metadata` can rewrite, with the options each encoder is given.
_REWRITABLE_IMAGE_FORMATS: dict[str, dict[str, int]] = {
    "JPEG": {"quality": 90},
    "PNG": {},
    "WEBP": {"quality": 90},
}


#: Pillow's name for a JPEG that holds further pictures after the first, as phones write a depth or gain map.
_MULTI_PICTURE_JPEG = "MPO"


@contextlib.contextmanager
def _open_upright_image(data: bytes) -> Generator[tuple[Image.Image, str, bytes | None]]:
    """Decode an image, check it and turn it upright, keeping it open while the caller uses it.

    Args:
        data: The image bytes, already accepted by the byte-level validator.

    Yields:
        The decoded image with its EXIF orientation applied, the name of its format (``JPEG``, ``PNG`` or ``WEBP``)
        and its ICC profile, if any.

    Raises:
        UnsupportedMediaTypeError: When the image is not a JPEG, PNG or WebP.
        InvalidInputError: When the bytes cannot be decoded as an image.
        PayloadTooLargeError: When the image would decode to more than the pixel cap.
    """
    with contextlib.ExitStack() as stack:
        try:
            image = stack.enter_context(Image.open(io.BytesIO(data)))
            # A JPEG of several pictures is read as its first one, which is the photo.
            image_format = "JPEG" if image.format == _MULTI_PICTURE_JPEG else image.format
            if image_format is None or image_format not in _REWRITABLE_IMAGE_FORMATS:
                raise core_exceptions.UnsupportedMediaTypeError("The image must be a JPEG, PNG or WebP file")
            if image.width * image.height > _MAX_IMAGE_PIXELS:
                raise core_exceptions.PayloadTooLargeError("Image dimensions are too large")
            icc_profile = image.info.get("icc_profile")
            # Transposing in place decodes the image once and only builds a second pixel buffer when the
            # orientation needs one. The image stays open until the caller is done, since closing it frees its pixels.
            ImageOps.exif_transpose(image, in_place=True)
        except Image.DecompressionBombError as err:
            raise core_exceptions.PayloadTooLargeError("Image dimensions are too large") from err
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as err:
            raise core_exceptions.InvalidInputError("The image could not be read") from err
        yield image, image_format, icc_profile


@dataclass(frozen=True)
class PhotoCapture:
    """Where and when a photo was taken, as its EXIF says; every field is ``None`` when it does not.

    Attributes:
        latitude: Latitude in degrees, set together with ``longitude``.
        longitude: Longitude in degrees.
        taken_at: When it was taken: in UTC when the EXIF gives the offset, otherwise the camera's local time, without
            a time zone.
    """

    latitude: float | None = None
    longitude: float | None = None
    taken_at: datetime | None = None


#: How EXIF writes a time.
_EXIF_TIME_FORMAT = "%Y:%m:%d %H:%M:%S"

#: What Pillow raises on a file that is no image and on damaged EXIF.
_UNREADABLE_EXIF_ERRORS = (
    Image.DecompressionBombError,
    OSError,
    SyntaxError,
    ValueError,
    TypeError,
    KeyError,
    struct.error,
)


def read_photo_capture(data: bytes) -> PhotoCapture:
    """Read where and when a photo was taken from its EXIF, without decoding its pixels.

    What is missing, damaged or impossible is left out: the metadata is a bonus, and the photo is as good without it.

    Args:
        data: The image bytes as uploaded, before :func:`strip_image_metadata` or :func:`encode_webp`.

    Returns:
        The position and the time, as far as the EXIF gives them.
    """
    try:
        with Image.open(io.BytesIO(data)) as image:
            exif = image.getexif()
            gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
            details = exif.get_ifd(ExifTags.IFD.Exif)
    except _UNREADABLE_EXIF_ERRORS:
        return PhotoCapture()
    latitude = _exif_degrees(gps, ExifTags.GPS.GPSLatitudeRef, ExifTags.GPS.GPSLatitude, sides="NS", limit=90)
    longitude = _exif_degrees(gps, ExifTags.GPS.GPSLongitudeRef, ExifTags.GPS.GPSLongitude, sides="EW", limit=180)
    # A camera without a fix may write zeros for both.
    has_position = latitude is not None and longitude is not None and (latitude, longitude) != (0, 0)
    return PhotoCapture(
        latitude=latitude if has_position else None,
        longitude=longitude if has_position else None,
        taken_at=_exif_time(details),
    )


def _exif_degrees(gps: Mapping[int, object], side_tag: int, value_tag: int, *, sides: str, limit: int) -> float | None:
    """Return a latitude or longitude in signed degrees, or ``None`` when the tags do not give one.

    Args:
        gps: The GPS tags.
        side_tag: The tag of the hemisphere.
        value_tag: The tag of the degrees, minutes and seconds.
        sides: The letters of the positive and the negative hemisphere.
        limit: The largest possible number of degrees.
    """
    side = gps.get(side_tag)
    value = gps.get(value_tag)
    if side not in tuple(sides) or not isinstance(value, tuple) or len(value) != 3:
        return None
    try:
        degrees, minutes, seconds = (float(part) for part in value)
    except TypeError, ValueError, ZeroDivisionError:
        return None
    total = degrees + minutes / 60 + seconds / 3600
    if not math.isfinite(total) or not 0 <= total <= limit:
        return None
    return total if side == sides[0] else -total


def _exif_time(details: Mapping[int, object]) -> datetime | None:
    """Return when the photo was taken, in UTC with an offset and as local time without, or ``None``."""
    taken = details.get(ExifTags.Base.DateTimeOriginal)
    if not isinstance(taken, str):
        return None
    try:
        local = datetime.strptime(taken, _EXIF_TIME_FORMAT)
    except ValueError:
        return None
    try:
        return datetime.strptime(
            f"{taken}{details.get(ExifTags.Base.OffsetTimeOriginal)}", f"{_EXIF_TIME_FORMAT}%z"
        ).astimezone(UTC)
    except ValueError:
        return local
    except OverflowError:
        return None


def strip_image_metadata(data: bytes, *, max_dimension: int | None = None) -> bytes:
    """Re-encode an image without its metadata.

    EXIF (including GPS), XMP, PNG text chunks and comments are dropped; the ICC colour profile and PNG
    transparency are kept. The EXIF orientation is applied to the pixels first, so the picture stays upright
    without the tag. The image keeps its format, since callers derive the stored content type from it.

    Args:
        data: The image bytes, already accepted by the byte-level validator.
        max_dimension: When set, the longest edge is reduced to at most this many pixels, keeping the aspect
            ratio. An image already within it is never upscaled.

    Returns:
        The re-encoded image bytes.

    Raises:
        UnsupportedMediaTypeError: When the image is not a JPEG, PNG or WebP.
        InvalidInputError: When the bytes cannot be decoded as an image.
        PayloadTooLargeError: When the image would decode to more than the pixel cap.
    """
    with _open_upright_image(data) as (image, image_format, icc_profile):
        if max_dimension is not None:
            image.thumbnail((max_dimension, max_dimension))
        # Only what is named here is written: the decoded metadata in ``info`` never reaches the encoder.
        options: dict[str, object] = dict(_REWRITABLE_IMAGE_FORMATS[image_format])
        if icc_profile:
            options["icc_profile"] = icc_profile
        if "transparency" in image.info:
            options["transparency"] = image.info["transparency"]
        image.info = {}
        output = io.BytesIO()
        image.save(output, format=image_format, **options)
    return output.getvalue()


#: WebP quality of a photo: visually close to the source at a fraction of a JPEG's size.
_WEBP_QUALITY = 85

#: Longest side, in pixels, the WebP format can hold.
_MAX_WEBP_SIDE = 16383


def _to_rgb(image: Image.Image, icc_profile: bytes | None) -> tuple[Image.Image, bytes | None]:
    """Convert an image to RGB, or RGBA when it has transparency, with the profile that describes the result.

    An RGB profile still describes the converted pixels and is kept. CMYK pixels go through their profile to sRGB,
    which is what a viewer reads an untagged image as. Any other profile, or one that cannot be read, describes no
    RGB pixels, so it is left out.

    Args:
        image: The decoded image.
        icc_profile: Its colour profile, if any.

    Returns:
        The converted image, and the profile to save with it, if any.
    """
    mode = "RGBA" if image.has_transparency_data else "RGB"
    if icc_profile:
        try:
            profile = ImageCms.ImageCmsProfile(io.BytesIO(icc_profile))
            color_space = profile.profile.xcolor_space.strip()
            if color_space == "CMYK" and image.mode == "CMYK":
                converted = ImageCms.profileToProfile(
                    image,
                    profile,
                    ImageCms.createProfile("sRGB"),
                    renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
                    outputMode="RGB",
                )
                if converted is not None:
                    return converted, None
        except (OSError, ImageCms.PyCMSError) as err:
            logger.debug("Left out a colour profile that cannot be read", exc_info=err)
            color_space = None
        if color_space != "RGB":
            icc_profile = None
    return image if image.mode == mode else image.convert(mode), icc_profile


def _webp_bytes(image: Image.Image, icc_profile: bytes | None) -> bytes:
    """Encode an RGB or RGBA image as WebP with its colour profile and no other metadata."""
    # Only what is named here is written: the decoded metadata in ``info`` never reaches the encoder.
    image.info = {}
    options: dict[str, object] = {"quality": _WEBP_QUALITY}
    if icc_profile:
        options["icc_profile"] = icc_profile
    output = io.BytesIO()
    image.save(output, format="WEBP", **options)
    return output.getvalue()


def encode_webp(data: bytes) -> bytes | None:
    """Re-encode an image as WebP at its own size, without its metadata.

    The EXIF orientation is applied first. An RGB colour profile and transparency are kept, and CMYK pixels are
    converted through their profile; EXIF, XMP, PNG text and comments are dropped.

    Args:
        data: The image bytes, already accepted by the byte-level validator.

    Returns:
        The WebP bytes, or ``None`` when a side is longer than the format can hold.

    Raises:
        UnsupportedMediaTypeError: When the image is not a JPEG, PNG or WebP.
        InvalidInputError: When the bytes cannot be decoded as an image.
        PayloadTooLargeError: When the image would decode to more than the pixel cap.
    """
    with _open_upright_image(data) as (image, _, icc_profile):
        if max(image.width, image.height) > _MAX_WEBP_SIDE:
            return None
        return _webp_bytes(*_to_rgb(image, icc_profile))


def encode_square_webp(data: bytes, *, max_side: int, min_side: int = 1) -> bytes:
    """Crop an image to its centred square and re-encode it as WebP without its metadata.

    The EXIF orientation is applied first, so the square is taken from the upright picture. The square is reduced
    to at most ``max_side`` pixels a side and never enlarged. An RGB colour profile and transparency are kept, and
    CMYK pixels are converted through their profile; EXIF, XMP, PNG text and comments are dropped.

    Args:
        data: The image bytes, already accepted by the byte-level validator.
        max_side: The longest side, in pixels, the square may have.
        min_side: The shortest side, in pixels, the image may have.

    Returns:
        The WebP bytes.

    Raises:
        UnsupportedMediaTypeError: When the image is not a JPEG, PNG or WebP.
        InvalidInputError: When the bytes cannot be decoded as an image, or its shorter side is under ``min_side``.
        PayloadTooLargeError: When the image would decode to more than the pixel cap.
    """
    with _open_upright_image(data) as (image, _, icc_profile):
        if min(image.width, image.height) < min_side:
            raise core_exceptions.InvalidInputError(f"The image must be at least {min_side} pixels on each side")
        upright, icc_profile = _to_rgb(image, icc_profile)
        side = min(upright.width, upright.height, max_side)
        square = ImageOps.fit(upright, (side, side), method=Image.Resampling.LANCZOS)
        return _webp_bytes(square, icc_profile)


# ---------------------------------------------------------------------------
# Filesystem cleanup helpers
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# In-memory bytes validation and persistence
# ---------------------------------------------------------------------------


def validate_bytes_sync(
    data: bytes,
    *,
    kind: UploadKind,
    filename: str,
) -> None:
    """Validate raw bytes as if they were an upload.

    Used for server-side ingestion paths where the bytes did not
    arrive via multipart upload (e.g. a file read from a profile import archive).

    Args:
        data: Raw byte payload to validate.
        kind: Logical content type to validate against.
        filename: Logical filename used for filename and extension
            checks. Server-generated names only.

    Raises:
        DomainError: 400/413/415/500 mapped from safeuploads.
    """
    _validate_file(io.BytesIO(data), filename, kind=kind)


# ---------------------------------------------------------------------------
# Zip-slip-safe extraction
# ---------------------------------------------------------------------------

# Per-entry safety caps for extract_validated_zip_sync. These mirror the
# safeuploads SecurityLimits but apply during *consumer* iteration so
# that a malformed entry cannot exceed limits even after the archive
# itself passed validation.
_MAX_EXTRACTED_ENTRY_BYTES = _MAX_ACTIVITY_BYTES
_MAX_TOTAL_EXTRACTED_BYTES = _MAX_UNCOMPRESSED_BYTES


def _is_safe_extraction_target(entry_name: str, dest_dir: Path) -> Path | None:
    """Resolve a ZIP entry against ``dest_dir`` and reject escapes.

    Args:
        entry_name: Raw entry name from :meth:`zipfile.ZipFile.namelist`.
        dest_dir: Resolved destination directory.

    Returns:
        Resolved absolute path strictly under ``dest_dir`` or
        ``None`` if the entry is unsafe (absolute, traversal,
        symlink, or escapes the destination).
    """
    # Reject absolute paths and Windows drive prefixes outright.
    candidate = entry_name.replace("\\", "/")
    if not candidate or candidate.startswith("/"):
        return None
    windows_path = PureWindowsPath(candidate)
    if windows_path.is_absolute() or windows_path.drive:
        return None
    # Reject NUL and Windows-reserved characters.
    if "\x00" in candidate:
        return None
    target = (dest_dir / candidate).resolve()
    try:
        target.relative_to(dest_dir)
    except ValueError:
        return None
    if target == dest_dir:
        return None
    return target


def _extract_to_staging(
    zip_path: Path,
    dest_dir: Path,
    max_entries: int | None,
) -> tuple[Path, list[tuple[Path, Path]]]:
    """Extract ``zip_path`` into a staging directory under ``dest_dir``.

    Performs zip-slip-safe extraction into a private staging dir with
    per-entry and total-size enforcement. Skips directory entries;
    rejects symlinks; refuses duplicate and existing targets.
    """
    extracted: list[tuple[Path, Path]] = []
    seen_targets: set[Path] = set()
    staging_dir: Path | None = None
    total_bytes = 0
    dest_resolved = dest_dir.resolve()

    try:
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            members = zip_ref.infolist()
            if max_entries is not None and len(members) > max_entries:
                raise core_exceptions.InvalidInputError(
                    f"Archive contains {len(members)} entries; maximum allowed is {max_entries}"
                )

            staging_dir = Path(
                tempfile.mkdtemp(
                    prefix=".extract-",
                    dir=dest_resolved,
                )
            ).resolve()

            for member in members:
                # Skip directory entries; they are recreated implicitly.
                if member.is_dir():
                    continue

                # Reject symlinks (high bits of external_attr indicate
                # the file mode on Unix; 0xA000 = symlink).
                mode = (member.external_attr >> 16) & 0xFFFF
                if mode and (mode & 0o170000) == 0o120000:
                    raise core_exceptions.InvalidInputError(f"Archive contains symlink entry: {member.filename!r}")

                target = _is_safe_extraction_target(member.filename, dest_resolved)
                if target is None:
                    raise core_exceptions.InvalidInputError(f"Archive entry escapes destination: {member.filename!r}")

                if target in seen_targets:
                    raise core_exceptions.InvalidInputError(f"Archive contains duplicate target: {member.filename!r}")
                if target.exists():
                    raise core_exceptions.InvalidInputError(f"Archive target already exists: {member.filename!r}")
                seen_targets.add(target)

                # Per-entry uncompressed size guard (declared size).
                if member.file_size > _MAX_EXTRACTED_ENTRY_BYTES:
                    raise core_exceptions.PayloadTooLargeError("Archive entry exceeds maximum entry size")
                total_bytes += member.file_size
                if total_bytes > _MAX_TOTAL_EXTRACTED_BYTES:
                    raise core_exceptions.PayloadTooLargeError("Archive total uncompressed size exceeds maximum")

                staged_target = staging_dir / target.relative_to(dest_resolved)
                staged_target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with zip_ref.open(member, "r") as src, open(staged_target, "xb") as dst:
                        # Stream copy with a hard cap so a lying
                        # file_size in the central directory cannot
                        # fill the disk.
                        written = 0
                        while True:
                            chunk = src.read(_STREAM_CHUNK_BYTES)
                            if not chunk:
                                break
                            written += len(chunk)
                            if written > _MAX_EXTRACTED_ENTRY_BYTES:
                                raise core_exceptions.PayloadTooLargeError("Archive entry exceeds maximum entry size")
                            dst.write(chunk)
                except BaseException:
                    with contextlib.suppress(OSError):
                        staged_target.unlink(missing_ok=True)
                    raise
                extracted.append((staged_target, target))
    except BaseException:
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    if staging_dir is None:
        staging_dir = Path(tempfile.mkdtemp(prefix=".extract-", dir=dest_resolved)).resolve()
    return staging_dir, extracted


def _promote_extracted_files_sync(
    extracted: list[tuple[Path, Path]],
    dest_dir: Path,
) -> list[Path]:
    """Move staged files into ``dest_dir`` without overwriting.

    Args:
        extracted: Pairs of staged file path and final destination.
        dest_dir: Resolved destination directory.

    Returns:
        Final paths promoted into ``dest_dir``.

    Raises:
        DomainError: 400 when a final target is unsafe or exists.
        OSError: Re-raised for filesystem failures.
    """
    final_paths: list[Path] = []
    created_dirs: list[Path] = []

    try:
        for staged_path, final_path in extracted:
            parent_resolved = final_path.parent.resolve()
            try:
                parent_resolved.relative_to(dest_dir)
            except ValueError as err:
                raise core_exceptions.InvalidInputError("Archive entry escapes destination") from err

            # Track every directory level we create, not just the
            # leaf, so rollback removes intermediate dirs too
            # (`mkdir(parents=True)` may have created several).
            missing_ancestors: list[Path] = []
            probe = parent_resolved
            while not probe.exists() and probe != dest_dir:
                missing_ancestors.append(probe)
                probe = probe.parent
            parent_resolved.mkdir(parents=True, exist_ok=True)
            # Deepest-first so rmdir succeeds during reverse cleanup.
            created_dirs.extend(missing_ancestors)

            final_resolved = (parent_resolved / final_path.name).resolve()
            try:
                final_resolved.relative_to(dest_dir)
            except ValueError as err:
                raise core_exceptions.InvalidInputError("Archive entry escapes destination") from err

            if final_resolved.exists():
                raise core_exceptions.InvalidInputError("Archive target already exists")

            try:
                # ``os.link`` is atomic but requires the staging dir
                # and ``dest_dir`` to live on the same filesystem. We
                # guarantee this by creating ``staging_dir`` via
                # ``tempfile.mkdtemp(dir=dest_resolved)`` in
                # :func:`_extract_to_staging`. Do not relocate
                # the staging dir without revisiting this contract.
                os.link(staged_path, final_resolved)
            except FileExistsError as err:
                raise core_exceptions.InvalidInputError("Archive target already exists") from err
            staged_path.unlink()
            final_paths.append(final_resolved)
    except BaseException:
        for path in reversed(final_paths):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        # ``created_dirs`` is already deepest-first within each
        # ancestor chain (see ``missing_ancestors`` build above), so
        # iterate in natural order to ensure children are removed
        # before their parents during rollback.
        for created in created_dirs:
            with contextlib.suppress(OSError):
                created.rmdir()
        raise

    return final_paths


# ---------------------------------------------------------------------------
# Path-bounded filesystem helpers
# ---------------------------------------------------------------------------


def _resolve_within(path: str | os.PathLike[str], base_dir: Path) -> Path:
    """Resolve ``path`` and verify it stays under ``base_dir``.

    Symlinks are followed via ``Path.resolve``; the resolved target
    must be strictly inside ``base_dir``.

    Args:
        path: Filesystem path to verify.
        base_dir: Trusted base directory (already resolved).

    Returns:
        Resolved :class:`Path`.

    Raises:
        DomainError: 400 when the resolved path escapes ``base_dir``.
    """
    resolved = Path(os.fspath(path)).resolve()
    try:
        resolved.relative_to(base_dir)
    except ValueError as err:
        raise core_exceptions.InvalidInputError("Path escapes the allowed directory") from err
    return resolved


def move_within(
    src: str | os.PathLike[str],
    dest_dir: str | os.PathLike[str],
    *,
    filename: str,
    src_base_dir: str | os.PathLike[str] | None = None,
    overwrite: bool = False,
) -> Path:
    """Move ``src`` into ``dest_dir`` as ``filename`` safely.

    The final destination is always constrained to ``dest_dir``. When
    ``src_base_dir`` is provided, the source path is also required
    to resolve under that trusted directory before the move.

    Args:
        src: Source path to move.
        dest_dir: Trusted destination directory; created if missing.
        filename: **Server-generated** filename within ``dest_dir``.
            Validated via :func:`_resolve_upload_path`.
        src_base_dir: Optional trusted source directory. When set,
            ``src`` must resolve under it.
        overwrite: When ``False`` (default) an existing destination
            file aborts the move with HTTP 400 — mirrors the
            no-overwrite contract of :func:`extract_validated_zip_sync`.
            Callers that intentionally need to replace an existing
            file must opt in explicitly.

    Returns:
        Resolved destination :class:`Path`.

    Raises:
        DomainError: 400 for unsafe filename / containment
            violations or pre-existing destination, 500 for I/O
            failures.
    """
    dest_dir_str = os.fspath(dest_dir)
    try:
        os.makedirs(dest_dir_str, exist_ok=True)
        destination = _resolve_upload_path(dest_dir_str, filename)
        if not overwrite and destination.exists():
            raise core_exceptions.InvalidInputError("Destination file already exists")
        source = Path(os.fspath(src)).resolve()
        if src_base_dir is not None:
            source = _resolve_within(source, Path(os.fspath(src_base_dir)).resolve())
        shutil.move(source, destination)
        return destination
    except core_exceptions.DomainError:
        raise
    except (OSError, shutil.Error) as err:
        logger.debug("move_within failed", exc_info=err)
        raise core_exceptions.ProcessingError("Failed to move file") from err


def safe_remove_within(
    path: str | os.PathLike[str],
    *,
    base_dir: str | os.PathLike[str],
) -> bool:
    """Remove ``path`` only if it resolves under ``base_dir``.

    Best-effort: missing files are treated as success. Any path
    that escapes ``base_dir`` is rejected before any I/O.

    Args:
        path: File to remove.
        base_dir: Trusted directory the file must live under.

    Returns:
        ``True`` if a file was removed, ``False`` if it did not
        exist.

    Raises:
        DomainError: 400 when ``path`` escapes ``base_dir``.
    """
    base_resolved = Path(os.fspath(base_dir)).resolve()
    target = _resolve_within(path, base_resolved)
    try:
        if target.is_file():
            target.unlink()
            return True
        return False
    except FileNotFoundError:
        return False
    except OSError as err:
        logger.warning("safe_remove_within failed", exc_info=err, extra=core_logger.context(file_name=target.name))
        return False


# ---------------------------------------------------------------------------
# Generic on-disk file helpers
# ---------------------------------------------------------------------------


def sha256_file(file_path: str | os.PathLike[str]) -> str:
    """Return the hex SHA-256 of a file's contents, streamed in chunks.

    Streaming (rather than reading the whole file) keeps memory bounded for the
    large payloads this codebase handles. Callers use the digest as a stable
    content fingerprint — e.g. to make re-importing an identical file a no-op.

    Args:
        file_path: File to hash.

    Returns:
        The lowercase hex digest.
    """
    digest = hashlib.sha256()
    with open(file_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_STREAM_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def remove_files(file_paths: Iterable[str | os.PathLike[str]]) -> None:
    """Best-effort removal of files, logging (not raising) on failure.

    Used to clean up artifacts left behind by a failed multi-step operation, where
    a cleanup failure must not mask the original error.

    Args:
        file_paths: Files to remove if they still exist.

    Returns:
        None.
    """
    for file_path in file_paths:
        try:
            if os.path.isfile(file_path):
                os.remove(file_path)
        except OSError as err:
            logger.warning(
                "Failed to clean up a file",
                exc_info=err,
                extra=core_logger.context(file_name=os.path.basename(file_path)),
            )


def decompress_gzip(file_path: str | os.PathLike[str]) -> tuple[str, str]:
    """Decompress a ``.gz`` file to a temp file with a bounded output size.

    The output is capped at the same limit a direct activity upload gets, so a
    decompression bomb cannot fill the disk (defense in depth: the wrapping
    ``.gz`` upload is already size-checked before it reaches here). The source
    ``.gz`` is left in place: the caller removes it once the payload has been
    imported, so a failed import still has the user's original to hand back.
    The returned temp file is the caller's to remove.

    Args:
        file_path: Path to the gzipped file.

    Returns:
        A ``(temp_file_path, inner_extension)`` tuple, where the extension is
        derived from the filename inside the ``.gz`` (e.g. ``".fit"``).

    Raises:
        DomainError: 400 for invalid gzip content, 413 when the decompressed
            content exceeds the allowed size.
    """
    path = Path(os.fspath(file_path))

    inner_filename = path.stem  # eg "activity_1234567890.fit"
    inner_file_extension = Path(inner_filename).suffix
    temp_file_path: str | None = None
    bytes_written = 0

    try:
        with (
            gzip.open(path, "rb") as gzipped_file,
            tempfile.NamedTemporaryFile(suffix=inner_file_extension, delete=False) as temp_file,
        ):
            temp_file_path = temp_file.name
            while True:
                chunk = gzipped_file.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                bytes_written += len(chunk)
                if bytes_written > _MAX_ACTIVITY_BYTES:
                    temp_file.close()
                    with contextlib.suppress(OSError):
                        os.remove(temp_file_path)
                    raise core_exceptions.PayloadTooLargeError("Decompressed file exceeds maximum allowed size")
                temp_file.write(chunk)
            temp_file.flush()

        logger.debug(
            "Decompressed <path> with inner type <inner_file_extension> to <temp_file_path>",
            extra=core_logger.context(
                path=str(path), inner_file_extension=inner_file_extension, temp_file_path=temp_file_path
            ),
        )

        return temp_file_path, inner_file_extension
    except core_exceptions.DomainError:
        raise
    except (OSError, EOFError, gzip.BadGzipFile) as err:
        if temp_file_path is not None:
            with contextlib.suppress(OSError):
                os.remove(temp_file_path)
        raise core_exceptions.InvalidInputError("Invalid gzip file") from err


def sha256_activity_bytes(data: bytes, *, gzipped: bool) -> str:
    """Return the hex SHA-256 of an activity file held in memory, decompressing it first when it is gzipped.

    The digest is the one :func:`sha256_file` gives the decompressed file, so a ``.gz`` member and the file it holds
    compare equal. The decompressed size is capped as :func:`decompress_gzip` caps it, so a decompression bomb is
    refused without being inflated whole.

    Args:
        data: The file's bytes, as stored.
        gzipped: Whether the bytes are a gzip stream of the file.

    Returns:
        The lowercase hex digest of the file's content.

    Raises:
        PayloadTooLargeError: When the decompressed content exceeds the size an activity file may have.
        InvalidInputError: When the bytes are not valid gzip.
    """
    if not gzipped:
        return hashlib.sha256(data).hexdigest()
    digest = hashlib.sha256()
    written = 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as stream:
            while chunk := stream.read(_STREAM_CHUNK_BYTES):
                written += len(chunk)
                if written > _MAX_ACTIVITY_BYTES:
                    raise core_exceptions.PayloadTooLargeError("Decompressed file exceeds maximum allowed size")
                digest.update(chunk)
    except (OSError, EOFError, gzip.BadGzipFile) as err:
        raise core_exceptions.InvalidInputError("Invalid gzip file") from err
    return digest.hexdigest()


def extract_validated_zip_sync(
    zip_path: str | os.PathLike[str],
    *,
    dest_dir: str | os.PathLike[str],
    per_entry_kind: UploadKind | None = None,
    max_entries: int | None = None,
) -> list[Path]:
    """Extract ``zip_path`` into ``dest_dir`` with zip-slip safety.

    The ZIP archive itself MUST already have been validated (it arrived
    through :func:`validate_local_file_sync` or
    :func:`save_validated_upload_sync`); this helper enforces *consumer*
    safety during iteration.

    Args:
        zip_path: Path of the ZIP archive to extract.
        dest_dir: Destination directory; created if missing.
        per_entry_kind: When provided, every extracted entry is
            re-validated via :func:`validate_local_file_sync` against the
            given :class:`UploadKind` and removed if invalid.
        max_entries: Hard cap on number of entries; defaults to the
            module-wide ``_MAX_FILES_SAME_TYPE`` if not specified.

    Returns:
        List of extracted file paths under ``dest_dir``.

    Raises:
        DomainError: 400 for zip-slip / symlink / unsafe entries,
            413 for size-cap violations, 500 for I/O failures.
    """
    if max_entries is None:
        max_entries = _MAX_FILES_SAME_TYPE
    dest_path = Path(os.fspath(dest_dir))
    os.makedirs(dest_path, exist_ok=True)

    staging_dir: Path | None = None
    try:
        staging_dir, extracted = _extract_to_staging(Path(os.fspath(zip_path)), dest_path, max_entries)
    except core_exceptions.DomainError:
        raise
    except zipfile.BadZipFile as err:
        logger.debug("extract_validated_zip_sync rejected a corrupt archive", exc_info=err)
        raise core_exceptions.InvalidInputError("Failed to extract archive") from err
    except OSError as err:
        logger.warning("extract_validated_zip_sync failed", exc_info=err)
        raise core_exceptions.InvalidInputError("Failed to extract archive") from err

    try:
        if per_entry_kind is not None:
            kept: list[tuple[Path, Path]] = []
            for staged_entry, final_entry in extracted:
                try:
                    validate_local_file_sync(staged_entry, kind=per_entry_kind, filename=final_entry.name)
                except core_exceptions.DomainError:
                    with contextlib.suppress(OSError):
                        staged_entry.unlink(missing_ok=True)
                    logger.warning(
                        "extract_validated_zip_sync dropped an invalid entry",
                        extra=core_logger.context(entry=final_entry.name),
                    )
                    continue
                kept.append((staged_entry, final_entry))
            extracted = kept

        try:
            return _promote_extracted_files_sync(extracted, dest_path.resolve())
        except core_exceptions.DomainError:
            raise
        except OSError as err:
            logger.debug("extract_validated_zip_sync promotion failed", exc_info=err)
            raise core_exceptions.ProcessingError("Failed to promote extracted files") from err
    finally:
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)


#: Caps for a bulk-import archive, which is read member by member and never
#: extracted to disk wholesale, so they are looser than the extraction caps: a
#: Strava export holds thousands of activity files.
#: Largest archive member read into memory (a manifest or a photo); activity files
#: are streamed to disk instead.
MAX_READ_MEMBER_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 8 * 1024 * 1024 * 1024


#: What reading a damaged, unsupported or encrypted archive member raises besides ``DomainError``
#: (``RuntimeError`` is an encrypted member).
UNREADABLE_MEMBER_ERRORS = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    NotImplementedError,
    RuntimeError,
)


@dataclass(frozen=True)
class ZipMember:
    r"""One regular file inside an archive.

    Attributes:
        name: The member's path inside the archive, with ``/`` separators. A file of a ZIP inside the archive has that
            ZIP's path in front of its own.
        size: Its uncompressed size in bytes.
        stored_name: The name the archive stores the member under, which opens it
            (it keeps a ``\`` the archive was written with).
        nested_in: The ``name`` of the ZIP inside the archive that holds the member; ``None`` for the archive's own.
    """

    name: str
    size: int
    stored_name: str
    nested_in: str | None = None


def save_text_upload_sync(file: UploadFile, *, upload_dir: str, filename: str, max_bytes: int) -> str:
    """Stream a small text upload (a CSV) to a server-named file, capped on bytes.

    No signature validator covers plain text, so the protection is the cap and a
    server-generated name; the caller parses the content with a bounded reader.

    Args:
        file: The incoming upload.
        upload_dir: Trusted destination directory.
        filename: **Server-generated** filename within ``upload_dir``.
        max_bytes: Hard cap on bytes accepted.

    Returns:
        Absolute filesystem path of the saved file.

    Raises:
        PayloadTooLargeError: When the upload exceeds ``max_bytes``.
    """
    os.makedirs(upload_dir, exist_ok=True)
    destination = _resolve_upload_path(upload_dir, filename)
    _stream_to_path_sync(file, destination, max_bytes)
    return str(destination)


def is_opened_archive(name: str, nested_archive_patterns: tuple[str, ...]) -> bool:
    """Whether a file inside an archive is one of the ZIPs the importer opens.

    The upload validator matches the same way, so what is opened is what was inspected.

    Args:
        name: The file's path inside the archive, with ``/`` separators.
        nested_archive_patterns: The patterns, as :func:`fnmatch.fnmatchcase` reads them (``*`` also matches ``/``).

    Returns:
        True when a pattern matches.
    """
    return any(fnmatchcase(name, pattern) for pattern in nested_archive_patterns)


class _MemberListing:
    """Lists the files of an archive, and of the ZIPs opened inside it, under one set of caps."""

    def __init__(self, max_entries: int, nested_archive_patterns: tuple[str, ...]) -> None:
        """Start an empty listing.

        Args:
            max_entries: The most entries the archive may hold, those of the ZIPs opened inside it included.
            nested_archive_patterns: Which ZIPs inside the archive are opened.
        """
        self._max_entries = max_entries
        self._patterns = nested_archive_patterns
        self._entries = 0
        self._total_bytes = 0
        self._names: set[str] = set()

    def add(self, zip_ref: zipfile.ZipFile, *, nested_in: str | None = None) -> list[ZipMember]:
        """Check and list the regular files of one ZIP.

        Args:
            zip_ref: The open ZIP.
            nested_in: The path of the ZIP inside the archive; ``None`` for the archive itself.

        Returns:
            Its regular files, in archive order.

        Raises:
            InvalidInputError: When the ZIP is unsafe, or the archive passes the entry cap with it.
            PayloadTooLargeError: When a size cap is exceeded.
        """
        infos = zip_ref.infolist()
        self._entries += len(infos)
        if self._entries > self._max_entries:
            raise core_exceptions.InvalidInputError(
                f"Archive contains {self._entries} entries; maximum allowed is {self._max_entries}"
            )
        members: list[ZipMember] = []
        for info in infos:
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and (mode & 0o170000) == 0o120000:
                raise core_exceptions.InvalidInputError("Archive contains a symlink entry")
            name = info.filename.replace("\\", "/")
            if (
                not name
                or name.startswith("/")
                or "\x00" in name
                or ".." in PurePosixPath(name).parts
                or PureWindowsPath(name).drive
            ):
                raise core_exceptions.InvalidInputError("Archive contains an unsafe entry name")
            opened = nested_in is None and is_opened_archive(name, self._patterns)
            if nested_in is not None:
                name = f"{nested_in}/{name}"
            if name in self._names:
                raise core_exceptions.InvalidInputError("Archive contains a duplicate entry")
            self._names.add(name)
            if info.file_size > (_MAX_ZIP_BYTES if opened else _MAX_EXTRACTED_ENTRY_BYTES):
                raise core_exceptions.PayloadTooLargeError("Archive entry exceeds the allowed size")
            self._total_bytes += info.file_size
            if self._total_bytes > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise core_exceptions.PayloadTooLargeError("Archive contents exceed the allowed size")
            members.append(ZipMember(name=name, size=info.file_size, stored_name=info.filename, nested_in=nested_in))
        return members


def list_zip_members(
    zip_path: str | os.PathLike[str],
    *,
    max_entries: int | None = None,
    nested_archive_patterns: tuple[str, ...] = (),
) -> list[ZipMember]:
    """List an archive's regular files after checking it is safe to read by name.

    Rejects what extraction would reject (traversal and absolute names, symlinks,
    duplicates, too many entries, an entry or total beyond the size caps) without
    reading any member's bytes, so a caller can refuse an archive up front. A ZIP inside the archive is
    listed as the one file it is; :func:`open_zip_archive` opens it.

    Args:
        zip_path: Path of the ZIP archive.
        max_entries: Hard cap on entries; defaults to :data:`MAX_ARCHIVE_MEMBERS`.
        nested_archive_patterns: Which ZIPs inside the archive the importer opens; each may be as large as an upload.

    Returns:
        The archive's regular files, in archive order.

    Raises:
        InvalidInputError: When the archive is malformed or unsafe.
        PayloadTooLargeError: When a size cap is exceeded.
    """
    limit = MAX_ARCHIVE_MEMBERS if max_entries is None else max_entries
    try:
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            return _MemberListing(limit, nested_archive_patterns).add(zip_ref)
    except zipfile.BadZipFile as err:
        raise core_exceptions.InvalidInputError("Invalid ZIP archive") from err


class ZipArchive:
    """An open archive whose files are read one at a time, those of the ZIPs opened inside it included.

    Attributes:
        members: The archive's regular files by their name. A ZIP that was opened is not one of them; its files are.
    """

    def __init__(self, members: Iterable[ZipMember], zips: Mapping[str | None, zipfile.ZipFile]) -> None:
        """Wrap the open ZIPs.

        Args:
            members: The files of all of them.
            zips: The open archive under ``None``, and each ZIP opened inside it under its name.
        """
        self.members = {member.name: member for member in members}
        self._zips = zips

    def copy(self, name: str, destination: str | os.PathLike[str]) -> int:
        """Stream one file to a path the caller chose, as :func:`copy_zip_member` does.

        Args:
            name: The file's name in :attr:`members`.
            destination: Where to write it.

        Returns:
            The number of bytes written.

        Raises:
            PayloadTooLargeError: When it inflates beyond the activity-file cap.
        """
        member = self.members[name]
        return copy_zip_member(self._zips[member.nested_in], member.stored_name, destination)

    def read(self, name: str, *, max_bytes: int) -> bytes:
        """Read one file into memory, as :func:`read_zip_member` does.

        Args:
            name: The file's name in :attr:`members`.
            max_bytes: Cap on bytes read.

        Returns:
            The file's bytes.

        Raises:
            PayloadTooLargeError: When it inflates beyond the cap.
        """
        member = self.members[name]
        return read_zip_member(self._zips[member.nested_in], member.stored_name, max_bytes=max_bytes)

    def read_head(self, name: str, size: int) -> bytes:
        """Read the first bytes of one file, inflating no more than those.

        Args:
            name: The file's name in :attr:`members`.
            size: How many bytes to read.

        Returns:
            The bytes; fewer when the file is shorter.
        """
        member = self.members[name]
        with self._zips[member.nested_in].open(member.stored_name) as source:
            return source.read(size)


@contextlib.contextmanager
def open_zip_archive(
    zip_path: str | os.PathLike[str], work_dir: str, *, nested_archive_patterns: tuple[str, ...] = ()
) -> Generator[ZipArchive]:
    """Open an archive to read its files, and those of the ZIPs inside it that the patterns name.

    Checks what :func:`list_zip_members` checks. The entry and byte caps hold for the archive and the opened ZIPs
    together. A ZIP inside an opened ZIP stays closed.

    Args:
        zip_path: Path of the ZIP archive.
        work_dir: A private directory the ZIPs inside the archive are copied to; it must outlive the archive.
        nested_archive_patterns: Which ZIPs inside the archive to open.

    Yields:
        The open archive.

    Raises:
        InvalidInputError: When the archive or a ZIP to open is malformed or unsafe.
        PayloadTooLargeError: When a size cap is exceeded.
    """
    with contextlib.ExitStack() as opened:
        listing = _MemberListing(MAX_ARCHIVE_MEMBERS, nested_archive_patterns)
        zips: dict[str | None, zipfile.ZipFile] = {}
        members: list[ZipMember] = []
        try:
            outer = zips[None] = opened.enter_context(zipfile.ZipFile(zip_path, "r"))
            for member in listing.add(outer):
                if not is_opened_archive(member.name, nested_archive_patterns):
                    members.append(member)
                    continue
                nested_path = os.path.join(work_dir, f"nested-{len(zips)}.zip")
                copy_zip_member(outer, member.stored_name, nested_path, max_bytes=_MAX_ZIP_BYTES)
                nested = zips[member.name] = opened.enter_context(zipfile.ZipFile(nested_path, "r"))
                members.extend(listing.add(nested, nested_in=member.name))
        except UNREADABLE_MEMBER_ERRORS as err:
            raise core_exceptions.InvalidInputError("Invalid ZIP archive") from err
        yield ZipArchive(members, zips)


def copy_zip_member(
    zip_ref: zipfile.ZipFile,
    member_name: str,
    destination: str | os.PathLike[str],
    *,
    max_bytes: int | None = None,
) -> int:
    """Stream one archive member to a path the caller chose.

    The destination is never derived from the member name, so a hostile name
    cannot place the file anywhere. The copy is capped on bytes actually written,
    not on the size the archive header claims.

    Args:
        zip_ref: An open archive.
        member_name: The member to read, as its ``stored_name`` from :func:`list_zip_members`.
        destination: Where to write it.
        max_bytes: Cap on bytes written; defaults to the activity-file cap.

    Returns:
        The number of bytes written.

    Raises:
        InvalidInputError: When the member does not exist.
        PayloadTooLargeError: When the member inflates beyond the cap; the partial
            file is removed.
    """
    cap = _MAX_ACTIVITY_BYTES if max_bytes is None else max_bytes
    written = 0
    try:
        with open(destination, "wb") as out:
            for chunk in _iter_zip_member(zip_ref, member_name, cap):
                written += len(chunk)
                out.write(chunk)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(destination)
        raise
    return written


def read_zip_member(zip_ref: zipfile.ZipFile, member_name: str, *, max_bytes: int) -> bytes:
    """Read one archive member into memory, inflating no more than the cap.

    The cap is on bytes actually inflated, not on the size the archive header claims, so a member whose
    header lies cannot grow memory beyond it.

    Args:
        zip_ref: An open archive.
        member_name: The member to read, as its ``stored_name`` from :func:`list_zip_members`.
        max_bytes: Cap on bytes read.

    Returns:
        The member's bytes.

    Raises:
        InvalidInputError: When the member does not exist.
        PayloadTooLargeError: When the member inflates beyond the cap.
    """
    return b"".join(_iter_zip_member(zip_ref, member_name, max_bytes))


def _iter_zip_member(zip_ref: zipfile.ZipFile, member_name: str, cap: int) -> Generator[bytes]:
    """Yield an archive member in chunks, refusing it once it has inflated beyond the cap.

    Args:
        zip_ref: An open archive.
        member_name: The member to read.
        cap: Cap on bytes yielded in all.

    Yields:
        The member's content, one chunk at a time.

    Raises:
        InvalidInputError: When the member does not exist.
        PayloadTooLargeError: When the member inflates beyond the cap.
    """
    try:
        source = zip_ref.open(member_name, "r")
    except KeyError as err:
        raise core_exceptions.InvalidInputError("Archive entry not found") from err
    total = 0
    with source:
        while chunk := source.read(_STREAM_CHUNK_BYTES):
            total += len(chunk)
            if total > cap:
                raise core_exceptions.PayloadTooLargeError("Archive entry exceeds the allowed size")
            yield chunk
