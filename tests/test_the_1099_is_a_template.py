"""A 1099-NEC is a legal document, and it was an f-string in a `pass`.

2026-12-24. `routes/tax.py:send_1099` built the recipient's copy of Form
1099-NEC as an f-string in the route body -- the one user-facing message
in this tree that was never a template, against the owner's standing rule
(*"all communications to users should be in email templates so I can
always see what is going out to all the users of gigsfill"*) -- and
wrapped the whole send in:

    except Exception:
        pass

so the `UPDATE tax_1099s SET status = 'sent'` below it ran whether or not
anything left the building. **The audit comment ten lines beneath that
block has described exactly this failure since May 2026**: *"Wrapped in
try/except so it failed silently -- venue saw 'Send 1099' succeed but
artists never saw the notification."* That pass fixed the NOTIFICATION
half and left the mail half doing it, which is this repo's commonest
shape -- one of two call sites fixed.

SEVERITY, measured rather than assumed, and lower than it first looks:
the 1099-NEC UI was removed in Jul 2026 (`venue-create-gigs.html`:
*"Stripe (a TPSO) issues 1099-Ks directly to artists paid via GigsFill"*),
these endpoints are kept deliberately auth-gated with no UI entry point
"for legacy record recovery if ever needed", and `tax_1099s` holds zero
rows. So nothing has ever been mailed through it. That is the usual
reason such a defect is still present and not evidence it was not one --
the endpoint is live and reachable by any authenticated venue user.

Four properties, and three of them are POSITIONS rather than presences:

1. The body is a template (`tax_1099_issued`), so it appears in the admin
   dropdown -- `_syncSelectorWithApi` folds in everything
   `GET /api/email-templates` returns, so the key is enough.
2. It is in `MANDATORY_NOTIFICATIONS`. A payer is required to furnish the
   recipient's copy, so a stored `email_preferences` row must not be able
   to suppress it.
3. `venue_id=` is passed -- the demo guard. The recipient is the artist,
   so a demo venue must not mail a real musician a tax document. The
   existing sweep for this could not see the new site: it is scoped to
   `waitlist.py`.
4. A send that did not happen leaves `status` alone and RAISES, and the
   raise is ABOVE both the notification fan-out and the status write. A
   test that merely asks whether the `raise` exists passes against a
   version that raises after stamping the row -- and an unsent 1099
   stamped `sent` is the worst of both: invisible to the venue (which has
   no reason to retry) and wrongly visible to the artist, since
   `get_artist_1099s` filters `status = 'sent'`, so the in-app
   notification would point at a document whose paper copy never came.

There is deliberately NO fallback on a False return, unlike
`/api/forgot-password`. That carve-out is safe only for a type that is
BOTH mandatory and passes no `venue_id`; this one passes one, so False
can legitimately mean "demo venue, held", and a direct send on it would
be precisely the leak the guard exists to stop.
"""
import ast
import re
import types
from pathlib import Path

import pytest
from sqlalchemy import text

import backend.routes.tax as TAX
from backend.email_templates import TEMPLATES
from backend.email_service import MANDATORY_NOTIFICATIONS

ROOT = Path(__file__).resolve().parents[1]
TAX_SRC = (ROOT / "backend/routes/tax.py").read_text()
KEY = "tax_1099_issued"


def _user(uid):
    return types.SimpleNamespace(id=uid)


def _fn_node(src, name):
    """The FunctionDef for `name`, from the AST -- never a text slice.

    Three of this file's assertions are about where a statement sits
    relative to its siblings, which a brace- or line-slice cannot answer.
    """
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"no function {name} in source")


def _strip_comments(src):
    """Comments and docstrings out, because this file's own prose quotes
    the shapes it asserts are gone -- the fourth time that has bitten in
    this repo."""
    tree = ast.parse(src)
    spans = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef, ast.Module)):
            body = getattr(node, "body", None)
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                spans.append((body[0].lineno, body[0].end_lineno))
    lines = src.splitlines()
    out = []
    for i, line in enumerate(lines, start=1):
        if any(a <= i <= b for a, b in spans):
            out.append("")
            continue
        out.append(re.sub(r"#.*$", "", line))
    return "\n".join(out)


