from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.database import get_db
from app.models.card import Card
from app.models.card_type import CardType
from app.models.todo import Todo
from app.models.user import User
from app.schemas.common import ChangeRequestClose, TodoCreate, TodoUpdate
from app.services import todo_change_request_service, todo_service
from app.services.card_read_scope import CardReadScope, require_card_readable
from app.services.cost_field_filter import cost_field_keys_from_card_schema
from app.services.permission_service import PermissionService
from app.services.todo_service import TodoActor, TodoError

router = APIRouter(tags=["todos"])

_LOAD = (
    selectinload(Todo.card),
    selectinload(Todo.assignee),
    selectinload(Todo.creator),
    selectinload(Todo.resolver),
)

#: ``?status=`` values that stand for a set of statuses: ``active`` is every
#: todo still to act on, ``closed`` every finished one (a task's ``done`` and
#: a change request's ``resolved`` / ``rejected``).
_STATUS_GROUPS = {
    "active": todo_service.ACTIVE_STATUSES,
    "closed": todo_service.CLOSED_STATUSES,
}


def _changes_for_reader(t: Todo, cost_hidden: bool) -> dict | None:
    if t.proposed_changes is None:
        return None
    if not cost_hidden:
        return t.proposed_changes
    return {key: {"old": None, "new": None, "redacted": True} for key in t.proposed_changes}


def _todo_to_dict(
    t: Todo, read_scope: CardReadScope | None = None, *, cost_hidden: bool = False
) -> dict:
    """A todo as the caller sees it.

    A todo on a card hidden from the caller keeps everything that is the
    caller's own (description, status, due date) but loses the card reference
    — and, for a change request, the field values, which are the card's.
    ``cost_hidden`` blanks the values of a change request that names a cost
    field the caller may not see.
    """
    card = t.card
    if card is not None and read_scope is not None:
        if not read_scope.readable(card.id, card.type, mode="module"):
            card = None
    return {
        "id": str(t.id),
        "card_id": str(card.id) if card else None,
        "card_name": card.name if card else None,
        "card_type": card.type if card else None,
        "description": t.description,
        "status": t.status,
        "link": t.link,
        "is_system": t.is_system,
        "kind": t.kind,
        "proposed_changes": (
            _changes_for_reader(t, cost_hidden) if card is not None or t.card is None else None
        ),
        "resolution_note": t.resolution_note,
        "resolved_by": str(t.resolved_by) if t.resolved_by else None,
        "resolver_name": t.resolver.display_name if t.resolver else None,
        "resolved_at": t.resolved_at.isoformat() if t.resolved_at else None,
        "assigned_to": str(t.assigned_to) if t.assigned_to else None,
        "assignee_name": t.assignee.display_name if t.assignee else None,
        "created_by": str(t.created_by) if t.created_by else None,
        "creator_name": t.creator.display_name if t.creator else None,
        # Computed provenance (ppm/risk/adr/soaw/bpm/extension/manual) —
        # drives the origin filter chips on the My Tasks page.
        "origin": todo_service.derive_origin(t),
        "due_date": str(t.due_date) if t.due_date else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "series_id": str(t.series_id) if t.series_id else None,
        "recurrence_unit": t.recurrence_unit,
        "recurrence_interval": t.recurrence_interval,
        "lead_time_days": t.lead_time_days,
        # Read-only external-tracker mirror fields; written only by the SDK
        # todos bridge, never by the REST API.
        "external_ref": t.external_ref,
        "external_url": t.external_url,
        "external_source": t.external_source,
    }


async def _cost_hidden_ids(db: AsyncSession, user: User, todos: list[Todo]) -> set[uuid.UUID]:
    """The change requests whose values name a cost field ``user`` may not see
    on that card. One schema query for the types involved, then one cost
    check per such request (rare: only requests naming a cost field)."""
    requests = [t for t in todos if t.proposed_changes and t.card is not None]
    if not requests:
        return set()
    types = {t.card.type for t in requests}
    rows = await db.execute(
        select(CardType.key, CardType.fields_schema).where(CardType.key.in_(types))
    )
    cost_keys = {key: cost_field_keys_from_card_schema(schema) for key, schema in rows.all()}
    hidden: set[uuid.UUID] = set()
    allowed: dict[uuid.UUID, bool] = {}
    for t in requests:
        if not cost_keys.get(t.card.type, frozenset()) & set(t.proposed_changes):
            continue
        if t.card_id not in allowed:
            allowed[t.card_id] = await PermissionService.can_view_costs(db, user, t.card_id)
        if not allowed[t.card_id]:
            hidden.add(t.id)
    return hidden


