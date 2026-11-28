"""The Activity Center line for an offer has to say WHICH act.

2026-11-28, the owner, from the venue demo, minutes after pressing
"Confirm & Offer It" on a showcase pitch:

  *"i just accepted an offer at top of calendar page, and not sure now it
  was for an artist instead"*

Nothing was wrong with what the button did -- it created the night on the
venue's calendar and sent the offer to the act, exactly as its copy said.
What they then read, in the Activity Center, was:

    Offer from Venue Demo - 2026-12-03
    You've got 24 hours to accept or decline. Open the Calendar page to
    respond.

That line does not name the act. The account owns three (Fridays Past,
Fifty Proof, Test Artist New) and only one of them had been offered the
night, so the honest reading of that sentence is "one of your acts has an
offer somewhere". `_create_artist_notification` took `artist_id` purely as
the fan-out key and never wrote it to the row -- which also meant
`/api/notifications` had nothing to join `artists.name` off, so neither
renderer could hyperlink the act or draw a link that did not guess one.

This is the same rule as every endpoint that must not resolve an act by
itself: name the act on screen. The sibling lines added a day earlier
(offer moved, offer withdrawn) already passed `artist_id`; this one, the
original, never had.

The deliberate non-assertion: the Pending Offers banner was always right
-- `/api/me/hold-offers` is account-wide and selects `a.name`, and the
card renders "Offered to <act>". The banner is the primary surface and
this is the backup channel, which is exactly why it went six months
without being noticed.
"""
import io
import re

import pytest
from sqlalchemy import text

from backend.services import venue_lineup as vl

from tests.test_the_night_moved_under_them import night  # noqa: F401
from tests.test_an_offer_out_when_the_night_moves import no_transport  # noqa: F401