TAX_CODE = _strip_comments(TAX_SRC)


# ── fixtures ──────────────────────────────────────────────────────────

@pytest.fixture
def record(db, seed_entities):
    """One generated 1099 for Alice Band (10) from Bobs Bar (20).

    `status` is 'generated', which is `db.py`'s own DEFAULT -- staging it
    as anything else would hide the property that a failed send LEAVES it
    where it was.
    """
    db.execute(text("""
        INSERT INTO tax_1099s (id, venue_id, artist_id, tax_year,
            total_earnings_cents, gig_count, artist_name, artist_tin_last4,
            venue_name, venue_tin_last4, status)
        VALUES (900, 20, 10, 2026, 420050, 7, 'Alice Band LLC', '1234',
                'Bobs Bar', '9876', 'generated')
    """))
    db.commit()
    return 900


class _Svc:
    """Stands in for EmailService. `ok` decides what the real sender's
    bool return would have been."""
    def __init__(self, ok=True, raises=False):
        self.ok, self.raises, self.calls = ok, raises, []
        self.enabled = True
        self.from_name, self.from_email = "GigsFill", "x@gigsfill.com"

    def send_notification_email(self, email, user_id, ntype, variables,
                                _smtp_server=None, venue_id=None):
        self.calls.append({"email": email, "user_id": user_id,
                           "type": ntype, "vars": variables,
                           "venue_id": venue_id})
        if self.raises:
            raise RuntimeError("transport exploded")
        return self.ok


@pytest.fixture
def svc(monkeypatch):
    """Patch the class on its OWN module, because the route imports it
    inside the function body -- a setattr on `backend.routes.tax` would
    be invisible."""
    import backend.email_service as ES
    holder = {}

    def _install(ok=True, raises=False):
        s = _Svc(ok=ok, raises=raises)
        holder["svc"] = s
        monkeypatch.setattr(ES, "EmailService", lambda db: s)
        return s

    holder["install"] = _install
    return holder


# ── 1. it is a template at all ────────────────────────────────────────

def test_the_body_is_a_template():
    assert KEY in TEMPLATES, (
        f"{KEY} is not in email_templates.py, so the owner cannot read "
        "what goes out to an artist")
    tpl = TEMPLATES[KEY]
    assert tpl["subject"].strip(), "no subject"
    assert "1099-NEC" in tpl["subject"]


def test_the_template_carries_its_own_branded_shell():
    """`EmailService` attaches no wrapper, so the body brings its own."""
    body = TEMPLATES[KEY]["body"]
    assert '<table role="presentation"' in body
    assert "gigsfill-logo_light.png" in body, (
        "no logo: this is a bare fragment, which renders unbranded")
    assert body.count("<!DOCTYPE html>") == 1


def test_no_fstring_body_survives_in_the_route():
    """The old shape, gone rather than left beside the new one.

    A dead hand-rolled mailer with a confident comment is what the next
    reader calls again.
    """
    for dead in ("MIMEMultipart", "smtplib", "_smtp_send",
                 "1099-NEC Tax Document"):
        assert dead not in TAX_CODE, (
            f"{dead!r} still in routes/tax.py: the hand-rolled 1099 "
            "mailer was not removed, only bypassed")


def test_the_template_mentions_neither_date_nor_pay():
    """Those two carry the artist_type / band_formats row requirement
    (`tests/test_email_template_editor.py`), and a tax document has no
    lineup. Keeping them out is why this template needs no such rows."""
    body = TEMPLATES[KEY]["body"]
    assert "{{date}}" not in body
    assert "{{pay}}" not in body


# ── 2. it cannot be switched off ──────────────────────────────────────

def test_a_tax_document_is_not_a_preference():
    assert KEY in MANDATORY_NOTIFICATIONS, (
        "a stored email_preferences row with enabled=0 would suppress "
        "the recipient's copy of a tax form the payer is required to "
        "furnish")


