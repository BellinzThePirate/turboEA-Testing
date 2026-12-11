"""Change requests on todos: a todo that asks for a card's fields to change.

Five columns on ``todos``:

- ``kind`` String(20) NOT NULL default ``task`` — ``task`` is every todo that
  existed before (plain, recurring and system todos); ``change_request`` is a
  ticket naming fields of its card with the values the requester proposes;
- ``proposed_changes`` JSONB nullable — ``{field_key: {"old": v, "new": v}}``,
  ``old`` being the card's value when the request was raised;
- ``resolution_note`` Text nullable — what the handler wrote on resolving or
  rejecting;
- ``resolved_by`` UUID FK users (SET NULL) nullable, ``resolved_at`` nullable.

Every existing row becomes a ``task``, so nothing changes for them. The
workflow lives in ``app/services/todo_change_request_service.py``.

Revision ID: 188
Revises: 187
"""

from typing import Union

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision: str = "188"
down_revision: Union[str, None] = "187"
branch_labels: Union[str, None] = None
depends_on: Union[str, None] = None


def upgrade() -> None:
    op.add_column(
        "todos",
        sa.Column("kind", sa.String(20), nullable=False, server_default="task"),
    )
    op.add_column("todos", sa.Column("proposed_changes", JSONB(), nullable=True))
    op.add_column("todos", sa.Column("resolution_note", sa.Text(), nullable=True))
    op.add_column(
        "todos",
        sa.Column(
            "resolved_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column("todos", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("todos", "resolved_at")
    op.drop_column("todos", "resolved_by")
    op.drop_column("todos", "resolution_note")
    op.drop_column("todos", "proposed_changes")
    op.drop_column("todos", "kind")
