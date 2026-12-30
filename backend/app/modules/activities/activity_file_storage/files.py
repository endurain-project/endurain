"""Storage addressing and removal for retained activity source files.

Package-private: the key layout is shared by the service and the cleanup subscriber, neither of which may import
the other's private names. A file with a row is stored under ``files/{file_id}{ext}.gz``, gzip-compressed, and the
row holds the key. A row may still name an older uncompressed key (``files/{file_id}{ext}``, or a ``processed/`` key
from before v0.22): the key's ``.gz`` suffix says whether the blob is compressed.
"""

import gzip
import uuid

import modules.activities.activity_file_storage.constants as activity_file_storage_constants

#: The suffix of a storage key whose blob is gzip-compressed.
COMPRESSED_SUFFIX = ".gz"

# The gzip level of a stored blob: source files are text or sparse binary, and level 6 trades size against time.
_COMPRESSION_LEVEL = 6


def normalize_extension(extension: str) -> str:
    """Return an extension lowercased with its leading dot.

    Args:
        extension: The extension, with or without its dot (``".FIT"`` or ``"fit"``).

    Returns:
        The extension, e.g. ``".fit"``.
    """
    return extension.lower() if extension.startswith(".") else f".{extension.lower()}"


def file_key(file_id: uuid.UUID, extension: str) -> str:
    """Return the storage key of a retained file that has a row.

    Args:
        file_id: The file row's id.
        extension: The source-file extension, with or without a leading dot.

    Returns:
        The storage key, e.g. ``"files/{file_id}.fit.gz"``.
    """
    return (
        f"{activity_file_storage_constants.FILE_KEY_PREFIX}/{file_id}{normalize_extension(extension)}"
        f"{COMPRESSED_SUFFIX}"
    )


def is_compressed_key(key: str) -> bool:
    """Return whether the blob stored under a key is gzip-compressed.

    Args:
        key: A storage key in the activity-files area.

    Returns:
        ``True`` when the key ends in :data:`COMPRESSED_SUFFIX`.
    """
    return key.endswith(COMPRESSED_SUFFIX)


def encode_blob(key: str, data: bytes) -> bytes:
    """Return the bytes to store under a key: gzip-compressed for a compressed key, unchanged otherwise.

    The gzip header carries no timestamp, so the same bytes always compress to the same blob.

    Args:
        key: The storage key the blob is written to.
        data: The file's uncompressed bytes.

    Returns:
        The blob to store.
    """
    if is_compressed_key(key):
        return gzip.compress(data, compresslevel=_COMPRESSION_LEVEL, mtime=0)
    return data


def decode_blob(key: str, data: bytes) -> bytes:
    """Return a stored blob's file bytes: decompressed for a compressed key, unchanged otherwise.

    Args:
        key: The storage key the blob was read from.
        data: The stored blob.

    Returns:
        The file's uncompressed bytes.
    """
    if is_compressed_key(key):
        return gzip.decompress(data)
    return data