def test_the_carve_out_is_not_a_blanket_repeal(db, seed_users):
    """An ordinary type still honors its switch, or the list above means
    nothing."""
    from backend.email_service import EmailService
    db.execute(text(
        "INSERT INTO email_preferences (user_id, notification_type, enabled) "
        "VALUES (1, 'gig_reminder', 0), (1, :k, 0)"), {"k": KEY})
    db.commit()
    svc = EmailService(db)
    assert svc.user_has_email_enabled(1, KEY) is True, (
        "the 1099 must ignore a disabled preference row")
    assert svc.user_has_email_enabled(1, "gig_reminder") is False, (
        "an ordinary type stopped honoring its switch")


# ── 3. the demo guard ─────────────────────────────────────────────────

def test_the_send_site_passes_venue_id():
    """Read off the CALL, not off the file.

    `venue_id` appears ~40 times in this module; a file-wide search says
    nothing about whether the artist's copy is guarded.
    """
    node = _fn_node(TAX_SRC, "send_1099")
    calls = [n for n in ast.walk(node)
             if isinstance(n, ast.Call)
             and getattr(n.func, "attr", None) == "send_notification_email"]
    assert len(calls) == 1, (
        f"{len(calls)} send_notification_email calls in send_1099, "
        "expected exactly 1")
    kw = {k.arg for k in calls[0].keywords}
    assert "venue_id" in kw, (
        "the artist's 1099 is sent without the demo guard, so a demo "
        "venue would mail a real musician a tax document")


def test_the_guard_is_the_route_argument_not_the_record():
    """`venue_id=venue_id` -- the path parameter the access check already
    validated, not `record['venue_id']`, which is the same number by the
    SELECT's own WHERE and would read as though it could differ."""
    node = _fn_node(TAX_SRC, "send_1099")
    call = next(n for n in ast.walk(node)
                if isinstance(n, ast.Call)
                and getattr(n.func, "attr", None) == "send_notification_email")
    vid = next(k.value for k in call.keywords if k.arg == "venue_id")
    assert isinstance(vid, ast.Name) and vid.id == "venue_id", (
        "venue_id= is not the plain route argument")


def _enable_mail(db):
    db.execute(text("""
        INSERT INTO platform_settings (setting_key, setting_value)
        VALUES ('platform_email', 'booking@gigsfill.com'),
               ('platform_email_password', 'x'),
               ('platform_smtp_server', 'smtp.zoho.com'),
               ('platform_smtp_port', '465')"""))
    db.execute(text(
        "INSERT INTO email_templates (template_key, subject, body) "
        "VALUES (:k, :s, :b)"),
        {"k": KEY, "s": TEMPLATES[KEY]["subject"], "b": TEMPLATES[KEY]["body"]})
    db.commit()


def _drive_real_route(db, record_id, monkeypatch):
    """`send_1099` through the REAL EmailService, intercepting only the
    transport.

    A stub on `EmailService` proves the route calls something; it cannot
    prove the demo redirect fires, because the redirect lives INSIDE the
    real sender. The admin address `demo_mail` reads comes from
    `platform_settings`, so this is the whole path bar the socket.
    """
    import backend.email_service as es
    sent = []
    monkeypatch.setattr(es, "_smtp_send",
                        lambda h, p, u, pw, msg, **kw: sent.append(msg))
    return sent


