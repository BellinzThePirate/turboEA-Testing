"""Keep the TIME model out of change requests on existing installs.

Change requests (188) let anyone who can read a card propose new field values.
The TIME model is a portfolio decision, not a data correction, so the seed now
marks the built-in ``timeModel`` field ``noChangeRequests: true``. The seed only
writes a card type that is missing, so this sets the same flag on installs that
already have the built-in Application type — on a ``timeModel`` field that does
not carry the flag at all. A flag an admin has already set either way is left
alone; they can clear it in the field editor afterwards.

Revision ID: 189
Revises: 188
Create Date: 2026-12-11
"""

from __future__ import annotations

import copy
import json
from typing import Union

import sqlalchemy as sa

from alembic import op

revision: str = "189"
down_revision: Union[str, None] = "188"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None

FIELD_KEY = "timeModel"
FLAG = "noChangeRequests"


def mark(fields_schema, value: bool | None):
    """``fields_schema`` with the flag set to ``value`` (``None``: removed) on
    every ``timeModel`` field that does not have it (upgrade) or has it set
    (downgrade); ``None`` when nothing changes."""
    schema = copy.deepcopy(fields_schema) if isinstance(fields_schema, list) else []
    changed = False
    for section in schema:
        if not isinstance(section, dict):
            continue
        for field in section.get("fields") or []:
            if not isinstance(field, dict) or field.get("key") != FIELD_KEY:
                continue
            if value is not None and FLAG not in field:
                field[FLAG] = value
                changed = True
            elif value is None and field.get(FLAG) is True:
                del field[FLAG]
                changed = True
    return schema if changed else None


def _rewrite(value: bool | None) -> None:
    bind = op.get_bind()
    card_types = sa.table(
        "card_types",
        sa.column("id"),
        sa.column("built_in", sa.Boolean),
        sa.column("fields_schema", sa.JSON),
    )
    rows = bind.execute(
        sa.select(card_types.c.id, card_types.c.fields_schema).where(
            card_types.c.built_in.is_(True)
        )
    ).all()
    for row_id, fields_schema in rows:
        if isinstance(fields_schema, str):
            fields_schema = json.loads(fields_schema)
        updated = mark(fields_schema, value)
        if updated is not None:
            bind.execute(
                card_types.update().where(card_types.c.id == row_id).values(fields_schema=updated)
            )


def upgrade() -> None:
    _rewrite(True)


def downgrade() -> None:
    _rewrite(None)
