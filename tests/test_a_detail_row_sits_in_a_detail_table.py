"""A detail row belongs in a detail table, not in the card's outer table.

2026-12-03, the venue countersign email: `venue_contract_sign_needed`'s
`{{#title}}` row — label cell + value cell — was written directly into the
OUTER card table, between the logo row and the row holding the body copy.
Every other row of that table is a single full-width `<td>` (the logo, the
body, the footer), so dropping a two-cell row among them made the table
two-column: the label landed above the headline with the value pushed out to
its own narrow column, which is the *" Event  New Draft Gig" at the very top,
under the logo, looks right justified, out of place"* the owner reported.

The other FOURTEEN `{{#title}}` rows in the file were all correct — inside
the grey detail table, between Address and Date — so this was one row in one
template, and nothing about it looked wrong in the source: the row's own HTML
is well-formed and identical in shape to its siblings. What makes it wrong is
the table it sits in, which is why the check here is structural rather than a
search for a string.

The generalisable rule is the HTML one: **within a single `<table>`, every
`<tr>` spans the same number of columns.** A detail row misfiled into a card
table is exactly a 2-wide row among 1-wide rows, and a card row misfiled into
a detail table is the same fault inverted. The whole tree satisfies it, so
the rule costs nothing to keep and does not need repointing when copy or
colours change — unlike a test that pinned this row's text or position.

`test_the_ragged_table_check_can_see_the_bug` is the anti-vacuous half: it
rebuilds the broken template and asserts the checker flags it. Without that,
a checker that silently stopped parsing (an entity, an unclosed tag, a
mustache marker it tripped on) would report a clean tree forever.
"""

import re
from html.parser import HTMLParser

from backend.email_templates import TEMPLATES


def _strip_mustache(body: str) -> str:
    """Drop section markers, keeping their contents, and reduce every
    `{{var}}` to a placeholder.

    A row-emitting variable (`{{slots_html}}`, `{{dates_table_rows}}`) becomes
    a bare text node inside a `<tbody>`, which changes no OTHER row's width —
    and the rows it would emit are built in Python, not here.
    """
    body = re.sub(r"\{\{[#/^][^}]*\}\}", "", body)
    return re.sub(r"\{\{[^}]*\}\}", "X", body)


