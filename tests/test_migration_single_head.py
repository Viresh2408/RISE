from alembic.config import Config
from alembic.script import ScriptDirectory


def test_exactly_one_alembic_head():
    # alembic.ini: script_location = db/migrations. ScriptDirectory walks the
    # version files WITHOUT opening a DB connection.
    # NOTE: ScriptDirectory.get_heads() returns a list in this repo's Alembic;
    # normalise to a tuple so the single-value comparison below is type-correct.
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    heads = tuple(script.get_heads())
    assert heads == ("0009_backfill_project_scope",), (
        f"Expected exactly one Alembic head (0009); got {heads}. "
        "A second head means two migrations share a down_revision — rebase them into a chain."
    )
