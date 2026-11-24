"""An artist's own mailing list: parsing what they paste, and storing it.

2026-11-10. Artists arrive with their people already somewhere — a phone,
a Mailchimp export, a spreadsheet column, the To: line of an old email.
The import takes a blob and copes, because "export a CSV with these
headers" is a step most of them will not complete.

The storage tests guard one thing above all: these contacts belong to the
artist. An unsubscribe is permanent, a re-import cannot resurrect it, and
no query may cross from one artist's list to another's.
"""
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.services import artist_contacts as ac


# ── parsing ───────────────────────────────────────────────────────────────

def emails(blob):
    return [c["email"] for c in ac.parse_contacts(blob)["contacts"]]


def pairs(blob):
    return [(c["name"], c["email"]) for c in ac.parse_contacts(blob)["contacts"]]


def test_one_address_per_line():
    assert emails("jo@x.com\nsam@y.com\n\npat@z.com") == [
        "jo@x.com", "sam@y.com", "pat@z.com"]


def test_a_pasted_to_line():
    """What you get selecting the recipients of an old email."""
    assert emails("jo@x.com, sam@y.com; pat@z.com") == [
        "jo@x.com", "sam@y.com", "pat@z.com"]


def test_names_in_angle_brackets():
    assert pairs("Jo Blog <jo@x.com>\nSam Ray <sam@y.com>") == [
        ("Jo Blog", "jo@x.com"), ("Sam Ray", "sam@y.com")]


def test_a_mail_client_to_line_with_names_and_commas():
    """The hard one: commas separate the entries AND sit inside the names."""
    got = pairs('"Blog, Jo" <jo@x.com>, "Ray, Sam" <sam@y.com>')
    assert got == [("Jo Blog", "jo@x.com"), ("Sam Ray", "sam@y.com")]


def test_a_single_last_comma_first_is_not_two_contacts():
    """One address on the line means the comma is part of the name."""
    assert pairs("Blog, Jo <jo@x.com>") == [("Jo Blog", "jo@x.com")]


def test_name_after_the_address_in_parentheses():
    assert pairs("jo@x.com (Jo Blog)") == [("Jo Blog", "jo@x.com")]


def test_a_csv_row():
    assert pairs("Jo Blog,jo@x.com,555-1234\nSam Ray,sam@y.com,555-9999") == [
        ("Jo Blog", "jo@x.com"), ("Sam Ray", "sam@y.com")]


def test_tab_separated_from_a_spreadsheet():
    assert pairs("Jo Blog\tjo@x.com\nSam Ray\tsam@y.com") == [
        ("Jo Blog", "jo@x.com"), ("Sam Ray", "sam@y.com")]


def test_a_mailto_link():
    assert emails("mailto:jo@x.com") == ["jo@x.com"]


def test_addresses_are_lowercased():
    assert emails("Jo.Blog@Example.COM") == ["jo.blog@example.com"]


def test_plus_tags_and_dots_are_left_alone():
    """Two addresses that reach the same inbox are still two things the
    person typed. Merging them silently loses a contact."""
    assert emails("jo+gigs@x.com\njo@x.com") == ["jo+gigs@x.com", "jo@x.com"]


def test_the_same_address_twice_is_one_contact():
    assert emails("jo@x.com\nJO@X.COM\n jo@x.com ") == ["jo@x.com"]


def test_zero_width_junk_from_a_doc_is_stripped():
    assert emails("﻿jo@x.com​") == ["jo@x.com"]


def test_apostrophes_in_addresses_survive():
    """o'brien@ is a real address shape and must not be eaten by the
    quote-stripping that handles pasted \\"Name\\" <addr>."""
    assert emails("pat.o'brien@x.com") == ["pat.o'brien@x.com"]


def test_lines_with_no_address_are_reported_not_silently_dropped():
    out = ac.parse_contacts("jo@x.com\nphone only: 555-1234\nsam@y.com")
    assert [c["email"] for c in out["contacts"]] == ["jo@x.com", "sam@y.com"]
    assert out["skipped"] == ["phone only: 555-1234"]


def test_obvious_non_addresses_are_skipped():
    out = ac.parse_contacts("not-an-email\n@nope\nfoo@\n@bar.com\njo@x.com")
    assert [c["email"] for c in out["contacts"]] == ["jo@x.com"]
    assert len(out["skipped"]) == 4


def test_an_empty_paste_is_not_an_error():
    assert ac.parse_contacts("") == {"contacts": [], "skipped": [], "duplicates": 0}
    assert ac.parse_contacts(None)["contacts"] == []


