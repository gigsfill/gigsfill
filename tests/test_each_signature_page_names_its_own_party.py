"""A signature page says whose signature it is.

2026-12-06, the owner, after downloading the executed contract 130:
*"i downloaded the executed contract and the artist sign page, shows
Venue Countersignature as the header of the page"*.

`_generate_signature_page_pdf` was written for the venue countersignature
and every word on it was the venue's -- the header, the four lines of
legal language, the party line, the signature label, the "Countersigned:"
timestamp. The download path appends TWO of these pages, one per
signature, and passed the artist's name into the venue's page. So a
fully-executed contract carried two pages a reader could not tell apart,
and the artist's own signature sat under "Venue Signature:" beneath a
line reading "Venue: The Aztec Shawnee Theater".

Three smaller faults came out with it, each of which the single-template
page made invisible:

  * the second signature block rendered `artist_name`, which on the
    download path is the ACT's billing name -- so "Fifty Proof" appeared
    in a cursive font under "Artist Signature:" as though somebody had
    signed it, on both pages. `_stamp_venue_signature_on_pdf` had always
    passed the artist's real signature name, so the two paths already
    disagreed about what that block meant.
  * the green FULLY EXECUTED stamp was unconditional, so an artist's page
    generated before the venue countersigned asserted an executed
    contract. That is the one thing on this page that reads as a legal
    claim rather than a record of who clicked what.
  * the details box was a fixed 130pt tall for five rows, so the sixth
    row this fix adds would have been drawn outside its own border with
    no browser here to notice it.

THE PAGES ARE READ, not grepped. The content is a raw PDF stream built by
string concatenation, so a source-text assertion would pass against a
page that never renders -- the same inertness as a stale `?v=`. These
tests extract the `Tj` text operators from the real output.
"""
import io
import re
import zlib

from pypdf import PdfReader

from backend.routes.contracts import _generate_signature_page_pdf as _gen

VENUE = "The Aztec Shawnee Theater"
ACT = "Fifty Proof"
ARTIST_SIGNER = "John Carta"
VENUE_SIGNER = "Pat Manager"


def _page(**kw):
    """One rendered page, as (raw_bytes, [text pieces in draw order])."""
    args = dict(venue_name=VENUE, signature_name=ARTIST_SIGNER,
                sig_date="2026-12-06T21:21:27.982446Z",
                sig_ip="47.156.9.19", artist_name=ACT,
                gig_date="2026-12-09", contract_id=130)
    args.update(kw)
    raw = _gen(**args)
    out = []
    for m in re.finditer(rb'stream\r?\n(.*?)\r?\nendstream', raw, re.S):
        body = m.group(1)
        try:
            body = zlib.decompress(body)
        except Exception:
            pass
        for t in re.finditer(rb'\((.*?)\) Tj', body, re.S):
            out.append(t.group(1).decode('latin-1'))
    return raw, out


def _blob(**kw):
    return "\n".join(_page(**kw)[1])


# ── the header, which is the report ──────────────────────────────────────

def test_the_artist_page_is_headed_artist_signature():
    t = _blob(party="artist", counterparty_sig=VENUE_SIGNER,
              fully_executed=True)
    assert "ARTIST SIGNATURE" in t, t
    assert "VENUE COUNTERSIGNATURE" not in t, t


def test_the_venue_page_is_still_headed_venue_countersignature():
    """The half that was right. A fix that renamed both pages would pass
    every assertion above and lose the distinction entirely."""
    t = _blob(party="venue", signature_name=VENUE_SIGNER,
              counterparty_sig=ARTIST_SIGNER, fully_executed=True)
    assert "VENUE COUNTERSIGNATURE" in t, t
    assert "ARTIST SIGNATURE" not in t, t


def test_the_two_pages_of_one_contract_are_not_the_same_page():
    """The owner's actual complaint, stated directly: a reader with both
    pages in front of them can tell which is which."""
    a = _blob(party="artist", signature_name=ARTIST_SIGNER,
              counterparty_sig=VENUE_SIGNER, fully_executed=True)
    v = _blob(party="venue", signature_name=VENUE_SIGNER,
              counterparty_sig=ARTIST_SIGNER, fully_executed=True)
    assert a != v
    # And not merely different by the name in them -- the HEADER differs,
    # which is what a reader sees first.
    assert a.split("\n")[0] != v.split("\n")[0], (a.split("\n")[0],)


# ── whose page it is, and who the other party is ─────────────────────────

def test_the_artist_page_names_the_act_as_the_party():
    t = _blob(party="artist", counterparty_sig=VENUE_SIGNER)
    lines = t.split("\n")
    assert "Artist:" in lines, t
    # The act's name follows its own label, not the venue's.
    assert lines[lines.index("Artist:") + 1] == ACT, t
    assert lines[lines.index("Venue:") + 1] == VENUE, t


def test_the_signature_label_matches_the_party():
    a = _blob(party="artist", counterparty_sig="")
    assert "Artist Signature:" in a, a
    assert "Venue Signature:" not in a, a
    v = _blob(party="venue", signature_name=VENUE_SIGNER, counterparty_sig="")
    assert "Venue Signature:" in v, v
    assert "Artist Signature:" not in v, v


