"""Change requests: tickets asking for fields of a card to change.

A ``ChangeRequest`` names a card, the keys to change with the value proposed
for each, and the requester's reason. The assignee works it like a ticket:
``open`` → ``in_progress`` (``update``) → ``resolved`` or ``rejected``.

Resolving **applies** the proposed values through
``card_write_service.update_card`` — the very write the card editor makes —
so validation, the card's History entry, approval-breaking, subscriber
notifications and rollback are exactly those of a manual edit. The resolver
needs edit rights on the card; the request does not borrow the requester's.

A request may name the card's own fields (``fields_schema``) and its
lifecycle dates, keyed ``lifecycle.<phase>``. A field the metamodel marks
``noChangeRequests`` (the TIME model, by default) cannot be requested, nor a
read-only or calculated one.

Who may do what:

- anyone who can read the card raises a request on it;
- it can be assigned only to a user whose role holds ``change_requests.manage``
  and ``inventory.edit`` (``assignees``);
- its requester, its assignee and a ``change_requests.manage`` holder may
  update it; only the requester may change the reason;
- its assignee or a manager resolves or rejects it;
- its requester withdraws (deletes) it while it is active; a manager may
  delete any.

Every function flushes, never commits; failures raise ``ChangeRequestError``
subclasses carrying the HTTP status.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.calculation import Calculation
from app.models.card import Card
from app.models.card_type import CardType
from app.models.change_request import ChangeRequest
from app.models.role import Role
from app.models.user import User
from app.services import notification_service
from app.services.cost_field_filter import cost_field_keys_from_card_schema
from app.services.event_bus import event_bus
from app.services.lifecycle import PHASE_CHRONOLOGICAL
from app.services.permission_service import PermissionService, role_grants

MANAGE = "change_requests.manage"
#: Statuses of a request someone still has to act on.
ACTIVE_STATUSES = ("open", "in_progress")
#: Statuses of a finished request.
CLOSED_STATUSES = ("resolved", "rejected")
#: Most fields one request may name — a ticket, not a bulk edit.
MAX_FIELDS = 50
#: Proposed-change keys naming a lifecycle date: ``lifecycle.<phase>``.
LIFECYCLE_PREFIX = "lifecycle."
LIFECYCLE_KEYS = {LIFECYCLE_PREFIX + phase: phase for phase in PHASE_CHRONOLOGICAL}


class ChangeRequestError(Exception):
    status_code = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class ChangeRequestValidationError(ChangeRequestError):
    status_code = 400


class ChangeRequestForbiddenError(ChangeRequestError):
    status_code = 403


class ChangeRequestConflictError(ChangeRequestError):
    status_code = 409


def _schema_fields(fields_schema: Any) -> dict[str, dict]:
    """``{field_key: field_def}`` over every section of a type's schema."""
    out: dict[str, dict] = {}
    for section in fields_schema or []:
        if not isinstance(section, dict):
            continue
        for field in section.get("fields") or []:
            if isinstance(field, dict) and field.get("key"):
                out[str(field["key"])] = field
    return out


def _from_http(exc: HTTPException) -> ChangeRequestError:
    """Carry a card-write refusal over, keeping its status code and message."""
    detail = exc.detail
    if isinstance(detail, dict):
        message = str(detail.get("message") or detail.get("error") or detail)
    else:
        message = str(detail)
    err = ChangeRequestError(message)
    err.status_code = exc.status_code
    return err


def _lifecycle_date(key: str, value: Any) -> str | None:
    """A lifecycle date as the card stores it: ``YYYY-MM-DD``, or ``None`` to
    clear the phase."""
    if value in (None, ""):
        return None
    if isinstance(value, str) and len(value) == 10:
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise ChangeRequestValidationError(f"{key} must be a date (YYYY-MM-DD)")


