"""`artists.booking_contact` is printed verbatim, so it must never be an id.

The Booking Contact dropdown's `<option value>` is a USER ID -- that is how a
band delegates to a bandmate or agent, and `artist.edit.js` PUTs that id
straight to `/artists/{id}`. But the column is read VERBATIM on both sides:
`artist-profile-init.js` renders `Booking: <value>` on the PUBLIC profile, and
the venue-side UI prints the field as-is. Nothing downstream resolved it, so
the first act to name a bandmate would have published `Booking: 7` and lost
its contact line entirely.

Why production shows no sign of it: the dropdown could not write an id until
the Oct 2026 fix (it read `body.users` against an endpoint returning a bare
array, so the list always fell back to the owner alone). The defect was
simply never reachable -- zero numeric values exist today. That is the
"unreachable but wrong" shape, not evidence the code is fine.

The resolver fails CLOSED on a user who is not on the act, because the
resolved value becomes that person's name, email and phone on a PUBLIC page.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.routes.artists import (
    _resolve_booking_contact,
    _default_booking_contact,
)


def _mk_user(db, uid, first, last, email, phone):
    # `password_hash` is the FIXTURE's column, not production's. Production
    # and `models.py` both carry `password` and the string "password_hash"
    # appears nowhere in `backend/` -- but conftest declares
    # `password_hash VARCHAR NOT NULL`, so a production-shaped insert
    # (`password` alone) is rejected here. 85 test files already write it,
    # so this follows them rather than starting a rename.
    db.execute(text(
        "INSERT INTO users (id, email, password_hash, first_name, last_name, "
        "phone) VALUES (:i, :e, 'x', :f, :l, :p)"),
        {"i": uid, "e": email, "f": first, "l": last, "p": phone})


def _mk_artist(db, aid, owner_id):
    db.execute(text("INSERT INTO artists (id, user_id, name) "
                    "VALUES (:i, :u, 'Test Act')"), {"i": aid, "u": owner_id})


@pytest.fixture
def act(db):
    _mk_user(db, 901, "Ada", "Owner", "ada@example.com", "555-0101")
    _mk_user(db, 902, "Ben", "Member", "ben@example.com", "555-0202")
    _mk_user(db, 903, "Cal", "Stranger", "cal@example.com", "555-0303")
    _mk_artist(db, 801, 901)
    db.execute(text(
        "INSERT INTO entity_users (user_id, entity_type, entity_id, role) "
        "VALUES (902, 'artist', 801, 'member')"))
    db.commit()
    return 801


def test_the_owners_id_becomes_a_readable_contact(db, act):
    got = _resolve_booking_contact(db, act, "901")
    assert got == "Ada Owner - ada@example.com - 555-0101"
    assert not got.strip().isdigit()


def test_a_bandmates_id_resolves_too(db, act):
    """The whole point of the dropdown -- delegation must keep working."""
    assert _resolve_booking_contact(db, act, "902") == \
        "Ben Member - ben@example.com - 555-0202"


def test_a_user_not_on_the_act_is_REFUSED(db, act):
    """Fails closed: this value is published, so never guess at it."""
    with pytest.raises(HTTPException) as e:
        _resolve_booking_contact(db, act, "903")
    assert e.value.status_code == 400
    with pytest.raises(HTTPException):
        _resolve_booking_contact(db, act, "99999")   # no such user at all


def test_an_already_formatted_string_passes_through(db, act):
    """Signup and the add-another modal write the string directly."""
    s = "Ada Owner - ada@example.com - 555-0101"
    assert _resolve_booking_contact(db, act, s) == s


def test_none_and_empty_are_left_alone(db, act):
    """None means "not supplied" to the UPDATE's COALESCE; "" clears."""
    assert _resolve_booking_contact(db, act, None) is None
    assert _resolve_booking_contact(db, act, "") == ""


def test_it_is_spelled_exactly_like_the_signup_default(db, act):
    """Two writers, one string -- the venue UI prints this verbatim, so a
    contact set from the dropdown must read identically to one from signup."""
    assert _resolve_booking_contact(db, act, "901") == \
        _default_booking_contact(db, 901)


def test_the_editor_discloses_that_this_is_public():
    """The field is auto-filled from the account at signup and is rendered on
    the public profile; the owner's 2026-12-18 call was to say so plainly."""
    import pathlib
    html = pathlib.Path("app/artist-edit.html").read_text()
    i = html.index(">Booking Contact<")
    j = html.index('id="booking_contact"', i)
    section = html[i:j]
    assert "publicly" in section.lower(), (
        "the Booking Contact field must state that it is shown publicly, "
        "and the notice must sit ABOVE the control (between the heading and "
        "the select) so it is read before the choice is made")


def test_update_artist_actually_calls_the_resolver():
    """The bug was in the CALL SITE, not the helper.

    Every behavioral test above calls `_resolve_booking_contact` itself, so
    deleting its one use in `update_artist` leaves them all green while the
    raw id goes straight back into the column. Read the call out of the AST,
    inside that function, the same way
    `test_each_signature_page_names_its_own_party.py` has to.
    """
    import ast
    import pathlib as _pl
    src = _pl.Path("backend/routes/artists.py").read_text()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
              and n.name == "update_artist")
    called = {
        (c.func.attr if isinstance(c.func, ast.Attribute)
         else getattr(c.func, "id", ""))
        for c in ast.walk(fn) if isinstance(c, ast.Call)
    }
    assert "_resolve_booking_contact" in called, (
        "update_artist no longer resolves booking_contact, so the editor's "
        "user_id is stored raw and the public profile renders 'Booking: 7'")

    # ...and the raw value must not ALSO be bound anywhere in that function,
    # which is how a resolver gets added beside the bug instead of in place
    # of it.
    body = ast.get_source_segment(src, fn) or ""
    assert '"booking_contact": data.get("booking_contact")' not in body, (
        "the raw payload value is still bound for booking_contact -- the "
        "resolver was added alongside the defect rather than replacing it")
