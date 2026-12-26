"""The public half of `artists.booking_contact`, and only the public half.

2026-12-26. `GET /api/artists/{id}` is unauthenticated and returned this
column VERBATIM, and the column is auto-filled at signup from the account's
own name, email and phone (`auth.signup`, `_default_booking_contact`), which
18 of 22 real acts had never edited. So every artist profile published a
working email address and a mobile number to anyone who asked, and
`artist-profile-v2.js:linkifyContact` helpfully turned both into `mailto:`
and `tel:` links.

It was being COLLECTED. Between 2026-12-23 and 2026-12-26 a distributed
pool walked the vanity URLs out of `sitemap.xml` -- Tencent Cloud, Huawei
Cloud, Chinanet, China Unicom, plus Singapore, Hong Kong and Germany exit
pools -- at one request per exit IP, three to nine requests per burst,
seconds apart. 14 of the 22 acts were read. Per-IP rate limiting
(`gf_api`, `rate=20r/s` on `$binary_remote_addr`) cannot see that shape,
and `robots.txt`'s `Disallow: /api/` is irrelevant because the scraper
executes the page's own JavaScript -- it fired our `page_view` and
`app_page_view` analytics events, which is how we know.

The owner's 2026-12-18 call on this field was *disclose rather than hide*,
on the reasoning that **a booking contact a venue cannot reach is not a
booking contact**. That reasoning is untouched here and is why the field is
not simply suppressed: the NAME stays public, so a venue still sees who to
ask for, and the email and phone move behind a session. The evidence of
active harvesting is what changed; the principle did not.

**The whole module fails CLOSED.** `venue_pitch._booker_contact` already
records the governing fact about this column -- *"a single free-text field
... it cannot be split reliably"* -- so this does not try to split it. It
publishes the leading segment ONLY when that segment is unambiguously a
plain person's or company's name, and returns None for everything else.
Returning None costs a venue one click; returning a name wrongly costs a
musician their mobile number, permanently and to whoever is scraping.

Production shapes, measured rather than assumed (all 22 live rows,
2026-12-26):

    18x  'NAME - <email> - (<phone>'
     2x  'NAME  - <email> - (<phone>'      double space
     1x  'NAME-W - <email> - (<phone>'     hyphenated surname
     1x  'W "W" W - <email> - (<phone>'    quoted nickname

All 22 carry the `" - "` separator and in all 22 the first segment is a
clean name. The hyphenated surname is why the split is on `" - "` with
spaces around it and NEVER on a bare `-`; the quoted nickname is why `"` is
an accepted name character.
"""

import re

SEPARATOR = " - "

# Everything in a name that is not a letter. Letters are tested with
# `str.isalpha()`, NOT a character range: this was first written as
# `[A-Za-zÀ-ÖØ-öø-ÿ]`, which covers "Renée" and refuses "Łukasz" and "李" --
# so an ordinary name would have failed closed and sent a venue to a login
# screen for nothing.
#
# This list is also what makes a separate digit check and a separate "@"
# check unnecessary. Both were here; both their mutations survived as
# equivalents, because neither character is a letter and neither is on this
# list. They are deleted rather than left reading as the thing keeping an
# address out of a public page.
_NAME_PUNCT = frozenset(" '’.-,&\"()")

# These two are genuinely load-bearing and each has its own mutation, because
# a bare domain ("band.com") and an obfuscated address ("john dot carta at
# gmail dot com") are made ENTIRELY of letters, spaces and dots -- every one
# of which the list above admits.
_OBFUSCATED = re.compile(
    r"\b(?:at|dot)\s+(?:com|net|org|io|co|uk|gmail|yahoo|hotmail|outlook|icloud|me)\b",
    re.I,
)
_URLISH = re.compile(
    r"(https?:|www\.|\.(?:com|net|org|io|co|uk|info|biz)\b)", re.I)

MAX_NAME_LEN = 60

# A name is at least two letters. A stray initial is not worth publishing and
# is the shape a bad split leaves behind.
MIN_NAME_LETTERS = 2


def _looks_like_a_name(s):
    """Fail-closed validator: letters plus a little punctuation, nothing else.

    Every unrecognised character is a refusal -- a digit, an "@", a colon, an
    exclamation mark, a newline. See `_NAME_PUNCT` for why that single rule
    replaced three.
    """
    if not s or len(s) > MAX_NAME_LEN:
        return False
    if not s[0].isalpha():
        return False
    letters = 0
    for ch in s:
        if ch.isalpha():
            letters += 1
        elif ch not in _NAME_PUNCT:
            return False
    return letters >= MIN_NAME_LETTERS


def public_name(raw):
    """The part of a booking contact that may be shown to anyone, or None."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None

    # The canonical shape puts the name first. With no separator the whole
    # value is the candidate -- somebody may have typed a name and nothing
    # else -- and it still has to pass every check below.
    candidate = text.split(SEPARATOR)[0].strip() if SEPARATOR in text else text

    # A trailing bare hyphen survives "Name -- email" and similar typing; it
    # is not part of the name and must not be published as one.
    candidate = candidate.strip(" -–—\t")

    if _OBFUSCATED.search(candidate) or _URLISH.search(candidate):
        return None
    if not _looks_like_a_name(candidate):
        return None
    return candidate


def has_private_half(raw):
    """Whether anything is being withheld, so the screen can say so.

    A value holding only a name withholds nothing, and a page offering
    "sign in to see the contact details" over it would promise something
    that is not there.
    """
    if raw is None:
        return False
    text = str(raw).strip()
    if not text:
        return False
    shown = public_name(text) or ""
    # What is left once the published part is removed. Whitespace and the
    # separator are not something withheld; anything else is -- an address, a
    # number, a second name, an agency, a note.
    #
    # This single rule is the whole function. It was written with an explicit
    # email/phone test in front of it and that mutation survived as an
    # equivalent: an address is never empty, so a remainder holding one is
    # always substantive and the extra test could not change an answer.
    remainder = text.replace(shown, "", 1) if shown else text
    return bool(remainder.strip(" -–—\t\r\n"))


def for_viewer(raw, signed_in):
    """What `GET /api/artists/{id}` should publish, by who is asking.

    Returns `(value, private)`. A signed-in caller gets the column as
    stored; everybody else gets the name alone, with `private` telling the
    page whether to offer a way to see the rest.

    `signed_in` is deliberately "any session", not "a venue session": it is
    the line between a scraper and an identifiable, rate-limitable,
    bannable account, which is the distinction that matters here, and a
    venue-only rule would hide the details from the act's own bandmates
    reading their public page.
    """
    if signed_in:
        return (raw, False)
    return (public_name(raw), has_private_half(raw))