async def _check_keys(db: AsyncSession, user: User, card: Card, keys: set[str]) -> None:
    """Refuse a key no request may name: an unknown field or phase, a field
    that is read-only, calculated or marked ``noChangeRequests``, and a cost
    field ``user`` may not see. Run when raising and again when resolving, so
    a field locked in between is not written."""
    fields_schema = await db.scalar(select(CardType.fields_schema).where(CardType.key == card.type))
    fields = _schema_fields(fields_schema)
    calculated = set(
        (
            await db.execute(
                select(Calculation.target_field_key).where(
                    Calculation.target_type_key == card.type,
                    Calculation.is_active.is_(True),
                )
            )
        ).scalars()
    )
    attribute_keys = set()
    for key in keys:
        if key.startswith(LIFECYCLE_PREFIX):
            if key not in LIFECYCLE_KEYS:
                raise ChangeRequestValidationError(f"Unknown lifecycle phase: {key}")
            continue
        field = fields.get(key)
        if field is None:
            raise ChangeRequestValidationError(f"Unknown field for {card.type}: {key}")
        if field.get("readonly") or key in calculated:
            raise ChangeRequestValidationError(f"Field {key} is calculated or read-only")
        if field.get("noChangeRequests"):
            raise ChangeRequestValidationError(
                f"Field {key} cannot be changed through a change request"
            )
        attribute_keys.add(key)
    cost_keys = cost_field_keys_from_card_schema(fields_schema) & attribute_keys
    if cost_keys and not await PermissionService.can_view_costs(db, user, card.id):
        raise ChangeRequestForbiddenError("You may not request or apply changes to cost fields")


def _current_value(card: Card, key: str) -> Any:
    if key in LIFECYCLE_KEYS:
        return (card.lifecycle or {}).get(LIFECYCLE_KEYS[key])
    return (card.attributes or {}).get(key)


def _write_payload(card: Card, changes: dict[str, dict[str, Any]]) -> dict[str, dict]:
    """The ``update_card`` payload applying ``changes`` over the card's stored
    attributes and lifecycle: only the parts the request touches."""
    payload: dict[str, dict] = {}
    attributes = {k: v.get("new") for k, v in changes.items() if k not in LIFECYCLE_KEYS}
    lifecycle = {LIFECYCLE_KEYS[k]: v.get("new") for k, v in changes.items() if k in LIFECYCLE_KEYS}
    if attributes:
        payload["attributes"] = {**(card.attributes or {}), **attributes}
    if lifecycle:
        payload["lifecycle"] = {**(card.lifecycle or {}), **lifecycle}
    return payload


async def build_proposed_changes(
    db: AsyncSession, user: User, card: Card, new_values: dict[str, Any] | None
) -> dict[str, dict[str, Any]]:
    """Check a request's proposed values and snapshot the card's current ones.

    Returns ``{key: {"old", "new"}}``, leaving out every key whose proposed
    value is what the card already holds. Refuses an archived card, a key
    ``_check_keys`` refuses, a lifecycle value that is not a date, and any
    value the card editor would refuse — the last by running the write itself
    as a dry run inside a savepoint that is rolled back.
    """
    if card.status != "ACTIVE":
        raise ChangeRequestValidationError("Only an active card can be changed")
    if not isinstance(new_values, dict) or not new_values:
        raise ChangeRequestValidationError("A change request needs at least one field")
    if len(new_values) > MAX_FIELDS:
        raise ChangeRequestValidationError(f"A change request may name at most {MAX_FIELDS} fields")
    await _check_keys(db, user, card, set(new_values))
    values = {
        key: _lifecycle_date(key, value) if key in LIFECYCLE_KEYS else value
        for key, value in new_values.items()
    }

    changes = {
        key: {"old": _current_value(card, key), "new": value}
        for key, value in values.items()
        if _current_value(card, key) != value
    }
    if not changes:
        raise ChangeRequestValidationError("The proposed values are what the card already holds")

    from app.services.card_write_service import WriteActor, update_card

    savepoint = await db.begin_nested()
    try:
        await update_card(
            db, WriteActor.from_user(user), card, _write_payload(card, changes), dry_run=True
        )
    except HTTPException as exc:
        raise _from_http(exc) from exc
    finally:
        await savepoint.rollback()
        # The dry run wrote onto the instance; read the stored row back.
        await db.refresh(card)
    return changes


# --- who may do what -------------------------------------------------------