def test_the_timestamp_verb_matches_the_party():
    """"Countersigned" is what the venue does. On the artist's own page it
    described the wrong act."""
    a = _blob(party="artist", counterparty_sig="")
    assert any(x.startswith("Signed: ") for x in a.split("\n")), a
    assert not any(x.startswith("Countersigned: ") for x in a.split("\n")), a
    v = _blob(party="venue", signature_name=VENUE_SIGNER, counterparty_sig="")
    assert any(x.startswith("Countersigned: ") for x in v.split("\n")), v


# ── the counterparty block is a SIGNATURE, not a band name ───────────────

def test_the_venue_page_shows_the_artists_signature_not_the_act_name():
    t = _blob(party="venue", signature_name=VENUE_SIGNER,
              counterparty_sig=ARTIST_SIGNER, fully_executed=True)
    lines = t.split("\n")
    i = lines.index("Artist Signature:")
    assert lines[i + 1] == ARTIST_SIGNER, (
        f"the act's billing name is rendered as a signature: {lines[i + 1]!r}")
    # The act is still NAMED on the page -- as the party, which is where a
    # billing name belongs.
    assert ACT in lines, t


def test_no_counterparty_means_no_counterparty_block():
    """Before the other side has signed there is nothing to show, and an
    empty signature line under a label is worse than no label."""
    t = _blob(party="artist", counterparty_sig="", fully_executed=False)
    assert "Venue Signature:" not in t, t


# ── the stamp is a claim, so it has to be true ───────────────────────────

def test_an_unexecuted_artist_page_does_not_claim_to_be_executed():
    t = _blob(party="artist", counterparty_sig="", fully_executed=False)
    assert "FULLY EXECUTED" not in t, t
    assert "SIGNED - AWAITING VENUE" in t, t


def test_an_unexecuted_venue_page_says_so_in_its_own_words():
    t = _blob(party="venue", signature_name=VENUE_SIGNER,
              counterparty_sig="", fully_executed=False)
    assert "FULLY EXECUTED" not in t, t
    assert "AWAITING ARTIST" in t, t


def test_an_executed_page_still_stamps_fully_executed():
    """The control. A fix that only ever stamped the waiting state would
    satisfy both assertions above."""
    for party, signer, other in (("artist", ARTIST_SIGNER, VENUE_SIGNER),
                                 ("venue", VENUE_SIGNER, ARTIST_SIGNER)):
        t = _blob(party=party, signature_name=signer, counterparty_sig=other,
                  fully_executed=True)
        assert "FULLY EXECUTED" in t, (party, t)
        assert "AWAITING" not in t, (party, t)


# ── it is a real PDF, and it stays on the page ───────────────────────────

def _min_y(raw):
    """The lowest y any text or box is drawn at.

    There is no browser and no layout engine here, so this is the only way
    to catch the failure the fixed-height box would have produced: content
    drawn below the page edge, or a border that does not enclose its rows.
    """
    ys = []
    for m in re.finditer(rb'stream\r?\n(.*?)\r?\nendstream', raw, re.S):
        body = m.group(1)
        try:
            body = zlib.decompress(body)
        except Exception:
            pass
        for t in re.finditer(
                rb'(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+Td', body):
            ys.append(float(t.group(2)))
        for t in re.finditer(
                rb'(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+'
                rb'\d+(?:\.\d+)?\s+\d+(?:\.\d+)?\s+re', body):
            ys.append(float(t.group(2)))
    return min(ys) if ys else 0.0


SHAPES = [
    dict(party="artist", counterparty_sig=VENUE_SIGNER, fully_executed=True),
    dict(party="artist", counterparty_sig="", fully_executed=False),
    dict(party="venue", signature_name=VENUE_SIGNER,
         counterparty_sig=ARTIST_SIGNER, fully_executed=True),
    dict(party="venue", signature_name=VENUE_SIGNER, counterparty_sig="",
         fully_executed=False),
    dict(party="artist", counterparty_sig="", gig_date="", contract_id=0),
    dict(),                                    # the legacy call, unchanged
]


def test_every_shape_is_one_valid_page_that_fits():
    for kw in SHAPES:
        raw, pieces = _page(**kw)
        assert len(PdfReader(io.BytesIO(raw)).pages) == 1, kw
        assert pieces, f"a page with no text at all: {kw}"
        assert _min_y(raw) >= 0, f"content drawn off the bottom: {kw}"


