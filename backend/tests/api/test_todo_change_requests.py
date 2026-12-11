"""Change requests: todos that ask for a card's fields to change.

Create (validated by a dry run, current values snapshotted), the open →
in progress → resolved / rejected workflow, resolving applying the values
through the card write path, and the read shaping (status groups, cost
values hidden from a reader without cost access).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.permissions import MEMBER_PERMISSIONS, VIEWER_PERMISSIONS
from app.models.card import Card
from app.models.card_type import CardType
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
        f"/api/v1/cards/{card.id}/todos",
        json={
            "description": extra.pop("description", "Risk was reassessed"),
            "kind": "change_request",
            "proposed_changes": changes,
            **extra,
        },
        headers=auth_headers(user),
    )


async def _stored_attributes(db, card) -> dict:
    await db.refresh(card)
    return dict(card.attributes or {})


class TestCreate:
    async def test_records_the_current_and_proposed_value(self, client, db, env):
        resp = await _request(
            client,
            env["member"],
            env["card"],
            {"riskLevel": "high"},
            assigned_to=str(env["admin"].id),
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["kind"] == "change_request"
        assert data["status"] == "open"
        assert data["description"] == "Risk was reassessed"
        assert data["proposed_changes"] == {"riskLevel": {"old": "low", "new": "high"}}
        # Raising a request does not touch the card.
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"

    async def test_a_value_the_card_would_refuse_is_refused_and_nothing_written(
        self, client, db, env
    ):
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "extreme"})
        assert resp.status_code == 422
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"
        assert (await db.execute(select(Todo))).scalars().all() == []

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

    async def test_a_cost_field_needs_cost_access(self, client, db, env):
        resp = await _request(client, env["viewer"], env["card"], {"costTotalAnnual": 5})
        assert resp.status_code == 403

    async def test_needs_a_card(self, client, db, env):
        resp = await client.post(
            "/api/v1/todos",
            json={
                "description": "x",
                "kind": "change_request",
                "proposed_changes": {"riskLevel": "high"},
            },
            headers=auth_headers(env["member"]),
        )
        assert resp.status_code == 400

    async def test_an_unknown_card_is_404(self, client, db, env):
        resp = await client.post(
            f"/api/v1/cards/{uuid.uuid4()}/todos",
            json={
                "description": "x",
                "kind": "change_request",
                "proposed_changes": {"riskLevel": "high"},
            },
            headers=auth_headers(env["member"]),
        )
        assert resp.status_code == 404

    async def test_an_archived_card_is_refused(self, client, db, env):
        env["card"].status = "ARCHIVED"
        await db.flush()
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "high"})
        assert resp.status_code == 400

    async def test_cannot_recur(self, client, db, env):
        resp = await _request(
            client, env["member"], env["card"], {"riskLevel": "high"}, recurrence_unit="weeks"
        )
        assert resp.status_code == 400

    async def test_a_task_carries_no_proposed_changes(self, client, db, env):
        resp = await client.post(
            f"/api/v1/cards/{env['card'].id}/todos",
            json={"description": "x", "proposed_changes": {"riskLevel": "high"}},
            headers=auth_headers(env["member"]),
        )
        assert resp.status_code == 400

    async def test_an_unknown_kind_is_422(self, client, db, env):
        resp = await client.post(
            f"/api/v1/cards/{env['card'].id}/todos",
            json={"description": "x", "kind": "incident"},
            headers=auth_headers(env["member"]),
        )
        assert resp.status_code == 422


async def _raised(client, env, *, assignee="admin", changes=None) -> str:
    resp = await _request(
        client,
        env["member"],
        env["card"],
        changes or {"riskLevel": "high"},
        assigned_to=str(env[assignee].id),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _reassign_in_db(db, todo_id: str, user) -> None:
    """Point a request at ``user`` behind the API's back, as if their rights
    had changed after they were assigned."""
    todo = await db.get(Todo, uuid.UUID(todo_id))
    todo.assigned_to = user.id
    await db.flush()


class TestWorkflow:
    async def test_the_assignee_starts_work(self, client, db, env):
        todo_id = await _raised(client, env)
        resp = await client.patch(
            f"/api/v1/todos/{todo_id}",
            json={"status": "in_progress"},
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "in_progress"

    async def test_done_is_not_a_change_request_status(self, client, db, env):
        todo_id = await _raised(client, env)
        resp = await client.patch(
            f"/api/v1/todos/{todo_id}",
            json={"status": "done"},
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 400

    async def test_a_closed_request_stays_closed(self, client, db, env):
        todo_id = await _raised(client, env)
        await client.post(
            f"/api/v1/todos/{todo_id}/reject",
            json={"note": "No"},
            headers=auth_headers(env["admin"]),
        )
        resp = await client.patch(
            f"/api/v1/todos/{todo_id}",
            json={"status": "open"},
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 409


class TestResolve:
    async def test_applies_the_values_and_closes_the_request(self, client, db, env):
        todo_id = await _raised(client, env)
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/resolve",
            json={"note": "Done, thanks"},
            headers=auth_headers(env["admin"]),
        )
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
        todo_id = await _raised(client, env)
        await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["admin"])
        )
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
        assert [e.data.get("todo_id") for e in events] == [todo_id]
        assert events[0].user_id == env["admin"].id
        types = set(
            (await db.execute(select(Event.event_type).where(Event.card_id == env["card"].id)))
            .scalars()
            .all()
        )
        assert "todo.resolved" in types

    async def test_the_requester_is_told(self, client, db, env):
        todo_id = await _raised(client, env)
        await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["admin"])
        )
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
        todo_id = await _raised(client, env)
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["member"])
        )
        assert resp.status_code == 403
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"

    async def test_an_assignee_without_edit_rights_cannot_apply(self, client, db, env):
        # Only admins are assignable, but a role can change afterwards.
        todo_id = await _raised(client, env)
        await _reassign_in_db(db, todo_id, env["viewer"])
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["viewer"])
        )
        assert resp.status_code == 403
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"
        todo = await db.get(Todo, uuid.UUID(todo_id))
        await db.refresh(todo)
        assert todo.status == "open"

    async def test_resolving_twice_is_409(self, client, db, env):
        todo_id = await _raised(client, env)
        url = f"/api/v1/todos/{todo_id}/resolve"
        assert (
            await client.post(url, json={}, headers=auth_headers(env["admin"]))
        ).status_code == 200
        resp = await client.post(url, json={}, headers=auth_headers(env["admin"]))
        assert resp.status_code == 409

    async def test_an_in_progress_request_resolves(self, client, db, env):
        todo_id = await _raised(client, env)
        await client.patch(
            f"/api/v1/todos/{todo_id}",
            json={"status": "in_progress"},
            headers=auth_headers(env["admin"]),
        )
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["admin"])
        )
        assert resp.status_code == 200

    async def test_a_plain_task_cannot_be_resolved(self, client, db, env):
        resp = await client.post(
            f"/api/v1/cards/{env['card'].id}/todos",
            json={"description": "x", "assigned_to": str(env["admin"].id)},
            headers=auth_headers(env["admin"]),
        )
        resp = await client.post(
            f"/api/v1/todos/{resp.json()['id']}/resolve",
            json={},
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 400

    async def test_a_value_no_longer_valid_is_refused_and_the_request_stays_open(
        self, client, db, env
    ):
        todo_id = await _raised(client, env)
        # The option was removed from the type after the request was raised.
        todo = await db.get(Todo, uuid.UUID(todo_id))
        todo.proposed_changes = {"riskLevel": {"old": "low", "new": "gone"}}
        await db.flush()
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["admin"])
        )
        assert resp.status_code == 422
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"

    async def test_an_archived_card_is_not_changed(self, client, db, env):
        todo_id = await _raised(client, env)
        env["card"].status = "ARCHIVED"
        await db.flush()
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["admin"])
        )
        assert resp.status_code == 400


class TestReject:
    async def test_needs_a_reason(self, client, db, env):
        todo_id = await _raised(client, env)
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/reject",
            json={"note": "  "},
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 400

    async def test_closes_without_touching_the_card(self, client, db, env):
        todo_id = await _raised(client, env)
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/reject",
            json={"note": "Risk is still low"},
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "rejected"
        assert resp.json()["resolution_note"] == "Risk is still low"
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"

    async def test_only_the_assignee_or_an_admin(self, client, db, env):
        todo_id = await _raised(client, env)
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/reject",
            json={"note": "No"},
            headers=auth_headers(env["viewer"]),
        )
        assert resp.status_code == 403

    async def test_unknown_todo_is_404(self, client, db, env):
        resp = await client.post(
            f"/api/v1/todos/{uuid.uuid4()}/reject",
            json={"note": "No"},
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 404


class TestReads:
    async def test_status_groups(self, client, db, env):
        started = await _raised(client, env)
        await client.patch(
            f"/api/v1/todos/{started}",
            json={"status": "in_progress"},
            headers=auth_headers(env["admin"]),
        )
        closed = await _raised(client, env, changes={"website": "https://b.io"})
        await client.post(
            f"/api/v1/todos/{closed}/reject",
            json={"note": "No"},
            headers=auth_headers(env["admin"]),
        )
        active = await client.get(
            "/api/v1/todos?assigned_only=true&status=active", headers=auth_headers(env["admin"])
        )
        assert [t["id"] for t in active.json()] == [started]
        done = await client.get(
            "/api/v1/todos?assigned_only=true&status=closed", headers=auth_headers(env["admin"])
        )
        assert [t["id"] for t in done.json()] == [closed]

    async def test_an_in_progress_request_counts_on_the_badge(self, client, db, env):
        todo_id = await _raised(client, env)
        await client.patch(
            f"/api/v1/todos/{todo_id}",
            json={"status": "in_progress"},
            headers=auth_headers(env["admin"]),
        )
        resp = await client.get(
            "/api/v1/notifications/badge-counts", headers=auth_headers(env["admin"])
        )
        assert resp.json()["open_todos"] == 1

    async def test_cost_values_are_hidden_from_a_reader_without_cost_access(self, client, db, env):
        resp = await client.post(
            f"/api/v1/cards/{env['card'].id}/todos",
            json={
                "description": "Budget cut",
                "kind": "change_request",
                "proposed_changes": {"costTotalAnnual": 500},
            },
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 201
        await _reassign_in_db(db, resp.json()["id"], env["viewer"])
        assert resp.json()["proposed_changes"]["costTotalAnnual"]["new"] == 500
        listed = await client.get(
            "/api/v1/todos?assigned_only=true", headers=auth_headers(env["viewer"])
        )
        assert listed.json()[0]["proposed_changes"] == {
            "costTotalAnnual": {"old": None, "new": None, "redacted": True}
        }
        on_card = await client.get(
            f"/api/v1/cards/{env['card'].id}/todos", headers=auth_headers(env["viewer"])
        )
        assert on_card.json()[0]["proposed_changes"]["costTotalAnnual"]["redacted"] is True

    async def test_a_plain_task_reads_as_a_task(self, client, db, env):
        resp = await client.post(
            f"/api/v1/cards/{env['card'].id}/todos",
            json={"description": "x"},
            headers=auth_headers(env["admin"]),
        )
        assert resp.json()["kind"] == "task"
        assert resp.json()["proposed_changes"] is None

    async def test_the_request_card_survives_the_dry_run(self, client, db, env):
        """The validation dry run is rolled back: the card row keeps its
        stored values, not the proposed ones."""
        await _raised(client, env)
        card = (await db.execute(select(Card).where(Card.id == env["card"].id))).scalar_one()
        await db.refresh(card)
        assert card.attributes["riskLevel"] == "low"


class TestHandlers:
    """A change request can only be assigned to an admin."""

    async def _handlers(self, client, env, user="member") -> list[dict]:
        resp = await client.get(
            f"/api/v1/cards/{env['card'].id}/change-request-handlers",
            headers=auth_headers(env[user]),
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def test_lists_the_admins_and_nothing_more(self, client, db, env):
        # The member has edit rights on the card, but is not an admin.
        handlers = await self._handlers(client, env, user="viewer")
        assert [h["id"] for h in handlers] == [str(env["admin"].id)]
        assert all(set(h) == {"id", "display_name"} for h in handlers)

    async def test_an_inactive_admin_is_not_listed(self, client, db, env):
        env["admin"].is_active = False
        await db.flush()
        assert await self._handlers(client, env) == []

    async def test_a_custom_wildcard_role_counts_as_admin(self, client, db, env):
        await create_role(db, key="superuser", label="Superuser", permissions={"*": True})
        su = await create_user(db, email="su@test.com", role="superuser")
        ids = {h["id"] for h in await self._handlers(client, env)}
        assert ids == {str(env["admin"].id), str(su.id)}

    async def test_a_stakeholder_with_edit_rights_is_not_listed(self, client, db, env):
        await create_stakeholder_role_def(db, key="owner", permissions={"card.edit": True})
        db.add(Stakeholder(card_id=env["card"].id, user_id=env["viewer"].id, role="owner"))
        await db.flush()
        ids = {h["id"] for h in await self._handlers(client, env)}
        assert str(env["viewer"].id) not in ids

    async def test_a_card_the_caller_cannot_read_is_404(self, client, db, env):
        card_type = (
            await db.execute(select(CardType).where(CardType.key == "Application"))
        ).scalar_one()
        card_type.role_permissions = {"viewer": {"inventory.view": False}}
        await db.flush()
        PermissionService.invalidate_type_permission_cache()
        resp = await client.get(
            f"/api/v1/cards/{env['card'].id}/change-request-handlers",
            headers=auth_headers(env["viewer"]),
        )
        assert resp.status_code == 404

    async def test_a_non_admin_assignee_is_refused(self, client, db, env):
        # Edit rights on the card are not enough.
        resp = await _request(
            client,
            env["member"],
            env["card"],
            {"riskLevel": "high"},
            assigned_to=str(env["member"].id),
        )
        assert resp.status_code == 400
        assert "admin" in resp.json()["detail"]
        assert (await db.execute(select(Todo))).scalars().all() == []

    async def test_a_malformed_assignee_is_refused(self, client, db, env):
        resp = await _request(
            client, env["member"], env["card"], {"riskLevel": "high"}, assigned_to="nope"
        )
        assert resp.status_code == 400

    async def test_an_unassigned_request_is_allowed(self, client, db, env):
        resp = await _request(client, env["member"], env["card"], {"riskLevel": "high"})
        assert resp.status_code == 201

    async def test_reassigning_checks_the_new_assignee(self, client, db, env):
        todo_id = await _raised(client, env)
        url = f"/api/v1/todos/{todo_id}"
        headers = auth_headers(env["admin"])
        refused = await client.patch(
            url, json={"assigned_to": str(env["member"].id)}, headers=headers
        )
        assert refused.status_code == 400
        admin2 = await create_user(db, email="admin2@test.com", role="admin")
        moved = await client.patch(url, json={"assigned_to": str(admin2.id)}, headers=headers)
        assert moved.status_code == 200
        assert moved.json()["assigned_to"] == str(admin2.id)
        cleared = await client.patch(url, json={"assigned_to": None}, headers=headers)
        assert cleared.status_code == 200

    async def test_a_plain_task_can_still_go_to_anyone(self, client, db, env):
        resp = await client.post(
            f"/api/v1/cards/{env['card'].id}/todos",
            json={"description": "Read this", "assigned_to": str(env["viewer"].id)},
            headers=auth_headers(env["admin"]),
        )
        assert resp.status_code == 201
        patched = await client.patch(
            f"/api/v1/todos/{resp.json()['id']}",
            json={"assigned_to": str(env["viewer"].id)},
            headers=auth_headers(env["admin"]),
        )
        assert patched.status_code == 200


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

        resolved = await client.post(
            f"/api/v1/todos/{resp.json()['id']}/resolve",
            json={},
            headers=auth_headers(env["admin"]),
        )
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
        todo_id = await _raised(
            client, env, changes={"riskLevel": "high", "lifecycle.plan": "2023-01-01"}
        )
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["admin"])
        )
        assert resp.status_code == 200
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
        assert (await db.execute(select(Todo))).scalars().all() == []

    async def test_a_field_locked_after_raising_is_not_written(self, client, db, env):
        todo_id = await _raised(client, env)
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
        resp = await client.post(
            f"/api/v1/todos/{todo_id}/resolve", json={}, headers=auth_headers(env["admin"])
        )
        assert resp.status_code == 400
        assert (await _stored_attributes(db, env["card"]))["riskLevel"] == "low"
