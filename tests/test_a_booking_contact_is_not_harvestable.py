"""The public artist profile publishes a NAME, never a way to reach it.

2026-12-26. `GET /api/artists/{id}` is unauthenticated and returned
`artists.booking_contact` as stored -- a free-text field auto-filled at
signup with the account holder's own name, EMAIL and PHONE, which 18 of 22
real acts had never edited. Measured at the time of the fix: all 22 real
acts published both an email and a phone, and for 20 of 22 that email was
also their login.

It was being collected. Between 12-23 and 12-26 a distributed pool walked
the vanity URLs out of `sitemap.xml` (Tencent / Huawei / Chinanet / China
Unicom, plus Singapore, Hong Kong and Germany exits) at one request per
exit IP, seconds apart, reading 14 of the 22. `gf_api`'s `rate=20r/s` is
keyed on `$binary_remote_addr` and cannot see that shape, and
`robots.txt`'s `Disallow: /api/` does not apply because the scraper runs
the page's own JS -- it fired our analytics events, which is how we know.

`tests/test_public_endpoint_auth.py` is the sibling: its first 2026-10-26
finding was *"an email-harvesting endpoint: walk venue ids, collect
addresses"* on `GET /api/venues/{id}/invitations`. That audit closed the
venue side and left this one, which is the one-of-two-call-sites shape this
repo keeps producing.

Four things this pins that a weaker suite would miss.

**The CALL SITE, out of the AST.** Every behavioral assertion below could
be satisfied by `booking_contact.for_viewer` alone, so deleting its one use
in `get_artist_public` leaves them green -- the `_resolve_booking_contact`
lesson from the same column. The raw bind must be GONE, not sitting beside
the resolver.

**The signed-in arm.** A redactor that hides the contact from everybody
satisfies every "is it hidden?" assertion and silently breaks the product:
the owner's standing reasoning on this field is that *a booking contact a
venue cannot reach is not a booking contact*. The inverted failure is the
expensive one, so it has its own case, and so does the AUTHED edit
endpoint, which an act uses to read its own profile.

**Fail CLOSED, which is the opposite direction from the gates near it.**
`venue_pitch._booker_contact` records that this column *"cannot be split
reliably"*, so `public_name` does not try: it publishes the leading segment
only when that segment is unambiguously a name. A missed publication costs
a venue one click; a wrong one costs a musician their mobile number.

**`has_private_half` must not promise what is not there.** A value holding
only a name withholds nothing, and a page offering "sign in to see the
contact details" over it sends a venue to a login screen for no reason.
"""

import ast
import inspect
import re

import pytest
from sqlalchemy import text

from backend.routes import artists as artists_route
from backend.services import booking_contact as bc
from tests.conftest import code_only


EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"\+?\d[\d().\-\s]{6,}\d")


# ─────────────────────────────── 1. the real production shapes ───────────
# Measured off all 22 live rows on 2026-12-26, not invented. The hyphenated
# surname is why the split is on " - " and never a bare "-"; the quoted
# nickname is why `"` is an accepted name character; the double space is
# what an empty last_name leaves behind.

@pytest.mark.parametrize("raw,name", [
    ("John Carta - john@example.com - (805) 231-0046", "John Carta"),
    ("Mary-Jane Smith - mj@b.com - 805-231-0046", "Mary-Jane Smith"),
    ('John "Jonny" Carta - j@b.com - (805) 231-0046', 'John "Jonny" Carta'),
    ("Jane  - jane@b.com - (805) 231-0046", "Jane"),
    ("Renée O'Brien - r@b.com - 8052310046", "Renée O'Brien"),
    ("Smith & Sons, Agency - a@b.com - 8052310046", "Smith & Sons, Agency"),
    # Letters are tested with `str.isalpha()`, not a Latin-1 range. The
    # first version was `[A-Za-zÀ-ÖØ-öø-ÿ]`, which takes "Renée" and refuses
    # these two -- an ordinary name failing closed and sending a venue to a
    # login screen for nothing.
    ("Łukasz Nowak - l@b.com - 8052310046", "Łukasz Nowak"),
    ("李 Wang - w@b.com - 8052310046", "李 Wang"),
])
def test_the_name_survives_and_nothing_else_does(raw, name):
    got = bc.public_name(raw)
    assert got == name
    assert not EMAIL.search(got), "an address reached the public value"
    assert not PHONE.search(got), "a phone number reached the public value"