async def assignees(db: AsyncSession) -> list[User]:
    """Who a change request can be assigned to: the active users whose stored
    role grants ``change_requests.manage`` and ``inventory.edit`` (the
    wildcard grants both). Reads stored roles, never an impersonation."""
    roles = (await db.execute(select(Role.key, Role.permissions))).all()
    keys = [
        key
        for key, perms in roles
        if role_grants(perms or {}, None, MANAGE)
        and role_grants(perms or {}, None, "inventory.edit")
    ]
    result = await db.execute(
        select(User)
        .where(User.is_active == True, User.role.in_(keys))  # noqa: E712
        .order_by(User.display_name)
    )
    return list(result.scalars().all())


async def check_assignee(db: AsyncSession, user_id: uuid.UUID | str | None) -> uuid.UUID | None:
    """The assignee as a UUID, once it is someone ``assignees`` lists.
    Unassigned is allowed: a manager can still pick it up."""
    if not user_id:
        return None
    try:
        wanted = uuid.UUID(str(user_id))
    except ValueError as exc:
        raise ChangeRequestValidationError("Unknown assignee") from exc
    if wanted not in {u.id for u in await assignees(db)}:
        raise ChangeRequestValidationError(
            "A change request can only be assigned to someone who manages change requests"
        )
    return wanted


async def can_manage(db: AsyncSession, user: User) -> bool:
    return await PermissionService.has_app_permission(db, user, MANAGE)


def _require_active(cr: ChangeRequest) -> None:
    if cr.status not in ACTIVE_STATUSES:
        raise ChangeRequestConflictError("This change request is already closed")


# --- events and notifications ---------------------------------------------


async def _publish(db: AsyncSession, actor: User, event_type: str, cr: ChangeRequest) -> None:
    # card_id threads the request's activity into the card's history.
    await event_bus.publish(
        event_type,
        {
            "change_request_id": str(cr.id),
            "card_id": str(cr.card_id),
            "reason": cr.reason[:200],
            "status": cr.status,
            "assigned_to": str(cr.assigned_to) if cr.assigned_to else None,
        },
        db=db,
        card_id=cr.card_id,
        user_id=actor.id,
    )


def _link(cr: ChangeRequest) -> str:
    return f"/change-requests?id={cr.id}"


async def _notify_assignee(db: AsyncSession, actor: User, cr: ChangeRequest) -> None:
    if cr.assigned_to is None:
        return
    await notification_service.create_notification(
        db,
        user_id=cr.assigned_to,
        notif_type="change_request_assigned",
        title="Change Request Assigned",
        message=f'{actor.display_name} assigned you a change request: "{cr.reason[:80]}"',
        link=_link(cr),
        data={"change_request_id": str(cr.id)},
        card_id=cr.card_id,
        actor_id=actor.id,
    )


async def _notify_requester(
    db: AsyncSession, actor: User, cr: ChangeRequest, *, title: str, message: str
) -> None:
    if cr.requested_by is None:
        return
    await notification_service.create_notification(
        db,
        user_id=cr.requested_by,
        notif_type="change_request_closed",
        title=title,
        message=message,
        link=_link(cr),
        data={"change_request_id": str(cr.id), "status": cr.status},
        card_id=cr.card_id,
        actor_id=actor.id,
    )


# --- writes ----------------------------------------------------------------


async def create(
    db: AsyncSession,
    actor: User,
    card: Card,
    *,
    reason: str,
    proposed_changes: dict[str, Any] | None,
    assigned_to: uuid.UUID | str | None = None,
    due_date: date | None = None,
) -> ChangeRequest:
    """Raise a request on ``card``, which the caller has checked ``actor`` can
    read."""
    reason = (reason or "").strip()
    if not reason:
        raise ChangeRequestValidationError("Give a reason for the change request")
    changes = await build_proposed_changes(db, actor, card, proposed_changes)
    cr = ChangeRequest(
        card_id=card.id,
        reason=reason,
        status="open",
        proposed_changes=changes,
        requested_by=actor.id,
        assigned_to=await check_assignee(db, assigned_to),
        due_date=due_date,
    )
    db.add(cr)
    await db.flush()
    await _notify_assignee(db, actor, cr)
    await _publish(db, actor, "change_request.created", cr)
    return cr


