from alembic.config import Config
from alembic.script import ScriptDirectory


def test_exactly_one_alembic_head():
    # alembic.ini: script_location = db/migrations. ScriptDirectory walks the
    # version files WITHOUT opening a DB connection.
    # NOTE: ScriptDirectory.get_heads() returns a list in this repo's Alembic;
    # normalise to a tuple so the length check below is type-correct.
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    heads = tuple(script.get_heads())

    # The real guard is "exactly one head": a second head means two migrations
    # share a down_revision and must be rebased into a chain. Assert on the COUNT,
    # not the exact head NAME, so a legitimate future 0010 does not red the build.
    assert len(heads) == 1, (
        f"Expected exactly one Alembic head; got {heads}. "
        "A second head means two migrations share a down_revision — rebase them into a chain."
    )

    # Still tie the single chain to this WS-0 work: 0009 must sit in the head's
    # ancestry. Walk down_revision from the head script (the head itself counts)
    # so the anchor survives future migrations stacked on top of 0009 instead of
    # re-pinning the exact head name.
    anchor = "0009_backfill_project_scope"
    rev = heads[0]
    lineage: list[str] = []
    while rev is not None:
        lineage.append(rev)
        down = script.get_revision(rev).down_revision
        if isinstance(down, (tuple, list)):  # merge point: follow first parent
            down = down[0] if down else None
        rev = down
    assert anchor in lineage, (
        f"Head {heads[0]} does not descend from {anchor}; lineage={lineage}. "
        "The migration chain must build on this WS-0 work."
    )
