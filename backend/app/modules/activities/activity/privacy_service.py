"""Who may see an activity: the audit row of a change and the privacy a group of activities shares.

An edit, the reprocess walk that regroups legs stored on their own, an import that regroups them all and a merge of
two activities of one effort change who can see an activity. The rules they share are here once: the strictest
privacy of several activities, and the audit row a change of visibility stages. Making activities legs is here too,
with the likes and comments they carry moving to the multisport activity. A source that ends an activity being its
owner's alone is attached here, with its audit row. Nothing here commits or publishes.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence

import jasil.audit as jasil_audit
from sqlalchemy.orm import Session

import core.partial_update as core_partial_update
import modules.activities.activity.audit_actions as activity_audit_actions
import modules.activities.activity.constants as activity_constants
import modules.activities.activity.contracts as activity_contracts
import modules.activities.activity.crud as activity_crud
import modules.activities.activity.schema as activity_schema
import modules.activities.contributor_registry as activities_contributor_registry


def is_visibility_field(field: str) -> bool:
    """Return whether an activity field decides who can see the activity or a part of it.

    Args:
        field: The name of an activity field.

    Returns:
        True for every field in ``PRIVACY_FIELDS``: ``visibility``, ``is_hidden`` and the ``hide_*`` flags.
    """
    return field in activity_constants.PRIVACY_FIELDS


def stage_visibility_update(
    activity_id: uuid.UUID,
    user_id: uuid.UUID,
    before: activity_schema.ActivityRead,
    after: activity_schema.ActivityRead,
    visibility_fields: list[str],
    db: Session,
) -> None:
    """Stage the audit row of a change of who can see an activity.

    Nothing is staged when none of the given visibility fields changed value.

    Args:
        activity_id: ID of the changed activity.
        user_id: ID of the owner.
        before: The activity as it was before the change.
        after: The activity after the change.
        visibility_fields: The privacy fields (visibility, ``is_hidden`` and ``hide_*``) the change may have set.
        db: Database session.
    """
    changed = core_partial_update.changed_field_names(before, after, visibility_fields)
    if not changed:
        return
    jasil_audit.stage(
        db,
        activity_audit_actions.VISIBILITY_UPDATE,
        target_type="activity",
        target_id=str(activity_id),
        target_owner_id=str(user_id),
        details=activity_audit_actions.VisibilityUpdateDetails(changed_fields=changed),
    )


def most_private(activities: Sequence[activity_schema.ActivityFields]) -> activity_schema.ActivityEdit:
    """Combine the privacy of several activities into the strictest of them.

    Args:
        activities: The activities, stored or about to be.

    Returns:
        The lowest visibility, hidden when any is, and each ``hide_*`` flag set when any activity sets it.
    """
    values: dict[str, object] = {
        field: any(getattr(activity, field) for activity in activities)
        for field in activity_constants.PRIVACY_FIELDS
        if field != "visibility"
    }
    stored_visibilities = [activity.visibility.stored for activity in activities if activity.visibility is not None]
    values["visibility"] = activity_constants.ActivityVisibility.from_stored(
        max(stored_visibilities, default=activity_constants.ActivityVisibility.PRIVATE.stored)
    )
    return activity_schema.ActivityEdit.model_validate(values)


def adopt_legs(
    user_id: uuid.UUID,
    leg_ids: Collection[uuid.UUID],
    parent_activity_id: uuid.UUID,
    privacy: activity_schema.ActivityEdit,
    db: Session,
) -> list[tuple[activity_schema.ActivityRead, activity_schema.ActivityRead]]:
    """Stage activities stored on their own as the legs of a multisport activity, with the privacy it gives them.

    Each leg's ``version`` moves; a leg whose privacy fields change gets an audit row. The likes and comments on the
    legs, and the notifications that name them, move to the multisport activity through the installed absorbed stagers,
    as only that one shows them.

    Args:
        user_id: The owner.
        leg_ids: The activities that become legs, locked by the caller.
        parent_activity_id: The multisport activity.
        privacy: The privacy every leg takes.
        db: Database session; the caller commits.

    Returns:
        The ``(before, after)`` of each leg, in id order.
    """
    visibility_fields = [field for field in activity_constants.PRIVACY_FIELDS if is_visibility_field(field)]
    adopted = activity_crud.adopt_legs(user_id, leg_ids, parent_activity_id, privacy, db)
    for before, after in adopted:
        stage_visibility_update(after.id, user_id, before, after, visibility_fields, db)
    activities_contributor_registry.stage_absorbed([after.id for _before, after in adopted], parent_activity_id, db)
    return adopted


def attach_source(
    activity_id: uuid.UUID, user_id: uuid.UUID, source: activity_contracts.NewSource, db: Session
) -> activity_schema.ActivityRead:
    """Stage a source on an activity, with the audit row when it ends the activity being its owner's alone.

    An activity whose only sources are Strava's is visible to its owner only; another source ends that, and its own
    visibility applies to others from then on.

    Args:
        activity_id: The activity.
        user_id: The owner.
        source: The source to add.
        db: Database session; the caller commits.

    Returns:
        The activity as it reads now.
    """
    was_owner_only = activity_crud.is_live_strava_activity(activity_id, db)
    activity = activity_crud.attach_source(activity_id, user_id, source, db)
    if was_owner_only and not activity_crud.is_live_strava_activity(activity_id, db):
        jasil_audit.stage(
            db,
            activity_audit_actions.OWNER_ONLY_END,
            target_type="activity",
            target_id=str(activity_id),
            target_owner_id=str(user_id),
            details=activity_audit_actions.OwnerOnlyEndDetails(
                visibility=None if activity.visibility is None else activity.visibility.stored
            ),
        )
    return activity


def merge(
    kept_id: uuid.UUID, merged_id: uuid.UUID, user_id: uuid.UUID, values: Mapping[str, object], db: Session
) -> tuple[
    activity_schema.ActivityRead,
    activity_schema.ActivityRead,
    list[activity_contracts.DeletedActivity],
    list[tuple[activity_schema.ActivityRead, activity_schema.ActivityRead]],
]:
    """Stage the merge of an activity into another of its effort, with the audit row of a change of who can see it.

    The kept activity has the best source of the two, so it is never an activity whose only sources are Strava's
    taking another kind of source: no merge ends an activity being its owner's alone. The merged activity's likes and
    comments, and the notifications that name it, move to the kept one through the installed absorbed stagers before
    it is deleted. The legs of a kept multisport activity take the privacy values it takes, each with its own audit
    row of the change.

    Args:
        kept_id: The activity that stays, locked by the caller.
        merged_id: The activity whose sources move to the kept one before it is deleted, locked by the caller.
        user_id: The owner of both.
        values: The column values the kept activity takes.
        db: Database session; the caller commits.

    Returns:
        The kept activity before and after, the deleted activity followed by the legs deleted with it, and the
        ``(before, after)`` of each leg of the kept activity whose privacy changed, in id order.
    """
    activities_contributor_registry.stage_absorbed([merged_id], kept_id, db)
    before, after, deleted = activity_crud.merge_into(kept_id, merged_id, user_id, values, db)
    stage_visibility_update(kept_id, user_id, before, after, sorted(activity_constants.PRIVACY_FIELDS), db)
    privacy = {field: value for field, value in values.items() if field in activity_constants.PRIVACY_FIELDS}
    legs = activity_crud.write_legs_privacy(user_id, kept_id, privacy, db)
    for leg_before, leg_after in legs:
        stage_visibility_update(
            leg_after.id, user_id, leg_before, leg_after, sorted(activity_constants.PRIVACY_FIELDS), db
        )
    return before, after, deleted, legs