def test_a_demo_venue_holds_the_tax_document(db, record, monkeypatch):
    """`is_test` on the venue diverts the artist's copy to the admin.

    This is the leak the guard exists for: a demo venue must not mail a
    real musician a tax document naming a room that does not exist.
    """
    _enable_mail(db)
    # `demo_mail.admin_address` reads a USER with a truthy `is_admin`,
    # not a platform setting -- and takes the LOWEST id, so this must not
    # be user 1, who owns the act and whose address is what the test is
    # checking the mail does NOT go to. `is_admin` is TEXT here: the
    # literal 'false' is truthy in Python, which is why the query spells
    # it `LOWER(CAST(is_admin AS TEXT)) IN ('true','1')`.
    db.execute(text(
        "INSERT INTO users (id, first_name, last_name, email, password, "
        "is_admin) VALUES (90, 'Ops', 'Admin', 'admin@gigsfill.com', "
        "'h', '1')"))
    db.execute(text("UPDATE venues SET is_test = 1 WHERE id = 20"))
    db.execute(text("UPDATE users SET email = 'band@real.test' WHERE id = 1"))
    db.commit()
    sent = _drive_real_route(db, record, monkeypatch)

    out = TAX.send_1099(20, record, _user(2), db)

    assert out["status"] == "sent"
    assert len(sent) == 1, f"expected one message, got {len(sent)}"
    assert sent[0]["To"] != "band@real.test", (
        "a demo venue mailed a real musician a 1099-NEC")
    assert sent[0]["To"] == "admin@gigsfill.com", sent[0]["To"]
    assert "band@real.test" in sent[0]["Subject"], (
        "the redirected copy does not name who it was really for")


def test_a_real_venue_reaches_the_artist(db, record, monkeypatch):
    """POSITIVE CONTROL. Without it, a guard that diverted EVERY 1099 --
    or one that sent none at all -- satisfies the test above."""
    _enable_mail(db)
    db.execute(text("UPDATE venues SET is_test = 0 WHERE id = 20"))
    db.execute(text("UPDATE users SET email = 'band@real.test' WHERE id = 1"))
    db.commit()
    sent = _drive_real_route(db, record, monkeypatch)

    TAX.send_1099(20, record, _user(2), db)

    assert [m["To"] for m in sent] == ["band@real.test"], sent
    assert "1099-NEC" in sent[0]["Subject"]


def test_the_real_send_renders_the_figures(db, record, monkeypatch):
    """Through the real renderer, so an unsupplied `{{var}}` shows up as
    literal braces in a message a person would have received."""
    _enable_mail(db)
    db.execute(text("UPDATE venues SET is_test = 0 WHERE id = 20"))
    db.commit()
    sent = _drive_real_route(db, record, monkeypatch)

    TAX.send_1099(20, record, _user(2), db)

    assert len(sent) == 1
    body = ""
    for part in sent[0].walk():
        if part.get_content_type() == "text/html":
            body = part.get_payload(decode=True).decode("utf-8", "replace")
    assert body, "no HTML part on the message"
    assert "$4,200.50" in body, "Box 1 does not show the earnings"
    assert "***-**-9876" in body and "***-**-1234" in body
    leftover = re.findall(r"\{\{(?!/|#|\^)(\w+)\}\}", body)
    assert not leftover, (
        f"variables nothing supplies, mailing literal braces to a real "
        f"person: {sorted(set(leftover))}")


# ── 4. a send that did not happen ─────────────────────────────────────

def test_a_failed_send_leaves_the_row_unsent(db, record, svc):
    s = svc["install"](ok=False)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        TAX.send_1099(20, record, _user(2), db)
    assert e.value.status_code == 502
    row = db.execute(text(
        "SELECT status, sent_at FROM tax_1099s WHERE id = :r"),
        {"r": record}).mappings().first()
    assert row["status"] == "generated", (
        f"status is {row['status']!r}: a 1099 nobody was mailed is "
        "marked as sent, so the venue has no reason to retry and the "
        "artist can see a document whose copy never arrived")
    assert row["sent_at"] is None
    assert len(s.calls) == 1, "the send was not even attempted"


def test_a_failed_send_writes_no_notification(db, record, svc):
    """The raise is ABOVE the fan-out.

    `get_artist_1099s` filters `status = 'sent'`, so a notification
    without the mail points the artist at a document they cannot see.
    """
    svc["install"](ok=False)
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        TAX.send_1099(20, record, _user(2), db)
    n = db.execute(text(
        "SELECT COUNT(*) FROM notifications WHERE notification_type = 'tax_1099'"
    )).scalar()
    assert n == 0, (
        "a 1099 notification was written for mail that never went")


