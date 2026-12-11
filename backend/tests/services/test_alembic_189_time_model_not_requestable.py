"""Migration 189 marks the built-in TIME model field ``noChangeRequests`` on
existing installs, leaving a flag an admin already set either way alone.
No DB: the schema rewrite is a pure function of the stored ``fields_schema``."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_MIG_PATH = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "189_time_model_not_requestable.py"
)
_spec = importlib.util.spec_from_file_location("mig189", _MIG_PATH)
mig = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
_spec.loader.exec_module(mig)
SOURCE = _MIG_PATH.read_text(encoding="utf-8")


def _schema(**time_field):
    return [
        {"section": "Other", "fields": [{"key": "notes", "type": "text"}]},
        {"section": "Fit", "fields": [{"key": "timeModel", "type": "single_select", **time_field}]},
    ]


def test_revision_chain():
    assert (mig.revision, mig.down_revision) == ("189", "188")


def test_the_migration_imports_no_app_code():
    assert "from app" not in SOURCE
    assert "import app" not in SOURCE


def test_upgrade_flags_the_time_model_and_nothing_else():
    stored = _schema()
    updated = mig.mark(stored, True)
    assert updated[1]["fields"][0]["noChangeRequests"] is True
    assert "noChangeRequests" not in updated[0]["fields"][0]
    # The stored value is not mutated in place.
    assert "noChangeRequests" not in stored[1]["fields"][0]


def test_upgrade_leaves_an_admins_choice_alone():
    assert mig.mark(_schema(noChangeRequests=False), True) is None
    assert mig.mark(_schema(noChangeRequests=True), True) is None


def test_a_type_without_the_field_is_untouched():
    assert mig.mark([{"section": "x", "fields": [{"key": "notes"}]}], True) is None
    assert mig.mark(None, True) is None
    assert mig.mark(["junk", {"fields": ["junk"]}], True) is None


def test_downgrade_removes_only_a_set_flag():
    updated = mig.mark(_schema(noChangeRequests=True), None)
    assert "noChangeRequests" not in updated[1]["fields"][0]
    assert mig.mark(_schema(noChangeRequests=False), None) is None
    assert mig.mark(_schema(), None) is None


def test_the_seed_ships_the_same_flag():
    from app.services.seed import TYPES

    fields = [
        f
        for t in TYPES
        for s in t.get("fields_schema") or []
        for f in s.get("fields") or []
        if f.get("key") == "timeModel"
    ]
    assert fields and all(f.get("noChangeRequests") is True for f in fields)