def test_the_details_box_encloses_its_rows():
    """The box height was a constant for a row count that has now
    changed twice. Measured rather than trusted: the border is drawn
    BEFORE the rows, so a stale constant leaves the last row outside it
    and nothing fails.
    """
    for kw in SHAPES:
        raw, _ = _page(**kw)
        body = b""
        for m in re.finditer(rb'stream\r?\n(.*?)\r?\nendstream', raw, re.S):
            body += m.group(1)
        # The details box is the filled rectangle at x=48.
        box = re.search(rb'48 (-?\d+(?:\.\d+)?) \d+(?:\.\d+)? '
                        rb'(\d+(?:\.\d+)?) re f', body)
        assert box, f"the details box is gone: {kw}"
        box_bottom = float(box.group(1))
        box_top = box_bottom + float(box.group(2))
        # Every label row is drawn at x=66, inside the box.
        rows = [float(m.group(1)) for m in
                re.finditer(rb'BT /F2 10 Tf 66 (-?\d+(?:\.\d+)?) Td', body)]
        assert rows, f"no detail rows drawn: {kw}"
        assert min(rows) >= box_bottom, (
            f"a detail row is below the box: row={min(rows)} "
            f"box_bottom={box_bottom} {kw}")
        assert max(rows) <= box_top, (
            f"a detail row is above the box: row={max(rows)} "
            f"box_top={box_top} {kw}")


def test_the_default_party_is_the_venue():
    """Two of the three callers mean the countersignature and say nothing,
    so the default has to stay what it was -- a flipped default would
    rename the venue's page on the pdf_upload stamp path, which no test
    above covers."""
    t = _blob()
    assert "VENUE COUNTERSIGNATURE" in t, t


def test_a_parenthesis_in_a_name_does_not_break_the_page():
    """`(` and `)` delimit strings in a PDF content stream, so an
    unescaped one truncates the page or corrupts the file. Act names
    carry them ("Fifty Proof (Duo)") and the escaping is `esc`'s job --
    asserted here because every string on this page goes through it.
    """
    raw, pieces = _page(party="artist", artist_name="Fifty Proof (Duo)",
                        signature_name="O'Brien (Jr.)",
                        counterparty_sig="A \\ B", fully_executed=True)
    assert len(PdfReader(io.BytesIO(raw)).pages) == 1
    joined = "\n".join(pieces)
    assert "Fifty Proof" in joined, joined
    # The escape survives as an escape rather than ending the string.
    assert "ARTIST SIGNATURE" in joined, joined
    assert "Generated by GigsFill" in joined, (
        "the page was truncated by an unescaped delimiter")

# ── and the CALL SITES, which is where the bug actually was ──────────────

def test_the_download_path_marks_each_page_with_its_own_party():
    """The function above can be perfectly right and the bug still ship.

    It WAS right for the venue and the download path handed it the
    artist's signature with no `party` at all, so it rendered the venue's
    page twice. A mutation that deleted `party="artist"` from that call
    survived every behavioral test in this file, because they all pass
    `party` themselves -- the "correct helper, wrong call site" shape, and
    the reason this reads the call sites instead.

    Read from the AST rather than by text search, so a keyword passed
    positionally or buried in a dict cannot read as absent, and a mention
    inside a comment cannot read as present.
    """
    import ast as _ast
    import os as _os

    root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    src = open(_os.path.join(root, "backend", "routes", "contracts.py")).read()
    tree = _ast.parse(src)

    calls = []
    for node in _ast.walk(tree):
        if not isinstance(node, _ast.Call):
            continue
        if getattr(node.func, "id", "") != "_generate_signature_page_pdf":
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        party = None
        if isinstance(kw.get("party"), _ast.Constant):
            party = kw["party"].value
        sig = kw.get("signature_name")
        # Which signature is being rendered, by the attribute it reads.
        reads = _ast.dump(sig) if sig is not None else ""
        calls.append({
            "line": node.lineno,
            "party": party,
            "artist_sig": "artist_signature_name" in reads,
            "venue_sig": "venue_signature_name" in reads,
            "has_counterparty": "counterparty_sig" in kw,
            "has_executed": "fully_executed" in kw,
        })

    assert len(calls) == 3, (
        f"the call sites changed; re-read them rather than widening this: "
        f"{calls}")

    # Every call now says which party it is for. Before the fix, none did.
    for c in calls:
        assert c["party"] in ("artist", "venue"), (
            f"line {c['line']} does not say whose signature page this is, "
            f"so it renders the default (the venue's): {c}")

    # The one that renders the ARTIST's signature must be the artist page.
    artist_calls = [c for c in calls if c["artist_sig"]]
    assert len(artist_calls) == 1, artist_calls
    assert artist_calls[0]["party"] == "artist", (
        f"line {artist_calls[0]['line']} renders the artist's signature "
        f"into the venue's page -- the reported bug, exactly")

    # And the two that render the VENUE's are the countersignature.
    venue_calls = [c for c in calls if c["venue_sig"]]
    assert len(venue_calls) == 1, venue_calls
    assert venue_calls[0]["party"] == "venue", venue_calls

    # The stamp is a claim, so no call site may let it default to true.
    for c in calls:
        assert c["has_executed"], (
            f"line {c['line']} lets FULLY EXECUTED default on, which "
            f"stamps a contract executed before it is: {c}")
        assert c["has_counterparty"], (
            f"line {c['line']} does not pass the other party's signature, "
            f"so that block falls back to the act's billing name: {c}")

