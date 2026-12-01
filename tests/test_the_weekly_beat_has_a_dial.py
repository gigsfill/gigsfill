"""The two weekly-update knobs are reachable from the admin page.

2026-12-01, found on the dive. Both digests shipped with
`open_gig_digest_frequency` and `weekly_digest_weekday` seeded in
`db.py` and reachable from NOWHERE: not in the admin GET response, not in
the PUT whitelist, and with no control on the page. The same "switch
nobody could reach" this page was fixed for earlier the same day -- which
is why this file exists rather than a note in the doc.

The three layers are asserted separately because each one failing looks
different: no GET is a control that always shows the default, no PUT is a
control that silently does nothing, and no control is a setting only a
`sqlite3` prompt can change.
"""
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
KEYS = ("open_gig_digest_frequency", "weekly_digest_weekday",
        # The two master switches and their hours, added the same day for
        # the same reason: `get_digest_stats` REPORTED the artist pair and
        # nothing set it, and the venue pair was not in `admin.py` at all.
        # Both pairs are read by their sender, so they were real switches
        # reachable only from a `sqlite3` prompt.
        "open_gig_daily_digest_enabled", "open_gig_daily_digest_hour",
        "venue_weekly_digest_enabled", "venue_weekly_digest_hour")
IDS = {"open_gig_digest_frequency": "openGigDigestFrequency",
       "weekly_digest_weekday": "weeklyDigestWeekday",
       "open_gig_daily_digest_enabled": "artistDigestEnabled",
       "open_gig_daily_digest_hour": "artistDigestHour",
       "venue_weekly_digest_enabled": "venueDigestEnabled",
       "venue_weekly_digest_hour": "venueDigestHour"}

#: Who actually reads each key. A control for a setting nothing honors is
#: worse than no control -- it is a switch that reports success and
#: changes nothing, which is the shape of the affiliate "Recommend"
#: toggle this page was fixed for earlier the same day.
HONORED_BY = {
    "open_gig_digest_frequency": "backend/services/open_gig_digest.py",
    "weekly_digest_weekday": "backend/services/venue_digest.py",
    "open_gig_daily_digest_enabled": "backend/services/open_gig_digest.py",
    "open_gig_daily_digest_hour": "backend/services/open_gig_digest.py",
    "venue_weekly_digest_enabled": "backend/services/venue_digest.py",
    "venue_weekly_digest_hour": "backend/services/venue_digest.py",
}


@pytest.fixture(scope="module")
def admin_py():
    return (ROOT / "backend/routes/admin.py").read_text()


@pytest.fixture(scope="module")
def platform_js():
    return (ROOT / "app/static/js/admin-platform.js").read_text()


@pytest.fixture(scope="module")
def admin_html():
    return (ROOT / "app/admin.html").read_text()


@pytest.mark.parametrize("key", KEYS)
def test_the_setting_is_seeded(key):
    """The premise. If it stopped being seeded the default would come from
    whichever reader guessed, and the three readers do not agree."""
    assert key in (ROOT / "backend/db.py").read_text(), (
        f"{key} is no longer seeded -- has it been renamed?")


@pytest.mark.parametrize("key", KEYS)
def test_the_admin_get_returns_it(admin_py, key):
    body = admin_py[admin_py.index("def get_settings"):]
    body = body[:body.index("async def update_settings")]
    assert f"'{key}'" in body, (
        f"{key} is not in the settings GET, so its control can only ever "
        f"show the default no matter what is stored")


@pytest.mark.parametrize("key", KEYS)
def test_the_admin_put_accepts_it(admin_py, key):
    body = admin_py[admin_py.index("async def update_settings"):]
    body = body[:body.index("key_mapping") + 4000]
    assert f"'{key}'" in body, (
        f"{key} is not in the PUT whitelist, so saving it is a no-op the "
        f"page reports as success")


@pytest.mark.parametrize("key", KEYS)
def test_the_page_has_a_control_for_it(admin_html, key):
    el = IDS[key]
    assert f'id="{el}"' in admin_html, (
        f"{key} has no control, so only a sqlite3 prompt can change it")


@pytest.mark.parametrize("key", KEYS)
def test_something_actually_honors_it(key):
    """A control for a setting nothing reads is a switch that reports
    success and changes nothing.

    Matched as a WHOLE quoted key, not as a substring: a mutation
    renaming `venue_weekly_digest_enabled` to
    `venue_weekly_digest_enabled_x` survived a plain `in`, the original
    name still being a prefix of the new one. The reader looks the key up
    by its exact string, so that is what has to be present.
    """
    src = (ROOT / HONORED_BY[key]).read_text()
    assert re.search(r"""["']%s["']""" % re.escape(key), src), (
        f"{key} now has a control on the admin page and nothing reads it "
        f"under that exact name")


