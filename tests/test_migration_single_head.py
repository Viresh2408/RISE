"""Single-head guard: exactly ONE Alembic head must exist.

Multiple heads mean two workstreams authored migrations in parallel and the
upgrade path is ambiguous. This fails the build rather than relying on the
single-owner discipline.
"""

from __future__ import annotations

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_exactly_one_alembic_head():
    cfg = Config("alembic.ini")
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1, f"Expected exactly 1 Alembic head, found {len(heads)}: {heads}"