async def update(
    db: AsyncSession, actor: User, cr: ChangeRequest, changes: dict[str, Any]
) -> ChangeRequest:
    """Start, reassign, re-date or reword an active request.

    ``status`` moves only between open and in progress: closing goes through
    ``resolve`` / ``reject``. Only the requester may change the reason."""
    manager = await can_manage(db, actor)
    if actor.id not in (cr.requested_by, cr.assigned_to) and not manager:
        raise ChangeRequestForbiddenError("Not enough permissions")
    _require_active(cr)
    if "status" in changes and changes["status"] not in ACTIVE_STATUSES:
        raise ChangeRequestValidationError("Resolve or reject a change request to close it")
    if "reason" in changes:
        if actor.id != cr.requested_by:
            raise ChangeRequestForbiddenError("Only the requester can change the reason")
        changes["reason"] = (changes["reason"] or "").strip()
        if not changes["reason"]:
            raise ChangeRequestValidationError("Give a reason for the change request")
    old_assignee = cr.assigned_to
    if "assigned_to" in changes:
        changes["assigned_to"] = await check_assignee(db, changes["assigned_to"])
    for key, value in changes.items():
        setattr(cr, key, value)
    await db.flush()
    if cr.assigned_to and cr.assigned_to != old_assignee:
        await _notify_assignee(db, actor, cr)
    await _publish(db, actor, "change_request.updated", cr)
    return cr


async def _require_handler(db: AsyncSession, actor: User, cr: ChangeRequest) -> None:
    if cr.assigned_to != actor.id and not await can_manage(db, actor):
        raise ChangeRequestForbiddenError("Only the assignee can resolve or reject this request")
    _require_active(cr)


def _close(cr: ChangeRequest, actor: User, status: str, note: str | None) -> None:
    cr.status = status
    cr.resolution_note = note
    cr.resolved_by = actor.id
    cr.resolved_at = datetime.now(timezone.utc)


async def resolve(
    db: AsyncSession, actor: User, cr: ChangeRequest, card: Card, note: str | None
) -> None:
    """Apply the proposed values to the card and close the request as
    ``resolved``. Needs the right to handle the request and edit rights on
    the card."""
    await _require_handler(db, actor, cr)
    if not await PermissionService.check_permission(
        db, actor, "inventory.edit", cr.card_id, "card.edit"
    ):
        raise ChangeRequestForbiddenError("You need edit rights on the card to apply this request")
    if card.status != "ACTIVE":
        raise ChangeRequestValidationError("Only an active card can be changed")
    changes: dict = cr.proposed_changes or {}
    await _check_keys(db, actor, card, set(changes))

    from app.services.card_write_service import WriteActor, update_card

    try:
        await update_card(
            db,
            WriteActor.from_user(actor),
            card,
            _write_payload(card, changes),
            event_extra={"change_request_id": str(cr.id)},
        )
    except HTTPException as exc:
        raise _from_http(exc) from exc

    _close(cr, actor, "resolved", (note or "").strip() or None)
    await db.flush()
    await _notify_requester(
        db,
        actor,
        cr,
        title="Change Request Resolved",
        message=f'{actor.display_name} applied your change request: "{cr.reason[:80]}"',
    )
    await _publish(db, actor, "change_request.resolved", cr)


async def reject(db: AsyncSession, actor: User, cr: ChangeRequest, note: str | None) -> None:
    """Close the request as ``rejected``; the card is left alone. A reason is
    required so the requester learns why."""
    await _require_handler(db, actor, cr)
    note = (note or "").strip()
    if not note:
        raise ChangeRequestValidationError("Give a reason for rejecting the change request")
    _close(cr, actor, "rejected", note)
    await db.flush()
    await _notify_requester(
        db,
        actor,
        cr,
        title="Change Request Rejected",
        message=f'{actor.display_name} rejected your change request: "{cr.reason[:80]}"',
    )
    await _publish(db, actor, "change_request.rejected", cr)


async def delete(db: AsyncSession, actor: User, cr: ChangeRequest) -> None:
    """The requester withdraws an active request; a manager deletes any."""
    if not await can_manage(db, actor):
        if actor.id != cr.requested_by:
            raise ChangeRequestForbiddenError("Only the requester can withdraw this request")
        _require_active(cr)
    await _publish(db, actor, "change_request.deleted", cr)
    await db.delete(cr)
    await db.flush()
