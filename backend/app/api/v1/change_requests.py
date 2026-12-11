"""Change requests: tickets asking for a card's fields to change.

The rules live in ``app/services/change_request_service.py``; these routes
load, check card visibility and shape the response.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.database import get_db
from app.models.card import Card
from app.models.card_type import CardType
from app.models.change_request import ChangeRequest
from app.models.user import User
from app.schemas.change_request import (
    ChangeRequestClose,
    ChangeRequestCreate,
    ChangeRequestUpdate,
)
from app.services import change_request_service as service
from app.services.card_read_scope import CardReadScope, require_card_readable
from app.services.change_request_service import ChangeRequestError
from app.services.cost_field_filter import cost_field_keys_from_card_schema
from app.services.permission_service import PermissionService

router = APIRouter(tags=["change-requests"])

_LOAD = (
    selectinload(ChangeRequest.card),
    selectinload(ChangeRequest.requester),
    selectinload(ChangeRequest.assignee),
    selectinload(ChangeRequest.resolver),
)

#: ``?status=`` values that stand for a set of statuses.
_STATUS_GROUPS = {"active": service.ACTIVE_STATUSES, "closed": service.CLOSED_STATUSES}

Scope = Literal["mine", "assigned", "requested", "all"]


def _name(user: User | None) -> str | None:
    return user.display_name if user else None


def _to_dict(cr: ChangeRequest, *, cost_hidden: bool) -> dict:
    """A request as the caller sees it. ``cost_hidden`` blanks the values of a
    request naming a cost field the caller may not see."""
    changes = cr.proposed_changes or {}
    if cost_hidden:
        changes = {key: {"old": None, "new": None, "redacted": True} for key in changes}
    return {
        "id": str(cr.id),
        "card_id": str(cr.card_id),
        "card_name": cr.card.name if cr.card else None,
        "card_type": cr.card.type if cr.card else None,
        "reason": cr.reason,
        "status": cr.status,
        "proposed_changes": changes,
        "requested_by": str(cr.requested_by) if cr.requested_by else None,
        "requester_name": _name(cr.requester),
        "assigned_to": str(cr.assigned_to) if cr.assigned_to else None,
        "assignee_name": _name(cr.assignee),
        "due_date": str(cr.due_date) if cr.due_date else None,
        "resolution_note": cr.resolution_note,
        "resolved_by": str(cr.resolved_by) if cr.resolved_by else None,
        "resolver_name": _name(cr.resolver),
        "resolved_at": cr.resolved_at.isoformat() if cr.resolved_at else None,
        "created_at": cr.created_at.isoformat() if cr.created_at else None,
        "updated_at": cr.updated_at.isoformat() if cr.updated_at else None,
    }


async def _cost_hidden_ids(
    db: AsyncSession, user: User, rows: list[ChangeRequest]
) -> set[uuid.UUID]:
    """The requests naming a cost field ``user`` may not see on that card: one
    schema query for the types involved, then one cost check per card."""
    rows = [r for r in rows if r.card is not None]
    if not rows:
        return set()
    types = {r.card.type for r in rows}
    result = await db.execute(
        select(CardType.key, CardType.fields_schema).where(CardType.key.in_(types))
    )
    cost_keys = {key: cost_field_keys_from_card_schema(schema) for key, schema in result.all()}
    hidden: set[uuid.UUID] = set()
    allowed: dict[uuid.UUID, bool] = {}
    for r in rows:
        if not cost_keys.get(r.card.type, frozenset()) & set(r.proposed_changes or {}):
            continue
        if r.card_id not in allowed:
            allowed[r.card_id] = await PermissionService.can_view_costs(db, user, r.card_id)
        if not allowed[r.card_id]:
            hidden.add(r.id)
    return hidden


async def _serialize(db: AsyncSession, user: User, rows: list[ChangeRequest]) -> list[dict]:
    hidden = await _cost_hidden_ids(db, user, rows)
    return [_to_dict(r, cost_hidden=r.id in hidden) for r in rows]


async def _reload(db: AsyncSession, user: User, cr_id: uuid.UUID) -> dict:
    result = await db.execute(
        select(ChangeRequest)
        .where(ChangeRequest.id == cr_id)
        .options(*_LOAD)
        # The first, option-less SELECT left the instance in the identity map
        # with its noload relationships set to None; refresh them.
        .execution_options(populate_existing=True)
    )
    return (await _serialize(db, user, [result.scalar_one()]))[0]


async def _load(db: AsyncSession, user: User, cr_id: uuid.UUID) -> ChangeRequest:
    """The request, once the caller can read its card — the same rule as the
    card's own list. 404 otherwise, so the answer never confirms a request on
    a card they cannot read. Who may change it is the service's check."""
    cr = await db.get(ChangeRequest, cr_id)
    if cr is None:
        raise HTTPException(404, "Change request not found")
    await require_card_readable(db, user, cr.card_id, mode="module")
    return cr