def test_a_header_row_is_skipped_like_any_other_junk():
    out = ac.parse_contacts("Name,Email,Phone\nJo Blog,jo@x.com,555")
    assert [c["email"] for c in out["contacts"]] == ["jo@x.com"]


def test_a_company_name_with_a_comma_is_not_reordered():
    assert pairs("Acme, Inc. <hi@acme.com>") == [("Acme, Inc.", "hi@acme.com")]


def test_an_address_with_digits_in_the_name_is_not_reordered():
    assert pairs("Suite 2, 14 High St <hi@acme.com>")[0][0] == "Suite 2, 14 High St"


# ── storage ───────────────────────────────────────────────────────────────

SCHEMA = [
    """CREATE TABLE artist_contacts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, artist_id INTEGER NOT NULL,
        email TEXT NOT NULL, name TEXT, phone TEXT, city TEXT, state TEXT,
        zip TEXT, source TEXT DEFAULT 'paste', unsubscribed_at DATETIME,
        unsubscribe_reason TEXT, bounced INTEGER DEFAULT 0,
        last_emailed_at DATETIME, deleted_at DATETIME,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE UNIQUE INDEX idx_ac_unique ON artist_contacts(artist_id, email)""",
]


@pytest.fixture
def db():
    s = sessionmaker(bind=create_engine("sqlite:///:memory:"))()
    for ddl in SCHEMA:
        s.execute(text(ddl))
    s.commit()
    return s


def test_importing_stores_what_was_parsed(db):
    out = ac.import_contacts(db, 1, "Jo Blog <jo@x.com>\nsam@y.com")
    assert out["added"] == 2 and out["total"] == 2
    rows = ac.list_contacts(db, 1)
    assert [(r["name"], r["email"]) for r in rows] == [
        ("Jo Blog", "jo@x.com"), ("", "sam@y.com")]


def test_re_importing_the_same_list_adds_nothing(db):
    ac.import_contacts(db, 1, "jo@x.com\nsam@y.com")
    out = ac.import_contacts(db, 1, "jo@x.com\nsam@y.com\npat@z.com")
    assert out["added"] == 1 and out["total"] == 3


def test_a_re_import_fills_in_a_missing_name(db):
    ac.import_contacts(db, 1, "jo@x.com")
    out = ac.import_contacts(db, 1, "Jo Blog <jo@x.com>")
    assert out["updated"] == 1
    assert ac.list_contacts(db, 1)[0]["name"] == "Jo Blog"


def test_a_re_import_cannot_resurrect_an_unsubscribe(db):
    """The single most important rule here. Artists re-paste their old
    list, and someone who opted out must stay out."""
    ac.import_contacts(db, 1, "jo@x.com")
    ac.unsubscribe(db, 1, "jo@x.com")
    ac.import_contacts(db, 1, "Jo Blog <jo@x.com>")
    assert ac.mailable_contacts(db, 1) == []
    assert ac.list_contacts(db, 1)[0]["unsubscribed_at"] is not None


def test_unsubscribing_twice_keeps_the_first_timestamp(db):
    """Backdated on purpose. CURRENT_TIMESTAMP has second resolution, so
    two calls in the same test tick produce the same value and the
    assertion passes whether or not the COALESCE is there."""
    ac.import_contacts(db, 1, "jo@x.com")
    ac.unsubscribe(db, 1, "jo@x.com", reason="link")
    db.execute(text("UPDATE artist_contacts SET unsubscribed_at = '2026-01-02 03:04:05'"))
    db.commit()
    ac.unsubscribe(db, 1, "jo@x.com", reason="complaint")
    row = ac.list_contacts(db, 1)[0]
    assert str(row["unsubscribed_at"]) == "2026-01-02 03:04:05"
    assert row["unsubscribe_reason"] == "link"


def test_unsubscribing_an_address_that_is_not_on_the_list_is_quiet(db):
    """The link is public, so it must not become a way to ask whether an
    address is on an artist's list.

    2026-11-24: this used to assert that NOTHING was written, and that was
    the wrong guarantee. What protects against enumeration is the
    endpoint's answer being identical either way -- `public_unsubscribe`
    returns the same body for an address it has never seen -- and that is
    asserted below. Writing nothing instead meant the opt-out was
    ACCEPTED AND STORED NOWHERE for an address with no contact row, which
    one production row had (a showcase reply from before
    `upsert_from_rsvp` was wired in). The announcement path then mailed
    them anyway, after a page promising they would not hear again.

    There is no leak in recording it: the token is signed per (artist,
    email), so a row can only appear for an address this artist actually
    mailed, and the artist is the owner of the list either way.
    """
    ac.unsubscribe(db, 1, "stranger@x.com")
    # Recorded, so the promise can be kept...
    assert ac.mailable_contacts(db, 1) == []
    row = ac.list_contacts(db, 1)[0]
    assert row["email"] == "stranger@x.com"
    assert row["unsubscribed_at"]
    # ...and never mailable again, which is the whole point.
    ac.import_contacts(db, 1, "stranger@x.com")
    assert ac.mailable_contacts(db, 1) == [], (
        "a re-import must not resurrect an opt-out")