@pytest.mark.parametrize("key", KEYS)
def test_the_control_is_read_and_written_by_the_js(platform_js, key):
    el = IDS[key]
    assert f"set('{el}'" in platform_js, f"{el} is never populated on load"
    assert f"'{el}'" in platform_js and key in platform_js, (
        f"{el} is never sent on save")
    # The save goes through `push`, which is what trims and skips blanks.
    pushes = re.findall(r"push\(payload,\s*'(\w+)',\s*'(\w+)'\)", platform_js)
    assert (el, key) in pushes, (
        f"{el} is not pushed to {key} -- a control wired to the wrong key "
        f"writes somebody else's setting")


def test_an_hour_box_cannot_ask_for_an_hour_that_does_not_exist(admin_html):
    """`due_venues` compares the venue's wall hour against this integer.
    A 24 or a -1 is never reached, so the digest would simply stop, with
    nothing in the log saying why."""
    for el in ("artistDigestHour", "venueDigestHour"):
        block = admin_html[admin_html.index(f'id="{el}"'):]
        block = block[:block.index(">") + 1]
        assert 'type="number"' in block, f"{el} is not a number box"
        assert 'min="0"' in block and 'max="23"' in block, block


def test_each_switch_offers_only_true_and_false(admin_html):
    """Both senders test `in ("true", "1")`, so any third value is
    silently OFF."""
    import re as _re
    for el in ("artistDigestEnabled", "venueDigestEnabled"):
        block = admin_html[admin_html.index(f'id="{el}"'):]
        block = block[:block.index("</select>")]
        assert sorted(_re.findall(r'value="(\w+)"', block)) == ["false", "true"]


def test_the_hour_label_says_whose_clock_each_one_is(admin_html):
    """They are different clocks: the artist's is the READER's own and the
    venue's is the VENUE's, resolved through `VenueClock`. A single
    unqualified "send hour" on a UTC droplet is CLAUDE.md's three-clocks
    bug waiting to be reintroduced."""
    for el, whose in (("artistDigestHour", "reader"),
                      ("venueDigestHour", "venue")):
        i = admin_html.index(f'id="{el}"')
        label = admin_html[admin_html.rindex("<label", 0, i):i].lower()
        # The word "clock" is the load-bearing half. Asserting only the
        # OWNER let a mutation to plain "Venue send hour" pass, the word
        # "venue" already being in the label naming which digest it is.
        assert "clock" in label, (
            f"{el}'s label names an hour without saying it is on anybody's "
            f"clock: {label}")
        assert whose in label, (
            f"{el}'s label says 'clock' without saying WHOSE: {label}")


def test_the_weekday_options_cover_the_week_in_the_order_python_uses(
        admin_html):
    """`date.weekday()` is Monday=0, and `due_venues` compares against it
    directly. A dropdown numbered Sunday-first would silently shift every
    send by a day."""
    block = admin_html[admin_html.index('id="weeklyDigestWeekday"'):]
    block = block[:block.index("</select>")]
    pairs = re.findall(r'value="(\d)"[^>]*>([A-Za-z]+)', block)
    assert pairs == [("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"),
                     ("3", "Thursday"), ("4", "Friday"), ("5", "Saturday"),
                     ("6", "Sunday")], pairs


def test_the_frequency_offers_exactly_the_two_values_the_code_reads(
        admin_html):
    """A third option would be accepted by the PUT and then fall through
    every reader's `== 'daily'` test to the weekly branch."""
    block = admin_html[admin_html.index('id="openGigDigestFrequency"'):]
    block = block[:block.index("</select>")]
    assert sorted(re.findall(r'value="(\w+)"', block)) == ["daily", "weekly"]


def test_the_note_says_the_weekday_is_ignored_on_a_daily_beat(platform_js):
    """Two dropdowns where one sometimes does nothing is a promise the
    page does not keep. The daily branch has to say so."""
    fn = platform_js[platform_js.index("function gfPaintDigestNote"):]
    fn = fn[:fn.index("window.gfPaintDigestNote")]
    daily = fn[fn.index("'daily'"):]
    assert "ignored" in daily, (
        "the daily branch does not say the day above stops applying")


def test_the_note_says_whose_clock_6am_is(platform_js):
    """This droplet runs UTC, which is already Monday for eight hours of
    every US Sunday evening. "Monday at 6" without whose clock is the bug
    CLAUDE.md's three-clocks note is about."""
    fn = platform_js[platform_js.index("function gfPaintDigestNote"):]
    fn = fn[:fn.index("window.gfPaintDigestNote")]
    weekly = fn.rsplit("} else {", 1)[-1]
    assert "6am" in weekly
    assert "reader" in weekly.lower(), (
        "the note names an hour without saying whose clock it is on")


def test_the_page_loading_the_control_also_loads_its_script(admin_html):
    """A `typeof` guard with a stale script is the worst case: the guard
    falls through, nothing paints, and the fix is silently inert."""
    assert "admin-platform.js?v=" in admin_html, (
        "the control's script is not cache-busted on this page")