@pytest.fixture
def two_acts(db, night):
    """User 401 owns a SECOND act, so "which one?" is a real question.

    The bug is invisible on a one-act account -- the reader supplies the
    only possible answer themselves. That is how it survived: the owner
    of three acts is the unusual case, and also the only person who could
    see it.
    """
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, artist_type,
                             band_formats, styles)
        VALUES (413, 401, 'The Other Act', 'Shawnee', 'OK', 'Live Band',
                'Full Band', 'Rock')"""))
    db.commit()
    return night


def _offer(db, w):
    vl.pick(db, w["venue"], w["gig"], w["head"], slot_id=w["slot_head"])
    rep = vl.finalize(db, w["venue"], gig_ids=[w["gig"]],
                      artist_ids=[w["head"]])
    assert rep["sent_count"] == 1, rep
    db.commit()


def _lines(db, user_id=401):
    return db.execute(
        text("""SELECT id, title, message, gig_id, venue_id, artist_id
                  FROM notifications
                 WHERE user_id = :u AND notification_type = 'hold_offer'
                 ORDER BY id DESC"""),
        {"u": user_id}).mappings().all()


# ── the row carries the act ──────────────────────────────────────────────

def test_the_offer_line_is_stamped_with_the_act(db, two_acts, no_transport):
    _offer(db, two_acts)
    rows = _lines(db)
    assert len(rows) == 1, [dict(r) for r in rows]
    r = rows[0]
    assert r["artist_id"] == two_acts["head"], dict(r)
    assert r["venue_id"] == two_acts["venue"], dict(r)
    assert r["gig_id"] == two_acts["gig"], dict(r)


def test_the_title_names_the_act(db, two_acts, no_transport):
    """The title is the only part of the line that is always on screen:
    the dropdown shows it in bold and the panel leads with it. It is
    rendered escaped, with no link substitution, so the act's name has to
    be IN it -- not merely available to a renderer."""
    _offer(db, two_acts)
    title = _lines(db)[0]["title"]
    assert "Headline Act" in title, title
    assert "Roster Room" in title, title
    assert "The Other Act" not in title, title


def test_the_body_names_the_act_too_so_it_can_be_linked(db, two_acts,
                                                        no_transport):
    """`message` is the one string both renderers substitute links into
    (`activity-center.js`'s `linkify`, `notifications-all.js`'s replace),
    and each one keys off the name text matching the joined row. A body
    that never says the name gets no link however well the row is
    stamped."""
    _offer(db, two_acts)
    msg = _lines(db)[0]["message"]
    assert "Headline Act" in msg, msg
    assert "Roster Room" in msg, msg


@pytest.mark.parametrize("hours,label", [(24, "24 hours"), (168, "1 week"),
                                         (72, "3 days")])
def test_the_deadline_in_the_line_is_the_window_the_venue_chose(
        db, two_acts, no_transport, hours, label):
    """The deadline is a duration on the ROW, not a sentence.

    The window is chosen per SEND, so this line has to render whatever
    `finalize` was given -- the failure this guards against is the one
    that already happened four times elsewhere: a literal "24 hours"
    surviving in prose after the number became the venue's choice. The
    24-hour case is the default and would pass against a hardcoded
    string, which is why the other two are here.
    """
    vl.pick(db, two_acts["venue"], two_acts["gig"], two_acts["head"],
            slot_id=two_acts["slot_head"])
    rep = vl.finalize(db, two_acts["venue"], gig_ids=[two_acts["gig"]],
                      artist_ids=[two_acts["head"]], window_hours=hours)
    assert rep["sent_count"] == 1, rep
    db.commit()
    msg = _lines(db)[0]["message"]
    assert label in msg, (hours, msg)


def test_every_user_with_access_gets_a_named_line(db, two_acts,
                                                  no_transport):
    """The fan-out is per entity-user and that behavior is unchanged --
    what changed is that each row now says which act. A band whose
    secondary booker handles offers reads the same sentence."""
    db.execute(text("""INSERT INTO users (id, first_name, last_name, email,
                                          password_hash)
                       VALUES (404, 'Second', 'Booker', 'sb@t.test', 'h')"""))
    db.execute(text("""INSERT INTO entity_users
                           (entity_type, entity_id, user_id, role)
                       VALUES ('artist', 410, 404, 'member')"""))
    db.commit()
    _offer(db, two_acts)
    for uid in (401, 404):
        rows = _lines(db, uid)
        assert len(rows) == 1, (uid, [dict(r) for r in rows])
        assert rows[0]["artist_id"] == 410, (uid, dict(rows[0]))
        assert "Headline Act" in rows[0]["title"], (uid, rows[0]["title"])


# ── and it must not tell the reader where to click ─────────────────────

#: Words that only make sense to one of the two readers. The Activity
#: Center is per USER, not per entity, so a sentence cannot be gated on
#: who is looking at it.
_NAV = re.compile(r"\b(page|tab|banner|dropdown|menu|sidebar|button|click|"
                  r"navigate)\b", re.I)


def test_the_line_sends_nobody_anywhere(db, two_acts, no_transport):
    """2026-11-28, the owner, reading the ACT's offer line in the VENUE's
    Activity Center: *"venue user doesnt need to see where the artist
    should click to respond"*.

    Notifications are stored per `user_id`, not per entity, and
    `activity-center.js` loads on the venue page as well as the artist
    one -- so on any account that owns a venue and an act, and that is
    every demo, the venue reads this exact row. The body said *"Respond
    from the Pending Offers banner on the Book Gigs page"*, which is
    directions to a surface the reader may not be on, for an action that
    is not theirs.

    A sentence cannot be gated on the reader; a LINK can, and is
    (`!this.isVenue`). So the body states the fact and stops.
    """
    _offer(db, two_acts)
    r = _lines(db)[0]
    for field in ("title", "message"):
        hit = _NAV.search(r[field] or "")
        assert not hit, (field, hit.group(0), r[field])


def test_the_series_line_sends_nobody_anywhere_either(db):
    """The series line had the same sentence and no `gig_id` to hang a
    Respond link on, so it is the one case with no in-app route back at
    all -- deliberately. The act holds the email, which carries its own
    pick and decline links; this row exists to say the offer is out."""
    src = io.open("backend/services/gig_hold.py", encoding="utf-8").read()
    i = src.index('f"{_s_act} — series offer from')
    body = src[i:src.index("venue_id=", i)]
    hit = _NAV.search(body.replace("_s_act", ""))
    assert not hit, (hit.group(0) if hit else None, body)


# ── the venue's copy of the same type must not get the act's link ───────

def test_the_respond_link_is_guarded_against_the_venue_panel(db):
    """`hold_offer` is not the act's type alone -- `venue_lineup` writes
    rows of it to the venue team as well (`notify_venue_team`), and both
    pages load `activity-center.js`. So the Respond link has to be gated
    on the viewer, not only on the row having an `artist_id`: the venue's
    copy carries one too, and a Respond button there would send the venue
    off to the artist calendar.

    Read from source because the guard is a branch no Python test can
    reach; it is a pin on the invariant, not coverage of the renderer.
    """
    js = io.open("app/static/js/activity-center.js", encoding="utf-8").read()
    i = js.index("case 'hold_offer':")
    block = js[i:js.index("case 'contract_awaiting_venue':", i)]
    assert "!this.isVenue" in block, block
    assert "artist-book-gigs.html" in block, block
    assert "artist_id=${_aid}" in block, block
    assert "open_gig=" in block, block


def test_the_series_line_carries_no_gig_and_still_names_the_act(db):
    """A series offer is ONE token across every eligible night, so there
    is no single gig to point a Respond link at -- stamping one would
    offer a date the act was never offered on its own. It names the act
    and the venue and stops there."""
    src = io.open("backend/services/gig_hold.py", encoding="utf-8").read()
    i = src.index('f"{_s_act} — series offer from')
    block = src[max(0, i - 700):i + 500]
    assert "gig_id=" not in block.split("_create_artist_notification(")[-1], \
        "a series line was stamped with one night's gig_id"
    assert "venue_id=" in block