def test_the_public_unsubscribe_answers_the_same_either_way(db):
    """The actual enumeration guarantee, asserted where it lives: in the
    response, not in whether a row was written."""
    from starlette.requests import Request
    from backend.routes import showcases as sc
    from backend.services.artist_blast import unsubscribe_token

    # The endpoint is rate limited, and slowapi insists on a real Request.
    def req():
        return Request({"type": "http", "method": "GET", "path": "/",
                        "headers": [], "query_string": b"",
                        "client": ("203.0.113.7", 0)})

    ac.import_contacts(db, 1, "known@x.com")
    known = sc.public_unsubscribe(
        request=req(), t=unsubscribe_token(1, "known@x.com"), db=db)
    stranger = sc.public_unsubscribe(
        request=req(), t=unsubscribe_token(1, "nobody@x.com"), db=db)
    assert known == stranger, (known, stranger)


def test_a_bounced_address_stops_being_mailed(db):
    ac.import_contacts(db, 1, "jo@x.com\nsam@y.com")
    ac.mark_bounced(db, 1, "jo@x.com")
    assert [c["email"] for c in ac.mailable_contacts(db, 1)] == ["sam@y.com"]


def test_one_artists_list_is_invisible_to_another(db):
    ac.import_contacts(db, 1, "jo@x.com")
    ac.import_contacts(db, 2, "sam@y.com")
    assert [c["email"] for c in ac.mailable_contacts(db, 1)] == ["jo@x.com"]
    assert [c["email"] for c in ac.mailable_contacts(db, 2)] == ["sam@y.com"]
    assert ac.count_contacts(db, 1) == 1


def test_the_same_address_can_belong_to_two_artists(db):
    """A fan of two local bands is on both lists, and one unsubscribing
    does not remove them from the other."""
    ac.import_contacts(db, 1, "jo@x.com")
    ac.import_contacts(db, 2, "jo@x.com")
    ac.unsubscribe(db, 1, "jo@x.com")
    assert ac.mailable_contacts(db, 1) == []
    assert [c["email"] for c in ac.mailable_contacts(db, 2)] == ["jo@x.com"]


def test_deleting_is_scoped_to_the_artist(db):
    """An id from someone else's list must do nothing, not delete theirs."""
    ac.import_contacts(db, 1, "jo@x.com")
    ac.import_contacts(db, 2, "sam@y.com")
    victim = ac.list_contacts(db, 2)[0]["id"]
    ac.delete_contact(db, 1, victim)
    assert ac.count_contacts(db, 2) == 1


def test_a_deleted_contact_is_not_mailed_or_listed(db):
    ac.import_contacts(db, 1, "jo@x.com\nsam@y.com")
    ac.delete_contact(db, 1, ac.list_contacts(db, 1)[0]["id"])
    assert ac.count_contacts(db, 1) == 1
    assert [c["email"] for c in ac.mailable_contacts(db, 1)] == ["sam@y.com"]


def test_the_import_is_capped(db):
    """Not a performance limit — the line between 'my people' and a list
    somebody bought."""
    blob = "\n".join(f"fan{i}@x.com" for i in range(ac.MAX_IMPORT + 50))
    out = ac.import_contacts(db, 1, blob)
    assert out["added"] == ac.MAX_IMPORT
    assert out["over_cap"] == 50


def test_searching_the_list(db):
    ac.import_contacts(db, 1, "Jo Blog <jo@x.com>\nSam Ray <sam@y.com>")
    assert [c["email"] for c in ac.list_contacts(db, 1, query="sam")] == ["sam@y.com"]
    assert [c["email"] for c in ac.list_contacts(db, 1, query="X.COM")] == ["jo@x.com"]


# ── an RSVP is an opt-in ──────────────────────────────────────────────────

def test_an_rsvp_adds_the_person_to_the_artists_list(db):
    cid = ac.upsert_from_rsvp(db, 1, "Jo@X.com", name="Jo Blog", city="Ventura", state="CA")
    assert cid
    row = ac.list_contacts(db, 1)[0]
    assert (row["email"], row["name"], row["city"], row["source"]) == (
        "jo@x.com", "Jo Blog", "Ventura", "rsvp")


