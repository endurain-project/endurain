"""Public operations for retained activity source files.

The surface ``activity_ingestion``, the profile export and import, reprocess and account erasure call. A file is a
row (``activity_files``) plus a blob under the activity-files area; the activity core only holds the row's opaque id
(``activities.file_id``), so staging and attaching are arranged by the caller above both: stage the file, store the
activity with the file's id, attach in the same transaction.

There is no servable URL: the file is read in-process (reprocess, profile export, and ``activity_export``, which sends
it to its owner) and on cleanup.
"""

import uuid
from collections.abc import Sequence

import jasil.providers as platform_providers
from sqlalchemy.orm import Session

import modules.activities.activity.integration_service as activity_integration
import modules.activities.activity_file_storage.contracts as activity_file_storage_contracts
import modules.activities.activity_file_storage.service as activity_file_storage_service


def stage_file(
    user_id: uuid.UUID,
    sha256: str,
    extension: str,
    data: bytes,
    storage: platform_providers.StorageProvider,
) -> activity_file_storage_contracts.StagedFile:
    """Record a user's file and store its blob, ready for an activity to attach it.

    Commits its own short transaction for the row before it writes the blob, so the caller's session is not used
    and none is open across the storage call. Bytes the user already retained share the existing row.

    Args:
        user_id: The owner.
        sha256: Hex SHA-256 of ``data``.
        extension: The file's extension, e.g. ``".fit"``.
        data: The raw (already decompressed) file bytes.
        storage: The blob-storage provider.

    Returns:
        The file, and whether this call created its row.
    """
    return activity_file_storage_service.stage_file(user_id, sha256, extension, data, storage)


def mark_attached(file_id: uuid.UUID, db: Session) -> None:
    """Stage a file row as referenced by the activity the caller stores in the same transaction.

    The caller commits.

    Args:
        file_id: The file row.
        db: Database session.

    Raises:
        StagedFileReleasedError: When the row is gone or being deleted, so the caller runs again and stages a new row.
    """
    activity_file_storage_service.mark_attached(file_id, db)


def release_unattached(file_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Remove a row the caller created and no activity referenced, with its blob, unless another upload took it.

    A row a second upload of the same bytes took stays for that upload; see the service's ``release_unattached``.

    Commits its own short transactions and deletes the blob with no session open.

    Args:
        file_id: The file row.
        storage: The blob-storage provider.
    """
    activity_file_storage_service.release_unattached(file_id, storage)


def mark_unreferenced(file_id: uuid.UUID, db: Session) -> None:
    """Stage a file row as being deleted when no activity references it, in the transaction that dropped the reference.

    For the file a better source replaced. The caller commits, then calls :func:`delete_deleting_file`; a crash in
    between leaves a ``deleting`` row the daily sweep finishes. A file another activity still references is kept.

    Args:
        file_id: The file row the caller's transaction stopped referencing.
        db: Database session, in that transaction.
    """
    activity_file_storage_service.mark_unreferenced(file_id, db)


def delete_deleting_file(file_id: uuid.UUID, storage: platform_providers.StorageProvider) -> None:
    """Delete the blob of a row that is ``deleting``, then the row; a row in another state is left alone.

    Commits its own short transaction and deletes the blob with no session open; raises on a storage failure, and the
    sweep finishes the removal.

    Args:
        file_id: The file row.
        storage: The blob-storage provider.
    """
    activity_file_storage_service.delete_deleting_file(file_id, storage)


def resolve_refs(
    file_ids: Sequence[uuid.UUID], db: Session
) -> dict[uuid.UUID, activity_file_storage_contracts.ActivityFileRef]:
    """Return the references of the given file rows.

    Args:
        file_ids: The file rows.
        db: Database session.

    Returns:
        The reference by id; a missing row is absent.
    """
    return activity_file_storage_service.resolve_refs(file_ids, db)


def get_activity_file_ref(
    activity_id: uuid.UUID, db: Session
) -> activity_file_storage_contracts.ActivityFileRef | None:
    """Return the retained file row an activity references.

    Args:
        activity_id: The activity.
        db: Database session.

    Returns:
        The reference, or ``None`` when the activity has no retained file or its file expired.
    """
    file_id = activity_integration.get_file_ids([activity_id], db).get(activity_id)
    return None if file_id is None else resolve_refs([file_id], db).get(file_id)


def read_file(
    ref: activity_file_storage_contracts.ActivityFileRef, storage: platform_providers.StorageProvider
) -> tuple[str, bytes] | None:
    """Read a retained source file.

    Args:
        ref: The file row.
        storage: The blob-storage provider.

    Returns:
        The file's ``(extension, data)``, or ``None`` when its blob is missing.
    """
    return activity_file_storage_service.read_file(ref, storage)


def has_blob(ref: activity_file_storage_contracts.ActivityFileRef, storage: platform_providers.StorageProvider) -> bool:
    """Return whether a file row's blob is in storage.

    Args:
        ref: The file row.
        storage: The blob-storage provider.

    Returns:
        ``True`` when the blob is stored under the row's key.
    """
    return activity_file_storage_service.has_blob(ref, storage)


def restore_blob(
    ref: activity_file_storage_contracts.ActivityFileRef, data: bytes, storage: platform_providers.StorageProvider
) -> bool:
    """Write a file row's bytes back under its key, for a row whose blob was lost.

    Args:
        ref: The file row.
        data: The file's bytes, fetched again from where it came from.
        storage: The blob-storage provider.

    Returns:
        ``True`` when the bytes are the row's and were written, ``False`` when they differ and nothing was written.
    """
    return activity_file_storage_service.restore_blob(ref, data, storage)


def erase_user_files(
    user_id: uuid.UUID, storage: platform_providers.StorageProvider, time_budget: float | None
) -> bool:
    """Delete every retained file a user has, with its row, for account erasure, within a time budget.

    Commits its own short transactions and deletes blobs with no session open.

    Args:
        user_id: The user.
        storage: The blob-storage provider.
        time_budget: Seconds after which to stop, or ``None`` to delete them all.

    Returns:
        True when the time budget ran out with files possibly left, so the caller runs it again; False when none are.
    """
    return activity_file_storage_service.erase_user_files(user_id, storage, time_budget)
