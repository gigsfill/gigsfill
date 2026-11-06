"""The test suite must never write to the production database.

2026-11-06. `backend/main.py` calls `ensure_database()` at module level, so
importing it runs `setup_database()` and upserts all 65 `email_templates`
rows. Three test modules import `backend.main`, so every `pytest` run was
doing that against the live `/opt/gigsfill/backend.db`. The in-memory engine
in conftest.py covers the fixtures but cannot cover an import side effect.

Found because an edit to `email_templates.py` appeared in the production DB
with `updated_at` falling inside the test run, before any restart. Mostly
quiet — `setup_database()` is additive — with one real bite: the template
upsert is ON CONFLICT DO UPDATE, so any admin-UI template edit not yet
auto-exported back to the file was silently reverted by anyone running tests.

These tests exist so that if the wiring in conftest.py ever breaks, the suite
fails loudly instead of resuming writes to production.
"""
import os
from pathlib import Path

PRODUCTION_DB = Path("/opt/gigsfill/backend.db")


def test_the_override_is_set_before_backend_is_imported():
    assert os.environ.get("GIGSFILL_DB_PATH"), (
        "conftest.py must set GIGSFILL_DB_PATH before any backend import"
    )


def test_backend_resolved_its_db_path_to_the_override():
    """Not just that the variable is set — that `backend.db` actually read it.

    It is read once at import time, so a conftest that sets it too late would
    leave this pointing at production while the variable looks correct.
    """
    from backend.db import DB_PATH
    assert Path(DB_PATH) == Path(os.environ["GIGSFILL_DB_PATH"])


def test_the_resolved_path_is_not_the_production_database():
    from backend.db import DB_PATH
    assert Path(DB_PATH).resolve() != PRODUCTION_DB.resolve()


def test_the_sqlalchemy_engine_follows_the_same_file():
    """DATABASE_URL is derived from DB_PATH, so the ORM must not disagree —
    and a stray DATABASE_URL in the environment must not win."""
    from backend.db import DATABASE_URL
    assert str(PRODUCTION_DB) not in DATABASE_URL
    assert os.environ["GIGSFILL_DB_PATH"] in DATABASE_URL


def test_importing_backend_main_does_not_write_to_production():
    """The actual regression, reproduced end to end.

    `backend.main` is imported for its side effect on purpose here. If the
    override is not in force, this rewrites every production email template.
    """
    before = PRODUCTION_DB.stat().st_mtime_ns if PRODUCTION_DB.exists() else None
    import backend.main  # noqa: F401
    from backend.db import DB_PATH
    assert Path(DB_PATH).resolve() != PRODUCTION_DB.resolve()
    if before is not None:
        # The WAL file absorbs writes in WAL mode, so mtime on the main file
        # is weak evidence on its own — the path assertion above is the real
        # check. This catches a non-WAL or checkpointing write.
        assert PRODUCTION_DB.stat().st_mtime_ns == before


def test_the_throwaway_database_is_actually_being_built():
    """Guards the opposite failure: an override so wrong that nothing works
    and the tests pass by never touching any database at all."""
    from backend.db import DB_PATH
    import backend.main  # noqa: F401
    p = Path(DB_PATH)
    assert p.exists(), f"{p} was never created — setup_database() never ran"
    assert p.stat().st_size > 0