def test_an_rsvp_from_someone_already_on_the_list_fills_in_blanks(db):
    ac.import_contacts(db, 1, "jo@x.com")
    ac.upsert_from_rsvp(db, 1, "jo@x.com", name="Jo Blog", city="Ventura", state="CA")
    row = ac.list_contacts(db, 1)[0]
    assert row["name"] == "Jo Blog" and row["city"] == "Ventura"
    assert ac.count_contacts(db, 1) == 1


def test_an_rsvp_does_not_overwrite_a_name_with_nothing(db):
    ac.import_contacts(db, 1, "Jo Blog <jo@x.com>")
    ac.upsert_from_rsvp(db, 1, "jo@x.com", name="")
    assert ac.list_contacts(db, 1)[0]["name"] == "Jo Blog"


def test_an_rsvp_does_not_un_unsubscribe_anyone(db):
    """They are saying they will come to a show, not asking for email
    again. One is about a night out, the other is consent."""
    ac.import_contacts(db, 1, "jo@x.com")
    ac.unsubscribe(db, 1, "jo@x.com")
    ac.upsert_from_rsvp(db, 1, "jo@x.com", name="Jo Blog")
    assert ac.mailable_contacts(db, 1) == []


def test_an_rsvp_with_no_address_stores_nothing(db):
    assert ac.upsert_from_rsvp(db, 1, "") is None
    assert ac.count_contacts(db, 1) == 0


def test_re_pasting_a_deleted_contact_brings_them_back(db):
    """An unsubscribe is the RECIPIENT's decision and is permanent. A
    delete is the artist's own tidying, and pasting the address back is
    them undoing it.

    Before this, the soft-deleted row was found by the duplicate check,
    skipped, and left invisible -- the artist got "0 added, 0 updated"
    and no way to work out where their contact went. It could not simply
    insert either: the row still occupies the unique index."""
    ac.import_contacts(db, 1, "jo@example.com")
    cid = db.execute(text("SELECT id FROM artist_contacts")).scalar()
    ac.delete_contact(db, 1, cid)
    assert ac.list_contacts(db, 1) == []

    out = ac.import_contacts(db, 1, "jo@example.com")
    assert out["restored"] == 1
    assert out["added"] == 0                      # not a second row
    assert len(ac.list_contacts(db, 1)) == 1
    assert len(ac.mailable_contacts(db, 1)) == 1
    assert db.execute(text("SELECT COUNT(*) FROM artist_contacts")).scalar() == 1


def test_restoring_a_deleted_contact_does_not_resurrect_an_unsubscribe(db):
    """The two states are independent, and the one that protects the
    recipient wins. Someone who opted out and was then deleted must not
    come back mailable."""
    ac.import_contacts(db, 1, "jo@example.com")
    ac.unsubscribe(db, 1, "jo@example.com")
    cid = db.execute(text("SELECT id FROM artist_contacts")).scalar()
    ac.delete_contact(db, 1, cid)

    out = ac.import_contacts(db, 1, "jo@example.com")
    assert out["restored"] == 1                   # visible again
    assert ac.mailable_contacts(db, 1) == []      # but still never mailed
    assert db.execute(
        text("SELECT unsubscribed_at FROM artist_contacts")).scalar() is not None


def test_counting_uses_the_same_predicate_as_listing(db):
    """The page prints "showing 50 of N" above the rows. If the count and
    the rows disagreed about what matched, the pager would offer pages
    that come back empty."""
    ac.import_contacts(db, 1, "jo@example.com\nsam@example.com\npat@elsewhere.com")
    assert ac.count_contacts(db, 1) == 3
    assert ac.count_contacts(db, 1, query="example.com") == 2
    assert len(ac.list_contacts(db, 1, query="example.com")) == 2
    # And a deleted row leaves both.
    cid = db.execute(text("SELECT id FROM artist_contacts WHERE email = :e"),
                     {"e": "jo@example.com"}).scalar()
    ac.delete_contact(db, 1, cid)
    assert ac.count_contacts(db, 1, query="example.com") == 1
    assert len(ac.list_contacts(db, 1, query="example.com")) == 1


def test_paging_walks_the_whole_list_once(db):
    """Every contact appears on exactly one page, and no page repeats
    one -- the ORDER BY has to be stable for that to hold."""
    ac.import_contacts(db, 1, "\n".join(
        f"person{i:03d}@example.com" for i in range(1, 26)))
    seen = []
    for off in range(0, 25, 10):
        seen += [c["email"] for c in ac.list_contacts(db, 1, limit=10, offset=off)]
    assert len(seen) == 25
    assert len(set(seen)) == 25