async def _serialize(
    db: AsyncSession, user: User, todos: list[Todo], read_scope: CardReadScope | None = None
) -> list[dict]:
    hidden = await _cost_hidden_ids(db, user, todos)
    return [_todo_to_dict(t, read_scope, cost_hidden=t.id in hidden) for t in todos]


async def _reload(db: AsyncSession, user: User, todo_id: uuid.UUID) -> dict:
    result = await db.execute(
        select(Todo)
        .where(Todo.id == todo_id)
        .options(*_LOAD)
        # The route's first, option-less SELECT left this instance in the
        # identity map with its noload relationships initialised to None;
        # expire_on_commit=False means commit() does not expire it, so a
        # plain re-select would keep those Nones. Force a refresh so the
        # response carries the card/assignee/creator names.
        .execution_options(populate_existing=True)
    )
    return (await _serialize(db, user, [result.scalar_one()]))[0]


@router.get("/todos")
async def list_all_todos(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    status: str | None = Query(None),
    assigned_to: str | None = Query(None),
    mine: bool = Query(True),
    assigned_only: bool = Query(False),
    created_only: bool = Query(False),
):
    q = select(Todo).order_by(Todo.created_at.desc())
    if status in _STATUS_GROUPS:
        q = q.where(Todo.status.in_(_STATUS_GROUPS[status]))
    elif status:
        q = q.where(Todo.status == status)
    if assigned_to:
        target_id = uuid.UUID(assigned_to)
        # Only allow querying another user's todos if the caller is an admin
        if target_id != user.id:
            if not await PermissionService.has_app_permission(db, user, "admin.todos"):
                raise HTTPException(403, "Cannot view other users' todos")
        q = q.where(Todo.assigned_to == target_id)
    elif assigned_only:
        # Strict scope: only todos assigned to the caller (used by the
        # workspace counter and the dashboard's My Open Todos preview).
        q = q.where(Todo.assigned_to == user.id)
    elif created_only:
        # Strict scope: only todos the caller created (used by the
        # "Created by me" tab on /todos).
        q = q.where(Todo.created_by == user.id)
    elif mine:
        # Default: todos assigned to OR created by the caller.
        q = q.where((Todo.assigned_to == user.id) | (Todo.created_by == user.id))

    result = await db.execute(q.options(*_LOAD))
    read_scope = await CardReadScope.load(db, user)
    return await _serialize(db, user, list(result.scalars().all()), read_scope)


