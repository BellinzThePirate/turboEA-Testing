"""Change requests: tickets asking for a card's fields or lifecycle dates to
change, on their own table and routes.

Create (validated by a dry run, current values snapshotted), the open →
in progress → resolved / rejected workflow, resolving applying the values
through the card write path, who may do what, and the read shaping (scopes,
status groups, hidden cards, cost values hidden from a reader without cost
access).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.permissions import MEMBER_PERMISSIONS, VIEWER_PERMISSIONS
from app.models.card_type import CardType
from app.models.change_request import ChangeRequest
from app.models.event import Event
from app.models.notification import Notification
from app.models.stakeholder import Stakeholder
from app.models.todo import Todo
from app.services.permission_service import PermissionService
from tests.conftest import (
    auth_headers,
    create_card,
    create_card_type,
    create_role,
    create_stakeholder_role_def,
    create_user,
)

API = "/api/v1"

FIELDS = [
    {
        "section": "General",
        "fields": [
            {
                "key": "riskLevel",
                "label": "Risk Level",
                "type": "single_select",
                "options": [{"key": "low", "label": "Low"}, {"key": "high", "label": "High"}],
            },
            {"key": "website", "label": "Website", "type": "url"},
            {"key": "costTotalAnnual", "label": "Annual Cost", "type": "cost"},
            {"key": "score", "label": "Score", "type": "number", "readonly": True},
            {
                "key": "timeModel",
                "label": "TIME Model",
                "type": "single_select",
                "options": [{"key": "invest", "label": "Invest"}],
                "noChangeRequests": True,
            },
        ],
    }
]


@pytest.fixture
async def env(db):
    await create_role(db, key="admin", label="Admin", permissions={"*": True})
    await create_role(db, key="member", label="Member", permissions=MEMBER_PERMISSIONS)
    await create_role(db, key="viewer", label="Viewer", permissions=VIEWER_PERMISSIONS)
    await create_card_type(db, key="Application", label="Application", fields_schema=FIELDS)
    admin = await create_user(db, email="admin@test.com", role="admin")
    member = await create_user(db, email="member@test.com", role="member")
    viewer = await create_user(db, email="viewer@test.com", role="viewer")
    card = await create_card(
        db,
        card_type="Application",
        name="Billing",
        user_id=admin.id,
        attributes={"riskLevel": "low", "costTotalAnnual": 1000},
        lifecycle={"active": "2024-01-01"},
    )
    return {"admin": admin, "member": member, "viewer": viewer, "card": card}


async def _request(client, user, card, changes, **extra):
    return await client.post(
        f"{API}/cards/{card.id}/change-requests",
        json={
            "reason": extra.pop("reason", "Risk was reassessed"),
            "proposed_changes": changes,
            **extra,
        },
        headers=auth_headers(user),
    )


async def _raised(client, env, *, changes=None) -> str:
    resp = await _request(
        client,
        env["member"],
        env["card"],
        changes or {"riskLevel": "high"},
        assigned_to=str(env["admin"].id),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _post(client, user, cr_id: str, action: str, **body):
    return await client.post(
        f"{API}/change-requests/{cr_id}/{action}", json=body, headers=auth_headers(user)
    )


async def _patch(client, user, cr_id: str, **body):
    return await client.patch(
        f"{API}/change-requests/{cr_id}", json=body, headers=auth_headers(user)
    )


async def _stored_attributes(db, card) -> dict:
    await db.refresh(card)
    return dict(card.attributes or {})


async def _rows(db) -> list[ChangeRequest]:
    return list((await db.execute(select(ChangeRequest))).scalars().all())


async def _reassign_in_db(db, cr_id: str, user) -> None:
    """Point a request at ``user`` behind the API's back, as if their rights
    had changed after they were assigned."""
    cr = await db.get(ChangeRequest, uuid.UUID(cr_id))
    cr.assigned_to = user.id
    await db.flush()


async def _hide_application_from(db, role: str) -> None:
    card_type = (
        await db.execute(select(CardType).where(CardType.key == "Application"))
    ).scalar_one()
    card_type.role_permissions = {role: {"inventory.view": False}}
    await db.flush()
    PermissionService.invalidate_type_permission_cache()


class TestCreate:
    async def test_records_the_current_and_proposed_value(self, client, db, env):
        resp = await _request(
            client,
            env["member"],
            env["card"],
            {"riskLevel": "high"},
            assigned_to=str(env["admin"].id),
            due_date="2027-01-31",
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["status"] == "open"
        assert data["reason"] == "Risk was reassessed"
        assert data["proposed_changes"] == {"riskLevel": {"old": "low", "new": "high"}}
        assert data["requested_by"] == str(env["member"].id)
        assert data["requester_name"] == env["member"].display_name
        assert data["assignee_name"] == env["admin"].display_name
        assert data["card_name"] == "Billing"
        assert data["due_date"] == "2027-01-31"
        # Raising a request does not touch the card, and makes no to-do.
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"
        assert (await db.execute(select(Todo))).scalars().all() == []

    async def test_the_assignee_is_notified(self, client, db, env):
        cr_id = await _raised(client, env)
        notes = (
            (
                await db.execute(
                    select(Notification).where(
                        Notification.user_id == env["admin"].id,
                        Notification.type == "change_request_assigned",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(notes) == 1
        assert notes[0].link == f"/change-requests?id={cr_id}"

    async def test_a_value_the_card_would_refuse_is_refused_and_nothing_written(
        self, client, db, env
    ):
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "extreme"})
        assert resp.status_code == 422
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"
        assert await _rows(db) == []

    async def test_a_bad_url_is_refused(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"website": "not a url"})
        assert resp.status_code == 422

    async def test_an_unknown_field_is_refused(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"nope": "x"})
        assert resp.status_code == 400
        assert "Unknown field" in resp.json()["detail"]

    async def test_a_read_only_field_is_refused(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"score": 3})
        assert resp.status_code == 400

    async def test_values_the_card_already_holds_are_refused(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "low"})
        assert resp.status_code == 400

    async def test_unchanged_fields_are_left_out(self, client, db, env):
        resp = await _request(
            client, env["member"], env["card"], {"riskLevel": "low", "website": "https://a.io"}
        )
        assert resp.status_code == 201
        assert set(resp.json()["proposed_changes"]) == {"website"}

    async def test_no_fields_is_refused(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {})
        assert resp.status_code == 400

    async def test_a_blank_reason_is_refused(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "high"}, reason=" ")
        assert resp.status_code == 400
        assert await _rows(db) == []

    async def test_a_cost_field_needs_cost_access(self, client, db, env):
        resp = await _request(client, env["viewer"], env["card"], {"costTotalAnnual": 5})
        assert resp.status_code == 403

    async def test_an_unknown_card_is_404(self, client, db, env):
        resp = await client.post(
            f"{API}/cards/{uuid.uuid4()}/change-requests",
            json={"reason": "x", "proposed_changes": {"riskLevel": "high"}},
            headers=auth_headers(env["member"]),
        )
        assert resp.status_code == 404

    async def test_a_card_the_caller_cannot_read_is_404(self, client, db, env):
        await _hide_application_from(db, "viewer")
        resp = await _request(client, env["viewer"], env["card"], {"riskLevel": "high"})
        assert resp.status_code == 404

    async def test_an_archived_card_is_refused(self, client, db, env):
        env["card"].status = "ARCHIVED"
        await db.flush()
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "high"})
        assert resp.status_code == 400

    async def test_a_to_do_cannot_carry_a_change_request(self, client, db, env):
        # The to-do API is back to tasks only: the old fields are ignored.
        resp = await client.post(
            f"{API}/cards/{env['card'].id}/todos",
            json={"description": "x", "kind": "change_request"},
            headers=auth_headers(env["member"]),
        )
        assert resp.status_code == 201
        assert "kind" not in resp.json()
        assert await _rows(db) == []


class TestAssignees:
    """A request can only be assigned to someone who manages change requests
    and can edit the inventory."""

    async def _assignees(self, client, env, user="member") -> list[dict]:
        resp = await client.get(f"{API}/change-requests/assignees", headers=auth_headers(env[user]))
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def test_lists_the_admins_and_nothing_more(self, client, db, env):
        assignees = await self._assignees(client, env, user="viewer")
        assert [a["id"] for a in assignees] == [str(env["admin"].id)]
        assert all(set(a) == {"id", "display_name"} for a in assignees)

    async def test_an_inactive_user_is_not_listed(self, client, db, env):
        env["admin"].is_active = False
        await db.flush()
        assert await self._assignees(client, env) == []

    async def test_a_role_granted_the_permission_is_listed(self, client, db, env):
        await create_role(
            db,
            key="steward",
            label="Steward",
            permissions={**MEMBER_PERMISSIONS, "change_requests.manage": True},
        )
        steward = await create_user(db, email="steward@test.com", role="steward")
        ids = {a["id"] for a in await self._assignees(client, env)}
        assert ids == {str(env["admin"].id), str(steward.id)}

    async def test_the_permission_without_edit_rights_is_not_enough(self, client, db, env):
        await create_role(
            db,
            key="clerk",
            label="Clerk",
            permissions={**VIEWER_PERMISSIONS, "change_requests.manage": True},
        )
        clerk = await create_user(db, email="clerk@test.com", role="clerk")
        assert str(clerk.id) not in {a["id"] for a in await self._assignees(client, env)}

    async def test_a_stakeholder_with_edit_rights_is_not_listed(self, client, db, env):
        await create_stakeholder_role_def(db, key="owner", permissions={"card.edit": True})
        db.add(Stakeholder(card_id=env["card"].id, user_id=env["viewer"].id, role="owner"))
        await db.flush()
        assert str(env["viewer"].id) not in {a["id"] for a in await self._assignees(client, env)}

    async def test_a_non_manager_assignee_is_refused(self, client, db, env):
        # Edit rights on the card are not enough.
        resp = await _request(
            client,
            env["member"],
            env["card"],
            {"riskLevel": "high"},
            assigned_to=str(env["member"].id),
        )
        assert resp.status_code == 400
        assert "manages change requests" in resp.json()["detail"]
        assert await _rows(db) == []

    async def test_an_unassigned_request_is_allowed(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "high"})
        assert resp.status_code == 201
        assert resp.json()["assigned_to"] is None

    async def test_reassigning_checks_the_new_assignee(self, client, db, env):
        cr_id = await _raised(client, env)
        refused = await _patch(client, env["admin"], cr_id, assigned_to=str(env["member"].id))
        assert refused.status_code == 400
        admin2 = await create_user(db, email="admin2@test.com", role="admin")
        moved = await _patch(client, env["admin"], cr_id, assigned_to=str(admin2.id))
        assert moved.status_code == 200
        assert moved.json()["assigned_to"] == str(admin2.id)
        notes = (
            (
                await db.execute(
                    select(Notification).where(
                        Notification.user_id == admin2.id,
                        Notification.type == "change_request_assigned",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(notes) == 1
        cleared = await _patch(client, env["admin"], cr_id, assigned_to=None)
        assert cleared.status_code == 200
        assert cleared.json()["assigned_to"] is None


class TestUpdate:
    async def test_the_assignee_starts_work(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _patch(client, env["admin"], cr_id, status="in_progress")
        assert resp.status_code == 200
        assert resp.json()["status"] == "in_progress"

    async def test_closing_by_patch_is_refused(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _patch(client, env["admin"], cr_id, status="resolved")
        assert resp.status_code == 422

    async def test_a_closed_request_stays_closed(self, client, db, env):
        cr_id = await _raised(client, env)
        await _post(client, env["admin"], cr_id, "reject", note="No")
        resp = await _patch(client, env["admin"], cr_id, status="open")
        assert resp.status_code == 409

    async def test_the_requester_rewords_the_reason(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _patch(client, env["member"], cr_id, reason="  New reason  ")
        assert resp.status_code == 200
        assert resp.json()["reason"] == "New reason"

    async def test_only_the_requester_rewords_the_reason(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _patch(client, env["admin"], cr_id, reason="Mine now")
        assert resp.status_code == 403

    async def test_a_blank_reason_is_refused(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _patch(client, env["member"], cr_id, reason=" ")
        assert resp.status_code == 400

    async def test_a_bystander_cannot_change_it(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _patch(client, env["viewer"], cr_id, status="in_progress")
        assert resp.status_code == 403

    async def test_the_due_date_moves(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _patch(client, env["admin"], cr_id, due_date="2027-03-01")
        assert resp.json()["due_date"] == "2027-03-01"


class TestResolve:
    async def test_applies_the_values_and_closes_the_request(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _post(client, env["admin"], cr_id, "resolve", note="Done, thanks")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["status"] == "resolved"
        assert data["resolution_note"] == "Done, thanks"
        assert data["resolved_by"] == str(env["admin"].id)
        assert data["resolver_name"] == env["admin"].display_name
        assert data["resolved_at"]
        attrs = await _stored_attributes(db, env["card"])
        assert attrs["riskLevel"] == "high"
        # Untouched fields keep their values.
        assert attrs["costTotalAnnual"] == 1000

    async def test_the_card_history_names_the_request(self, client, db, env):
        cr_id = await _raised(client, env)
        await _post(client, env["admin"], cr_id, "resolve")
        events = (
            (
                await db.execute(
                    select(Event).where(
                        Event.card_id == env["card"].id, Event.event_type == "card.updated"
                    )
                )
            )
            .scalars()
            .all()
        )
        assert [e.data.get("change_request_id") for e in events] == [cr_id]
        assert events[0].user_id == env["admin"].id
        types = set(
            (await db.execute(select(Event.event_type).where(Event.card_id == env["card"].id)))
            .scalars()
            .all()
        )
        assert {"change_request.created", "change_request.resolved"} <= types

    async def test_the_requester_is_told(self, client, db, env):
        cr_id = await _raised(client, env)
        await _post(client, env["admin"], cr_id, "resolve")
        notes = (
            (
                await db.execute(
                    select(Notification).where(
                        Notification.user_id == env["member"].id,
                        Notification.type == "change_request_closed",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(notes) == 1
        assert notes[0].data["status"] == "resolved"

    async def test_the_requester_cannot_decide_their_own_request(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _post(client, env["member"], cr_id, "resolve")
        assert resp.status_code == 403
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"

    async def test_an_assignee_without_edit_rights_cannot_apply(self, client, db, env):
        # Only a manager with edit rights is assignable, but rights can change.
        cr_id = await _raised(client, env)
        await _reassign_in_db(db, cr_id, env["viewer"])
        resp = await _post(client, env["viewer"], cr_id, "resolve")
        assert resp.status_code == 403
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"
        cr = await db.get(ChangeRequest, uuid.UUID(cr_id))
        await db.refresh(cr)
        assert cr.status == "open"

    async def test_a_manager_resolves_a_request_assigned_to_someone_else(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "high"})
        resolved = await _post(client, env["admin"], resp.json()["id"], "resolve")
        assert resolved.status_code == 200

    async def test_resolving_twice_is_409(self, client, db, env):
        cr_id = await _raised(client, env)
        assert (await _post(client, env["admin"], cr_id, "resolve")).status_code == 200
        assert (await _post(client, env["admin"], cr_id, "resolve")).status_code == 409

    async def test_an_in_progress_request_resolves(self, client, db, env):
        cr_id = await _raised(client, env)
        await _patch(client, env["admin"], cr_id, status="in_progress")
        assert (await _post(client, env["admin"], cr_id, "resolve")).status_code == 200

    async def test_a_value_no_longer_valid_is_refused_and_the_request_stays_open(
        self, client, db, env
    ):
        cr_id = await _raised(client, env)
        # The option was removed from the type after the request was raised.
        cr = await db.get(ChangeRequest, uuid.UUID(cr_id))
        cr.proposed_changes = {"riskLevel": {"old": "low", "new": "gone"}}
        await db.flush()
        resp = await _post(client, env["admin"], cr_id, "resolve")
        assert resp.status_code == 422
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"

    async def test_an_archived_card_is_not_changed(self, client, db, env):
        cr_id = await _raised(client, env)
        env["card"].status = "ARCHIVED"
        await db.flush()
        assert (await _post(client, env["admin"], cr_id, "resolve")).status_code == 400

    async def test_an_unknown_request_is_404(self, client, db, env):
        assert (await _post(client, env["admin"], str(uuid.uuid4()), "resolve")).status_code == 404


class TestReject:
    async def test_needs_a_reason(self, client, db, env):
        cr_id = await _raised(client, env)
        assert (await _post(client, env["admin"], cr_id, "reject", note="  ")).status_code == 400

    async def test_closes_without_touching_the_card(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await _post(client, env["admin"], cr_id, "reject", note="Risk is still low")
        assert resp.status_code == 200
        assert resp.json()["status"] == "rejected"
        assert resp.json()["resolution_note"] == "Risk is still low"
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"

    async def test_only_the_assignee_or_a_manager(self, client, db, env):
        cr_id = await _raised(client, env)
        assert (await _post(client, env["viewer"], cr_id, "reject", note="No")).status_code == 403


class TestDelete:
    async def test_the_requester_withdraws_an_active_request(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await client.delete(
            f"{API}/change-requests/{cr_id}", headers=auth_headers(env["member"])
        )
        assert resp.status_code == 204
        assert await _rows(db) == []

    async def test_a_closed_request_is_not_withdrawn(self, client, db, env):
        cr_id = await _raised(client, env)
        await _post(client, env["admin"], cr_id, "reject", note="No")
        resp = await client.delete(
            f"{API}/change-requests/{cr_id}", headers=auth_headers(env["member"])
        )
        assert resp.status_code == 409

    async def test_the_assignee_cannot_delete_it_without_the_permission(self, client, db, env):
        cr_id = await _raised(client, env)
        await _reassign_in_db(db, cr_id, env["viewer"])
        resp = await client.delete(
            f"{API}/change-requests/{cr_id}", headers=auth_headers(env["viewer"])
        )
        assert resp.status_code == 403

    async def test_a_manager_deletes_any(self, client, db, env):
        cr_id = await _raised(client, env)
        await _post(client, env["admin"], cr_id, "reject", note="No")
        resp = await client.delete(
            f"{API}/change-requests/{cr_id}", headers=auth_headers(env["admin"])
        )
        assert resp.status_code == 204

    async def test_deleting_the_card_deletes_its_requests(self, client, db, env):
        await _raised(client, env)
        await db.delete(env["card"])
        await db.flush()
        db.expire_all()
        assert await _rows(db) == []


class TestReads:
    async def _list(self, client, user, **params) -> list[dict]:
        resp = await client.get(f"{API}/change-requests", params=params, headers=auth_headers(user))
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def test_scopes(self, client, db, env):
        cr_id = await _raised(client, env)
        assert [r["id"] for r in await self._list(client, env["member"])] == [cr_id]
        assert await self._list(client, env["member"], scope="assigned") == []
        assert [r["id"] for r in await self._list(client, env["member"], scope="requested")] == [
            cr_id
        ]
        assert [r["id"] for r in await self._list(client, env["admin"], scope="assigned")] == [
            cr_id
        ]
        assert await self._list(client, env["viewer"]) == []

    async def test_all_needs_the_permission(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await client.get(
            f"{API}/change-requests?scope=all", headers=auth_headers(env["member"])
        )
        assert resp.status_code == 403
        assert [r["id"] for r in await self._list(client, env["admin"], scope="all")] == [cr_id]

    async def test_an_unknown_scope_is_422(self, client, db, env):
        resp = await client.get(
            f"{API}/change-requests?scope=everyone", headers=auth_headers(env["admin"])
        )
        assert resp.status_code == 422

    async def test_status_groups(self, client, db, env):
        started = await _raised(client, env)
        await _patch(client, env["admin"], started, status="in_progress")
        closed = await _raised(client, env, changes={"website": "https://b.io"})
        await _post(client, env["admin"], closed, "reject", note="No")
        active = await self._list(client, env["admin"], scope="assigned", status="active")
        assert [r["id"] for r in active] == [started]
        done = await self._list(client, env["admin"], scope="assigned", status="closed")
        assert [r["id"] for r in done] == [closed]
        exact = await self._list(client, env["admin"], scope="assigned", status="rejected")
        assert [r["id"] for r in exact] == [closed]

    async def test_a_request_on_a_hidden_card_is_left_out(self, client, db, env):
        cr_id = await _raised(client, env)
        await _reassign_in_db(db, cr_id, env["viewer"])
        await _hide_application_from(db, "viewer")
        assert await self._list(client, env["viewer"]) == []
        resp = await client.get(
            f"{API}/change-requests/{cr_id}", headers=auth_headers(env["viewer"])
        )
        assert resp.status_code == 404
        on_card = await client.get(
            f"{API}/cards/{env['card'].id}/change-requests", headers=auth_headers(env["viewer"])
        )
        assert on_card.status_code == 404

    async def test_one_request_reads_for_anyone_who_reads_the_card(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await client.get(
            f"{API}/change-requests/{cr_id}", headers=auth_headers(env["viewer"])
        )
        assert resp.status_code == 200
        assert resp.json()["id"] == cr_id
        missing = await client.get(
            f"{API}/change-requests/{uuid.uuid4()}", headers=auth_headers(env["viewer"])
        )
        assert missing.status_code == 404

    async def test_the_card_lists_its_requests(self, client, db, env):
        cr_id = await _raised(client, env)
        resp = await client.get(
            f"{API}/cards/{env['card'].id}/change-requests", headers=auth_headers(env["viewer"])
        )
        assert [r["id"] for r in resp.json()] == [cr_id]

    async def test_the_badge_counts_active_requests_assigned_to_me(self, client, db, env):
        cr_id = await _raised(client, env)
        await _patch(client, env["admin"], cr_id, status="in_progress")
        await _raised(client, env, changes={"website": "https://b.io"})
        resp = await client.get(
            f"{API}/notifications/badge-counts", headers=auth_headers(env["admin"])
        )
        assert resp.json()["open_change_requests"] == 2
        assert resp.json()["open_todos"] == 0

    async def test_cost_values_are_hidden_from_a_reader_without_cost_access(self, client, db, env):
        resp = await _request(client, env["admin"], env["card"], {"costTotalAnnual": 500})
        assert resp.status_code == 201
        assert resp.json()["proposed_changes"]["costTotalAnnual"]["new"] == 500
        listed = await client.get(
            f"{API}/cards/{env['card'].id}/change-requests", headers=auth_headers(env["viewer"])
        )
        assert listed.json()[0]["proposed_changes"] == {
            "costTotalAnnual": {"old": None, "new": None, "redacted": True}
        }

    async def test_the_request_card_survives_the_dry_run(self, client, db, env):
        """The validation dry run is rolled back: the card row keeps its
        stored values, not the proposed ones."""
        await _raised(client, env)
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"


class TestLifecycleAndLockedFields:
    async def test_a_lifecycle_date_is_requested_and_applied(self, client, db, env):
        resp = await _request(
            client,
            env["member"],
            env["card"],
            {"lifecycle.phaseOut": "2027-06-30", "lifecycle.active": "2024-03-01"},
            assigned_to=str(env["admin"].id),
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["proposed_changes"] == {
            "lifecycle.phaseOut": {"old": None, "new": "2027-06-30"},
            "lifecycle.active": {"old": "2024-01-01", "new": "2024-03-01"},
        }
        await db.refresh(env["card"])
        assert env["card"].lifecycle == {"active": "2024-01-01"}

        resolved = await _post(client, env["admin"], resp.json()["id"], "resolve")
        assert resolved.status_code == 200, resolved.text
        await db.refresh(env["card"])
        assert env["card"].lifecycle == {"active": "2024-03-01", "phaseOut": "2027-06-30"}
        # Attributes the request did not name are untouched.
        assert env["card"].attributes["riskLevel"] == "low"

    async def test_a_lifecycle_date_can_be_cleared(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"lifecycle.active": ""})
        assert resp.status_code == 201, resp.text
        assert resp.json()["proposed_changes"] == {
            "lifecycle.active": {"old": "2024-01-01", "new": None}
        }

    async def test_fields_and_dates_in_one_request(self, client, db, env):
        cr_id = await _raised(
            client, env, changes={"riskLevel": "high", "lifecycle.plan": "2023-01-01"}
        )
        assert (await _post(client, env["admin"], cr_id, "resolve")).status_code == 200
        await db.refresh(env["card"])
        assert env["card"].attributes["riskLevel"] == "high"
        assert env["card"].lifecycle["plan"] == "2023-01-01"

    async def test_a_malformed_date_is_refused(self, client, db, env):
        for bad in ("30/06/2027", "2027-13-01", 20270630, "2027-6-3"):
            resp = await _request(client, env["member"], env["card"], {"lifecycle.plan": bad})
            assert resp.status_code == 400, bad
            assert "YYYY-MM-DD" in resp.json()["detail"]

    async def test_an_unknown_phase_is_refused(self, client, db, env):
        resp = await _request(
            client, env["member"], env["card"], {"lifecycle.sunset": "2027-01-01"}
        )
        assert resp.status_code == 400
        assert "lifecycle phase" in resp.json()["detail"]

    async def test_an_unchanged_date_is_a_no_op(self, client, db, env):
        resp = await _request(
            client, env["member"], env["card"], {"lifecycle.active": "2024-01-01"}
        )
        assert resp.status_code == 400

    async def test_a_field_marked_no_change_requests_is_refused(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"timeModel": "invest"})
        assert resp.status_code == 400
        assert "cannot be changed through a change request" in resp.json()["detail"]
        assert await _rows(db) == []

    async def test_a_field_locked_after_raising_is_not_written(self, client, db, env):
        cr_id = await _raised(client, env)
        card_type = (
            await db.execute(select(CardType).where(CardType.key == "Application"))
        ).scalar_one()
        schema = [dict(section) for section in card_type.fields_schema]
        schema[0]["fields"] = [
            {**f, "noChangeRequests": True} if f["key"] == "riskLevel" else f
            for f in schema[0]["fields"]
        ]
        card_type.fields_schema = schema
        await db.flush()
        assert (await _post(client, env["admin"], cr_id, "resolve")).status_code == 400
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"
