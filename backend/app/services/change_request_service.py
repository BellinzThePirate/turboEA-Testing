"""Change requests: a todo asking for fields of a card to change.

A change request is a ``Todo`` with ``kind == "change_request"``. The requester
names the card, the fields and the value they propose for each, and the
todo's ``description`` is their reason. The assignee then works it like a
ticket: ``open`` → ``in_progress`` (an ordinary PATCH) → ``resolved`` or
``rejected`` (the two functions below).

Resolving **applies** the proposed values through
``card_write_service.update_card`` — the very write the card editor makes —
so validation, the card's History entry, approval-breaking, subscriber
notifications and rollback are exactly those of a manual edit. The resolver
needs edit rights on the card; the request does not borrow the requester's.
Only an admin (a role holding the ``*`` wildcard) can be the assignee.

A request may name the card's own fields (``fields_schema``) and its
lifecycle dates, keyed ``lifecycle.<phase>``. A field the metamodel marks
``noChangeRequests`` (the TIME model, by default) cannot be requested, nor a
read-only or calculated one. Relations and stakeholders are not part of a
change request.

Every function flushes, never commits; domain failures raise ``TodoError``
subclasses like the rest of the todo write path.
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
from app.models.role import Role
from app.models.todo import Todo
from app.models.user import User
from app.services import notification_service, todo_service
from app.services.cost_field_filter import cost_field_keys_from_card_schema
from app.services.lifecycle import PHASE_CHRONOLOGICAL
from app.services.permission_service import PermissionService
from app.services.todo_service import (
    TodoActor,
    TodoConflictError,
    TodoError,
    TodoForbiddenError,
    TodoValidationError,
)

CHANGE_REQUEST = "change_request"
#: Most fields one request may name — a ticket, not a bulk edit.
MAX_FIELDS = 50


#: Proposed-change keys naming a lifecycle date: ``lifecycle.<phase>``.
LIFECYCLE_PREFIX = "lifecycle."
LIFECYCLE_KEYS = {LIFECYCLE_PREFIX + phase: phase for phase in PHASE_CHRONOLOGICAL}


def is_change_request(todo: Todo) -> bool:
    return todo.kind == CHANGE_REQUEST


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


def _from_http(exc: HTTPException) -> TodoError:
    """Carry a card-write refusal over as the todo error the routes expect,
    keeping its status code and its message."""
    detail = exc.detail
    if isinstance(detail, dict):
        message = str(detail.get("message") or detail.get("error") or detail)
    else:
        message = str(detail)
    err = TodoError(message)
    err.status_code = exc.status_code
    return err


async def _require_cost_access(
    db: AsyncSession, user: User, card: Card, keys: set[str], fields_schema: Any
) -> None:
    cost_keys = cost_field_keys_from_card_schema(fields_schema) & keys
    if cost_keys and not await PermissionService.can_view_costs(db, user, card.id):
        raise TodoForbiddenError("You may not request or apply changes to cost fields")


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
    raise TodoValidationError(f"{key} must be a date (YYYY-MM-DD)")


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
                raise TodoValidationError(f"Unknown lifecycle phase: {key}")
            continue
        field = fields.get(key)
        if field is None:
            raise TodoValidationError(f"Unknown field for {card.type}: {key}")
        if field.get("readonly") or key in calculated:
            raise TodoValidationError(f"Field {key} is calculated or read-only")
        if field.get("noChangeRequests"):
            raise TodoValidationError(f"Field {key} cannot be changed through a change request")
        attribute_keys.add(key)
    await _require_cost_access(db, user, card, attribute_keys, fields_schema)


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
    value is what the card already holds. Refuses (``TodoError``) an archived
    card, a key ``_check_keys`` refuses, a lifecycle value that is not a date,
    and any value the card editor would refuse — the last by running the write
    itself as a dry run inside a savepoint that is rolled back.
    """
    if card.status != "ACTIVE":
        raise TodoValidationError("Only an active card can be changed")
    if not isinstance(new_values, dict) or not new_values:
        raise TodoValidationError("A change request needs at least one field")
    if len(new_values) > MAX_FIELDS:
        raise TodoValidationError(f"A change request may name at most {MAX_FIELDS} fields")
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
        raise TodoValidationError("The proposed values are what the card already holds")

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