def test_a_transport_exception_is_also_a_refusal(db, record, svc):
    """A raise from the sender must not read as success either -- that
    was the whole of the `except Exception: pass`."""
    svc["install"](raises=True)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        TAX.send_1099(20, record, _user(2), db)
    assert e.value.status_code == 502
    assert db.execute(text(
        "SELECT status FROM tax_1099s WHERE id = :r"),
        {"r": record}).scalar() == "generated"


def test_a_good_send_marks_sent_and_notifies(db, record, svc):
    s = svc["install"](ok=True)
    out = TAX.send_1099(20, record, _user(2), db)
    assert out["status"] == "sent"
    row = db.execute(text(
        "SELECT status, sent_at FROM tax_1099s WHERE id = :r"),
        {"r": record}).mappings().first()
    assert row["status"] == "sent"
    assert row["sent_at"], "sent_at not stamped"
    n = db.execute(text(
        "SELECT COUNT(*) FROM notifications "
        "WHERE notification_type = 'tax_1099'")).scalar()
    assert n >= 1, "no in-app notification on a successful send"
    assert len(s.calls) == 1


def test_the_refusal_sits_above_the_status_write():
    """A POSITION, because presence is not the property.

    Moving the `raise` below the UPDATE leaves every assertion that asks
    "is there a raise?" green while restoring the bug exactly.
    """
    node = _fn_node(TAX_SRC, "send_1099")
    raise_lines = [n.lineno for n in ast.walk(node)
                   if isinstance(n, ast.Raise)
                   and isinstance(n.exc, ast.Call)
                   and getattr(n.exc.func, "id", "") == "HTTPException"
                   and n.exc.args and getattr(n.exc.args[0], "value", None) == 502]
    assert len(raise_lines) == 1, (
        f"expected one 502 raise in send_1099, found {len(raise_lines)}")
    # Where the status write and the fan-out are.
    update_lines, notify_lines = [], []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            for a in n.args:
                if (isinstance(a, ast.Call)
                        and getattr(a.func, "id", "") == "text"
                        and a.args
                        and isinstance(a.args[0], ast.Constant)
                        and "UPDATE tax_1099s" in str(a.args[0].value)):
                    update_lines.append(n.lineno)
            if getattr(n.func, "id", "") == "create_notification":
                notify_lines.append(n.lineno)
    assert update_lines, "no UPDATE tax_1099s found in send_1099"
    assert notify_lines, "no create_notification found in send_1099"
    assert raise_lines[0] < min(update_lines), (
        "the 502 is raised AFTER the row is stamped sent")
    assert raise_lines[0] < min(notify_lines), (
        "the 502 is raised AFTER the artist is notified")


def test_there_is_no_direct_send_fallback():
    """Deliberate, and the opposite of `/api/forgot-password`.

    That route may fall back on a False return because `password_reset`
    is mandatory AND passes no `venue_id`, so neither the preference arm
    nor the demo redirect can be what returned False. This type passes a
    `venue_id`, so False can mean "demo venue, held" -- and a fallback
    would mail the real artist anyway.
    """
    node = _fn_node(TAX_SRC, "send_1099")
    seg = ast.get_source_segment(TAX_SRC, node) or ""
    seg = _strip_comments("def _x():\n" + "\n".join(
        "    " + l for l in seg.splitlines()[1:]))
    for dead in ("smtplib", "_smtp_send", "MIMEText"):
        assert dead not in seg, (
            f"{dead!r} is back in send_1099 as a fallback; on a type that "
            "passes venue_id that mails a demo venue's artist")


# ── 5. what the artist actually reads ─────────────────────────────────