@router.get("/cards/{card_id}/todos")
async def list_card_todos(
    card_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    card_uuid = uuid.UUID(card_id)
    await require_card_readable(db, user, card_uuid, mode="module")
    q = (
        select(Todo)
        .where(Todo.card_id == card_uuid)
        .options(*_LOAD)
        .order_by(Todo.created_at.desc())
    )
    result = await db.execute(q)
    return await _serialize(db, user, list(result.scalars().all()))


def _actor(user: User) -> TodoActor:
    return TodoActor(user_id=user.id, display_name=user.display_name)


async def _create_todo(
    db: AsyncSession, user: User, body: TodoCreate, card_id: uuid.UUID | None
) -> dict:
    try:
        proposed = body.proposed_changes
        if body.kind == todo_change_request_service.CHANGE_REQUEST:
            if card_id is None:
                raise HTTPException(400, "A change request needs a card")
            # The requester must be able to read the card they ask to change.
            await require_card_readable(db, user, card_id, mode="module")
            card = await db.get(Card, card_id)
            proposed = await todo_change_request_service.build_proposed_changes(
                db, user, card, body.proposed_changes
            )
            await todo_change_request_service.check_assignee(db, card_id, body.assigned_to)
        todo = await todo_service.create_todo(
            db,
            _actor(user),
            description=body.description,
            card_id=card_id,
            assigned_to=body.assigned_to,
            due_date=body.due_date,
            link=body.link,
            recurrence_unit=body.recurrence_unit,
            recurrence_interval=body.recurrence_interval,
            lead_time_days=body.lead_time_days,
            kind=body.kind,
            proposed_changes=proposed,
        )
    except TodoError as e:
        raise HTTPException(e.status_code, e.message) from e

    await db.commit()
    return await _reload(db, user, todo.id)


@router.post("/cards/{card_id}/todos", status_code=201)
async def create_todo(
    card_id: str,
    body: TodoCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return await _create_todo(db, user, body, uuid.UUID(card_id))


@router.post("/todos", status_code=201)
async def create_standalone_todo(
    body: TodoCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create a todo that is not attached to a card — e.g. pointing at an
    ADR, a risk, or an extension page via ``link``. Same shape and rules as
    card todos (assignment notification included), just without a card."""
    return await _create_todo(db, user, body, None)


async def _load_for_write(db: AsyncSession, user: User, todo_id: str) -> Todo:
    """The todo, once the caller may change it: its assignee, its creator or
    an ``admin.todos`` holder."""
    result = await db.execute(select(Todo).where(Todo.id == uuid.UUID(todo_id)))
    todo = result.scalar_one_or_none()
    if not todo:
        raise HTTPException(404, "Todo not found")
    if todo.assigned_to != user.id and todo.created_by != user.id:
        if not await PermissionService.has_app_permission(db, user, "admin.todos"):
            raise HTTPException(403, "Not enough permissions")
    return todo


@router.patch("/todos/{todo_id}")
async def update_todo(
    todo_id: str,
    body: TodoUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    todo = await _load_for_write(db, user, todo_id)
    changes = body.model_dump(exclude_unset=True)
    try:
        if (
            todo_change_request_service.is_change_request(todo)
            and todo.card_id is not None
            and "assigned_to" in changes
        ):
            await todo_change_request_service.check_assignee(
                db, todo.card_id, changes["assigned_to"]
            )
        await todo_service.update_todo(db, _actor(user), todo, changes)
    except TodoError as e:
        raise HTTPException(e.status_code, e.message) from e

    await db.commit()
    return await _reload(db, user, todo.id)


@router.post("/todos/{todo_id}/promote")
async def promote_todo(
    todo_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Manually activate a scheduled recurring todo ("do the review early").

    Short-circuits the wait for the daily promotion loop. Idempotent on
    todos that are already open.
    """
    todo = await _load_for_write(db, user, todo_id)
    try:
        await todo_service.promote_todo(db, _actor(user), todo)
    except TodoError as e:
        raise HTTPException(e.status_code, e.message) from e

    await db.commit()
    return await _reload(db, user, todo.id)


async def _load_for_handling(db: AsyncSession, user: User, todo_id: str) -> Todo:
    """A change request, once the caller may close it: its assignee or an
    ``admin.todos`` holder. The requester may withdraw (delete) their request
    but not decide it."""
    result = await db.execute(select(Todo).where(Todo.id == uuid.UUID(todo_id)))
    todo = result.scalar_one_or_none()
    if not todo:
        raise HTTPException(404, "Todo not found")
    if todo.assigned_to != user.id:
        if not await PermissionService.has_app_permission(db, user, "admin.todos"):
            raise HTTPException(403, "Only the assignee can resolve or reject this request")
    return todo


@router.get("/cards/{card_id}/change-request-handlers")
async def list_change_request_handlers(
    card_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Who a change request on this card can be assigned to: the active users
    with edit rights on it. Least privilege: id and display name only."""
    await require_card_readable(db, user, card_id, mode="module")
    return [
        {"id": str(u.id), "display_name": u.display_name}
        for u in await todo_change_request_service.handlers(db, card_id)
    ]


@router.post("/todos/{todo_id}/resolve")
async def resolve_change_request(
    todo_id: str,
    body: ChangeRequestClose,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Apply a change request's proposed values to its card and close it.

    Needs the right to handle the request and the right to edit the card —
    the values are written by the resolver, through the card editor's own
    write path."""
    todo = await _load_for_handling(db, user, todo_id)
    if not todo_change_request_service.is_change_request(todo) or todo.card_id is None:
        raise HTTPException(400, "Only a change request can be resolved")
    if not await PermissionService.check_permission(
        db, user, "inventory.edit", todo.card_id, "card.edit"
    ):
        raise HTTPException(403, "You need edit rights on the card to apply this request")
    card = await db.get(Card, todo.card_id)
    try:
        await todo_change_request_service.resolve(db, user, todo, card, body.note)
    except TodoError as e:
        raise HTTPException(e.status_code, e.message) from e

    await db.commit()
    return await _reload(db, user, todo.id)


@router.post("/todos/{todo_id}/reject")
async def reject_change_request(
    todo_id: str,
    body: ChangeRequestClose,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Close a change request without changing the card. ``note`` (the
    reason) is required."""
    todo = await _load_for_handling(db, user, todo_id)
    try:
        await todo_change_request_service.reject(db, user, todo, body.note)
    except TodoError as e:
        raise HTTPException(e.status_code, e.message) from e

    await db.commit()
    return await _reload(db, user, todo.id)


@router.delete("/todos/{todo_id}", status_code=204)
async def delete_todo(
    todo_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    todo = await _load_for_write(db, user, todo_id)
    await todo_service.delete_todo(db, _actor(user), todo)
    await db.commit()
