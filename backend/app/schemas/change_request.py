from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class ChangeRequestCreate(BaseModel):
    """``proposed_changes`` is ``{key: proposed value}``, a key being a field
    of the card's type or ``lifecycle.<phase>``; the server checks each value
    and records the card's current one beside it."""

    reason: str = Field(min_length=1, max_length=5000)
    proposed_changes: dict[str, object]
    assigned_to: uuid.UUID | None = None
    due_date: date | None = None


class ChangeRequestUpdate(BaseModel):
    status: Literal["open", "in_progress"] | None = None
    assigned_to: uuid.UUID | None = None
    due_date: date | None = None
    reason: str | None = Field(default=None, max_length=5000)


class ChangeRequestClose(BaseModel):
    """Body of ``/resolve`` and ``/reject``. Rejecting needs the note (the
    reason); resolving takes one optionally."""

    note: str | None = Field(default=None, max_length=5000)