async def handlers(db: AsyncSession) -> list[User]:
    """Who a change request can be assigned to: the active admins, i.e. the
    users whose stored role holds the wildcard. An admin can always edit the
    card, which ``resolve`` requires."""
    roles = (await db.execute(select(Role.key, Role.permissions))).all()
    admin_roles = [key for key, perms in roles if (perms or {}).get("*")]
    result = await db.execute(
        select(User)
        .where(User.is_active == True, User.role.in_(admin_roles))  # noqa: E712
        .order_by(User.display_name)
    )
    return list(result.scalars().all())


async def check_assignee(db: AsyncSession, user_id: uuid.UUID | str | None) -> None:
    """Refuse an assignee who is not an admin. Unassigned is allowed: an
    ``admin.todos`` holder can still pick it up."""
    if not user_id:
        return
    try:
        wanted = uuid.UUID(str(user_id))
    except ValueError as exc:
        raise TodoValidationError("Unknown assignee") from exc
    if wanted not in {u.id for u in await handlers(db)}:
        raise TodoValidationError("A change request can only be assigned to an admin")


async def _notify_requester(
    db: AsyncSession, actor: User, todo: Todo, *, title: str, message: str
) -> None:
    if todo.created_by is None:
        return
    await notification_service.create_notification(
        db,
        user_id=todo.created_by,
        notif_type="change_request_closed",
        title=title,
        message=message,
        link="/todos",
        data={"todo_id": str(todo.id), "status": todo.status},
        card_id=todo.card_id,
        actor_id=actor.id,
    )


def _close(todo: Todo, actor: User, status: str, note: str | None) -> None:
    todo.status = status
    todo.resolution_note = note
    todo.resolved_by = actor.id
    todo.resolved_at = datetime.now(timezone.utc)


def _require_active_request(todo: Todo) -> None:
    if not is_change_request(todo):
        raise TodoValidationError("Only a change request can be resolved or rejected")
    if todo.status not in todo_service.ACTIVE_STATUSES:
        raise TodoConflictError("This change request is already closed")


async def resolve(db: AsyncSession, actor: User, todo: Todo, card: Card, note: str | None) -> None:
    """Apply the proposed values to the card and close the request as
    ``resolved``. The caller has checked the resolver's right to the todo and
    to edit the card. Flushes, never commits."""
    _require_active_request(todo)
    if card.status != "ACTIVE":
        raise TodoValidationError("Only an active card can be changed")
    changes: dict = todo.proposed_changes or {}
    await _check_keys(db, actor, card, set(changes))

    from app.services.card_write_service import WriteActor, update_card

    try:
        await update_card(
            db,
            WriteActor.from_user(actor),
            card,
            _write_payload(card, changes),
            event_extra={"todo_id": str(todo.id)},
        )
    except HTTPException as exc:
        raise _from_http(exc) from exc

    _close(todo, actor, "resolved", (note or "").strip() or None)
    await db.flush()
    await _notify_requester(
        db,
        actor,
        todo,
        title="Change Request Resolved",
        message=f'{actor.display_name} applied your change request: "{todo.description[:80]}"',
    )
    await todo_service.publish_todo_event(
        db, TodoActor(user_id=actor.id, display_name=actor.display_name), "todo.resolved", todo
    )


async def reject(db: AsyncSession, actor: User, todo: Todo, note: str | None) -> None:
    """Close the request as ``rejected``; the card is left alone. A reason is
    required so the requester learns why. Flushes, never commits."""
    _require_active_request(todo)
    note = (note or "").strip()
    if not note:
        raise TodoValidationError("Give a reason for rejecting the change request")
    _close(todo, actor, "rejected", note)
    await db.flush()
    await _notify_requester(
        db,
        actor,
        todo,
        title="Change Request Rejected",
        message=f'{actor.display_name} rejected your change request: "{todo.description[:80]}"',
    )
    await todo_service.publish_todo_event(
        db, TodoActor(user_id=actor.id, display_name=actor.display_name), "todo.rejected", todo
    )