@pytest.mark.parametrize("raw", [
    "John Carta - john@example.com - (805) 231-0046",
    "Mary-Jane Smith - mj@b.com - 805-231-0046",
])
def test_the_published_value_is_shorter_than_what_was_stored(raw):
    """The point of the whole change, stated as a property.

    A mutation returning `raw` unchanged passes every "is the name there?"
    assertion above, because the name IS in the raw string.
    """
    assert len(bc.public_name(raw)) < len(raw)


# ─────────────────────────────── 2. fail closed ──────────────────────────

@pytest.mark.parametrize("raw", [
    "booking@band.com",                     # address in the name slot
    "john dot carta at gmail dot com",      # obfuscated, no @ and no digit
    "Call Mark on 555-1234",                # a sentence carrying a number
    "https://band.com/contact",             # a URL
    "band.com",                             # a bare domain, no scheme
    "7",                                    # the raw user id defect
    "A",                                    # one letter is not a name
    "   ",
    "",
    None,
    "x" * 200,                              # longer than any real name
    "John <script>alert(1)</script> Carta",  # not name characters
    # These two are reachable ONLY through the character allowlist: no
    # digit, no "@", no URL and no obfuscated address between them, so
    # every other check in `public_name` passes them. A mutation disabling
    # `_looks_like_a_name` survived the first draft of this file because
    # nothing here could see it.
    "Ring the bell!!! ???",
    "John Carta\nmailto:x",
    # A leading punctuation mark is what a split that went wrong leaves
    # behind, and both of these are made only of permitted characters, so
    # the first-character guard is the one check that sees them.
    ", Agency",
    "&& John",
])
def test_anything_surprising_publishes_nothing(raw):
    assert bc.public_name(raw) is None


def test_an_email_only_value_still_says_there_is_a_contact():
    """Publishing nothing is right; saying nothing exists is not.

    `public_name` returns None here, so without the second half the page
    would read "Not listed" about an act that has a booking address.
    """
    assert bc.public_name("booking@band.com") is None
    assert bc.has_private_half("booking@band.com") is True


# ─────────────────────────────── 3. honest promises ──────────────────────

def test_a_name_with_nothing_behind_it_withholds_nothing():
    assert bc.public_name("John Carta") == "John Carta"
    assert bc.has_private_half("John Carta") is False, (
        "offering 'sign in to see the contact details' over a value that "
        "holds only a name sends a venue to a login screen for nothing")


@pytest.mark.parametrize("raw", ["", "   ", None])
def test_an_empty_contact_withholds_nothing(raw):
    assert bc.has_private_half(raw) is False


@pytest.mark.parametrize("raw", [
    "John Carta - john@example.com - (805) 231-0046",
    "John Carta - john@example.com",
    "John Carta - (805) 231-0046",
])
def test_a_contact_detail_is_reported_as_withheld(raw):
    assert bc.has_private_half(raw) is True


# ─────────────────────────────── 4. for_viewer ───────────────────────────

RAW = "John Carta - john@example.com - (805) 231-0046"


def test_a_session_gets_the_column_as_stored():
    value, private = bc.for_viewer(RAW, signed_in=True)
    assert value == RAW
    assert private is False, "nothing is withheld from a signed-in caller"


def test_anonymous_gets_the_name_and_is_told_there_is_more():
    value, private = bc.for_viewer(RAW, signed_in=False)
    assert value == "John Carta"
    assert private is True


# ─────────────────────────────── 5. the call site ────────────────────────

def _fn_source(mod, name):
    src = inspect.getsource(mod)
    tree = ast.parse(src)
    base = tree.body[0].lineno if tree.body else 1
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            lines = src.splitlines()
            return "\n".join(lines[node.lineno - 1:node.end_lineno])
    raise AssertionError(f"{name} not found")


def test_the_public_endpoint_actually_calls_the_resolver():
    """Deleting the one call leaves every behavioral test above green."""
    body = code_only(_fn_source(artists_route, "get_artist_public"))
    assert "booking_contact.for_viewer(" in body, (
        "get_artist_public must resolve the column through the service; "
        "every other assertion in this file calls the service directly and "
        "so cannot see this call being removed")


def test_the_public_endpoint_takes_an_optional_session():
    sig = inspect.signature(artists_route.get_artist_public)
    assert "get_optional_user" in str(sig.parameters["user"].default), (
        "the endpoint cannot tell a scraper from a venue without it")


