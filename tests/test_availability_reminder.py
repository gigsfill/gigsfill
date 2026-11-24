"""Weekly "update your availability" reminder.

The trigger is the coverage horizon, not the last time someone clicked. Those
differ in ways that matter: last-activity nags a member who sat down last
month and marked a whole year, while the horizon asks the question that
actually matters — do we know whether this member is free over the window
venues are booking into?
"""

import re
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
SVC = ROOT / "backend" / "services" / "availability_reminder.py"
ROUTES = ROOT / "backend" / "routes" / "availability.py"


def test_the_trigger_is_the_horizon_not_the_last_click():
    src = SVC.read_text()
    fn = src[src.index("def members_needing_reminder"):src.index("def bands_for")]
    assert "MAX(d.day)" in fn, "not measuring how far ahead they are covered"
    assert "created_at" not in fn, "fell back to last-activity"


def test_a_member_with_nothing_marked_is_still_asked():
    """No marks is not the same as "available" — it means we cannot tell.
    The copy has to say that rather than assuming either way."""
    src = SVC.read_text()
    sentence = src[src.index("def _horizon_sentence"):][:700]
    assert "no idea which dates to avoid" in sentence


def test_an_always_free_member_can_stop_the_reminder():
    """Someone genuinely free for months has nothing to mark, so their horizon
    never moves. Without an acknowledgement this chases them forever on
    exactly the evidence that they are available."""
    src = SVC.read_text()
    assert "ACK_QUIET_DAYS" in src and "def record_ack" in src
    fn = src[src.index("def members_needing_reminder"):src.index("def bands_for")]
    assert "last_ack" in fn, "acknowledgement is recorded but never honoured"
    assert "MAX_UNANSWERED" in fn, "no cap on unanswered reminders"


def test_engagement_resets_the_unanswered_counter():
    """A member who ignored five emails then finally marked days should not be
    silenced after one more lapse."""
    assert "send_count = 0" in ROUTES.read_text()
    assert "def clear_on_update" in SVC.read_text()


def test_the_ack_token_cannot_be_forged_or_reused_elsewhere():
    src = SVC.read_text()
    assert '_ACK_SALT = "availability-all-clear"' in src, "shares a salt with another flow"
    assert "_ACK_MAX_AGE" in src, "a leaked link would work forever"
    fn = src[src.index("def read_ack_token"):][:400]
    assert "max_age=_ACK_MAX_AGE" in fn
    assert "return None" in fn, "invalid tokens must not raise into the route"


def test_the_ack_page_distinguishes_a_bad_link_from_a_failed_save():
    """Telling someone their good link is invalid sends them hunting for a
    problem that is ours."""
    src = ROUTES.read_text()
    fn = src[src.index("def availability_all_clear"):]
    assert "Link not valid" in fn and "Couldn't save that" in fn and "All clear" in fn


def test_a_missing_template_does_not_raise():
    """get_template falls back to a `notification_type` column this schema
    does not have, so a missing row raises rather than returning None."""
    src = SVC.read_text()
    blk = src[src.index("def send_availability_reminders"):][:900]
    assert "except Exception:" in blk and "tpl = None" in blk


def test_email_preferences_are_respected():
    src = SVC.read_text()
    assert "email_preferences" in src


def test_reminder_state_is_cleaned_up_with_the_user():
    for p in ("backend/routes/me.py", "backend/routes/admin.py"):
        assert "availability_reminders" in (ROOT / p).read_text(), p


def test_the_job_is_idempotent_per_tick():
    """It runs on every scheduler tick, so a gate and last_sent_at both have
    to hold.

    The gate was widened on 2026-10-05 from a single hour to Mon-Wed from
    10:00, because one hourly tick was the only chance the job got each week.
    That makes the per-member gap load-bearing rather than belt-and-braces:
    without it the wider window would send every hour for three days."""
    sched = (ROOT / "backend" / "scheduler.py").read_text()
    fn = sched[sched.index("def _send_availability_reminders"):][:2200]
    assert "local.hour < 10 or local.weekday() > 2" in fn, "the gate is gone"
    assert "MIN_GAP_DAYS" in SVC.read_text()


def test_html_bearing_variables_are_allow_listed():
    """render_template HTML-escapes every value unless the key is in
    _SCHED_HTML_SAFE_KEYS. The date list was passed as markup under a key
    that was not, so the first real email showed raw <ul><li> tags where the
    dates should have been.

    The convention is an _html suffix on anything carrying markup, so the
    name itself says the escaping is being skipped deliberately."""
    # 2026-11-24: the allowlist moved. Three renderers each kept a
    # hand-copied set under a "keep this in sync" comment and drifted
    # three times (`venue_address_link` mailed as literal markup for six
    # months), so there is now ONE set in `backend/email_html_safe.py`
    # that each of them references. Reading it from there is also the
    # stronger check -- this test used to pass if the key was on the
    # scheduler's copy alone, which is exactly how the drift hid.
    safe = (ROOT / "backend" / "email_html_safe.py").read_text()
    svc = SVC.read_text()

    block = svc[svc.index("variables = {"):svc.index("subject = render_template")]
    for key in re.findall(r'"(\w+)":', block):
        if key.endswith("_html") or key.endswith("_url"):
            assert f'"{key}"' in safe, f"{key} carries markup but is escaped"

    # And nothing passes markup under a name that hides it.
    assert "marked_block" not in svc, "pre-rename name is back"
    assert '"marked_days_html"' in svc