def test_the_rendered_body_carries_the_figures(db, record, svc):
    """Assert on the RENDERED output, not the variables dict.

    A variables-dict assertion passes even if the template stops carrying
    the row -- and an unsupplied `{{var}}` mails literal braces.
    """
    s = svc["install"](ok=True)
    TAX.send_1099(20, record, _user(2), db)
    v = s.calls[0]["vars"]
    body = TEMPLATES[KEY]["body"]
    subject = TEMPLATES[KEY]["subject"]
    for k, val in v.items():
        body = body.replace("{{" + k + "}}", str(val))
        subject = subject.replace("{{" + k + "}}", str(val))
    # 420050 cents, the fixture's figure.
    assert "$4,200.50" in body, "Box 1 does not show the earnings"
    assert "2026" in subject and "Bobs Bar" in subject
    assert "***-**-9876" in body, "payer TIN not masked into the body"
    assert "***-**-1234" in body, "recipient TIN not masked into the body"
    assert ">7<" in body or " 7" in body, "gig count missing"
    leftover = re.findall(r"\{\{(?!/|#|\^)(\w+)\}\}", body)
    assert not leftover, (
        f"template variables nothing supplies, which mail as literal "
        f"braces to a real person: {sorted(set(leftover))}")


def test_the_recipient_name_is_the_record_not_the_act(db, record, svc):
    """Form 1099-NEC's Recipient field is the legal/tax name on the
    record, which need not be the act's display name."""
    s = svc["install"](ok=True)
    TAX.send_1099(20, record, _user(2), db)
    v = s.calls[0]["vars"]
    assert v["recipient_name"] == "Alice Band LLC", (
        f"recipient_name is {v['recipient_name']!r}; the form must print "
        "the name on the record")
    assert v["artist_name"] == "Alice Band", (
        "the greeting should use the act's own name")


def test_the_calendar_link_names_the_act(db, record, svc):
    """A calendar URL with no `artist_id` alerts "No artist selected" and
    aborts `artist.book-gigs.js` before anything paints -- the six-month
    dead end. And `tab=taxes`, since `switchTab` returns SILENTLY on a
    name it does not know (the panel is `#taxes-tab`)."""
    s = svc["install"](ok=True)
    TAX.send_1099(20, record, _user(2), db)
    url = s.calls[0]["vars"]["taxes_url"]
    assert "artist_id=10" in url, f"no artist_id in {url!r}"
    assert "tab=taxes" in url, f"wrong or missing tab in {url!r}"
    page = (ROOT / "app/artist-book-gigs.html").read_text()
    assert 'id="taxes-tab"' in page, (
        "the taxes panel id moved; the deep link now lands on the bare "
        "calendar")


def test_a_missing_tin_does_not_print_none(db, record, svc):
    db.execute(text(
        "UPDATE tax_1099s SET artist_tin_last4 = NULL, "
        "venue_tin_last4 = NULL WHERE id = :r"), {"r": record})
    db.commit()
    s = svc["install"](ok=True)
    TAX.send_1099(20, record, _user(2), db)
    v = s.calls[0]["vars"]
    assert "None" not in v["artist_tin_masked"]
    assert "None" not in v["venue_tin_masked"]
    assert "N/A" in v["artist_tin_masked"]


# ── 6. send-all stops over-reporting ──────────────────────────────────

def test_send_all_counts_only_what_it_mailed(db, seed_entities, svc):
    """`send_1099` raises on a mail failure now, so `sent_count` is the
    number really sent. Before, every row was counted -- the swallow was
    one level up as well as one level down."""
    db.execute(text("""
        INSERT INTO tax_1099s (id, venue_id, artist_id, tax_year,
            total_earnings_cents, gig_count, artist_name, venue_name, status)
        VALUES (901, 20, 10, 2026, 10000, 1, 'Alice Band', 'Bobs Bar',
                'generated'),
               (902, 20, 11, 2026, 20000, 2, 'Charlie Solo', 'Bobs Bar',
                'generated')
    """))
    db.commit()
    svc["install"](ok=False)
    out = TAX.send_all_1099s(20, {"tax_year": 2026}, _user(2), db)
    assert out["sent_count"] == 0, (
        f"send-all reported {out['sent_count']} sent when every message "
        "failed")
    assert out["failed_count"] == 2
    assert sorted(out["failed_ids"]) == [901, 902], (
        "send-all does not name which rows failed, so a venue told "
        "'0 of 2' cannot act on it")
    statuses = [r[0] for r in db.execute(text(
        "SELECT status FROM tax_1099s WHERE id IN (901, 902)")).all()]
    assert statuses == ["generated", "generated"]


