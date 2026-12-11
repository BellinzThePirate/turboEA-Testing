"""Change requests: tickets asking for a card's fields to change.

One new table, ``change_requests``:

- ``card_id`` FK cards (CASCADE), the card to change;
- ``reason`` Text, why the requester wants it;
- ``status`` String(20) default ``open`` — open, in_progress, resolved,
  rejected;
- ``proposed_changes`` JSONB — ``{key: {"old": v, "new": v}}``, ``old`` being
  the card's value when the request was raised;
- ``requested_by`` / ``assigned_to`` / ``resolved_by`` FK users (SET NULL);
- ``due_date``, ``resolution_note``, ``resolved_at``, ``created_at`` /
  ``updated_at``.

The workflow lives in ``app/services/change_request_service.py``.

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


def _user_fk(name: str, *, index: bool = False) -> sa.Column:
    return sa.Column(
        name,
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=index,
    )


def upgrade() -> None:
    op.create_table(
        "change_requests",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "card_id",
            UUID(as_uuid=True),
            sa.ForeignKey("cards.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("proposed_changes", JSONB(), nullable=False),
        _user_fk("requested_by", index=True),
        _user_fk("assigned_to"),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        _user_fk("resolved_by"),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_change_requests_assigned_to_status", "change_requests", ["assigned_to", "status"]
    )


def downgrade() -> None:
    op.drop_table("change_requests")