def test_the_template_and_the_sender_agree_on_variable_names():
    """A renamed variable that is only half-renamed leaves {{placeholder}}
    text sitting in a sent email."""
    tpl_src = (ROOT / "backend" / "email_templates.py").read_text()
    body = tpl_src[tpl_src.index('"member_availability_reminder"'):]
    body = body[:body.index("\n    },")]
    used = set(re.findall(r"{{(\w+)}}", body))
    svc = SVC.read_text()
    block = svc[svc.index("variables = {"):svc.index("subject = render_template")]
    supplied = set(re.findall(r'"(\w+)":', block))
    assert used <= supplied, f"template wants {sorted(used - supplied)}"


# ── The weekly nudge must not depend on catching one tick ──────────────────

def test_the_send_window_is_wider_than_a_single_tick():
    """2026-10-05. The gate was `weekday() != 0 or hour != 10`, and the email
    scheduler ticks hourly — so exactly ONE tick per week fell inside it. Miss
    that tick (a restart, or an exception in an earlier job in the same run)
    and the whole week was skipped, with nothing logged to say so.

    Widened to 10:00 onward, Monday through Wednesday. Repeats cannot happen:
    members_needing_reminder excludes anyone sent within MIN_GAP_DAYS."""
    src = (Path(__file__).resolve().parent.parent / "backend" / "scheduler.py").read_text()
    i = src.index("def _send_availability_reminders():")
    fn = src[i:i + 2200]
    assert "local.hour != 10" not in fn, "back to a single-tick window"
    assert "local.hour < 10 or local.weekday() > 2" in fn


def test_repeat_sends_are_impossible_within_the_week():
    """What makes the wider window safe. If this gap ever goes, the window has
    to narrow again or members get a reminder every hour for three days."""
    from backend.services import availability_reminder as ar
    assert ar.MIN_GAP_DAYS >= 7, \
        "the send window spans 3 days; a shorter gap would allow repeats"


def test_the_catch_up_tail_stops_before_the_weekend():
    """A weekly nudge arriving on Friday is not the weekly nudge. Wednesday is
    the last day it may go out."""
    def fires(weekday, hour):
        return not (hour < 10 or weekday > 2)
    assert fires(0, 10) and fires(1, 10) and fires(2, 10)      # Mon-Wed
    assert not fires(3, 10) and not fires(6, 10)               # Thu, Sun
    assert not fires(0, 9) and not fires(1, 2)                 # never before 10


def test_a_date_in_another_year_carries_the_year():
    """The reminder goes weekly and the calendar runs 13 months ahead, so a
    December send listing "Jan 3" is genuinely ambiguous. The year appears
    only when it is not the current one — putting it on every line would be
    noise on the part of the email people actually read."""
    src = SVC.read_text()
    i = src.index("def fmt(d):")
    fn = src[i:i + 260]
    assert "d.year == this_year" in fn
    assert 'f"{base}, {d.year}"' in fn


def test_the_greeting_never_falls_back_to_an_email_address():
    """`name` is COALESCE(full name, email) because every other use of it
    wants something rather than nothing. A greeting does not: "Hi
    jeff.carta@gmail.com" is worse than no name at all."""
    src = SVC.read_text()
    assert "first_name" in src, "no first name is selected"
    assert '(m["first_name"] or "there")' in src, \
        "the greeting is back to the full-name-or-email field"


def test_the_selection_query_actually_runs(db):
    """The SELECT and the row unpack are positional. Adding a column to one
    without the other raises ValueError at run time — inside the scheduler
    thread, where the only symptom is a reminder that silently never goes.
    That happened while adding first_name on 2026-10-05.

    Running the query is the only check that catches it; counting aliases in
    the source does not, because three of the columns are subqueries that
    carry no AS.
    """
    from backend.services import availability_reminder as ar
    import datetime

    # The member has to actually be in a band, or the query returns no rows,
    # the unpack never executes and this test passes while blind — which is
    # exactly what the first version of it did.
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password_hash)
        VALUES (91, 'Nina', 'Reyes', 'nina@test.com', 'h')
    """))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state)
        VALUES (71, 91, 'Nina and the Reyes', 'Austin', 'TX')
    """))
    db.commit()
    cur = db.connection().connection.cursor()

    rows = ar.members_needing_reminder(cur, today=datetime.date.today())
    assert rows, "the fixture member should be due — nothing marked, never reminded"
    assert any(r["user_id"] == 91 for r in rows)
    r = [x for x in rows if x["user_id"] == 91][0]
    assert r["first_name"] == "Nina", "the greeting field is wrong or missing"