def test_the_endpoint_stays_public():
    """It must NOT start requiring a session.

    Over-correcting here hides every artist profile from the open web,
    which is the product. `tests/test_public_endpoint_auth.py` reads
    `get_current_user` / `check_admin` as 'requires auth'; neither may
    appear on this route.
    """
    sig = str(inspect.signature(artists_route.get_artist_public))
    assert "get_current_user" not in sig
    assert "check_admin" not in sig


def test_the_authed_edit_endpoint_is_untouched():
    """An act reading its own profile still gets the whole string."""
    body = code_only(_fn_source(artists_route, "get_artist"))
    assert "for_viewer" not in body, (
        "the edit page is where an act reads and changes its own contact; "
        "redacting it there would hide the field from its owner")


# ─────────────────────────────── 6. end to end ───────────────────────────

@pytest.fixture
def act(db):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (401, 'John', 'Carta', 'john@example.com', 'h')
    """))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, booking_contact)
        VALUES (401, 401, 'Fifty Proof', 'Westlake Village', 'CA', :bc)
    """), {"bc": RAW})
    db.commit()
    return 401


class _Session:
    """Stands in for whatever `get_optional_user` returned. The endpoint
    only asks whether it is None, so the shape does not matter."""
    id = 401


def test_an_anonymous_request_carries_no_way_to_reach_anybody(act, db):
    out = artists_route.get_artist_public(act, user=None, db=db)
    blob = str(out)
    assert out["booking_contact"] == "John Carta"
    assert out["booking_contact_private"] is True
    assert "john@example.com" not in blob, "the address is in the payload"
    assert "231-0046" not in blob, "the phone number is in the payload"


def test_a_signed_in_request_still_gets_the_details(act, db):
    out = artists_route.get_artist_public(act, user=_Session(), db=db)
    assert out["booking_contact"] == RAW
    assert "john@example.com" in out["booking_contact"]
    assert out["booking_contact_private"] is False


def test_the_flag_is_always_present(act, db):
    """The page branches on it, so an absent key must not read as 'no
    session needed' on one arm and 'gated' on the other."""
    for who in (None, _Session()):
        out = artists_route.get_artist_public(act, user=who, db=db)
        assert "booking_contact_private" in out


def test_an_act_with_no_contact_is_not_promised_one(db):
    db.execute(text("""
        INSERT INTO users (id, first_name, last_name, email, password)
        VALUES (402, 'No', 'Contact', 'nc@example.com', 'h')
    """))
    db.execute(text("""
        INSERT INTO artists (id, user_id, name, city, state, booking_contact)
        VALUES (402, 402, 'Quiet Act', 'Austin', 'TX', '')
    """))
    db.commit()
    out = artists_route.get_artist_public(402, user=None, db=db)
    assert out["booking_contact"] is None
    assert out["booking_contact_private"] is False


# ─────────────────────────────── 7. the page ─────────────────────────────

PAGE = "app/artist-profile.html"
V2 = "app/static/js/artist-profile-v2.js"


def _read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def test_the_live_renderer_reads_the_flag():
    """`artist-profile-v2.js` is the one the page loads.

    `artist-profile-init.js` also renders a booking line and is loaded by
    NO page -- CLAUDE.md described it as the public renderer, which was
    stale. Fixing the dead copy and not this one would have been inert.
    """
    assert "booking_contact_private" in _read(V2)


def test_the_page_loads_v2_and_not_the_dead_copy():
    page = _read(PAGE)
    assert "artist-profile-v2.js" in page
    assert "artist-profile-init.js" not in page


def test_the_cache_buster_moved():
    """A `typeof`-guarded or flag-driven change behind a stale `?v=` is an
    inert fix -- the repo's standing lesson. v58 is the version that shipped
    the ungated renderer."""
    page = _read(PAGE)
    m = re.search(r"artist-profile-v2\.js\?v=(\d+)", page)
    assert m, "the script must carry a cache-buster at all"
    assert int(m.group(1)) >= 59, (
        f"still ?v={m.group(1)}: browsers keep serving the renderer that "
        "printed the email and phone")


def test_the_browser_does_not_decide_what_to_hide():
    """The gate is server-side, and that is the whole fix.

    A renderer that withheld the details itself would leave them in the
    JSON, which is what the scraper reads -- it never looks at the DOM.
    """
    js = _read(V2)
    assert "v2-contact-signin" in js, "the way back in must be offered"
    # The JS must not try to strip the value itself.
    for banned in ("split(' - ')", 'split(" - ")'):
        assert banned not in js, (
            "the browser is re-deriving the public half; that decision "
            "belongs to services/booking_contact.py alone")