def test_send_all_keeps_going_past_one_failure(db, seed_entities, svc,
                                               monkeypatch):
    """A per-row handler, because one artist with no deliverable address
    must not stop the rest of the year's forms."""
    db.execute(text("""
        INSERT INTO tax_1099s (id, venue_id, artist_id, tax_year,
            total_earnings_cents, gig_count, artist_name, venue_name, status)
        VALUES (903, 20, 10, 2026, 10000, 1, 'Alice Band', 'Bobs Bar',
                'generated'),
               (904, 20, 11, 2026, 20000, 2, 'Charlie Solo', 'Bobs Bar',
                'generated')
    """))
    db.commit()
    s = svc["install"](ok=True)
    seen = []
    real = TAX.send_1099

    def _flaky(venue_id, record_id, user, db_):
        seen.append(record_id)
        if record_id == 903:
            from fastapi import HTTPException
            raise HTTPException(502, "nope")
        return real(venue_id, record_id, user, db_)

    monkeypatch.setattr(TAX, "send_1099", _flaky)
    out = TAX.send_all_1099s(20, {"tax_year": 2026}, _user(2), db)
    assert len(seen) == 2, "the loop stopped at the first failure"
    assert out["sent_count"] == 1
    assert out["failed_ids"] == [903]


# ── 7. the sweep that could not see this ──────────────────────────────

def _send_sites(rel):
    src = (ROOT / rel).read_text()
    out = []
    for m in re.finditer(r"send_notification_email\(", src):
        if src[:m.start()].rstrip().endswith("def"):
            continue
        i = m.end() - 1
        depth, j = 0, i
        while j < len(src):
            if src[j] == "(":
                depth += 1
            elif src[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append(src[m.start():j + 1])
    return out


def test_the_tax_site_is_swept_for_the_demo_guard():
    """`tests/test_demo_venue_never_mails_real_artists.py`'s sweep for
    this is scoped to `routes/waitlist.py`, so the new artist-facing site
    in `routes/tax.py` was invisible to it -- the same blindness as the
    aliased imports in `test_every_notification_knows_its_side.py` and
    the `smtp.get("password")` spelling in
    `test_a_blank_password_is_not_a_broken_mailer.py`. A sweep reports
    full coverage of exactly the files it walks."""
    sites = _send_sites("backend/routes/tax.py")
    assert len(sites) == 1, f"{len(sites)} send sites in tax.py, expected 1"
    assert "venue_id=" in sites[0], (
        "the 1099 send lost its demo guard")


def test_a_new_send_site_cannot_appear_unnoticed():
    """A DISCOVERY tripwire, not an audience registry.

    Most of the ~39 `send_notification_email` sites in the tree are
    legitimately unguarded -- everything addressed to a venue's own team,
    and the whole transactional side, where a booking confirmation has to
    reach the people on the gig. Declaring an audience for all of them
    would be a hand-written copy of a belief about 38 call sites nobody
    has audited, which is how `TEMPLATE_VARS` came to advertise 25
    variables that did not exist. So this pins the COUNT: a new site
    reddens it, and whoever adds it decides then whether it is
    artist-facing.
    """
    rels = sorted(
        str(p.relative_to(ROOT))
        for p in (ROOT / "backend").rglob("*.py")
    )
    total, guarded = 0, 0
    for rel in rels:
        for call in _send_sites(rel):
            total += 1
            if "venue_id=" in call:
                guarded += 1
    assert (total, guarded) == (39, 4), (
        f"send_notification_email sites moved: {total} total, {guarded} "
        f"carrying venue_id (expected 39 and 4). If you ADDED one, decide "
        f"whether it is artist-facing -- if the recipient is an artist it "
        f"must pass venue_id= or a demo venue will mail a real musician "
        f"-- then update these numbers.")
