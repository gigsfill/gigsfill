"""Who a showcase asks: the list is the control.

2026-11-21, the owner: *"artist creating showcase gig, option is Everyone on
my list (2), but user cant see these names or choose to unselect some"*, then
*"just list them and user can uncheck the ones they dont want"*, then *"get
rid of everyone on my lost...choose who has them all and preselected"*.

The picker already existed, behind a "Choose Who" radio, and nothing said the
names were in there -- the artist got a count and no roster. Diagnosed before
changing anything: the endpoint and the data were both correct (two contacts,
neither unsubscribed nor bounced, `mailable: 2`), so this was never a bug in
the usual sense. It was a control nobody could find.

The behavior lives in `tests/js/showcase_recipient_list_dom.js`, which drives
the real functions in jsdom. Checked HERE is the part that has to stay true
on the server side, and the deploy.
"""
import os
import re
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
JS = os.path.join(APP, "static", "js", "artist-external-gigs.js")
PAGE = os.path.join(APP, "artist-book-gigs.html")


def test_the_recipient_radios_are_gone():
    page = open(PAGE, encoding="utf-8").read()
    assert 'name="extGigScWho"' not in page, (
        "a recipient radio is still rendered; the list is meant to BE the "
        "control now")
    assert 'id="extGigScPicker" style="display:none;"' not in page, (
        "the list is hidden again, which is the state the owner could not "
        "find his contacts in")


def test_the_contacts_endpoint_returns_the_names_the_list_needs():
    """The picker renders `name || email` per row and filters on
    `unsubscribed_at` / `bounced`. All four fields have to travel or the
    rows render blank or wrongly included."""
    src = open(os.path.join(ROOT, "backend", "services", "artist_contacts.py"),
               encoding="utf-8").read()
    for field in ("email", "name", "unsubscribed_at", "bounced"):
        assert field in src, "artist_contacts no longer selects %s" % field


def test_an_untouched_long_list_still_reaches_everyone():
    """The one thing the removed radio genuinely carried. "Everyone On My
    List" sent NO `contact_ids`, letting the server mail everyone mailable.
    The browser fetches at most 500, so an artist with 600 who changed
    nothing must not be converted into 500 explicit ids -- that drops a
    hundred people with nothing on screen to say so.
    """
    js = open(JS, encoding="utf-8").read()
    body = js[js.index("function _scMode()"):]
    body = body[:body.index("\n  }") + 4]
    assert "_scTruncated" in body, (
        "_scMode no longer considers a truncated list, so a 600-person list "
        "would be silently capped at the 500 the browser holds")
    assert "'all'" in body and "'none'" in body and "'some'" in body, body
    # And the cap it relies on is still the one it was written against.
    assert "limit=500" in js, (
        "the fetch limit changed; _scMode's truncation branch is calibrated "
        "to it")


def test_nothing_points_at_the_deleted_option():
    """Three places named it: the radio, the label and the truncation note."""
    js = open(JS, encoding="utf-8").read()
    code = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    assert "Everyone On My List" not in code, (
        "the removed control is still named in live code: a sentence telling "
        "the artist to use a button that is gone")


def test_the_list_under_jsdom():
    res = subprocess.run(
        ["node", os.path.join("tests", "js", "showcase_recipient_list_dom.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "FAIL" not in res.stdout, res.stdout


def test_the_script_moved_its_cache_buster():
    page = open(PAGE, encoding="utf-8").read()
    m = re.findall(r"artist-external-gigs\.js\?v=(\d+)", page)
    assert m, "artist-external-gigs.js is not loaded with a version"
    assert len(set(m)) == 1, "served at %s on one page" % sorted(set(m))
    assert int(m[0]) >= 42, (
        "served at v=%s, below the v=42 this change needs" % m[0])