class _TableRows(HTMLParser):
    """Per `<table>`, the total colspan of each `<tr>` and its first cell's text.

    Nested tables are the norm in these emails (a card table holding a row
    whose cell holds a detail table), so tables are tracked on a stack and a
    row is attributed to the innermost open one.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._open = []        # one record per table currently open
        self.tables = []       # finished records, innermost first
        self._row = None       # (width, label-so-far) of the open <tr>
        self._in_first_cell = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self._open.append({"widths": [], "labels": []})
        elif tag == "tr" and self._open:
            self._row = [0, []]
        elif tag in ("td", "th") and self._open and self._row is not None:
            try:
                self._row[0] += int(a.get("colspan", 1))
            except (TypeError, ValueError):
                self._row[0] += 1
            self._in_first_cell = self._row[0] == 1

    def handle_data(self, data):
        if self._in_first_cell and self._row is not None:
            self._row[1].append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._in_first_cell = False
        elif tag == "tr" and self._open and self._row is not None:
            width, label = self._row
            self._open[-1]["widths"].append(width)
            self._open[-1]["labels"].append(" ".join("".join(label).split()))
            self._row = None
        elif tag == "table" and self._open:
            self.tables.append(self._open.pop())

    def finish(self):
        """Tables left open by unbalanced markup still count."""
        self.close()
        while self._open:
            self.tables.append(self._open.pop())
        return self.tables


def _tables(body: str):
    p = _TableRows()
    p.feed(_strip_mustache(body))
    return p.finish()


def _ragged(body: str):
    """Every table whose rows do not all span the same number of columns."""
    out = []
    for t in _tables(body):
        widths = [w for w in t["widths"] if w]
        if widths and len(set(widths)) > 1:
            out.append((sorted(set(widths)), t["labels"]))
    return out


# --------------------------------------------------------------------------
# the rule
# --------------------------------------------------------------------------

def test_no_template_has_a_ragged_table():
    """A two-cell row among full-width ones (or the reverse) is a row filed
    into the wrong table, which is how the countersign email put `Event`
    above its own headline."""
    bad = {}
    for key, tpl in TEMPLATES.items():
        r = _ragged(tpl["body"])
        if r:
            bad[key] = r
    assert not bad, (
        "these templates have a table whose rows span different numbers of "
        "columns, which means a row is in the wrong table:\n"
        + "\n".join(f"  {k}: widths {w} among rows {l}" for k, v in bad.items()
                    for w, l in v))


def test_the_title_row_shares_a_table_with_the_date_row():
    """The `{{#title}}` row is a gig detail, so it belongs in whichever table
    carries `Date` — the specific placement the countersign email got wrong,
    pinned across all fifteen templates that have a title row."""
    DATE_LABELS = ("Date", "Gig date")
    checked = 0
    for key, tpl in TEMPLATES.items():
        if "{{#title}}" not in tpl["body"]:
            continue
        tables = _tables(tpl["body"])
        title_in = [i for i, t in enumerate(tables)
                    if any(l in ("Title", "Event") for l in t["labels"])]
        date_in = [i for i, t in enumerate(tables)
                   if any(l in DATE_LABELS for l in t["labels"])]
        assert title_in, f"{key}: a {{{{#title}}}} row with no Title/Event label"
        if not date_in:
            continue
        assert set(title_in) & set(date_in), (
            f"{key}: the Title/Event row is not in the same table as the "
            f"Date row — it is in table(s) {title_in}, Date is in {date_in}. "
            f"A gig detail belongs in the detail table, not in the card.")
        checked += 1
    assert checked >= 14, (
        f"only {checked} templates were actually compared; this test passes "
        f"vacuously if the title rows stop being found")


# --------------------------------------------------------------------------
# the checker can see the bug it was written for
# --------------------------------------------------------------------------

def _reintroduce_the_bug() -> str:
    """Put the title row back where it was: in the outer card table, right
    after the logo row.

    The row is found by its SHAPE, not by its label. The label was `Event`
    when this was written and became `Title` hours later, on the owner's
    *"yes change to match the others"* -- and keying on the word made both
    reconstruction tests fail against correct code, which is the
    pinning-the-leftovers mistake `test_review_gate.py` made with
    `date('now')`. What is under test is which table the row sits in.
    """
    body = TEMPLATES["venue_contract_sign_needed"]["body"]
    detail = [l for l in body.split("\n")
              if l.startswith("{{#title}}") and "{{title}}" in l]
    assert len(detail) == 1, (
        "venue_contract_sign_needed no longer has exactly one {{#title}} "
        "row; this test's reconstruction of the bug needs repointing")
    # Strip the `width: 130px` the detail-table siblings carry, so the
    # reconstruction is the row as it actually shipped in the card.
    broken_row = detail[0].replace(" width: 130px;", "") + "\n"
    body = body.replace(detail[0] + "\n", "", 1)
    logo = [l for l in body.split("\n") if "gigsfill-logo_light.png" in l]
    assert len(logo) == 1, "expected exactly one logo row to anchor on"
    i = body.index(logo[0]) + len(logo[0])
    j = body.index("</tr>", i) + len("</tr>\n")
    return body[:j] + broken_row + body[j:]


def test_the_ragged_table_check_can_see_the_bug():
    """Delete the fix and this must go red. A checker that stopped parsing
    early would otherwise report the whole tree clean for ever."""
    broken = _reintroduce_the_bug()
    assert _ragged(broken), (
        "the ragged-table check did not flag the original bug, so it is not "
        "testing anything — check that _strip_mustache and _TableRows still "
        "parse these bodies")
    widths = _ragged(broken)[0][0]
    assert widths == [1, 2], (
        f"expected the card table to be flagged as 1-wide rows mixed with a "
        f"2-wide one, got {widths}")


def test_the_title_check_can_see_the_bug():
    """The same reconstruction must also fail the shares-a-table check."""
    broken = _reintroduce_the_bug()
    tables = _tables(broken)
    title_in = {i for i, t in enumerate(tables)
                if any(l in ("Title", "Event") for l in t["labels"])}
    date_in = {i for i, t in enumerate(tables) if "Date" in t["labels"]}
    assert title_in and date_in, "reconstruction lost one of the two rows"
    assert not (title_in & date_in), (
        "the reconstruction put Event and Date in the same table, so it is "
        "not reproducing the bug")
