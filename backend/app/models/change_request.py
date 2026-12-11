from __future__ import annotations

import uuid

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDMixin


class ChangeRequest(Base, UUIDMixin, TimestampMixin):
    """A ticket asking for fields or lifecycle dates of a card to change.

    Status runs ``open`` → ``in_progress`` → ``resolved`` | ``rejected``;
    resolving writes ``proposed_changes`` onto the card
    (``app/services/change_request_service.py``).
    """

    __tablename__ = "change_requests"

    card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Why the requester wants the change.
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", server_default="open")
    # {key: {"old": value when requested, "new": proposed value}}; a key is a
    # field of the card's type or ``lifecycle.<phase>``.
    proposed_changes: Mapped[dict] = mapped_column(JSONB, nullable=False)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    due_date = mapped_column(Date, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at = mapped_column(DateTime(timezone=True), nullable=True)

    card = relationship("Card", lazy="noload")
    requester = relationship("User", foreign_keys=[requested_by], lazy="noload")
    assignee = relationship("User", foreign_keys=[assigned_to], lazy="noload")
    resolver = relationship("User", foreign_keys=[resolved_by], lazy="noload")

    __table_args__ = (Index("ix_change_requests_assigned_to_status", "assigned_to", "status"),)
