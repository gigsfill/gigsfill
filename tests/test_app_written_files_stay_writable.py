"""The app writes `backend/email_templates.py`, and loses it if root owns it.

The admin Email Templates editor exports the whole template set back to
`backend/email_templates.py` on every save (`routes/admin.py`
`_export_email_templates_to_disk`, via `Path(__file__).parent.parent`).
That file is
canonical -- `_populate_email_templates()` copies it INTO the database on
every restart -- so the round trip is what makes an admin edit survive a
deploy.

The export is wrapped in a `try/except` that logs and returns, so when the
file is not writable by `www-data` **the save appears to succeed and the
edit is silently lost at the next restart**. CLAUDE.md records the rule;
nothing enforced it.

It has now gone wrong twice in two days, from two different causes, neither
of them a deploy:

  * `git checkout -- backend/email_templates.py`, restoring the file after
    a bad export, rewrote it as root (2026-11-17).
  * a mutation-testing harness doing `shutil.copy2` then `shutil.move` to
    restore the original replaced the INODE, and the replacement was owned
    by whoever ran the harness (2026-11-18, six files).

Both are things you do while fixing something else, which is exactly when
nobody checks. Hence a test.

Deliberately narrow: only the files the app itself writes. A root-owned
file the app merely READS is harmless at mode 644, and asserting on all of
them would cry wolf. Skips entirely off this droplet.
"""
import os
import pathlib
import pwd

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Written by routes/admin.py:export_email_templates on every admin save.
APP_WRITES = ["backend/email_templates.py"]


def _service_user():
    """The user the API runs as, or None when this is not that machine."""
    if str(ROOT) != "/opt/gigsfill":
        return None
    try:
        return pwd.getpwnam("www-data")
    except KeyError:
        return None


@pytest.mark.parametrize("rel", APP_WRITES)
def test_a_file_the_app_rewrites_is_owned_by_the_service_user(rel):
    svc = _service_user()
    if svc is None:
        pytest.skip("not the deployed droplet")
    p = ROOT / rel
    assert p.exists(), rel
    st = p.stat()
    owner = pwd.getpwuid(st.st_uid).pw_name
    assert owner == "www-data", (
        f"{rel} is owned by {owner!r}. The admin template editor writes this "
        f"file and its export is wrapped in try/except -- so saves will "
        f"appear to work and be lost on the next restart. "
        f"Fix: sudo chown www-data:www-data {rel}"
    )


@pytest.mark.parametrize("rel", APP_WRITES)
def test_and_its_directory_lets_that_user_replace_it(rel):
    """`open(path, 'w')` truncates in place so the directory bit is not
    strictly needed today -- but a future export that writes a temp file and
    renames it would need it, and that is the safer way to write a file
    the whole platform reads."""
    svc = _service_user()
    if svc is None:
        pytest.skip("not the deployed droplet")
    d = (ROOT / rel).parent
    st = d.stat()
    owner = pwd.getpwuid(st.st_uid).pw_name
    assert owner == "www-data" or bool(st.st_mode & 0o020), (
        f"{d} is owned by {owner!r} and not group-writable")


def test_the_export_really_does_write_that_path():
    """If the export moves, this file's list has to move with it.

    `_export_email_templates_to_disk` is the writer -- NOT the
    `export_email_templates` endpoint, which only calls it. The endpoint's
    body also contains a generated-source f-string with its own
    `def run_migration():` inside it, so searching the module for a
    function by line number finds text, not code. Anchor on the real one.
    """
    src = (ROOT / "backend/routes/admin.py").read_text()
    fn = src[src.index("def _export_email_templates_to_disk"):]
    fn = fn[:fn.index("\n@router")]
    assert 'Path(__file__).parent.parent / "email_templates.py"' in fn
    assert "open(email_templates_path, 'w'" in fn
    # And it swallows its own failure, which is why this file exists.
    assert "except Exception" in fn