def _http(e: ChangeRequestError) -> HTTPException:
    return HTTPException(e.status_code, e.message)


@router.get("/change-requests")
async def list_change_requests(
    scope: Scope = Query("mine"),
    status: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """``mine``: assigned to or requested by the caller; ``assigned`` /
    ``requested``: one of the two; ``all``: every request, for a
    ``change_requests.manage`` holder. ``status`` is one status or a group:
    ``active`` or ``closed``. Requests on cards the caller cannot read are
    left out."""
    q = select(ChangeRequest).join(Card, Card.id == ChangeRequest.card_id)
    if scope == "all":
        if not await service.can_manage(db, user):
            raise HTTPException(403, "Not enough permissions")
    elif scope == "assigned":
        q = q.where(ChangeRequest.assigned_to == user.id)
    elif scope == "requested":
        q = q.where(ChangeRequest.requested_by == user.id)
    else:
        q = q.where(
            (ChangeRequest.assigned_to == user.id) | (ChangeRequest.requested_by == user.id)
        )
    if status in _STATUS_GROUPS:
        q = q.where(ChangeRequest.status.in_(_STATUS_GROUPS[status]))
    elif status:
        q = q.where(ChangeRequest.status == status)
    read_scope = await CardReadScope.load(db, user)
    q = q.where(*read_scope.where(Card, mode="module"))
    result = await db.execute(q.options(*_LOAD).order_by(ChangeRequest.created_at.desc()))
    return await _serialize(db, user, list(result.scalars().all()))


@router.get("/change-requests/assignees")
async def list_assignees(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Who a change request can be assigned to. Least privilege: id and
    display name only."""
    return [{"id": str(u.id), "display_name": u.display_name} for u in await service.assignees(db)]


@router.get("/change-requests/{cr_id}")
async def get_change_request(
    cr_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cr = await _load(db, user, cr_id)
    return await _reload(db, user, cr.id)


@router.get("/cards/{card_id}/change-requests")
async def list_card_change_requests(
    card_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Every request on one card, for anyone who can read the card."""
    await require_card_readable(db, user, card_id, mode="module")
    result = await db.execute(
        select(ChangeRequest)
        .where(ChangeRequest.card_id == card_id)
        .options(*_LOAD)
        .order_by(ChangeRequest.created_at.desc())
    )
    return await _serialize(db, user, list(result.scalars().all()))


@router.post("/cards/{card_id}/change-requests", status_code=201)
async def create_change_request(
    card_id: uuid.UUID,
    body: ChangeRequestCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Raise a request. The requester needs only to be able to read the card."""
    await require_card_readable(db, user, card_id, mode="module")
    card = await db.get(Card, card_id)
    try:
        cr = await service.create(
            db,
            user,
            card,
            reason=body.reason,
            proposed_changes=body.proposed_changes,
            assigned_to=body.assigned_to,
            due_date=body.due_date,
        )
    except ChangeRequestError as e:
        raise _http(e) from e
    await db.commit()
    return await _reload(db, user, cr.id)


@router.patch("/change-requests/{cr_id}")
async def update_change_request(
    cr_id: uuid.UUID,
    body: ChangeRequestUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cr = await _load(db, user, cr_id)
    try:
        await service.update(db, user, cr, body.model_dump(exclude_unset=True))
    except ChangeRequestError as e:
        raise _http(e) from e
    await db.commit()
    return await _reload(db, user, cr.id)


@router.post("/change-requests/{cr_id}/resolve")
async def resolve_change_request(
    cr_id: uuid.UUID,
    body: ChangeRequestClose,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Apply the proposed values to the card and close the request."""
    cr = await _load(db, user, cr_id)
    card = await db.get(Card, cr.card_id)
    try:
        await service.resolve(db, user, cr, card, body.note)
    except ChangeRequestError as e:
        raise _http(e) from e
    await db.commit()
    return await _reload(db, user, cr.id)


@router.post("/change-requests/{cr_id}/reject")
async def reject_change_request(
    cr_id: uuid.UUID,
    body: ChangeRequestClose,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Close the request without changing the card; ``note`` is required."""
    cr = await _load(db, user, cr_id)
    try:
        await service.reject(db, user, cr, body.note)
    except ChangeRequestError as e:
        raise _http(e) from e
    await db.commit()
    return await _reload(db, user, cr.id)


@router.delete("/change-requests/{cr_id}", status_code=204)
async def delete_change_request(
    cr_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cr = await _load(db, user, cr_id)
    try:
        await service.delete(db, user, cr)
    except ChangeRequestError as e:
        raise _http(e) from e
    await db.commit()
