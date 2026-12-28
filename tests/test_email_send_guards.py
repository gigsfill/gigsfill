"""A send that failed must not leave state saying it succeeded.

`EmailService._send_raw_email` reports failure by **returning False**, not by
raising. That is easy to miss, and twice on 2026-10-05 it was: the affiliate
recommend and resend paths both discarded the return and wrote their row
anyway. The consequences were not "a missing email" — the row claimed the
recipient address, so the next affiliate to recommend that venue was refused
as "already recommended", the sender saw it listed as Sent, and nothing had
arrived. The resend variant also spent one of the three resends allowed per
recipient and refreshed `sent_at`.

These tests stop that shape coming back. They are deliberately about the
*pattern* rather than those two call sites, because the next instance will be
somewhere else.
"""

import re
from pathlib import Path

ROUTES = Path(__file__).resolve().parent.parent / "backend" / "routes"
SERVICES = Path(__file__).resolve().parent.parent / "backend" / "services"

# How far after a send a write still counts as "recording that send".
_WINDOW = 1400
# Evidence the caller looked at the result, in the lines around the call.
_GUARD = re.compile(r"(sent_ok|if\s+send_email\(|if\s+not\s+\w*sent|=\s*bool\(\s*\w+\._send_raw_email)")
_WRITE = re.compile(r"(INSERT INTO (\w+)|UPDATE (\w+)\s+SET)")


def _unguarded_sends(path):
    """Call sites that write to the database after an unchecked send."""
    src = path.read_text()
    out = []
    for m in re.finditer(r"_send_raw_email\s*\(", src):
        near = src[max(0, m.start() - 240):m.start() + 80]
        if _GUARD.search(near):
            continue
        writes = _WRITE.findall(src[m.end():m.end() + _WINDOW])
        if writes:
            line = src[:m.start()].count("\n") + 1
            tables = sorted({w[1] or w[2] for w in writes})
            out.append(f"{path.name}:{line} writes {','.join(tables)}")
    return out


def test_no_route_records_a_send_it_never_checked():
    offenders = []
    for f in sorted(ROUTES.glob("*.py")):
        offenders += _unguarded_sends(f)
    assert not offenders, (
        "a failed send would still write state here: " + "; ".join(offenders))


def test_the_detector_would_have_caught_the_original_bug():
    """Guards against the test passing because the pattern stopped matching
    rather than because the code is correct — the way a source-text test
    quietly dies. Rebuilds the original shape and expects a hit."""
    import tempfile, os
    bad = (
        "def send_it(db):\n"
        "    es._send_raw_email(to_email=x, subject=s, html_body=b)\n"
        "    db.execute(text('''INSERT INTO affiliate_recommend_emails (a) VALUES (1)'''))\n"
    )
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "canary.py"
        p.write_text(bad)
        assert _unguarded_sends(p), "the detector no longer detects anything"


def test_the_reminder_schedulers_only_record_a_send_that_went():
    """The availability reminder marks a user as reminded; the gig-confirmation
    scheduler writes gig_email_log. Either one recording a send that failed
    loses that notification for good, because the row is what suppresses the
    retry."""
    avail = (SERVICES / "availability_reminder.py").read_text()
    i = avail.index("if send_email(")
    assert "mark_sent" in avail[i:i + 200], \
        "the availability reminder marks sent outside the success branch"

    sched = (Path(__file__).resolve().parent.parent / "backend" / "scheduler.py").read_text()
    # Anchored on the PROPERTY, not on the argument list. This used to pin
    # the literal `if send_email(smtp_config, _uemail, subject, body):`,
    # which broke on 2026-12-28 the moment that call gained a
    # `template_key` -- a red suite saying nothing about the guard it
    # exists to protect. The guard is that `gig_email_log` is written only
    # inside the branch where a send succeeded.
    j = sched.index("if send_email(smtp_config, _uemail,")
    block = sched[j:j + 1800]
    assert "_sent_any = True" in block, \
        "the confirmation sender no longer records whether anything went"
    assert "if _sent_any:" in block, \
        "gig_email_log is written without checking that anything was sent"
