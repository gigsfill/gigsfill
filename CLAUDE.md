# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Authoritative reference

`gigsfill-claude-doc.md` (in repo root) is a hand-maintained reference covering data model, every route module, schedulers, email system, booking pipeline, payment flow, known issues, and deploy. **Read it first** for any non-trivial change — especially anything touching booking, payments, contracts, schedulers, or the affiliate program. It also has a Changelog at the top tracking recent fixes; check there before assuming current state.

When you make a meaningful code change, also update the relevant section of `gigsfill-claude-doc.md` and add a Changelog entry (this is the project convention — see existing entries for tone/format).

## Commands

```bash
# Activate the project virtualenv
source /opt/gigsfill/venv/bin/activate

# Run API locally (production uses systemd + 2 workers; see Deployment below)
uvicorn backend.main:app --host 0.0.0.0 --port 8001 --reload

# Run the schedulers locally (separate process; do NOT also enable in API)
GIGSFILL_RUN_SCHEDULERS=1 python -m backend.scheduler_main

# Tests (pytest, in-memory SQLite via tests/conftest.py)
pytest                                  # all tests
pytest tests/test_services.py           # one file
pytest tests/test_services.py::test_x   # one test
pytest -k cancel                        # by name match

# End-to-end cancel flow (requires a running local server)
python test_cancel_flow.py

# Production service control (DigitalOcean droplet)
sudo systemctl status  gigsfill            # API
sudo systemctl status  gigsfill-scheduler  # Schedulers (single process)
sudo systemctl restart gigsfill            # API only
sudo systemctl restart gigsfill-scheduler  # Schedulers only
sudo journalctl -u gigsfill           -f
sudo journalctl -u gigsfill-scheduler -f
```

There is no JS build step or linter — frontend is vanilla JS served as static files from `app/`.

## Architecture (the things you can't infer from one file)

**Two-sided marketplace**: venues post gigs, artists book them. Live music–specific (the UI says "artists" and "venues", not generic terms). Stripe handles charges (venues) and Connect Express transfers (artists), with payouts firing the day after the gig.

**Process topology**: the API (`gigsfill.service`, 2 uvicorn workers on port 8001) and the schedulers (`gigsfill-scheduler.service`, single process running `python -m backend.scheduler_main`) are **separate systemd units**. The split is gated by the `GIGSFILL_RUN_SCHEDULERS` env var — set only in the scheduler unit. This is deliberate: when the schedulers ran inside uvicorn, both workers fired them and emails double-sent. Do not move them back into the API process. Both services read the same `/opt/gigsfill/.env`. Drop-ins in `/etc/systemd/system/<unit>.service.d/` (`secret.conf`, `override.conf`) **must be mirrored to both units** — otherwise the scheduler can't sign tokens.

**Dual-engine SQL**: SQLite by default (`backend.db` in repo root, WAL mode), PostgreSQL via `DATABASE_URL`. A `_PgCompatConn` shim in `backend/db.py` translates `?` placeholders to `%s` so the same raw SQL runs on both. Schema lives in `backend/db.py:setup_database()` (one giant function with `CREATE TABLE IF NOT EXISTS` + an additive `_add_columns()` helper). `backend/models.py` mirrors the schema as SQLAlchemy ORM but is kept in sync **manually** — when adding/changing a column, update both. Alembic is declared in requirements but unused.

**Single-slot vs multi-slot gigs branch in ~70 places.** Single-slot gigs store the booked artist on `gigs.artist_id`. Multi-slot gigs store one artist per row in `gig_slots`. Pay/start/end live on `gigs` for single-slot, on `gig_slots` rows for multi-slot. Result: many UNION queries and `if is_multi_slot:` branches. When changing a query, check whether both shapes are handled.

**Three cancellation endpoints** in `routes/gigs.py`, easy to fix one and miss others:
- `cancel_gig`           → `DELETE /api/gigs/{id}/cancel`
- `cancel_slot`          → `POST  /api/gigs/slots/{slot_id}/cancel`
- `delete_gig_with_slots`→ `DELETE /api/gigs/{id}/with-slots`  ← the venue UI's "Cancel Gig" button uses this one

All three need consistent transaction cleanup, flyer cleanup, and `last_cancelled_artist_id` handling. To verify which fired in production: `journalctl -u gigsfill --since "5 minutes ago" | grep -E "/api/gigs/.+/(cancel|with-slots)"`.

**Three clocks, and a gig date is on none of the obvious ones.** `gigs.date`,
`start_time` and `end_time` are **venue-local naive** strings. SQLite's
`date('now')` / `datetime('now')` and `datetime.utcnow()` are **UTC**, which is
5–8 hours AHEAD of every US venue. `date.today()` is the **process** timezone,
which is UTC on this droplet. `review_links.platform_now` is
**America/Los_Angeles**.

So `WHERE date(g.date) > date('now')` is wrong for part of every single day:
from about 4pm Pacific the UTC date has already rolled over, and the query drops
the gigs dated *tomorrow local*. That broke the artist warning on venue
suspension — the act playing soonest was the one never told (2026-11-19). Use
`payout_scheduler.venue_today(conn, venue_id, tz)` when the rows belong to one
venue, `platform_today(tz)` otherwise, and bind the result rather than asking
SQL for the time. Note which direction the bug runs: an over-inclusive filter
shows a stale row, an under-inclusive one **silently sends nobody anything**.
A test for this must inject the time — three tests once failed only between
5pm and 1am Pacific, and a vacuously-passing one is the same mistake inverted.
It also emptied the venue's own Pending Offers banner for the last hours of
every day (`/api/me/venue-hold-offers`, 2026-11-28). That one adds a case
neither helper covers: its rows span **several** venues, each on its own
clock, so there is no single date to bind — widen the SQL floor by a day
(over-inclusive on purpose; no US zone is more than a day behind UTC) and
measure each row against **its own** venue's today, resolved once per venue.
`tests/test_the_banner_asks_the_venues_clock.py` pins it by building the gig
dates relative to the real UTC date, so SQLite's `date('now')` — which no
Python patch can reach — gives the wrong answer at any hour, and the suite
tells the fix from the bug at noon as well as at midnight.

**A night that runs past midnight is on neither side of the browser's
clock, and the fix is `gfGigRunsOvernight()`.** `isGigStartedToday` (one
copy per calendar page) required the gig's date to be exactly TODAY, so a
night booked 11pm–1am answered **started NO, ended NO** from midnight
until it finished — neither under way nor over, for the hour the band was
actually on stage. Everything keyed on `started && !ended` stood down:
the whole Gig In Progress lock came back live, the modal lost its title,
the Delete button reappeared, and on the artist calendar the bubble
stopped saying the night had begun. The widening is **one day wide and
only for a gig that really wraps** — a future date, a past date, and an
overnight night that has finished all answer NO as before — and it uses
`Math.round` on the day difference, never a bare division, because the
two midnights are 23 or 25 hours apart on the two DST nights a year
(`/86400000` gives 0.958 or 1.042, so "is it yesterday" comes out NO on
exactly those nights). `gfGigRunsOvernight` in
`app/static/js/timezone-utils.js` is the one spelling of "an end at or
before the start lands on the next day": it had been written out in
**three** places and was absent from the fourth, the one that needed it.
Both pages' `isGigStartedToday` AND `isGigEndPassed` consult it behind a
`typeof` guard, so `timezone-utils.js` is **`?v=4` on all nine pages** —
a `typeof` guard with a stale cache-buster is an inert fix, which is
exactly how `gfToday` shipped dead. Not swept into it:
`venue.create-gigs.js`'s slot validator, which compares one SLOT's end
against its own start to decide whether two slots overlap — different
rows, a different question, reached from the capture-phase save guard
this file is warned about, and the shared helper answers differently for
an empty string (`"" <= ""` is true; a falsy-guarded helper is false).
`tests/js/a_night_that_runs_past_midnight_is_still_on.js` FAKES the clock
per case, because the hole is open for about an hour a day and a suite on
the real clock passes against the bug twenty-three hours in twenty-four;
it runs every case against both pages' copies and requires them to
**agree** rather than merely to pass, and it carries both no-end shapes
(`null` and `""`) because the comparison is on strings and
`"null" <= "23:00"` is false by character code — a suite with only the
null row cannot see the falsy guard being dropped, and a mutation of
exactly that survived its first draft.

**The browser has its own copy of the clock bug, and its fix is
`gfToday()`.** `new Date().toISOString().slice(0, 10)` meant "today" in
four places, and `toISOString` is always UTC — from about 4pm Pacific it
answers TOMORROW, and every one of those comparisons was against
`gigs.date`. So for the last hours of every day the venue's own screen
called tonight's gig past: dropped from `venue-create-gigs-init.js`'s
booked-nights list, moved into Completed by `venue.contracts.js`, past
for `venue.create-gigs.js`'s Rate Artist gate, and on the artist side
`artist-external-gigs.js` closed a showcase about eight hours before its
deadline. The browser needs no venue lookup for this — it is already
sitting in the user's timezone — so `gfToday()` in
`app/static/js/timezone-utils.js` builds the date from the LOCAL parts,
and each call site asks for it behind `typeof gfToday === 'function'`
with the old expression as the fallback arm. **`timezone-utils.js` had no
`?v=` on any of its nine pages**, which is the worst case for a
`typeof` guard: a stale copy has no `gfToday`, the guard falls through to
the UTC fallback, and the fix is silently inert. It is `?v=3` everywhere
now and `tests/js/every_clock_is_the_viewers.js` fails if a page drops
it. That suite pins `process.env.TZ` itself — jsdom reads the PROCESS
zone, so under UTC `gfToday()` and `toISOString()` agree and every
assertion in it would pass without testing anything.

**`services/venue_clock.py` is the one place that answers "has this night
happened yet".** Ten sites were on the UTC clock until the 2026-11-28 sweep;
pick the shape by whose rows they are. **One venue** → bind
`VenueClock(db=db).today(venue_id)`. **Many venues** → there is no single date
to bind: widen the SQL bound with `utc_floor()` / `utc_ceiling(n)` and then
`keep_upcoming` / `keep_past` per row. A widened bound **without** the
narrowing is worse than the bug — it adds a stale day instead of losing
tonight, and the two halves sit far apart in the file, so
`tests/test_every_clock_is_the_venues.py` pins both on all four digest
fetchers. **A platform-wide roll-up** (an admin count across every venue) →
`platform_today`, not narrowed at all; the number is a number, not a venue's
night. **An aggregate whose date predicate runs before a `GROUP BY`** →
`earliest_us_today()` (Hawaii's), the only bound a gig must predate to be past
for every venue, since there are no gig rows left to narrow once they are
grouped. Rows with no venue at all (`artist_external_gigs`) resolve by
`state_key`. The 2026-11-30 pass took the rest of the tree, and what it
found was worse than stale reads. **A clock can be destructive**:
`scheduler._run_started_gig_waitlist_cleanup` DELETEd waitlist and
`waitlist_offered` rows on `date < date('now','localtime')` OR
`start_time <= time('now','localtime')` — so from 4pm Pacific a gig dated
TONIGHT satisfied the first and its live waitlist, offers included, was
deleted before the night happened; and the second compared a venue-local
clock time against a UTC one, a flat 5-8 hour error, reading a 19:00 set
as under way at about 11am local. `VenueClock.wall_time(venue_id)` is the
missing half for that question, and its no-zone fallback is `"00:00"` —
a time no set has reached, so "has it started" answers NO. Also found:
the **artist warning on venue suspension again**, this time
`stripe_connect`'s copy, so the act playing soonest was once more the
one never told; a venue that could **remove its card without being
suspended**, because the count of future booked gigs dropped tonight's;
and an account deletion that **left orphans** — `entity_delete` repeated
the predicate in eight statements, so the gig dated tonight was neither
cancelled nor deleted and the gig row outlived its venue. That one now
resolves the date ONCE and drives every child DELETE off the snapshot,
rather than asking again per statement. A statement may opt out with
`-- clock-ok:` INSIDE its SQL plus a reason (a twelve-month chart, a
thirty-day retention sweep); it must be a SQL comment and not a `#` one,
because the sweep strips `#` comments before it looks, and it must carry
no braces — a brace in a SQL `--` comment has 500'd an f-string query
twice.

Three things not to sweep: `datetime('now')` against
`offer_expires_at` / `created_at` / `updated_at` is **correct** — those are
naive UTC — and that is most of the 69 occurrences in the tree; a comment or
docstring quoting the old comparison is prose, so strip comments (and
docstrings, via `ast`) before any `date('now') not in src` assertion, which
has now bitten twice; and a test that pins the literal `date('now')` is
pinning the **bug** — `test_review_gate.py` did, and broke when the bug was
fixed.

**A raw `conn.execute` row is a `sqlite3.Row` — bracket-index it, never `.get`.**
`row["col"]`, with `"col" in row.keys()` when the column may be absent. `.get`
belongs to dicts and SQLAlchemy `.mappings()` rows. The last one to forget was a
*logging* line in `_handle_charge_failure`'s final branch, sitting between the
suspension commit and the emails — so a venue's third declined charge would have
suspended them and then raised, telling neither the venue nor the artists, and
aborting that hour's whole payout sweep. It had never run, because nothing had
ever failed three times.

**A hand-booked venue is not told how often to book.** The
artist-frequency limit stops an ARTIST self-booking the same room every
week, which is why every gate enforcing it already waives it for a blast
token — a booking the venue invited is one the venue chose. At a
`venue_books` venue it chooses all of them (`block_direct_booking` 409s
all three doors, the blasts and digest are gated off by
`not_venue_books_sql`, and the only way in is an offer the venue sent),
so the rule has nothing left to protect against: it was 403ing an act at
contract-signing time for a night the venue had hand-picked them for
(2026-12-02). **`booking_mode.frequency_waived` is that decision, once**,
scoped to the MODE because the mode is the reason; it falls **CLOSED**
on a lookup error, unlike the blocking gates that fall open — a gate
that refuses may fail safe open, one that waives may not. **FIVE places
asked**: `_run_prebooking_checks` (shared by `book_gig` and
`book_with_contract`), `book_gig`'s own second inline copy, `book_slot`,
`gig_hold.respond_to_hold_offer` (the door a line-up offer goes through,
and the last one hit), and the gig modal's pre-check — whose Book button
is drawn from `bookable_by_me` and never consulted it, so the UI offered
what the server refused. Not waived: a rotation hold at an
`artist_books` venue, which is automatic rather than hand-picked.
`tests/conftest.py` had NO `venue_tax_settings` table, so
`_run_prebooking_checks` raised `no such table` the first time a test
reached it; and a bare "must not raise" there tests Stripe onboarding,
since W-9 and payout gates run after the frequency one.

**A license fee is ANNUAL and a gig is one night, and prorating it as the
year runs is the trap.** Some venues take their PRO fees out of artist pay
(2026-12-23, the owner: *"some venues take these fees out of their artist
pay! We need to implement this"*), and the owner's own instinct --
*"prorated for the entire year ... depends on how many dates venue books
gigs, but we don't have that number"* -- names the problem and the wrong
fix. **The denominator was measured, not assumed**: the only venue with a
booking history is Venue Demo (23 in a year, `is_test`), and Aztec Shawnee,
the venue this is for, has ZERO gigs -- so for the venue in question there is
nothing to divide by. But running proration is the thing to avoid even with
the number: the deduction on show #3 would differ from show #40, two bands
playing the same room three weeks apart would be charged differently, a
contract signed in January could not state a figure, and a true-up is
impossible once somebody has been paid. So the annual total,
`venues.pro_recover_pct` and `pro_expected_shows` are a **CALCULATOR**, and
the thing stored and applied is one figure, `venues.pro_per_show_cents` -- a
venue that does not want to think about it types it straight in.
**It reaches the money by reducing `pay_amount` in
`_create_booking_transaction`**, which makes it exactly equivalent to the
venue having posted a lower figure: the venue's charge,
`artist_payout_cents`, `_recompute_gig_fees`, the door settle and the 1099
all follow from that one number, with no second money path. **The
PLATFORM FEE is the one carve-out** (2026-12-23, the owner, on the first
real booking to carry a deduction: *"fix the platform fee, this should be
taken from entire gig pay, not less their license fees"*) -- the
deduction is an arrangement between the venue and the act about who
carries a cost the venue already owed, not a discount on the booking, so
a $200 night stays a $200 night to the fee. `gross_fee_cents` grew a
`basis_cents` for it: the RATE and the TIER read that, while
`amount_cents` stays the money that moves and is deliberately still what
`assert_profitable` reads, because the processor's cut comes out of what
is really charged -- pass the gross to both and the cost backstop
over-estimates its own costs. The tier half is not cosmetic: the ladder
steps at $1000, so a $1 recovery on a $1000 night dropped it from 10% to
7.5%, a $25 swing. THREE call sites, and the two that matter are easy to
half-fix: `_create_booking_transaction` adds back
`_pro_deduction_cents`, `_recompute_gig_fees` adds back the SUM of the
children's `pro_license_deduction_cents` (which is why that column is on
the row and not merely in a tooltip -- the DOOR settle reaches the fee
only through this path), and the self-pay accrual adds it to `_ft_amt`.
With no deduction `basis_cents` is the same figure, so every booking
without a recovery is bit-for-bit unchanged, and that is the first
assertion in section 14 of the test. **`basis_cents=amount_cents` is the
bug wearing the fix's keyword**: a source assertion that only asks
whether the keyword is PRESENT passes against it, and both mutations of
exactly that survived the first draft -- it reads the expression out of
the AST and requires an `Add` that names the deduction. Keeping the fee
on the gross and crediting the venue back needs the deduction threaded
through the parent charge AND every child, which is the shape that produces
ghost transactions. `transactions.pro_license_deduction_cents` is a
**snapshot for display only** -- `amount_cents` is already net, so nothing
subtracts it twice -- and it exists because *"why is this $193 and not
$200"* has to be answerable a year later, when the venue's settings have
moved on. **The split is by SLOT COUNT, not by who has booked**
(*"split the acts"*): bookings arrive one at a time, so counting booked acts
would charge the first act the whole figure and re-cut it when the second
signed, after the first contract had stated a number. A cancelled slot is
excluded; a legacy gig with NO `gig_slots` rows answers 1.
**Three carve-outs, and the third is mechanical as well as fair.** A TBD
night (`gigs.pay` NULL) is skipped -- `_create_booking_transaction` writes no
row and the venue settles directly, so there is nothing to deduct from. A
**door slot takes nothing at booking** and is deducted in
`door_settle.settle_door_deal` instead, against the settled gross, with
`settled_pay_cents` and `gig_slots.pay` left GROSS because they record what
the act earned; a re-settle recomputes from the receipts so the deduction
cannot compound. And `MAX_SHARE_OF_PAY = 0.25` caps it per slot: a $14 share
of a $20 open-mic slot is not a cost recovery, AND a deduction reaching the
whole pay would make `amount_cents` zero, at which point
`_create_booking_transaction` **returns early and writes no payout row at
all** -- so the act would be booked with nothing to pay it. Every lookup in
`services/pro_license.py` falls **CLOSED**, unlike the blocking gates here
which fall open: a missed deduction costs the venue a few dollars it can see,
a wrongly-applied one underpays a musician and nobody finds out.
**The venue's own Total Paid hover had to be told too** (2026-12-24:
*"the Total Paid hover text shows gig fee of $199. + $20 platform fee. but
it should also show the licensing fee held back if venue user is doing
that"*). Every sentence there names the gig fee and that figure is
already NET, so the breakdown added up and still did not explain itself —
a night posted at $200 read back as $199 with nothing naming the dollar.
The FEED is the half that could not work: the deduction is on the
artist_payout CHILD rows and this tab renders the `venue_charge` PARENTS,
whose own column is NULL, so `_enrich_venue_txns_with_pro_deduction`
sums the children scoped exactly as `_recompute_gig_fees` scopes them
(and falls back to the row's own column for a `free_trial` audit row,
which IS the record and has no children). Deliberately NOT read off
`slot_details`, which carries the per-slot figure already: that list is
built from `gig_slots`, and a legacy single-slot gig keeps its act on
`gigs.artist_id` with no slot rows at all, so it is empty while the
deduction is real. The clause names the GROSS, because that is the figure
the venue set and remembers, and stays off a `payment_cancelled` row,
where the gig fee is not owed at all.
**And the ARTIST's Total Paid cell had no hover at all** (2026-12-24).
The venue's has carried one since Jul 2026; the act's was a bare green
number, so three figures sat in a row with nothing saying how they
relate -- which on a night carrying a recovery is precisely where the
arithmetic needs explaining. It answers the MONEY question only, because
the Status column already carries a per-state `statusTip` (where the
money is, when the bank sees it, what to do if it failed) and two
tooltips in one row explaining the same thing is worse than one; a test
pins that the payout timeline stays out of it. **The platform-fee
sentence is BRANCHED, not asserted, and that is the whole lesson**:
*"GigsFill takes nothing out of artist pay"* is the policy and is true
of every current row, and it is FALSE on **15 real `artist_payout`
rows** whose `amount_cents` exceeds their `artist_payout_cents` (gigs
496-591, from before the fee moved wholly onto the venue) -- rows still
sitting in somebody's Earnings History, so the copy reads the row's own
figure instead of restating the policy at it. There are **THREE** arms,
not two: a `self_paid` night (free trial or Venue Pays) is charged no
platform fee by anyone, so naming the venue as its payer describes a
charge nobody made -- it says only that nothing came out of the pay. The
first draft had two arms and that third one is pinned by its own
mutation. The licensing clause names the GROSS, like the venue's, and
stays ONE sentence rather than repeating the Gig Pay column's sub-line,
which already explains what the deduction is; both sides compute the
gross as `gig_fee + pro_deduction` (net on both feeds) and the test
compares them, while *"your platform fee is charged on the full"* stays
on the VENUE's copy alone -- on the artist's it would tell an act it had
been charged a fee on money it never saw. Cancelled rows carry neither
clause: nothing moved, so there is nothing for either to describe.
`tests/js/the_total_paid_hover_names_the_money.js` RENDERS the block out
of the real file rather than grepping it, because every interesting case
is a different arm of one `if` and a grep matches whichever arm is
first.

**`pro_license.explain` is the one speller** and `gfProFeeNote` in
`gig-modal.js` is its browser twin; `None` means render NOTHING, because a
"$0.00 licensing" line invents a charge. Disclosure is at FIVE surfaces and
each is pinned at its SOURCE, not its formatter: the gig modal (`pro_fee` on
the payload plus `slots[].pro_deduction_cents`, per slot because the cap is a
share of each slot's own pay), the booking email, **the approval email**
(`approve_booking` skips the artist half of `send_booking_emails`, so that is
the only confirmation an approved act gets -- the one place the deduction
could have gone undisclosed entirely), both contract builders, and the
Payments tabs via the shared `buildPaySlotTooltip`, which serves the venue's
table too. The settings panel moved from `venue-edit.html` to **Settings ->
PRO Licensing** on the calendar (`#ec-licensing`,
`switchEmailSubTab('licensing')`,
deep-linked with `&sub=licensing` -- the LABEL gained the two letters and the
ADDRESS did not, the `lineup` split again, because the address is also what
the onboarding route, the suspension dialog and the profile pointer all
name), and the old section is a **pointer, not a
second copy** -- `venue-email-center.html` is a whole page nothing loads
because the live one became a tab and the old one was kept. The ~130 dead
lines in `venue-edit-init.js` were DELETED rather than left guarded. Three
test traps: `pro_licenses` was absent from `tests/conftest.py` entirely, so
`annual_total_cents` raised `no such table` the first time a test reached it
(the `venue_tax_settings` shape); a mutation removing the explicit TBD guard
SURVIVES, because the cap already forces zero there -- an equivalent mutant,
not a gap; and `DROP TABLE venues` cannot stage a read failure (foreign keys
refuse it), so the unreadable-settings case renames the column instead.

**And the panel pass the day after is five layout facts and three
behavioral ones.** (1) **A heading sits at its track's left edge and an
input's text starts 13px in** (`gigsfill.css` gives every input
`padding: 10px 12px` inside a 1px border), so the two heading cells over an
input carry that inset and the two over plain text do not. (2) **The last
track is a NUMBER, not `auto`**: the heading row's last cell is empty while
the data row's holds the Upload button, so an `auto` track made the heading
row's one flexible column ~75px wider and every heading from Expires
rightward sat that far right of its box -- identical `grid-template-columns`
strings are NOT enough on their own, and this was found by measuring in
headless chromium, not by reading. The flexible track is the **file** column
in the middle, which is what keeps Expires / Annual Fee / Upload in the same
place whether or not a PDF is attached. (3) The calculator's value column is
one three-cell block, `[prefix][box][suffix]`, with the symbol cells
**present and EMPTY** where there is no symbol -- a collapsing cell puts the
shift straight back, which is the whole of *"the $ and % signs are making the
text boxes shift"*. (4) `mobile.css` carried four `!important` grid-area
rules aimed at `.pro-license-row` **as it stood on `venue-edit.html`**; the
panel moved, the rules did not, and `venue-create-gigs.html` loads that sheet
too -- so a dead fix out-shouted the live one on every touch device. Deleted,
and the row stacks at **1024px** rather than 700 so the iPad-portrait
collision it unpicked cannot happen (a coarse pointer forces 16px inputs and
a WebKit `input[type="date"]` is wide at that size). (5) The uploaded-license
link is a cell IN the row, which is a **POSITION**: the old shape kept the
same id and the same anchor and merely sat after the row's closing tag, so
every presence assertion passed against it.
Behaviorally: the panel **auto-saves as you type**, so
`gf-reload-after-save.js` skips `/pro-licenses` -- a reload 1.1s after the
last keystroke takes the focus and the sub-tab with it -- while the warranty
checkbox goes through the SHARED `PUT /api/venues/{id}`, which cannot be
skipped there and calls `window.gfSuppressReload()` for itself. A **new
venue is routed here by the checklist** (`VENUE_TASKS.pro_licensing`, NOT
mandatory -- an incomplete mandatory task is what refuses the Add Gig modal),
with a dated `INSERT OR IGNORE` backfill in `db.py` so adding the row does
not re-open the setup popup at every venue that had already finished. And a
**suspended venue can read it**: the server gates none of the three
`pro-licenses` endpoints, so the non-dismissible wall was the only thing in
the way, and `venue-payment-guard.js` now carries its own way in -- the wall
CLOSES rather than weakening, `suspensionActive` stays true and the gig-save
gate still re-opens it. There are **four** endpoints now: the file comes
back off beside the LINK, not beside Upload (2026-12-23, the owner's own
second reading of his ask). The difference is what the control can promise
-- beside the link it means *this file*, it exists only while there is one,
and nobody presses it without having seen what it takes away, whereas beside
Upload it would have had to clear the number and the expiry too, boxes that
already save an empty value as NULL in front of the venue. The ROW survives
the delete, because `annual_fee_cents` lives in it and is what the whole
calculator rests on; the column is cleared and COMMITTED before the unlink is
attempted, so a row whose file was lost is not the one row a venue can never
tidy up; and the stored path is a string, not a fact, so the bytes are
touched only where it resolves inside that venue's own licensing folder --
`_unlink_pro_file` is one copy of the containment check because `pro_name`
now reaches a path in both directions. Two test traps: a mutation making the
straight-to-delete path unconditional leaves every *"is `showConfirm`
there?"* assertion green, so the test slices to the first `_removeFile(` and
requires the `typeof` guard above it; and a refusal must put the cell BACK,
since an empty cell says the file has gone -- captured before the wipe,
restored in the `catch`.

**And the licenses are a LIST now, with a reminder on each row.**
2026-12-23, the owner: *"how about adding below the 4 PROs we currently
have, an + ADD License button ... In addition, we could add a simple alert
system, that the user can check for each row ... Default this setting as
on"*. The four stay fixed and are the panel's STRUCTURE -- deleting one
would take `annual_fee_cents`, the figure the whole calculator rests on,
and the panel would draw the row back empty on the next render, so the
total would move with nothing on screen to explain it. Anything added is
the venue's own and carries a small x; `is_custom` is DERIVED from
`PRO_NAMES` rather than stored, so there is no second fact to keep in
step. Five things worth knowing.
**`_PRO_UPLOAD_NAMES` is gone.** A frozen set of five codes cannot survive
a venue naming its own licenses, and a whitelist that admits anything is a
whitelist in name only -- so the question became *"does this venue have a
license by this name?"*, which `_resolve_pro_name` answers from the
venue's own rows and `_pro_file_slug` makes safe by stripping the filename
to `[a-z0-9]`. The fixed four pass before any row exists, because the
panel draws them before anything is saved. Deleted rather than left
beside it: a dead validator with a confident comment is what the next
reader calls again.
**`UNIQUE(venue_id, pro_name)` is case-SENSITIVE in SQLite**, so the PUT
folds a name against the venue's existing rows (the STORED spelling wins,
being the one they have been looking at) and `canonical_pro_name` folds a
fixed PRO back to upper case -- without either, "ascap" or "jukebox
license" is a SECOND row the panel draws twice and `annual_total_cents`
sums twice. A name that cannot be stored is SKIPPED, not 400'd: this
endpoint saves the whole panel on a debounce, so refusing over one bad row
loses the five good ones beside it. `_MAX_PRO_LICENSES` is the backstop,
because the save CREATES a row for any name it is handed.
**No license name ever reaches an inline `onclick`.** `_esc` turns an
apostrophe into `&#39;`, which the HTML parser hands straight back to the
JS parser as a bare quote, so "Joe's permit" would close the handler's
string mid-attribute: every row control is reached by DELEGATION off
`#proLicenseRows`, one listener, which also survives each re-render. Row
ids come from `_keyFor` -- `[a-z0-9_]` with a numeric suffix on collision,
since two rows answering one `getElementById` is a row whose boxes write
into its neighbour -- and the fixed four keep their old plain keys
(`pro_ascap_number`).
**The reminder's switch is the ROW's**, `pro_licenses.expiry_alerts`,
DEFAULT 1, and **NULL reads as ON in every reader** (`alerts_on`, the GET's
normalization, and `_fill` in the browser) because the owner asked for it
on by default and a row written before the column existed must not read as
*"they switched it off"*. It is deliberately NOT an `email_preferences`
type: the tick box beside the date IS the setting. Absent from a PUT means
"not told", the same rule the annual fee follows.
**And the venue says which licenses artists help carry.**
`pro_licenses.include_in_recovery`, DEFAULT **0**, and NULL reads as 0 --
the exact opposite of `expiry_alerts` beside it, deliberately: a reminder
costs nobody anything so it is opt-OUT, and a figure that comes out of a
musician's pay is opt-IN (2026-12-23, the owner: *"some may just be for
themselves to track, cost of doing business"*). `annual_total_cents` sums
only the ticked rows, which is where it reaches: **the tick moves the
CALCULATOR and never the money.** `per_show_cents` reads
`venues.pro_per_show_cents`, the figure the venue stored, so unticking a
license changes what the panel suggests and re-prices nothing already
contracted -- making it reach the deduction would be a second money path,
which is the shape this whole feature was designed to avoid, and a test
pins that the stored figure does not move. The fee STAYS on the row when
it is unticked, because the row records what the venue pays. The panel's
own `_recalc` applies the same filter, or it suggests a figure the server
will not, and the first calculator row stopped saying *"all PROs"* --
with a `#proRecoverCount` line under it, since a $0.00 total under a
switched-on recovery is the one state a venue reads as a fault. The row
is **eight cells** now, so the stacked layout starts at **1210px**
rather than 1024 and the uploaded-license label may WRAP; both grid
templates, the heading row's cell count and the narrow layout's
`nth-child` list move together, and this was MEASURED in headless
chromium rather than reasoned about. That breakpoint moved TWICE in one
day and for one reason each time -- the row got wider and the single
flexible track paid for it: 1024 -> 1100 at the eighth cell (fixed
tracks ~780px), then 1100 -> 1210 when the number box went 176px ->
**286px** (*"add 10 characters"*; 30 digits at 0.85rem system-ui is
259.5px, plus the 26px of chrome `gigsfill.css` gives every input).
**The track is what sets how much a venue can see** -- the input is
`width: 100%`, so `size="30"` agrees with it and decides nothing, which
is why the box showed about 17 characters while its `size` said 20.
Widen a track without moving the breakpoint and the uploaded-license
column, the only cell with nowhere else to go, is what gets squeezed. Three mutations that survived a first draft and are now pinned:
the GET's normalization is invisible unless a test sets the column to
**NULL** (a row the save path wrote already reads 0), nothing checked
that the panel SENDS the tick it draws, and nothing pinned the narrow
layout's span list -- a cell dropped from it silently pairs with
whatever follows.

**`payout_scheduler.remind_expiring_pro_licenses` is the sweep, and its
CLAIM is the whole rate limit** -- an `INSERT OR IGNORE` into
`pro_license_alerts` on `(pro_license_id, expiration_date, tier)`,
committed BEFORE anything is sent. That key cannot drift, which is the
whole lesson of the `remind_unfinalized_picks` tombstone; it re-arms only
when the venue sets a new expiry date, which is exactly when a new cycle
should start. The tier is the **tightest threshold CROSSED** (30, 7,
expired) and never an exact day -- an exact match is one tick wide and a
restart loses that notice outright -- and `EXPIRED_GRACE_DAYS` bounds it
below so the first sweep after a deploy does not mail every venue about
every stale date it ever typed. ONE email per venue per tick, not one per
license. The clock is the VENUE's: the rows span venues, so the SQL bound
is widened with `utc_floor`/`utc_ceiling` and each row is measured against
its own venue's `venue_today` -- a widened bound ALONE adds a stale day
rather than losing one. `pro_license_alerts` carries **no foreign key** to
`pro_licenses`, because every FK to a parent here is NO ACTION and these
parents really are deleted; both delete sites clean it explicitly. Three
test traps: the fixture had neither the table nor the column, and without
the table the sweep's `no such table` raises inside the per-venue `except`
and reports *"nothing was due"* -- so every assertion passes against a
sender that sends nothing, which is why these tests build the real schema
in a subprocess; every date is built relative to the real UTC date,
because a literal date falls outside the widened SQL bound and the sweep
then reports nothing due at any hour; and `_render_vars` does NOT escape,
unlike the three other renderers, so a license name is escaped on the way
in and a test plants `<b>` to prove it.

**A note about a NIGHT and a note about an ACT are two screens, and the
automatic half of the second must not accuse anybody.** `venue_gig_notes`
is the per-(venue, gig, artist) box behind My Artists -> Past Gigs and has
held live rows since May 2026; `venue_artist_notes` (2026-12-22) is the
running record of the ACT, a dated LOG for the reason `venue_prospect_notes`
is one -- working with an act is a sequence of things that happened and one
overwritable field means each erases the last. `note_date` is the day the
note is ABOUT, `created_at` when it was typed (Saturday's show written up on
Monday files under Saturday), and `author_user_id` is there because a venue
is a TEAM. **The site's own lines are DERIVED, never written**
(`services/venue_artist_log.timeline`): a written copy starts at the deploy,
needs a write at every event site -- cancellation alone has FIVE -- and can
contradict its source, while a derived line IS the source and reaches back
to the venue's first gig. Each source runs in its own `try` and a failure is
REPORTED to the screen, because quietly serving nine tenths of a reliability
record reads as *"nothing happened"*. **`gig_cancelled_artists` records BOTH
directions**, deliberately since May 2026 -- the venue-cancels branch of
`cancel_gig` writes it so the re-blast does not reach the act just taken off
the night -- so reading it as *"they cancelled"* prints a false mark on a
real act for a night the VENUE called off. `cancelled_by`
(`artist` | `venue` | `expired` | NULL) is the fix, taken from the value
`cancel_gig` already FORCES to match the caller's real role rather than
trusting the body; `expired` is `contracts._cleanup_expired_holds_impl`'s
hold lapse, apart from `artist` because *"they cancelled on me"* and *"they
never got round to signing"* are different complaints; and a pre-column row
says the neutral `UNATTRIBUTED_CANCEL` rather than the likely thing, because
a guess here is an accusation. The sweep is per CALL SITE, not per function:
three of the five sites sit in functions that already name `cancelled_by`
for the emails, so a grep of the enclosing function passes with the argument
deleted -- and the recorder's default is None, which prints the neutral
line, so the mutation is a SILENT downgrade with no error and no empty
screen. Two traps found while testing: `users` has `first_name`/`last_name`
and **no `name` column**, so a `u.name` join parses, reads correctly and
500s in production; and `gigs.date` is NOT NULL in production as well as in
the fixture, so the undated-row case is reachable only as an empty STRING.
**And the BLASTS read that same table the same wrong way** (2026-12-24).
`cancelled_by` was added on 12-22 for the notes screen, where reading
`gig_cancelled_artists` as *"they cancelled"* printed a false mark on a
real act. THREE senders read it too and none asked the direction -- the
preferred blast and the radius blast in `routes/gigs.py`, and
`gig_reminders._SHARED_EXCLUSIONS` -- so a venue that took an act OFF a
night could never tell that act about the night again, permanently and
with no way to undo it. There the cost is not a false sentence but
silently withheld work. **Two things make the direction safe to drop and
both are load-bearing.** The immediate case is covered by a DIFFERENT
mechanism: the blasts bind `:excl_aid` from
`gigs.last_cancelled_artist_id`, which IS that artist on the cancelling
request (`[BLAST] auto-excluding last_cancelled_artist_id=3`), so only a
LATER blast reaches them. And the venue already has a deliberate tool for
*"not this act"* -- `venue_artist_bans`, two clauses up in the same query
-- so a cancellation row was serving as a second, implicit, permanent
ban, the third implicit *"nobody should see this"* after
`venues.is_live = 0` and `gigs.is_draft = 1` and the one `roster_only_sql`
was deleted for being. A blast is a BROADCAST to the whole roster, not a
personal invitation, so re-including an act costs one email about a real
open night while excluding one costs the venue its night. **But NULL
falls CLOSED** -- four pre-column rows exist -- and `COALESCE` is the
whole of that: `cancelled_by != 'venue'` is NULL for a NULL row, which
SQL does not treat as true, so the row drops out of the subquery and the
artist is NOT excluded, the exact inversion of the intent and invisible
to any test that does not stage a NULL. `expired` stays excluded: a
lapsed hold is its own kind of not-answering. The two blast queries are
plain `text()` strings and NOT f-strings, so the predicate is three
copies rather than a spliced constant -- converting a 60-line
money-and-mail query to an f-string is how a brace in a SQL `--` comment
500s an endpoint -- and `tests/test_a_venue_can_ask_again.py` forces the
three to AGREE, pins the sender count so a fourth cannot appear unseen,
and reads each clause out of the source **paren-matched**, since
`COALESCE(cancelled_by, '')` made a naive stop-at-the-first-`)` hand
SQLite *"incomplete input"*. Live effect when it shipped: exactly one row
(Fifty Proof on gig 636). Noted next door:
`gig_reminders.DECLINE_EXCLUSION_SQL` is imported by NOTHING while its
comment calls it *"the SQL fragment every recipient query needs"* and its
test said it *"is pasted into the recipient queries in routes/gigs.py"* --
all three senders carry their own copy; the claim was corrected rather
than the constant deleted, since it is what a reader comparing the three
wants.

Severity note for the count beside the link: it is stamped onto all THREE
roster row shapes the way `has_completed_gig` is, since a column on the
first query would leave the banned and non-preferred rows without it --
which is exactly where a note about a difficult act lives.

**Every line in that record takes Edit and Delete, and the two words mean
three different things.** The controls were gated on
`isNote && source === 'note'`, so the automatic half had neither; the owner
asked for both on everything the same day (*"just always have an Edit and
Delete button even on the auto derived entries"*), pointing at a Dec 2 line
reading *"Hey accept!!"* -- which is `preferred_artists.request_note`, **the
ACT's own words**, and so the clearest case for why Edit cannot mean
*rewrite*. A typed note is edited in place. A per-NIGHT note writes the row
Past Gigs already owns, never a second copy here. A derived line gets the
venue's words **attached underneath it** (`venue_artist_notes.source_key`,
one per line by UNIQUE index, so a second Edit re-opens the same note);
overwriting the sentence would let the record contradict the tables it is
read from, which is the one failure deriving it was meant to rule out.
**Delete on a derived line HIDES it** (`venue_artist_log_hides`, per
venue+artist), because there is no source row it would be safe to remove --
the night really was cancelled, and `DELETE FROM gigs` takes the contract and
the money with it -- and the hide is REVERSIBLE behind a *"N removed lines"*
toggle, since a reliability record that can be pruned beyond recall is
whatever the venue felt like keeping. Every entry therefore carries a stable
`key` built from the SOURCE ROW's id (`cancellation:12`), never its position:
both writers outlive the render. Three traps. The migration is TWO-part --
`CREATE TABLE IF NOT EXISTS` never alters a live table, so `source_key` needs
`_add_columns` as well, and its UNIQUE index must be created **after** that
ALTER and not beside the CREATE, or it names a column that does not exist
yet. An attached note whose line is gone (the gig deleted, the offer swept)
is kept as a free-standing entry rather than dropped: the site's sentence may
vanish with its row, but the venue TYPED that. And **a source assertion that
searches the actions block for `>Edit<` cannot see the bug** -- re-gating the
whole block on `e.source === 'note'` leaves every such assertion green,
because the words are legitimately three lines below picking which Delete to
call. That mutation survived the first draft; the test now slices the
`} else if (` CONDITION and fails if `source`, `kind` or `isNote` appears in
it.

**`preferred_artists.status` has FOUR live values and `invited` is the
one nothing reads.** `make_artist_preferred` has written it since
2026-09-29 (`invited` grants nothing — every privilege check tests
`approved`), and for three months no venue-facing surface knew the value
existed: `venue.create-gigs.js` kept only the `approved` ids so the
Search Artists row re-offered Invite, which RE-SENDS the email;
`my-artists.js` had no filter arm, stat bubble, badge or action buttons,
so the feed returned the row and the UI dropped it; and the invitation
email's button pointed at the act's own profile page. `pending` is the
same wait in the other direction and has the full treatment — when
adding a status, that is the checklist. The accept/decline endpoints
(`/api/artists/{id}/preferred-invitations`,
`/api/preferred-invitations/{id}/respond`) existed with nothing pointing
at them; **`app/preferred-invite.html` is the splash page that does**,
and it LISTS rather than taking an invitation id, because a withdrawn
invitation then reads as "nothing waiting" rather than a 404 and because
a page that let the server resolve the act would repeat
`_artist_for_user` — here badly enough to let somebody ACCEPT another
act's invitation. **Withdrawing is its own door**
(`POST /api/preferred-artists/{id}/withdraw-invitation`): the generic
DELETE refuses anything but `revoked`/`denied`, and an `invited` row is
the one case where nothing of the artist's is dropped but they HAVE been
emailed — so it removes the row (a new `withdrawn` status would read as
BLOCKED to `gig_modal`'s `preferred_status not in ('approved', None)`
arm) and sends `artist_preferred_invite_withdrawn`. The venue's invite
note is stored in `request_note` so the splash page shows what the email
showed, and must be read BEFORE the write that stores it.

**An empty slot is not an outstanding task, and `open_all` is one
UPDATE with two meanings.** `resolve-exhausted`'s `open_all` arm and
`/hold/release` both do exactly `UPDATE gigs SET hold_status = NULL`. At
an `artist_books` venue that really does open the empty slots, because
`book_gig` / `book_slot` 403 a held gig; at a `venue_books` venue it
opens nothing an artist can use, because `block_direct_booking` 409s all
three doors on the MODE whatever `hold_status` says. So *"Open Empty
Slots To All"* was simply false at a hand-booking venue, where the honest
name is **"Leave Slot Un-Filled"** — the same button, not a second one,
since a second would be two controls with one effect. The mode-dependent
SENTENCE lives on the server, because `hold-mgmt.js`'s handler sees only
the POST response: a branch written there takes the artist_books arm
every time. `venue_books` is on `GET /hold-status` too, for the label the
panel picks before anything is pressed. Both senders need it —
`release_hold` was the sibling copy carrying the same falsehood.
The panel also stopped SHOUTING (2026-12-03, the owner: *"we shouldn't
force the user to do anything with the open slots if they don't want to
... maybe having open slot 1 is fine for them and they'll never fill
them"*). With a slot booked it goes quiet — slate, not amber, *"Open Slot
— Nothing Required"* — and the old *"N slots still need someone — your
call"* is gone, because it was true in only one of three cases: a booked
night and an unbooked `venue_books` night both cost nothing, while an
unbooked `artist_books` night is the one that still asks, and says WHY
(`hold_status` is what keeps the booking doors 403ing, so the date sits
shut to every artist until it clears). Two traps. **`cancel_empty`
DELETEs** — the Jul 2026 rewrite — and deletes the WHOLE GIG via
`delete_gig_completely` when no booked or in-flight slot survives, which
is the usual exhausted shape; the series copy in
`venue-hold-offers-banner.js` was updated to say so and the per-gig
dialog still promised *"the slot rows themselves stay on the gig"*, while
its success line read `data.cancelled_count`, a field the endpoint has
never returned. And **`from_lineup` is `bool(_n and _n == _fin)`, which
is False when `_n` is 0**, so a gig whose hold rows have been swept shows
this rotation panel even at a hand-booking venue (gig 780) — the copy
must not assert that a hold list declined when `waitlist` is empty.
`tests/js/a_hand_booked_venue_opens_nothing.js` reads the rendered
labels, hover text and the words `showConfirm` is really called with; a
colour assertion there must tolerate jsdom re-serializing
`rgba(245,158,11,…)` **with spaces**, which made one check unfailable.

**An artist's calendar is about a PLACE, and it was not until
2026-12-03.** `GET /api/gigs` filtered on four things -- test venues,
published-or-owned, the hand-booking roster rule, venue-is-live -- and
none was distance, so every live venue in the country was on every
act's calendar. Radius existed ONLY for the blasts and the digest (who
gets EMAILED). `roster_only_sql` hiding `venue_books` venues read as a
distance rule because the reported pair differed on both axes; reversing
that rule, as first proposed, would have put the 1300-mile venue ON the
calendar. `gig_visibility.within_radius_sql` is the real one. It **fails
OPEN** on a missing artist location, a missing venue location, or no
radius -- a distant gig costs a glance, an empty calendar tells an act
there is no work. **0 never means unlimited**: the field is `1-100` and
anything lower clamps UP to 1 (the range lives in the LABEL, *"Mile
Radius (1-100)"*, on all five such fields). **A relationship beats the
distance**: an approved preferred roster, a booking, or an availability
row exempts a venue, because a hand-booking venue that deliberately
approves a touring act 1300 miles away would otherwise have its dates
hidden from that very act, which could then never mark itself available.
`pending`/`invited` grant nothing. The radius lives on
`artists.calendar_radius_miles` (NULL = 20), never `localStorage` -- one
account owns several acts -- and
`gig_visibility.stored_calendar_radius` is the default `list_gigs`
applies, so the first paint is already right. **Both resolvers, because
there are two handles**: that one for a SQLAlchemy session and
`stored_calendar_radius_raw` for a DB-API cursor, which is how the
weekly digest reads it -- it computed its nearby block at a fixed 20
until the same day, so an act that set 100 saw a hundred miles of
calendar and was then emailed about twenty. The digest resolves it PER
ACT and quotes the **widest** contributing radius in *"these gigs are
within N miles of you"*, because that list is merged across every act on
the account and the minimum would describe a 40-mile gig as being within
5. The box still is not *"how far you will travel"*: every blast
measures outwards from the VENUE's own `radius_miles`, so who can reach
the act is still the venue's decision, and
`test_the_update_is_weekly.py` holds a tripwire against the copy
promising otherwise. **Before reporting what a visibility change will
cost, check `is_test` and `is_live`**: a first pass here claimed 18 of 22
artists would lose their calendar by counting Venue Demo, which is
`is_test = 1` and visible only to the admin and its own team.

**With distance real, the roster rule is DELETED -- and a filter had to
become a SENTENCE.** `roster_only_sql` no longer exists (2026-12-03,
both feeds, one day). It still hid a NEARBY hand-booking venue's
calendar from a nearby act, which is the opposite of the owner's intent:
*"do all published gigs show up, but when clicked they get the 'need to
be preferred artist to add availability banner on each gig modal'? ...
this way Aztec doesn't ever show a blank calendar."* Then the anonymous
city feed, which had kept it half a day because nobody there can ask for
preferred status: *"yes public city feed, display PUblished gigs for
hand-booking venues, same as all other venues."* **Removed rather than
left unused** -- a dead SQL visibility helper with a confident docstring
and a green suite is what the next reader calls again -- with a
tombstone where it was and
`tests/test_a_hand_booked_calendar_is_its_rosters.py` repointed to fail
if any live code names it (comments and docstrings stripped via `ast`
first: several modules discuss it on purpose). **The two deliberate
tools for "nobody should see this" are `venues.is_live = 0` and
`gigs.is_draft = 1`**; this was a third, implicit one. The owner drew
the draft line in the same breath -- *"Draft gigs are always hidden from
everyone except that venue user until published"* -- and on the PUBLIC
feed `published_sql` carries **no owner escape** (unlike `list_gigs`,
which uses `published_or_owned_sql`): a venue reads its drafts on its
own calendar, and the `only_venue` escape bypasses the is_live clause
and not the draft one, which is the right way round. `_gv_roster_pub()`
there BUNDLED the roster clause with `venue_live_sql`, so a careless
delete takes both. Two rules NOT swept with it: the 6am digest and the
three blasts still skip a `venue_books` venue (`not_venue_books_sql`),
because who gets EMAILED is a different question from what a calendar
shows.
**`booking_mode.roster_block_reason` is the replacement**, split out of
`block_if_not_roster` so the gate raises and the screen prints ONE
string: `gig_modal`'s `availability_block` and, per row for the bulk
list, `/gigs`'s `can_declare_availability` (resolved once per VENUE --
a calendar is dozens of dates at a handful of rooms, and a per-gig cache
would look identical in every test). Both fall OPEN, like the gate.
What the removal exposed is the lesson: the modal's three `venue_books`
banners each promised *"You can still tell them you're available"*, true
when written on 11-21 and **false from 11-23**, when
`block_if_not_roster` went on `declare_availability` -- and nothing
noticed for ten days because the rule being removed was hiding those
dates from precisely the acts the door refuses. The same stale promise
had reached the `venue_preferred_revoked` email (*"they can still mark
themselves available"*, to the VENUE), the venue digest's
empty-calendar note (*"artists in range"* -- it is the roster), and two
JS comments citing that email as authority. **Absent means YES** on both
new fields, deliberately: an older payload is an older
`roster_only_sql`, and that act could not have opened the modal at all.
The withdrawal is NOT gated -- an approval revoked after the act
answered leaves a live row on the venue's picking list, and the modal
and the bulk list are the only ways off it, so `_availabilityBtn`'s
guard is `block && !already` and `venuesWithDates()` keeps a blocked
venue the act already holds a row at. The calendar BUBBLE stays `open`
rather than `blocked`: grey-struck means *"nothing you can do here"*,
the venue may still pick this act, and `blocked` is also what the bulk
list reads for its row state.

**A refusal that explains nothing reads as a broken screen.** *"No
Matching Slot"* on a night with an OPEN slot is usually true, not a bug:
on gig 780 slot 1 asks `Solo,Duo` and the act is a `Full Band`. Do not
"fix" it by widening the dropdown -- `offered_slots` narrows the
ACCEPTANCE picker by type too, so an offer on an overridden slot returns
`"retyped"` and the act cannot accept it at all. The owner was offered
the override and **chose to keep the rule** (2026-12-03), so the tooltip
carries the reason instead: `gfLineupRow.noMatchWhy(act, openSlots)`
prints what each open slot asks for and what the act is, in the same
`axes` order so the differing line reads straight down, plus the two ways
out. It is DESCRIPTIVE on purpose -- `gig_hold._artist_matches_slot` is
the authority and the frontend already mirrors it once; a third copy
written to explain rather than decide drifts from both. The four status
labels in that column are Title Case together (`No Matching Slot`,
`Night Is Full`, `Slot Offered Out`, `Already Booked`); one lower-case
label among them reads as a fault.

**On the Gig Line-Up board a night has THREE fill states, and the colour
is the second cue.** `bookedFull` (`booked.length && !open_slots`) is
red; **`bookedPartial`** (`booked.length && open_slots`) is yellow, added
2026-12-03 because a part-booked night previously fell through to the
picked/offered edge and so looked like a night nobody was on. Yellow
rather than red deliberately: reddening it says *"finished"* about a
date that still needs filling, and a venue that believes a night is done
stops working on it. Both outrank picked and offered -- a booking is a
fact, a pick is a plan. The yellow SHARES the DRAFT amber; that is
tolerable only because `is_draft` is tested first in every chain, a
draft can barely be part-booked (artists cannot see it, `finalize`
refuses it), and DRAFT is printed as a word. **The owner is
colour-blind**, so every state must be legible without the hue: the
card's slot strip is that half. `get_venue_availability` sends `slots`
(every non-cancelled slot; a cancelled one is neither done nor
outstanding) and the card draws one chip per slot -- number, time, and
the act's name or **Open** -- because `open_slots` is a COUNT that never
said WHICH, and `booked` covers only the taken half. Drawn only when
there is more than one slot, and a feed that fails to send it must leave
the card intact, since colour and counts come from `booked` /
`open_slots`. The header time is the SPAN on a multi-slot night (the
owner: *"7:00 PM is weird, since there are two slots"* -- it was
`gigs.start_time`, the first set's start, reading as the only set time),
through the same `_fmtTime` the strip uses so the two cannot disagree.

**The gig modal's upper list is EVERY act on the night, and three
things were answering a narrower question.** (1) `roster_for_gig` reads
`gig_waitlist` with `source='availability'`, so an act booked by any
other door -- a rotation, a direct hold, an invite whose rows were later
swept -- was in no list at all; gig 780 showed one available act above a
slot somebody else was booked on. `_add_committed_acts` UNIONs the
committed slot artists into the SAME list (never a second panel, which
is what it was first built as): an act that declared AND was booked
keeps its one row and gains the slot number, a booked act that never
answered carries `declared_at = None` so `responseOrder` gives it no
ordinal -- an empty timestamp sorts FIRST and steals #1 from whoever
really answered first -- and committed acts sort to the top. Only
`COMMITTED_SLOT_STATUSES` count: the gig-level restore flips `cancelled`
back to `open` WITHOUT nulling `artist_id`, so an open slot can carry a
stale one, and reading that as booked announces an act nobody holds
while offering that same slot in the pulldown below. The legacy fallback
is load-bearing -- a single-slot gig keeps its act on `gigs.artist_id`
and may have NO `gig_slots` rows. Because the list now names every
booking, BOTH `_offersBlock`s drop their `accepted` rows (guard the
all-accepted night, or the card renders as a heading with nothing under
it); a decline and a no-answer stay, since the act is NOT on the night
and the venue needs to know it already asked. (2) `pickState` takes
`opts.multiSlot` and `opts.nightFull`, fed by BOTH surfaces (the modal
from `data.slots`, the Line-up tab from `open_slots + booked.length`).
A bare Pick never says WHICH slot, so on a multi-slot night even ONE
open slot draws a one-option dropdown that names it; a genuinely
single-slot night keeps the plain button. `nightFull` is the THIRD
reason an empty matched list means something, beside `noSlotLabel` and
`promisedLabel` -- *"No matching slot"* on a full night is a sentence
about the ACT, which may fit perfectly. It outranks `blocked_by_offer`,
asks whether any slot is **open** (a cancelled slot is not pickable
either), and is FALSE for a gig with no slot rows, or every legacy open
night reads *"Night is full"*. The booked row's words are
`bookedLabelFor`, one speller for both surfaces; `bookedLabel` must NOT
be shortened to a bare `'Booked'`, because the slot rows further down
the same modal already render that word as their own status chip and
`the_two_surfaces_function_the_same.js` rightly catches the collision.
(3) A finished hold at a `venue_books` venue on a night somebody is
already on renders NOTHING -- not the panel, not a row in
`/api/me/venue-hold-offers`, since a banner counting it as *"needs your
call"* that opens a modal with no panel is the dead end that
suppressing one alone creates. All three conditions carry weight: at
`artist_books` the hold is what 403s `book_gig`/`book_slot`, an ACTIVE
hold has live offers, an EMPTY night still needs the Leave-Un-Filled /
Delete pair. The tone of the panel that DOES render follows the MODE,
never the booking (`quiet = isExhausted && venue_books`) -- a booked
slot 2 does nothing for slot 1, and the `settled` rule told an
`artist_books` venue *"nothing here needs doing"* over a slot no artist
could take. **`hold_status` is not availability**: it is the rotation
queue, so *"no artists left"* was true of an empty queue while an
available act sat on the same night. And at a `venue_books` venue the
banner's *"Open to All"* is a promise `block_direct_booking` refuses, so
it is **"Find New Artists"** there, calling the same
`gfFindArtistsForGig` door the modal's own button uses; the mode rides
on the payload, because that handler sees only the row.

**A venue suspension is enforced in `services/venue_suspension.py`, not by the frontend.** `venues.payment_status = 'suspended'` used to be almost cosmetic: it hid the venue and dropped its gigs from the artist calendar, but no endpoint read it and the lockout was a modal on one page. 13 obligation-creating endpoints in `routes/gigs.py` now call `block_if_suspended` / `block_gig_if_suspended`; cancelling, denying, `booked_edit_gig`, contract signing and everything on Payments stay open **on purpose**, and `tests/test_a_suspension_that_actually_suspends.py` asserts both lists. Exemption is `billing_mode.card_required` — never a bespoke `is_test` check. The gate falls OPEN on a lookup error, deliberately. When adding an endpoint that commits a venue to paying, add the gate and add it to `GATED` in that test.

**A row the gig OUTLIVES is a row that stops it being deleted.**
`transactions.gig_id` has a FOREIGN KEY to `gigs` **and is NOT NULL**,
and `PRAGMA foreign_keys` is ON for every connection here — so any
surviving row makes `DELETE FROM gigs` fail outright, with the venue
seeing a raw `IntegrityError`. `delete_gig_completely` had no
`transactions` cleanup at all until 2026-12-02, and the row that blocked
it was there ON PURPOSE: `cleanup_gig_records` preserves
`status='free_trial'` rows for audit (the 2026-08-21 policy) and stamps
"Gig cancelled" into their notes instead of removing them. That is right
for a CANCEL, where the gig survives and the note still points at
something, and fatal for a hard delete afterwards — so a venue could
cancel a night and then never be rid of it, on every free-trial booked
gig and no charged one. **Detaching is not available**: `gig_id` is NOT
NULL, so the `SET gig_id = NULL` that `venue_reviews` gets in the same
function throws. Keeping the row therefore means keeping the gig, and the
choice is delete the row or refuse the delete. Money is refused a step
earlier by `assert_no_charged_transactions`, which 409s — **not** by
anything in `delete_gig_completely`, because `cleanup_gig_records` runs
at its top and has always deleted every non-free-trial row first. Two
things not to add back: a comment claiming the delete guards money (it
does not, and the test asserting a loud log failed against correct code),
and defensive `payment_cancellations` DELETEs here (it has NO ACTION
foreign keys to both `transactions` and `gigs`, and with a real row in
the fixture removing either DELETE changed nothing — that same cleanup
already clears it). Unexercised cleanup is worse than none: it reads as
the thing keeping the delete working. A test for any of this must assert
`PRAGMA foreign_keys` is on, because the constraint IS the bug and a
suite with keys off passes against the broken code.

**An element id belongs to ONE page, and the venue calendar reaches for
the artist page's.** `#modalOverlay`, `#modalBody` and `#modalActions`
exist on `artist-book-gigs.html` only; `venue-create-gigs.html`'s modal
is **`#gigModal`** (whose own class is `modal-overlay`, which is how the
confusion survives a grep). `venue.create-gigs.js`'s cancelled-gig branch
was written against `#modalOverlay`, so
`getElementById('modalOverlay').classList.remove('hidden')` threw on null
AFTER setting the title and inserting the banner — the modal never
appeared and the bubble read as dead, four clicks in four seconds in the
journal (2026-12-02). Note which derefs failed LOUDLY and which did not:
`getElementById(...).x` throws, while `querySelector('#modalOverlay .x')`
returns null and is usually guarded, so the CANCELLED watermark simply
never drew and nobody noticed for weeks. Every other branch in that
function uses the `modal` already in scope; so should any new one. The
bad id came from `openVenueDayGigsModal`, which is **dead code** —
nothing calls it — copied wholesale from the artist page; it is left
alone, and `tests/js/a_cancelled_gig_still_opens.js` names it so its ids
do not count against the live check while failing if it ever gains a
caller. That suite's rule is the generalisable one: **every id a branch
dereferences ON THE SPOT must exist in the page it ships with**, immediate
derefs only — a lookup assigned and then guarded is safe however absent
the id is, and a branch legitimately creates some of the ids it then looks
up.

**The lower banner is PENDING OFFERS; the word "hold" is the address, not
the label.** 2026-12-02: the heading read *"N PENDING HOLDS"*, and `hold`
is this codebase's internal word (`hold_status`, `gig_waitlist`,
`/hold/respond/{token}`, the rotation) that had leaked onto the one line a
venue reads above its calendar — a venue holds nothing, it has made an
OFFER and is waiting on an artist. `venue-hold-offers-banner.js`'s
`headerLabel` has TWO arms (the plain count and the *"N needs your call"*
one) and both say it; a copy change to one only reads correctly whenever
nothing is exhausted. **The element id `#venueHoldOffersBanner`, the feed
`/api/me/venue-hold-offers` and the global
`refreshVenueHoldOffersBanner` deliberately keep the old word** — same
split as `lineup` the tab versus "Gig Line-Up" the label — and renaming
them makes the banner silently never appear, so
`tests/test_the_two_banners_line_up.py` pins the label AND the address.
The label is lower case in source because `.vb-head-label` uppercases it,
and the rendered heading is asserted in jsdom rather than grepped.

**A pick nobody sent blinks, and has its own section above the calendar.**
`.calendar .gig.picked` carried `animation: none !important` with a
comment arguing a pick is "a quiet decision, not an action item"; that
was right about the decision and wrong about the state it leaves behind,
and it was reversed on the owner's request (2026-12-02). The **colour
does not change** — violet is `picked`, cyan is `offer-out`, and
"differentiate" was the owner's own word for that pair — so the blink is
the new signal and the hue still says which state it is; hover pauses it
and `prefers-reduced-motion` drops it, because nothing depends on the
motion. `venue-picked-banner.js` draws the section, ABOVE
`#venueHoldOffersBanner`, and that order is the substance: what is
waiting on the VENUE, then what is waiting on an ARTIST. It reads
**`/api/venues/{id}/lineup/picks`, the same feed `finalize` re-reads** —
a banner with its own predicate would eventually count nights Finalize
would not send, which is the one failure that feature cannot have. It
**sends nothing**; the whole card is navigation. Empty renders NOTHING, a
draft night is flagged rather than filtered (Finalize will not send one,
and dropping it leaves a pick with nothing on screen to explain it), a
failed poll leaves what is on screen alone, and with no `venue_id` in the
URL it asks nothing rather than letting the server resolve a venue for
it. The tab it points at is labelled **"Gig Line-Up"** since 2026-12-02,
while its ADDRESS stays `lineup` — `switchTab('lineup')`, `?tab=lineup`
and `#lineup-tab` are unchanged, and `gig-modal.js`'s "Nobody In Your
Line-Up Is Free" is the BAND's line-up, not this tab.

**The two calendar pages each have their own copy of `switchTab`, and a deep link needs it button-optional.** `venue-create-gigs-init.js` and `artist-book-gigs-init.js` both define one; a fix to either has to be applied to the sibling (the blank-page deref was fixed on the artist page 11-17 and on the venue page 11-18, by which time it had been live and latent for a day). Both now resolve the panel first, bail on an unknown tab name, and only then move `active`. Deep-link into a tab with **`?tab=<name>`** — the convention on both pages; there is no hash handling anywhere, so `#payments` is an inert fragment. Carry `venue_id`/`artist_id` through, or the page errors out.

**And "or the page errors out" is the whole of a six-month dead end: a
calendar link that does not name the act is not degraded, it is DEAD.**
`artist.book-gigs.js` reads `artist_id` off `location.search` as its
THIRD statement and, with none, alerts *"No artist selected"* and
`return`s — aborting the module before anything paints, which reads to
the user as a broken login (2026-12-05: *"I sign in to the site, but get
No Artist Selected error, then just back to sign in page"*). The page
cannot guess, deliberately — one account owns several acts, and guessing
is the `_artist_for_user` trap. **Eight server-built links were missing
it at once**, in five modules, and only one had ever been clicked:
`_hold_redirect_to_contract_landing`, whose docstring ASSERTED the fix
(*"artist_id is left out — the in-app page derives it from the artist's
session"*; it does not and never has); the series-hold redirect, which
SELECTs `wl.artist_id` two lines up *"so the redirect can target the
right calendar"* and then omitted it; **every date in the artist weekly
digest**, twice; the billing-mode and payout-pending emails; and the
three ERROR-PAGE footers, the one way back from a page somebody reached
because something already failed. The parameters that page reads are
**`artist_id`, `open_gig`, `tab`, `avail_venue`, `blast_token`,
`declined_gig`** and nothing else — three of the eight also named the gig
with `?gig=`/`?gig_id=`, so they would have landed on the bare calendar
even with the act fixed, and `switchTab` returns **silently** on an
unknown name, which hid `tab=reviews` (no such tab on either calendar)
and `tab=tax` (the panel is `#taxes-tab`). `lineup` is the one
legitimate non-panel name, an alias `switchTab` translates for itself.
A fragment alongside the query is fine and is read by real code
(`#hold_book=`, `#series-hold=`), and `auth.guard.js` carries
`pathname + search + hash` through the login bounce — but the query must
come FIRST, since `params.get` never sees inside a hash. Where the act
genuinely cannot be known (a token that did not resolve), **drop the
link** rather than point it somewhere that bounces; the "Log in" line
beside it already works.
`tests/test_the_calendar_link_names_the_act.py` sweeps for this, and
**five of seven mutations survived its first version**: a URL is usually
two adjacent string literals with the query on the next source line, so
implicit concatenations must be joined or every bare link reads as a
harmless base, and an escape hatch for *"no query, so probably a base"*
waved through every bare link — which IS the bug. Real bases are named by
variable and a sibling test holds the exemption to its promise;
resolving an interpolated placeholder needs `artist_id=` **with the
equals sign**, or `{token}` borrows one from a neighbouring line.

**`payment_failed` is terminal — nothing retries it.** The sweep reads `status IN ('scheduled','charge_retry')` only. So **`venue_suspension.lift_suspension` is the only thing that may set a venue back to `payment_status = 'active'`**: it lifts the flag *and* re-queues the charges, because lifting alone gives the venue its site back and leaves the artist unpaid forever. Three doors into it — `reinstate_for_payment_method` (a thin wrapper, used by `save_venue_payment_method` for a card and the `setup_intent.succeeded` webhook for ACH microdeposits, two paths that are easy to half-fix) and the admin `POST /api/admin/venues/{id}/lift-suspension` behind the Lift button in Venue Flags. It deliberately does **not** reset `charge_attempts` (same dead card ⇒ suspended again on the first failure, and the idempotency key is attempt-scoped) and does **not** notify the artists, because the re-queued charge has not cleared yet and "all sorted" is a promise it cannot keep — the settlement email closes that loop.

Two other places write `payment_status = 'active'` and both are safe **only** because they filter on `payment_suspension_reason`: `billing_mode.clear_no_card_suspension` (whitelisted to the three card-*absence* reasons) and `self_pay_billing` (`LIKE 'Self-pay%'`). A charge failure is stored as `"Payment failed: {reason}"`, and that prefix is the entire thing keeping it out of both filters — including the no-card charge failure, whose bare text would otherwise match the whitelist exactly. A third unscoped site is a venue let back in with its charges still terminal; `tests/test_a_suspension_that_actually_suspends.py` fails if one appears.

**An idempotency key is not a duplicate guard, and a retry must send what
the row PROMISED.** Stripe expires an idempotency key after **24 hours**, so
`aff_payout_{payout_id}` protected the affiliate quarterly payout for one day
and then stopped: a transfer that succeeded with its response lost left the
row `transfer_failed`, and the next run — the scheduler's, or an admin
pressing *Run payouts* — sent a **second** quarterly payout. Inside the 24
hours it failed the other way: the retry re-summed `affiliate_earnings`,
which only grow, and Stripe **refuses** a reused key whose parameters changed,
parking the row at `transfer_failed` for ever. So `affiliate_payouts` records
`total_cents` **plus `snapshot_max_earning_id`** — the amount promised and the
rows it covers — and every retry sends exactly that, with later accruals
rolling into next quarter. `transfer_group` is the durable handle the key
stops being, and `_existing_affiliate_transfer` asks Stripe before any retry
and **adopts** what it finds. That lookup **fails CLOSED**, unlike every other
gate here: a late payout is an email, a duplicate is money that cannot be
pulled back. `no_stripe` is the one refreshable status (that branch provably
never called Stripe); `processing` is not, because the process can die between
the INSERT and reading the response. Two traps: skipping the create by
clearing `has_account` drops into the `else` arm and stamps `no_stripe` over
the `paid` row, so adoption needs its own flag; and there is **no
module-level `import stripe`** in `routes/affiliate.py`, so a module-global
reference raises `NameError` that the helper's own `except` reports as "could
not ask Stripe" — and a test must patch `stripe.Transfer` on the **real
module**, never an attribute of the route module.

**Any loop that moves money needs a per-iteration handler.** `process_payouts_now`'s `for txn in pending` body is wrapped in one `try` calling `_isolate_txn_failure`; before 2026-11-18 a defect on one venue's row skipped every venue after it for that hour. The handler must **not** change the transaction's status — the row stays `processing` and the 15-minute reaper reverts it using the deterministic per-(gig, txn) idempotency key, which is the only safe replay. A decline is not a defect: `_handle_charge_failure` runs inside the try and never reaches the isolator.

**A fix that cannot observe the state it was written for is inert, and
`$0 should be TBD` was patched three times downstream of its cause.**
`gig_hold._effective_pay_for_artist` ends in `float(slot.pay or 0)`, so
every artist-facing feed sent `0.0` for a night nobody had priced — and
all three places fixed earlier ask *"is this None?"* of a value that
could never be None again: `gig-modal.js:_payStr`,
`hold-offers-banner.js`'s `gfPayText`, and the `/hold/respond/{token}`
picker's `gig_pay.pay_text`, whose
`s["effective_pay"] if ... is not None else s["pay"]` guard CANNOT fire.
Correct code, no effect on screen — the same class as a stale `?v=` or a
rule a later declaration outranks, which is why a test of this belongs on
the FEED and not on the formatter.
**`gig_hold.effective_pay_or_none` is the three-state display twin** and
the division of labour is `gig_pay.flat_cents_or_none`'s: the old helper
is what the booking write and the charge call, its `or 0` cannot change,
a None there would reach a Stripe amount, and a test PINS the flooring so
a later sweep cannot make the two symmetrical. A DOOR slot always returns
a number (no guarantee really is *"$0 + Y% door"*; the absent value is a
stated term, hence `gig-modal.js`'s deliberate `|| 0` on that branch).
Two traps when adding a caller: **`g.pay` must be in the SELECT** — three
of the four sites needed it added, and missing it inverts the bug into
quoting TBD for a gig that IS priced — and the gig row must not be the
SLOT row, which makes the slot-then-gig fallback a silent no-op (alias it
`gig_pay`). The older bug the split exposed: the base had come from
`slot["pay"]` alone, so an unpriced slot on a priced gig quoted $0.00
rather than the gig's figure; it is resolved slot-then-gig now, with the
per-artist override applied as a MAX against that resolved base and
obtained by feeding the base into the real helper rather than by copying
its `preferred_artists` query. **A TBD night costs nobody anything and is
not a figure to chase**: `_create_booking_transaction` returns early on a
flat zero (`amount_cents == 0 and not _is_door_zero`), so no transaction
row is written at all, and the owner's reading of the state (2026-12-02)
is that TBD means the venue settles with the act directly after the show
— its own ticket count, paid that night. A pure-DOOR zero is carved out
of that early return on purpose, because `/settle` needs a row to bump.

**A gate must ask the same question as the control it guards, and "who
paid" is answered by the ROW.** The artist Payments tab draws its
Pending / Mark as Paid dropdown from the `transactions` row
(`transaction_type` in `self_pay_fee` / `free_trial` — the recorded fact
that no platform money moved), while the gate on writing to it asked
`billing_mode.mode_for_gig`, the venue's ARRANGEMENT. Those diverge for a
reason worth remembering: **a free trial is never appended to
`venue_billing_mode_history`**, because `is_free_trial` reads the current
override row and nothing else — so the instant a trial ends, every night
played under it reads `full_service` for ever, and the tab offered a
control the server then refused (gig 759, 2026-12-01). A refusal the UI
contradicts reads as a dead button. The same line inverted is worse: a
venue on a trial TODAY re-labelled every night GigsFill really did pay,
which is the ledger-against-the-money contradiction the gate exists to
prevent, and it reached `billing_mode.disclosure` too — the gig modal
told the act *"GigsFill paid you the day after the gig"* about a comped
night. `recorded_payer(db, gig_id, artist_id=None)` is the shared answer
and `TXN_TYPES_SELF_PAID` / `TXN_TYPES_GIGSFILL_PAID` are its one copy of
the lists. For a night that has ENDED the row is trustworthy because both
switch paths keep it in step — `payout_scheduler.convert_to_self_pay` one
way, `billing_mode.reconcile_ended_self_pay_gigs` the other — so a test
that stages "a gig GigsFill pays" by deleting the arrangement rows from
under a `self_pay_fee` row is staging the BUG, which two did.

**Anything describing one gig's room spec must resolve it through `services/gig_spec`.** The sixteen `ovr_*` fields are an all-or-nothing per-gig snapshot, and reading `venues.has_sound_equipment` (or any sibling) directly silently ignores it. Two resolvers exist and are pinned against each other: `select_sql()` for queries and `apply_to_venue()` in Python. Call sites that must pass a gig: `email_dispatch._fetch_venue_detail_vars(..., gig_id=)` (seven per-gig senders), both contract builders, and `GET /api/venues/{id}/public?gig_id=` which feeds the shared "Venue Gig Details" modal. Venue-level surfaces — the multi-date blast, the venue profile's own Gig Details tab, `preview_auto_contract` — correctly pass no gig, because they describe the room rather than a night. The modal caches **per (venue, gig)**; a per-venue key serves one gig's overrides as the venue's standing answers everywhere else.

**The Content-Security-Policy is written twice and only one of them runs.**
`backend/main.py` builds a CSP and sets it on every response; the nginx vhost
carries a **hand-copied duplicate** in `set $CSP`, and **nginx's is the one a
browser gets** — `location /` does `proxy_hide_header
Content-Security-Policy` and re-adds the vhost's, while `/` and `/app/` are
served from disk by nginx without the app being involved. So the app's copy
is what a developer sees against `:8001` and the vhost's is what production
enforces. They drifted for months once already (the Instagram / TikTok /
Vimeo / Facebook hosts added in Jul 2026 reached `main.py` and not the
vhost, so those embeds were blocked in production while every local test
passed), and **the vhost was tracked nowhere** — `scripts/` held both systemd
units and no nginx config. `scripts/nginx-gigsfill.conf` is the tracked copy
now and `tests/test_the_two_csps_agree.py` compares them directive by
directive. It reads the app's CSP out of the **AST**, never by importing
`backend.main`, which runs `ensure_database()` at module level. Edit the live
file, `nginx -t`, reload, then copy it back over the tracked one.
**`unsafe-inline` stays**, by decision: known issue 6 said "~200 inline
`onclick=` handlers" and the real count is **1,292** (511 in HTML, 781 inside
JS-generated HTML strings), every one of which breaks the moment it is
removed, with no browser-based harness here to catch a miss.
The transferable half is the mutation that survived the first draft:
**blanking the header passed everything**, because the test read the `csp`
variable and never checked it reaches the response — building a policy
correctly and then sending something else is the same inertness as a stale
`?v=`.

**`venue-payment-guard.js` has two modes.** Default `block` (non-dismissible) belongs only on pages where the server really refuses things — `venue-create-gigs.html`. A page that gates nothing sets `window.VENUE_GUARD_MODE = 'notice'` before loading it (`venue-edit.html`, where profile editing stays permitted while suspended). Walling off a page the server allows is worse than saying nothing. `venue-prospects.html` is an admin tab, `venue-discovery.html` is artist-facing, and `venue-email-center.html` is dead — none takes a `venue_id`, so the guard is inert there by design.

**An async gf-modal handler owns the close, and the sweep for that is
per HANDLER.** `gf-modals._buildModal` keeps a dialog OPEN when a button
handler returns a Promise — deliberately, so inline validation can write
into the body still on screen — so `onClick: async` must call
`window.closeAllModals()` **itself, before its first `await`**: the failure
path opens its own dialog, and stacking that under a live confirmation is
the same bug twice. A handler that forgets is indistinguishable from a dead
button: the work lands, nothing visibly changes, and the user presses again
(the revoke-offer report of 2026-11-25 is a `200` followed seven seconds
later by a `404`). Watch for a handler whose status line writes into the
screen BEHIND the dialog, and for `closeAllModals` after a `showAlert` — it
drains the whole stack, including the alert just opened. Three shapes reach
a button: `onClick:` inline, a named async handler, and `showConfirm`'s
third POSITIONAL argument; `tests/test_modal_backdrop.py` reads all three
with brace-matched bodies, following one call deep. It was file-level until
2026-11-25 — one `closeAllModals` anywhere in a file passed every handler
in it, which is how seven more shipped. The behavioral half is
`tests/js/a_revoked_offer_closes_its_dialog.js`, which runs the REAL
`gf-modals.js` rather than the `showConfirm` stub every other dialog suite
here installs, and fails if that contract ever changes under it.

**There are TWO modal systems and their contracts are OPPOSITE.**
`gf-modals.js` keeps a dialog OPEN when a handler returns a Promise (above);
`modals.js` — the older one, on `index.html`, `signup-new.html` and the
other pre-login pages — wires every footer button as
`onClick(); closeModal();`, unconditionally and without awaiting. So a
handler there is running INSIDE the call stack that is already closing its
own dialog, and **anything it opens before its first `await` is destroyed
by its own caller**: `_renderModal` removes the dialog and appends the
alert, then that `closeModal()` runs, finds the alert — which is now the
dynamic modal — and closes THAT. `sendPasswordReset`'s empty-email branch
is entirely pre-`await`, so pressing *Send Reset Link* with an empty box
flashed an explanation and erased it (found 2026-12-13, while checking
whether anything could stop a real artist getting back in). `_afterClose`
is the one-tick deferral; past the first `await` the caller has long since
run and an alert opens safely. Note the caller's 200ms removal timer holds
the element it CAPTURED, so the new dialog survives it. Reaching for the
`gf-modals` rule here is the error that matters: the fix for one system is
the bug in the other. `tests/js/a_reset_dialog_keeps_its_own_alert.js` runs
the REAL `modals.js` for the same reason its sibling does, and its first
case fails if `_renderModal` ever stops auto-closing — which would make
every later case vacuously green.
The same function also reached for **`#modalOverlay`**, a third sighting of
the one-page-id rule: `index.html` has no such element and the dynamic
modal is `.modal-overlay[data-legacy-modal]`. It was a `querySelector`
assigned and then guarded, so nothing threw and the "Sending…" state simply
never appeared — DELETED rather than repointed, because the dialog is
already gone by then and a re-aimed lookup would have nothing to disable
while reading as the thing providing feedback.

**There are THREE API helper modules, and only one knew about the
verification lock.** `main.py`'s `EmailVerificationMiddleware` answers a
WRITE from an unverified session with
`403 {"detail": "EMAIL_NOT_VERIFIED", "message": "Please verify ..."}` — and
every error reader in this tree prefers `detail` when it is a string, which
is right for every other refusal, so the sibling `message` reached nobody.
`api-globals.js` has intercepted the code since 2026-08-15 and bounces to
`/app/verify-email.html?redirect=`. **`api.js` — the ES module
`artist.book-gigs.js` books slots through — did not**, so an unverified
artist pressing Book read the literal string `EMAIL_NOT_VERIFIED`, and
`email-verify-banner.js` lives on `user-profile.html` ALONE so nothing on
the calendar explained it. The third door is the ~13 raw `fetch` calls in
`gig-modal.js`, which go through neither helper. `api.js`'s own header
already made the argument — *"the sibling `api-globals.js` carried the same
flaw and was fixed in the same change … a caller moving between them must
not find one of them silently poorer"* — about a different flaw, one of two
sites fixed. **Bumping `api.js?v=` is not optional and not enough**: an ES
module import is its own cached request carrying no version, so the
specifier must move in EVERY importer (three, each on one page) *and* each
importer's own `<script ?v=>`; `tests/test_module_imports_are_versioned.py`
pins both halves. **The wall it lands on must be actionable**:
`/app/verify-email.html` carries its own resend button, and
`/api/resend-verification-email` is rate limited at **3/hour** while that
page printed *"Failed to send. Please try again."* and the banner's button
read *"Failed — try again"* and re-enabled after 10 seconds — advice that
could not work, at somebody locked out of their own account, where
`index-init.js` had read the real reason since the `gf-error-text.js` pass.
Both now read it, the banner's goes in its message SPAN rather than the
button label (a label is one phrase wide; the reason is a sentence) and the
banner re-syncs `body.paddingTop` from a captured base, since it is
`position: fixed` and a sentence can add a line.
`tests/js/an_unverified_write_lands_on_the_verify_wall.js` runs the REAL
`api.js` in a `vm` context — a source assertion passes on a
`_bounceIfUnverified` that is defined and never called — and checks per
VERB, since deleting the call from `apiPost` alone leaves the others green.
Two traps there: a cross-realm `instanceof Error` is false however correct
the code is, so it asserts on the message; and an ORDINARY 403 must still
not navigate and must still surface the server's own sentence, or the
bounce is worse than the bug.
Severity, measured rather than assumed: **three real artists are unverified
today** (all `is_test = 0`, all with locations), each sent
`artist_weekly_nothing_new` weekly since 12-01, one of whom reset their
password on 11-19 and logged in on 12-15. What they CANNOT currently lose
is a booking: the only two open gigs at a real venue are at Wolfe Canyon
Taphouse, which is `is_live = 0` and owned by the platform owner, and
Aztec Shawnee is 961–1370 miles from all three.
**Two of the three were chased on 2026-12-27 and the third deliberately
was not.** `email_log` begins on 11-13, so it is structurally blind to
their October signups and said nothing either way -- the answer came from
the changelog instead, where entry 2026-10-14f names the four signup
verification emails the 40-hour outage dropped. Katluna & The Chills and
NadeanSings signed up INSIDE that window (the second by six minutes) and
got `account_verification_missed`, the apology. **Faultline did not, and
the distinction is the point**: they signed up on 10-10, three days BEFORE
the outage began, so mail was healthy and they almost certainly received
the welcome email and never clicked it. Telling them "we never sent it"
would be a guess dressed as a fact. Their record is worth knowing for the
next time somebody asks whether these are dead accounts: **two failed
login attempts at 05:21, eight minutes before the account existed**, then
a signup at 05:29 with a real profile (San Diego, Live Band, Full Band,
Covers, Rock, a 101-character bio, name and phone) -- and then zero
successful logins ever, `last_login` NULL, zero `public_activity` rows,
no media, no availability, no gigs. Somebody who tried to sign in to an
account they did not have, signed up instead, and never came back. The
owner's call on 12-27 was to **leave it** rather than send the ordinary
`email_verification` re-send.

**Account recovery is not a preference.** `send_notification_email` asks
`user_has_email_enabled(user_id, type)` BEFORE it looks for a template, and
`/api/forgot-password` answers *"If an account exists with that email, a
reset link has been sent"* either way by design — so a single
`email_preferences` row with `enabled = 0` makes an account unrecoverable
by its owner AND by support, with no trace but an INFO line.
**The email a new signup actually gets is `welcome`, not
`email_verification`.** The 2026-08-15 change merged welcome and verify into
ONE message whose primary CTA is the verify link, so `email_verification` is
only the RE-SEND template — and until 2026-12-19 both carve-out lists named
the re-send and not the original. A stored `enabled = 0` row on `welcome`
would therefore have suppressed the only verification link a new account
ever gets, and a dev hold would have diverted it to the admin with
`[HELD -> them]` on the subject. **There is a live `email_preferences` row
with `welcome` disabled** (and another with `email_verification` disabled);
both belong to users who had already verified, which is the only reason this
never bit. The lists also both carry **`verify_email`, which has never been a
`template_key`** — it is the page key in `traffic_trails` and the handler
name in `auth.py` — so reading the count as coverage overstated it by one.
The test now derives the protected key from **`auth.signup`'s own source**
rather than from a second hand-written copy of the same belief, and asserts
every key on either list either names a real template or is a NAMED alias.
`email_service.MANDATORY_NOTIFICATIONS` is the carve-out and it lives in
the RESOLVER, not at the call site, because `scheduler.py` carries inline
gates reading these same constants — a carve-out at one call site is one
caller deep. Deliberately **not** `dev_mail_hold.ALWAYS_LIVE`, which holds
the same three keys today for a reason that only looks the same: that list
answers *"do not divert this while the dev hold is on"*, an operational
question, and this one answers *"a user may not switch this off"*, a
recovery one. A send urgent enough to escape the hold is not therefore one
a person may never decline, so merging them would make the next addition to
either silently rewrite the other.
`tests/test_a_reset_email_cannot_be_switched_off.py` pins the overlap that
DOES matter (every recovery key on both lists), that the two are not the
same object, that an ordinary type still honours its switch — or the
carve-out is a blanket repeal — and that the route still sends a type the
list covers, since renaming the key in `forgot_password` alone puts the
hole straight back.

**And a fallback gated on an exception cannot see a refusal that
RETURNS.** `send_notification_email` signals every refusal with a FALSE
RETURN, never a raise — service disabled, preference off, and
`get_template` finding no row, which also swallows its own query errors
into a `None`. `/api/forgot-password` discarded that value and put
`_send_reset_email_direct` in an `except` arm commented *"Fall back to
direct SMTP send if email template doesn't exist"* — the one condition it
provably could not observe. A missing or unreadable `password_reset`
template therefore meant the route answered *"If an account exists with
that email, a reset link has been sent."*, sent nothing, logged one INFO
line, and left a complete working fallback body twenty lines below it
unreached: the May 2026 lockout its own surviving comment describes
(*"user retried, hit rate limit, locked out, never knew why"*), restored.
**The sibling in the same file was always right** —
`_send_verification_email` does `sent = send_notification_email(...)` /
`if sent: return` / fallback — which is this repo's usual shape for such a
defect, one of two call sites written correctly. A tree sweep found
exactly ONE exception-gated fallback around this sender, which is why the
fix is three lines. Falling back on a false return is safe **for this type
only**, and the two halves are one decision: `password_reset` is in
`MANDATORY_NOTIFICATIONS`, so the preference arm cannot be what returned
False, and no `venue_id` is passed, so neither can the demo-venue
redirect — on a type without both, the same change mails somebody who
asked not to be mailed.
`tests/test_a_reset_falls_back_when_nothing_sent.py` pins it from both
ends, because reverting the fix leaves every "is the fallback there?"
source assertion green: both shapes hold the same call on the same line,
so the property is WHERE it sits. Its end-to-end case stubs **nothing**
between the route and the transport — a stub on
`_send_reset_email_direct` sees only whether the fallback was reached,
not whether it then refused — and it runs with a **blank**
`platform_email_password`, which is the correct production state and the
guard this tree has broken five times.

**A guard that gives one reason for every failure cannot be read, and the
ZERO in its other column was the instrument, not the world.**
`auth.guard.js` bounced to the sign-in screen on a 401, on a 5xx, on a
network error and on an unreadable body, and reported **`no_session`** for
all of them — which `traffic_trails.describe` prints as *"not signed in"*.
So a 502 during one of this droplet's frequent restarts, and a phone losing
signal mid-navigation, were both filed as somebody who was not logged in,
about a session that was almost certainly intact. The owner read a page of
those rows on 2026-12-13 and asked whether people could get back into their
accounts at all; they could — 107 `auth_bounce` rows ever, **50 bots and 11
internal**, and 36 of the 46 real ones followed by a successful login inside
30 minutes. **Check `is_bot` and `is_internal` before reading any count off
`public_activity`**, the same correction the artist-calendar pass needed for
`is_test`. The reasons are now `no_session` (401/403 only), `network`,
`timeout`, `server_<status>` and `bad_payload`, and **the renderer drops an
unmapped `why` silently** — no clause at all, not a raw value — so a reason
added in the browser and not in `traffic_trails` just quietly stops
explaining itself. `tests/test_a_bounce_says_why_it_bounced.py` reads the
reasons OUT OF the guard and fails if one renders nothing, if two render the
same sentence, or if anything but `no_session` says *"not signed in"*; its
rows name a page `APP_PAGE_NAMES` does not know, because with a real page
the *"tried their profile"* half keeps the detail non-empty and a mutation
deleting the whole `server_*` arm survives. The sweep must slice each
`_why =` to its SEMICOLON, not read its line: the assignment is a ternary
split across two lines and a line scan reported `no_session` as having
disappeared.
Two things worth keeping from the dig. **`timeout` reading zero was an
artifact**: `_ctrl.abort()` fires at 10s and `_guard_timeout` at 12s, so the
abort always won and its rejection was labelled `no_session` — the column
could not have been anything but zero, which is the shape of a vacuous test
wearing a number. And **the two `document.cookie` deletions in this file
were inert** — `session_token` is `httponly=True` and nothing in the tree
has ever SET a `user_id` cookie (only `clear_session_cookie` names it, for a
pre-2026 browser) — so a blip or a restart CANNOT destroy a valid session,
which is why those people are nearly all signed in again a minute later.
Deleted rather than left reading as load-bearing, in the guard and in
`logout`, where `POST /api/logout` is what actually ends the session.
Behavior is unchanged in every arm: each one still redirects, because the
pre-paint script hides `<html>` and a failure that does not navigate is a
blank screen. `auth.guard.js` is **`?v=6` on all thirteen pages**.

**Never interleave `_claim_once` with an open ORM session.** `_claim_once` writes through the raw sqlite connection; `create_notification` writes through a `SessionLocal` that holds its transaction until the commit. Claiming inside a loop that is also writing notifications means the session blocks the next claim, SQLite returns "database is locked", and `_claim_once` answers False — so the work is silently skipped with only a WARNING. Claim everything first, then open the session. See `_warn_artists_on_upcoming_gigs`.

**A swallowed write still holds the write lock, and SQLAlchemy will not
tell you.** A statement error does NOT invalidate the session: reads keep
working, a later `commit()` still succeeds, the request returns 200 — but
SQLite made that transaction a WRITE transaction the moment the INSERT was
attempted and holds the lock until commit or rollback. So an `except` that
logs and continues leaves the lock held **for the rest of the request**,
and every later write on another connection waits the full
`PRAGMA busy_timeout` (10000ms, `db.py:83`) and then fails. On 2026-12-07
00:39 one countersign cost the venue **21 seconds** and lost both
`email_log` rows: the `[FREE_TRIAL]` audit INSERT hit
`idx_transactions_gig_artist`, was swallowed, and the two booking emails
that follow each log through `_log_email`'s own short-lived session — which
is deliberately separate, so a booking that rolls back cannot erase the
record of mail already sent, and is therefore exactly what deadlocks
against its own caller. **The only trace is a warning line**, which is why
it sat there; the emails were correct and the request succeeded.
**The blast radius is not the request.** At 22:34 the same countersign
also took out `process_waitlist_expirations` — a whole hourly sweep in the
*scheduler* unit, which ERRORed out and expired no offers that hour — plus
`system_alerts`' heartbeat write. One request's unreleased lock stops the
other process, so a swallowed write is not a local matter.
`routes/gigs.py`'s handler rolls back now. Note which way the fix must
go: **roll back, never commit** — both release the lock, so no behavioral
test can tell them apart (a mutation swapping them passed every one), but
committing in an error handler commits whatever the caller had in flight.
Nothing of the caller's is lost here because all six
`_create_booking_transaction` call sites have committed or only read before
reaching it, and the function already commits on its success paths — that
has to be checked per site. **The sweep was done on 2026-12-17**, and its
ranking rule is the transferable part: a missing rollback is not itself the
harm, because the lock also goes when the request ends and the session
closes. What makes it the 12-07 incident is a **SEND inside the window** —
`_log_email` opens its own `SessionLocal` per message, so it contends with
its own caller. Of ~150 swallowed-write sites in `backend/`, **14 had mail
or Stripe before the next commit** and all 14 are fixed: `cancel_gig` 6,
`delete_gig` 5, `update_recurring_series` 2, `delete_gig_with_slots` 2,
`email_dispatch` 2 (`send_contract_sign_email`,
`send_approval_request_emails`), `auth.signup` 2 and
`venue_lineup.withdraw_stale_offer`. The rest are latent — their window
ends at a commit a statement or two later, or at the response.
`tests/test_nothing_mails_while_it_holds_the_lock.py` is the sweep.
**And the sweep is scoped to ONE function, which is a real gap** — the 12-07
incident is the shape it would miss, since the swallowed INSERT is in
`_create_booking_transaction` and the emails are sent by its CALLER. A second
pass followed every window reaching the end of its function with nothing
committed one level up and found **six more** helpers whose callers then send
(both flyer helpers, `_clear_waitlist_offer_notification`, `notify_waitlist`,
`mark_needs_reaffirm`, `process_waitlist_expirations`' per-row loop). Five of
them **commit** rather than roll back, because their success path commits
unconditionally and so already makes the caller's pending work durable — an
asymmetry between the two paths is its own bug. That pass is not shipped as a
sweep (after the real ones were fixed it still named three outer,
function-wide trys that commit internally, and a three-name allowlist would
mask the next fault in those same functions); the six outcomes are pinned
individually, INNERMOST blocks only, since an outer wrapper's release is its
nested structure's business and `db.close()` in a `finally` releases too.
**A rollback is usually NOT available.** Where substantive work is
pending, HOIST a commit above the cleanup — free, since the next block
committed it anyway. Where a GROUP of best-effort cleanups runs together,
commit each one: a single rollback discards the siblings that already
succeeded, and a surviving CHILD row then blocks `DELETE FROM gigs`, so
the tidy-looking fix turns a logged warning into a failed delete. The row
that does this is **not** `flyers` — that claim was here until 2026-12-18 and
is false: `flyers` declares no foreign key to `gigs` (in production or in
`db.py`), no trigger enforces one, and `gig_cleanup.py` never mentions
flyers at all, so a surviving flyers row blocks nothing. The confusion is
understandable and worth knowing: flyer cleanup genuinely IS one of the
best-effort siblings, via `_delete_flyer_if_no_bookings_remain` in the
CANCEL path, so it looks like the blocker without being one. **Nine tables
really do FK to `gigs` with `ON DELETE NO ACTION`** — `transactions`,
`gig_contracts`, `gig_messages`, `gig_email_log`, `notifications`,
`public_activity`, `payment_cancellations`, `gig_band_splits` and
`artist_gig_payment_status` — and any surviving row in one of those is a
failed delete. All nine are cleaned today; note that the last two are
removed by a LOOP that interpolates the table name
(`for _ledger in (...)`), so a `DELETE FROM <literal>` sweep reads them as
uncovered and reports a false positive. The best
fix is finding the write should not happen at all. And a handler that
COMMITS releases the lock just as well, which
`affiliate.run_quarterly_affiliate_payouts` does deliberately to record
`transfer_failed` — so "every handler rolls back" is the wrong rule in
both directions.
**The worst of them was not a swallowed write at all.** On 2026-12-15
20:23:45 `DELETE /api/gigs/794/with-slots` — the venue UI's Cancel Gig
target, at a real venue — took **31 SECONDS** and lost all three of its
`email_log` rows, one per recipient, each wait exactly the 10s timeout. In
that endpoint's full-delete branch **NOTHING committed**:
`delete_gig_completely` commits once near its top
(`gig_cleanup.py:511`) and runs every core DELETE after it, and `get_db`
only closes — which ROLLS BACK. The gig was being persisted by
`log_admin_action`'s own commit at the very end of the function, wrapped
in `except Exception: pass`, so a failed audit INSERT would have silently
un-deleted the gig while the response still said `{"ok": true}`. An
accidental commit boundary is not one. A swallowed-write sweep
structurally cannot see this (two mutations of it survived), so the
boundary is pinned by **POSITION** in its own test — presence is not the
property, because a commit after the sends IS the bug. A test
for any of this **cannot use the `db` fixture** — it is
`sqlite:///:memory:`, where a second connection is a different, empty
database, so there is nothing to contend for and the test passes against
the bug; build a file-backed engine with the real pragmas, shorten the
timeout, and assert the second writer SUCCEEDS rather than timing it.

**A write does not have to FAIL to hold the lock — a deferred commit does
it too, and the scheduler defers by design.** The morning after that
rollback shipped, the same `email_log write failed: database is locked`
appeared twice (2026-12-07 20:57 and 22:57), in the *scheduler*, with no
failed write anywhere near it: `[AVAIL] availability reminders sent: 2`
beside ONE lost audit row. `run_scheduled_emails`'s `_run` commits once
per JOB, so a loop that writes between sends holds that write across every
later send in the same job — and `send_availability_reminders`' loop is
`send_email(...)` then `mark_sent(cursor, ...)`, with no commit anywhere in
`availability_reminder.py`. The signature is **"n sent, n−1 logged"**: the
first send runs before any write and logs fine. Both halves of the fix are
one line — commit after the write, **inside the loop** — and the second
reason is as good as the first: a crash later in the loop used to roll back
the `mark_sent` rows for mail already delivered, so the next tick re-sent
it. `process_gig_confirmation` had the identical shape (its
`gig_email_log` dedup row for gig N held across gig N+1's sends), latent
only because it needs two gigs drawing confirmations in one tick.
`tests/test_the_reminder_sweep_lets_go_of_the_lock.py` pins the rule
per **LOOP BODY**, not per function — a commit elsewhere in the function
says nothing about the lock being released before the next iteration
sends, the same correction `test_modal_backdrop.py` made on 11-25. Two
things that sweep must keep doing, because its first version got both
wrong and **passed the bug that prompted it while catching only the latent
one**: it has to follow **one call deep**, since the real write was inside
`mark_sent(cursor, ...)` and an inline-`cursor.execute` scan reads that
function as clean; and it has to exclude a helper that commits its **own**
write, or every `_claim_once` caller in `payout_scheduler.py` reads as an
offender. `mark_sent` does not commit and `_claim_once` does — they are the
two sides of this rule, not two instances of it.

**A UNIQUE index is not a duplicate of the non-unique one beside it.**
`idx_transactions_gig_artist` (UNIQUE on `(gig_id, artist_id)` WHERE
`status NOT IN ('cancelled','payment_cancelled')`) was created in
production **by hand**, and no code in this repo made it: `setup_database()`
created `idx_transactions_gig_artist_unique` and then DROPped it as a
*"redundant duplicate index (was doing double writes)"* — mistaking a
CONSTRAINT for a copy of `idx_transactions_gig_artist_status`. So a fresh
database had no such rule while the live one enforced it, and the gig-790
collision was **reproducible only in production**. Declared under
production's own name since 2026-12-07, where `IF NOT EXISTS` makes it a
no-op; the DROP of the old name STAYS, because with both present they
would be real duplicates. The predicate must stay in step with
`gig_cleanup._retire_free_trial_row`, which retires a cancelled booking's
preserved audit row as `payment_cancelled` precisely to leave this index.
Fixing the schema does **not** fix the fixture: `conftest` copies only
COLUMNS out of the real schema (`_real_schema` reads `PRAGMA table_info`),
so no index `setup_database()` creates ever reaches a test database — which
is why both tests here still build it themselves, the same
"constraint IS the bug" reason the sibling asserts `PRAGMA foreign_keys`
is on. **`_real_schema` drops the `notnull` flag too** — it composes each
column's declaration from its TYPE and DEFAULT only — so no NOT NULL that
`setup_database()` declares has ever reached a test database either. And the
file it builds into, `/tmp/gigsfill-test-backend.db`, is deliberately REUSED
across runs: `_add_columns()` ALTERs and `CREATE INDEX IF NOT EXISTS` do
reach a stale copy, while a CREATE TABLE's own constraints, types, defaults
and UNIQUEs never do, since `CREATE TABLE IF NOT EXISTS` is a no-op once the
table exists. So a test that asserts on a DECLARATION and reads that shared
file is reading a snapshot — on 2026-12-18 one two edits old — which is the
stale-`?v=` shape wearing a schema. Build your own, in a subprocess
(`backend/db.py` reads `GIGSFILL_DB_PATH` once, at import), as
`tests/test_a_fresh_database_is_not_laxer.py` does.

**`artists.booking_contact` is printed VERBATIM on a public page, so it must
never hold an id.** The Booking Contact dropdown's `<option value>` is a USER
ID — that is how a band delegates to a bandmate or agent — and
`artist.edit.js` PUTs that id straight to `/artists/{id}`. But the column is
read as-is on both sides: the PUBLIC profile renders it (through
`artist-profile-v2.js`, which is what `artist-profile.html` loads —
`artist-profile-init.js` renders a `Booking:` line too and is loaded by NO
page, and this paragraph named the dead one until 2026-12-26), and the
venue-side UI prints the field unchanged. Nothing downstream resolved it, so the first act to name a
bandmate would have published **"Booking: 7"** and lost its contact line
entirely. **Production holds zero numeric values, and that is not evidence
the code was fine** — the dropdown could not write one until the Oct 2026 fix
(it read `body.users` against an endpoint returning a bare array, so the list
always fell back to the owner alone), so the defect had simply never been
reachable. `_resolve_booking_contact` is the fix and it **fails CLOSED**:
the resolved value becomes somebody's name, email and phone on a public page,
so a user who is not on the act is REFUSED rather than looked up — otherwise
any id could publish a stranger's details. It is spelled exactly like
`_default_booking_contact`, because signup, the profile page's "add another"
modal and this path must all produce the same string. A test of this has to
pin the **CALL SITE** out of the AST: every behavioral assertion calls the
helper directly, so deleting its one use in `update_artist` leaves them green
(that mutation survived the first draft), and the raw bind must be gone
rather than sitting beside the resolver.
**The field is PUBLIC and now says so.** It is auto-filled at signup from the
account's own name, email and phone, and 18 of 22 real acts had never edited
it — so it was their personal address and mobile. Two less-sensitive fields
in the same public payload are opt-in (`tips_public` strips the tip handles,
`website_public` gates the site) and this one is not; the owner's 2026-12-18
call was to **disclose rather than hide**, because a booking contact a venue
cannot reach is not a booking contact. The notice sits ABOVE the control, and
the test asserts that position — read before the choice, not after it. Worth
knowing for severity: the profile page is in the sitemap and `robots.txt`
allows it, but the page is JS-rendered and `/api/` is `Disallow`ed, so the
address is **not** in search indexes; the exposure is to anyone who opens the
profile or calls the public endpoint.

**And it was being harvested, so the email and phone moved behind a
session.** 2026-12-26, prompted by the owner reading the visitor log:
*"i see china cehcking out some artist pages"*. **No intrusion** — across
271,492 nginx lines not one sensitive path ever returned 2xx (`.env` 1,175
probes, `/boaform` 2,336, `credentials` 344, `.git/` 221, `id_rsa` 14, all
404/444), `login_attempts` tops out at 4 with nothing locked, the admin API
401s, and `backend.db` / `.env` / `.git/config` are unreachable over HTTP.
What was happening instead was a **distributed scrape**: between 12-23 and
12-26 a pool walked the vanity URLs out of `sitemap.xml` — Tencent, Huawei,
Chinanet, China Unicom, plus Singapore, Hong Kong and Germany exits — at
**one request per exit IP**, 3–9 per burst, seconds apart, reading 14 of the
22 acts. Three things to take from the shape. **Per-IP rate limiting cannot
see it**: `gf_api` is `rate=20r/s` on `$binary_remote_addr`, and twenty-five
IPs making one request each never approach that. **`robots.txt` is
irrelevant**: `Disallow: /api/` does not govern a subresource the page's own
JS fetches, and the scraper executes that JS — it fired our `page_view` and
`app_page_view` events, which is how we know. And **check `is_bot` first**,
as always: 20 of the 34 CN rows carry it, and the `tz` fingerprints
contradict the geo (`America/Los_Angeles` from Haidian), so the browser
identity is spoofed and the flag is the only honest column.
**`services/booking_contact.for_viewer` is the gate and the ONLY place the
decision is made.** The name stays public — the owner's *a booking contact a
venue cannot reach is not a booking contact* is untouched and is why the
field is not simply suppressed — while the email and phone need a session,
and `booking_contact_private` tells the page whether to offer the way in.
**Server-side, which is the whole fix**: a renderer that withheld the
details would leave them in the JSON, and the JSON is all the scraper reads
— it never looks at the DOM. `signed_in` is deliberately **any session**,
not a venue one: the line that matters is scraper versus identifiable,
rate-limitable, bannable account, and a venue-only rule would hide the
details from the act's own bandmates reading their public page. The whole
module falls **CLOSED**, the opposite direction from the blocking gates
here, because a missed publication costs a venue one click and a wrong one
costs a musician their mobile number. It does not try to SPLIT the column —
`venue_pitch._booker_contact` already records that it *"cannot be split
reliably"* — it publishes the leading `" - "` segment only when that segment
is unambiguously a name. `" - "` with spaces and never a bare `-`, because
one of the 22 is a hyphenated surname; `"` is a name character, because
another is a quoted nickname. Measured, not assumed: all 22 carried an email
AND a phone, **20 of 22 publishing the email that is also their login**.
Four test lessons. The **CALL SITE** needs pinning out of the AST, the same
as `_resolve_booking_contact` above — every behavioral assertion calls the
service directly, so deleting its one use in `get_artist_public` leaves them
green. The **signed-in arm needs its own case**, because a redactor that
hides the contact from everybody satisfies every *"is it hidden?"*
assertion and silently breaks the product; so does the authed edit
endpoint, which is where an act reads its own. **Three branches were deleted
rather than pinned**: an explicit digit check and an explicit `@` check both
survived mutation as equivalents (neither character is a letter and neither
is on the punctuation list, so the one allowlist already refused them), as
did an email/phone test in `has_private_half` (an address is never empty, so
a remainder holding one is always substantive) — an unexercised guard reads
as the thing keeping an address off a public page. And the validator tests
letters with **`str.isalpha()`, not `[A-Za-zÀ-ÖØ-öø-ÿ]`**, which was the
first version: that range takes "Renée" and refuses **"Łukasz"** and
**"李"**, so an ordinary name would have failed closed and sent a venue to a
login screen for nothing.

**A fixture column the application has never heard of does not merely
fail to test something — it makes broken production SQL green.**
`tests/conftest.py` hand-writes 28 tables, and six of their columns existed
in no schema this repo builds. Four were inert and two were not, and the
whole lesson is that you cannot tell which from the fixture. **`users.password_hash
VARCHAR NOT NULL`** was the loud one — production and `models.py` carry
`password`, the string appeared **nowhere in `backend/`**, so the fixture
*rejected* a production-shaped insert and demanded a column nothing writes,
and 141 references across 85 test files had grown around it (renamed
2026-12-18, the suite unchanged at 5540). `users.role`,
`users.account_locked`, `users.failed_login_attempts` were dead inventions.
`gigs.blast_radius` sat under a comment calling it one of *"the blast
columns"*: the real one is `radius_blast_token` and the radius comes from
`COALESCE(ven.blast_all_radius, 20)` on `venue_email_notifications` — so a
query selecting `g.blast_radius` would have passed every test and 500'd
live. **And `email_templates.notification_type` was the one that had already
happened.** Production's table is `(id, template_key, subject, body,
updated_at)` and **six** places queried a second key column, each written as
*"try both column names for DB compatibility"*: `scheduler.get_template`,
`routes/gigs.py`'s cancel blast, and `routes/admin.py`'s GET / PUT / export,
plus `email_service`'s own lookup. Four looked harmless and were not. The two
fallbacks are unreachable while the template exists and fire only when it
does **not** — turning the one case they were written for, a missing
template, from a clean `None` plus a log line naming the fix into
`no such column`. The admin **PUT** ran its copy unconditionally, raised
every time, was swallowed by its own `except`, and so the audit row's
before-state for an email-template edit has been empty since the day it was
written. The GET tried the phantom column FIRST, free on SQLite and not on
Postgres, where a failed statement aborts the transaction — the "fallback"
would have failed too and the admin would have seen the code defaults with
every customisation missing. And `email_service`'s `except` called
**`self.db.rollback()` on the caller's session**, the mirror of the
never-commit-in-an-error-handler rule, on every template not yet migrated.
The sweep is `tests/test_the_template_table_has_one_key_column.py`, and
`tests/test_a_fresh_database_is_not_laxer.py` now fails on any fixture
column `setup_database()` does not declare. Two traps it hit: a docstring
quoting the column it stopped querying counts as a match until docstrings
are stripped via `ast` (third time in this repo), and the legacy shape can
still be BORN — `backend/email_templates.py` carried a second declaration of
this table with `notification_type TEXT UNIQUE NOT NULL`, dead in a deploy
because `ensure_database()` runs first, and reachable by `python3
backend/email_templates.py`, which is exactly what the missing-template log
lines tell you to run. **A third copy of `run_migration` is an f-string in
`routes/admin.py` that REWRITES `backend/email_templates.py` wholesale on
every admin template save**, so the file is not the authority for its own
code and a fix applied only to it is reverted by the next save; the two are
compared line by line now.

**A table only an admin route creates is a table a user cannot reach.**
`support_ticket_replies` was created by `_ensure_support_replies_table` in
`routes/admin.py`, called from four admin endpoints — while the two
USER-facing paths in `main.py` (`GET /api/support/ticket/{id}`, the link in
the confirmation email, and `POST .../reply`) read and wrote it with no
guard. So on a fresh deploy the first person to open their own ticket got a
500 and stayed broken until an admin happened to open the Support tab. It is
declared in `setup_database()` since 2026-12-18 and the lazy creator is
gone. Found by diffing the live database's objects against a schema built
from `db.py`: live had five tables this repo never creates
(`gig_message_hides` and `pair_message_hides` create themselves in
`routes/messages.py`, `cities` and `artist_availability` are dead) and
fifteen indexes, of which only `idx_affiliate_earnings_txid` is a CONSTRAINT
— and `routes/affiliate.py` creates that one itself before each accrual.
`tests/test_every_index_names_a_real_column.py` deliberately does **not**
sweep live-vs-declared indexes; that is an operational check.

**A link in an email must reach a PAGE, carrying what that page reads.**
`support_ticket_received` — the confirmation EVERY ticket sends, for whoever
just pressed Help or Send Feedback in the user menu — built its "View My
Ticket" button as `f"{base_url}/api/support/ticket/{ticket_id}"`: the API
endpoint rather than `/app/support-ticket.html`, and with no `token`, so
`_validate_support_token` refused it and the button landed on a raw
`{"detail": "Invalid or expired link"}`. `routes/admin.py`'s reply sender
has always built the right shape, which is the shape of this defect rather
than an accident — one of two call sites fixed, the other left, the same
asymmetry as the contract-resend idempotency key. Nothing had hit it
(`support_tickets` holds zero rows), which is the usual reason such a defect
is still there and not evidence it was not one.
`tests/test_the_ticket_link_opens_the_page.py` reads the required
parameters OUT of `support-ticket-init.js` rather than listing them, and
pins the half a source assertion cannot see: the `token` in the URL has to
be one the door accepts, since a token computed from the wrong email is a
perfectly well-formed URL that 403s.

**A fresh database must not be LAXER than production, and the dangerous
direction is production being STRICTER.** `setup_database()` is what a new
deploy gets; production is what runs. When they disagree about a constraint
and production is the strict one, an INSERT that omits a column passes every
test and 500s live — and nothing in the suite can see it, because
`_real_schema` discards `notnull` (above). Found 2026-12-18 by diffing a
freshly-built schema against the live one: **three columns were NOT NULL in
production and nullable in `db.py`** — `affiliate_payouts.status`,
`affiliate_referrals.link_method` and `entity_invitations.invited_by_user_id`
— and `link_method` also defaulted to `'email'`, which is **not one of the
values that column accepts** (`cookie | email_match | manual`). All three
INSERTs happen to supply the column, so nothing was broken; the exposure was
the next one that did not. Aligned in `db.py` and pinned by
`tests/test_a_fresh_database_is_not_laxer.py`, which also carries the
divergences that were looked at and ACCEPTED, each with its reason:
`users.is_admin` (VARCHAR vs INTEGER, deliberate),
`venues.review_count` (REAL vs INTEGER, inert — the writer binds a `COUNT()`
and a JSON `2.0` parses to the JS Number `2`, so nothing renders "2.0";
`artists.review_count` is INTEGER on both sides) and
`onboarding_visits.visited_at` (TIMESTAMP vs DATETIME, the same NUMERIC
affinity). Two traps. **Changing `db.py` cannot fix production** —
`CREATE TABLE IF NOT EXISTS` never alters an existing table — so the repair
is forward-only and the live table keeps whatever it has; that is also why it
is safe. And `entity_invitations` is declared **twice**, in `db.py` and again
in `main.py`, with different nullability, so whichever CREATE runs first
wins: `db.py`'s comment claimed the column was "nullable so delete_account
can NULL the FK", which `routes/me.py` contradicts out loud — that policy is
`artist_invitations`' (nullable, and NULLed), while this column is NOT NULL
and its rows are DELETEd. Two declarations of one table must agree.

**`is_admin` is TEXT (`'true'`/`'false'`), not boolean — and
`utils.to_admin_bool(v)` is the one coercion.** Call it; never restate the
check inline, the same rule as the two access gates below. Never
`not user.is_admin` — the literal string `'false'` is truthy in Python and
would pass an admin gate. (One such bug shipped to production; see Changelog
2026-05-04.) The column really does carry **four** representations in
production: `NULL` (4 users), `'0'` as TEXT (18), `'1'` as TEXT (1 — the
only admin) and the literal `'false'` (1), so **19 of 24 users hold a truthy
value while not being admins**. `to_admin_bool` returns False for every one
of them and True only for `'1'`/`'true'`/`1`/`True`; all Python call sites
go through it — `backend/main.py`'s email-verification middleware was the
last inline restatement and was converted 2026-12-18 — and the one SQL
predicate
(`routes/gigs.py`) spells it `LOWER(is_admin) IN ('true','1')`, which is
right — a check for `'true'` alone would match **nobody**, since the real
admin is stored as `'1'`. Three declarations disagree on the type and that is
tolerated rather than a bug: `db.py` says `INTEGER` (the deliberate
post-2026-05-08 shape for new deploys), `models.py` says `String` and
production is `VARCHAR`; `to_admin_bool` is what makes all three safe, and it
is why the disagreement has never surfaced.

**A card charge is synchronous; an ACH debit is not.** A card settles inline off
`PaymentIntent.create`; an ACH debit parks the parent in `charge_processing` and
settles days later via the `payment_intent.succeeded` webhook in
`routes/stripe_connect.py`. So **anything that should happen "when the money
moves" needs a second call site in that webhook** — the venue's settlement
email, its text, its activity row and the review ask it carries were all
card-only until 2026-11-18. Don't assume the scheduler is the only settlement
path.

**Payment status invariants** (in `transactions` rows): artist_payout child rows are created with `status='scheduled'`. The scheduler transitions them `scheduled → paid` after the parent venue charge clears. `pending_transfer` is reserved for "transfer was attempted and is awaiting retry" — do **not** create child rows in that state at booking time, or the hourly retry sweep will fire transfers before venues are charged. Defense-in-depth guard in `payout_scheduler.py` requires parent status in `('charged','paid','transferred')` before transferring a child. See Changelog 2026-05-07 for the full incident.

**Email Center UI lives in `app/venue-create-gigs.html`**, embedded as a tab — NOT in `app/venue-email-center.html` (which exists but isn't loaded by the live UI). Edit the former for Email Center bugs.

**The Showcases UI is a TAB too, and this time the old page is a
redirect.** `app/static/js/artist-showcases-panel.js` holds the logic;
the markup and CSS are in `artist-book-gigs.html#showcases-tab`;
`app/artist-showcases.html` only `location.replace`s to
`?artist_id=N&tab=showcases` (2026-12-01). It is a redirect rather than a
deletion because four kinds of link already point at it and not all are
ours to change — two sibling artist pages' headers, the `showcases_url`
in every pitch email already sent, and bookmarks — and rather than a
second copy because of the Email Center line directly above. It must keep
carrying the act: a calendar URL with no `artist_id` bounces the visitor
to the **login screen**. **Nothing in the panel fetches until the tab is
opened** (`GfShowcasesPanel.open()`, called by `switchTab` and so by
`?tab=showcases`), and `startLoads` refuses to run until the act is known
— `/api/showcases` with no `artist_id` does not fail, it GUESSES the
account's lowest artist id, so opening the tab before `/api/me` answered
showed a three-band account another band's list. Keyed on
`_loadedFor === ART`, never a has-run flag: correcting the act must
re-fetch, re-opening the same tab must not. Only `.panel` and
`.gfsc-tally` are scoped to `#showcases-tab` in that sheet — those are the
only two class names the calendar page also uses; everything else is
`sh-*`. And the panel must never redefine `applyVanityToLinks`,
`openInboxModal` or `showRecentMessages`, which the host page already
owns.

**A showcase with an offer out is deleted in TWO presses, and there are
two doors.** `shDelete` (the panel) and `_confirmDelete`
(`artist-external-gigs.js`, the calendar's Delete on the gig) both reach
`showcase_cleanup`, so both ask `GET /api/showcases/{id}/delete-impact`
and build the warning with `GfShowcase.deleteWarningHtml` —
`showcase-actions.js` is the one place the sentence lives, and it names
the ROOM, because *"a venue is waiting on this"* is the version that gets
clicked through. Two states only (`agreed`, `waiting`): a NO does not
warn, and nor does a failed send. `deleteImpact` **fails open** — a
missed warning is one surprised venue getting an accurate email, a false
block is a dead Delete button. The venue is emailed by the DELETE itself
(`showcase_cleanup._asked_venues`), so the second dialog announces that
mail rather than sending it.

**And for three days that mail never reached the room that had agreed.**
`notify_asked_venues_of_cancellation` filtered
`p.claimed_venue_id IS NOT NULL`, on the reasoning that an unclaimed
pitch went to a cold address with nobody on GigsFill to notify. That
holds for an ask nobody answered and is **exactly inverted for the one
that matters**: a cold pitch is answered through `reply_token`, which
needs no account, so the room that read the email, pressed YES and
settled a pay figure on the reply page is the room MOST likely to have
no `claimed_venue_id`. A venue with a login got the mail; the venue that
had actually agreed did not — reported 2026-12-01, "fixed" by wiring
`_asked_venues` into the delete path, and **reported again on 12-03 with
the same symptom**, because the notice that function so carefully calls
filtered the row straight back out. The query is now
`claimed_venue_id IS NOT NULL OR LOWER(reply) = 'yes'`, and the split is
not "did they claim" or "did they answer" but **will GigsFill tell
them**. An unclaimed row gets the EMAIL only (no venue row, so no
Activity Center row) at `p.venue_email`, addressed through
`_email_venue_cancellation(..., address=)`; de-duplication is keyed by
venue id where there is one and by lower-cased ADDRESS where there is
not, since every cold row's id is NULL. An UNANSWERED cold ask is still
not mailed — a second unsolicited message to a room that ignored the
first is the pitch sending itself twice — so `delete-impact` returns it
as **`silent`** and the dialog says *"we will not email them again …
let them know yourself"*, naming the rooms the promise DOES cover. A
member ask stores an empty `venue_email` by design (an artist must never
be handed a venue person's address), so an unclaimed row with no address
is skipped rather than `int(None)`-ing. Two test traps: stubbing
`_email_venue_cancellation` with a fixed arity breaks in six places the
moment it grows a keyword (use `**k`), and stubbing that function at all
cannot catch this bug — the bug is which ROWS reach it, so
`tests/test_the_room_that_said_yes_is_told.py` intercepts
`backend.scheduler.send_email` and reads the address list the real code
built.

**Anything that rewrites a file in this tree as root steals it from `www-data`.** `git checkout --`, `git stash`, a script that copies a backup back (`shutil.move`), an editor under sudo — all replace the inode. `backend/email_templates.py` is the one the app writes back to, and its export swallows its own failure, so a root-owned copy means admin template edits appear to save and vanish on the next restart. `chown www-data:www-data` whatever you touched; `tests/test_app_written_files_stay_writable.py` fails if that file slips.

**Email templates: file is canonical, DB is runtime.** `backend/email_templates.py` defines templates in code; `_populate_email_templates()` syncs file → DB on startup. Admin UI edits go DB → file via auto-export in the PUT endpoint, so admin edits survive restarts. After deploying changes via `sudo cp`, **always run `chown www-data:www-data`** on touched files — auto-export breaks silently if `email_templates.py` is root-owned. Same for any file the app writes to.

**Every email to a user is a template, and must be reachable in the admin UI.** The owner's rule (2026-11-19): *"all communications to users should be in email templates so I can always see what is going out to all the users of gigsfill."* THREE different ways an email breaks it, and this repo has had all three. (1) **Not a template at all** — the five payment-trouble emails were f-strings in `payout_scheduler.py`. Every user-facing sender there now goes through `_render_template(conn, key, variables, fallback_subject, fallback_body)`, which keeps its inline body only as the fresh-database / blanked-row fallback; `_send_admin_alert` is the one exception, because it mails the operator. `tests/test_a_suspension_that_actually_suspends.py` section 12 fails if a sender in that module never consults a template, and pins the sender list. (2) **A template nothing can select** — the `<option>` list in `app/admin.html` is hand-written and had drifted to 45 of 74. `admin-templates.js:_syncSelectorWithApi` now folds everything `GET /api/email-templates` returns into the dropdown, so adding a key to `email_templates.py` is enough. (3) **A hint that advertises a variable the template does not have** — the `TEMPLATE_VARS` map in `admin-templates.js` was hand-written, and on 2026-12-16 **25 of its 61 entries named at least one variable the body lacks** while 29 of the 90 templates had no entry at all. An admin following the hint inserts a tag that mails as literal braces to a real person (`welcome` offered `{{login_url}}`, supplied nowhere in the tree; `artist_gig_booked` offered `gig_date`/`gig_time`/`gig_pay`/`city`/`state` for a body written on `date`/`start_time`/`end_time`/`pay`). **The map is gone**: `_varsFromTemplate(tpl)` derives the list from the body being edited, which is the authority and was already in hand — every `{{var}}` in a shipped body is one its sender fills, or the template would already be mailing braces. So adding a template needs **no** hint; the guide is right for all 90 with nobody maintaining it. Sections are listed apart from plain variables because they behave oppositely. The render had to move BELOW `fetchAllTemplates()` — it ran before `tpl` existed, which is why a static map was the only thing it could read — so `tests/test_the_admin_hint_is_the_body.py` pins a POSITION, and a grep for `_varsFromTemplate(tpl)` matches the function's own definition (anchor on `const vars = ...`).

**And the last f-string body was a 1099-NEC inside `except Exception:
pass`.** `routes/tax.py:send_1099` built the recipient's copy of a TAX
FORM in the route body -- the only user-facing message in `routes/` that
was never a template -- and swallowed the whole send, so the
`UPDATE tax_1099s SET status = 'sent'` beneath it ran whether or not
anything left the building. The audit comment **ten lines below that
block** has described exactly this failure since May 2026 (*"Wrapped in
try/except so it failed silently -- venue saw 'Send 1099' succeed"*): it
fixed the NOTIFICATION half and left the mail half doing it, one of two
call sites again. **Severity was measured and is lower than it reads**:
the 1099-NEC UI was removed in Jul 2026 (Stripe is a TPSO and issues
1099-Ks directly), these endpoints are deliberately kept auth-gated with
no UI entry point *"for legacy record recovery if ever needed"*, and
`tax_1099s` holds zero rows -- so nothing has ever been mailed through
it, which is the usual reason such a defect is still present rather than
evidence it was not one. Four things worth keeping. `tax_1099_issued` is
in **`MANDATORY_NOTIFICATIONS`** because a payer is REQUIRED to furnish
the recipient's copy, so a stored `email_preferences` row must not
suppress it -- the `password_reset` argument, applied to a document
somebody is owed rather than opted into. There is deliberately **NO
fallback on a False return**, and the asymmetry with
`/api/forgot-password` is the whole reason: that carve-out is safe only
for a type that is BOTH mandatory and passes no `venue_id`, and this one
PASSES one, so False can legitimately mean *"demo venue, held"* and a
direct send would be the leak the guard exists to stop. The refusal is a
**POSITION** -- the 502 is raised above both the status write and the
notification fan-out, because an unsent 1099 stamped `sent` is invisible
to the venue (no reason to retry) AND wrongly visible to the artist,
since `get_artist_1099s` filters `status = 'sent'` and the in-app row
would point at a document whose paper copy never came; a test asking
only *"is there a raise?"* passes against a version that raises after
stamping, and that mutation is pinned. And the **existing demo-guard
sweep could not see the new site**: the `send_notification_email` half of
`tests/test_demo_venue_never_mails_real_artists.py` is scoped to
`routes/waitlist.py`, so an artist-facing site anywhere else is
invisible to it -- the aliased-import blindness again. There are **39
sites tree-wide and only 4 carry `venue_id`**, and most of the rest are
legitimately unguarded (a venue's own team, and the whole transactional
side), so what was added is a **discovery tripwire on the count** rather
than a hand-written audience registry for 38 call sites nobody has
audited -- which is how `TEMPLATE_VARS` came to advertise 25 variables
that did not exist. `tax_1099s` was absent from `tests/conftest.py`, the
`pro_licenses` shape, so the first test to reach the route raised
`no such table`.

**And `connect_health` was the module the payout sweep could not see.**
2026-12-26. The 2026-11-19 pass put every user-facing sender in
`payout_scheduler.py` behind `_render_template`, and section 12 of
`test_a_suspension_that_actually_suspends.py` fails if one does not --
**both the fix and its sweep are scoped to that FILE**.
`services/connect_health.py` mails the same artists about the same money
off the same scheduler unit and held **two** f-string bodies the whole
time: the Stripe-requirements nudge and, worse, the **final notice** that
tells an act its payouts have been PAUSED after 30 days. Both are templates
now (`artist_connect_account_action_needed`,
`artist_connect_account_final_notice`), and the one remaining f-string is
`_maybe_admin_alert_first_fire`, which is the documented operator-mail
exemption. Distinct from `artist_payout_onboarding_required`, which is the
act that never FINISHED onboarding while a payout waits; these two are an
account that WAS working and has gone unhealthy, so the first names what
Stripe is asking for and the second says the suspension **reverses itself**
-- the escalation is automatic in both directions, and without that
sentence the only visible way out of a final notice looks like asking us.
**The second bug there has nothing to do with templates and is worse.**
The send was `if any(send_email(...) for _to in _recips):` and `any()` over
a **GENERATOR stops at the first truthy value** -- `send_email` returns
True on success, so the first recipient ended the loop and **every other
member of the band was never emailed**, silently undoing the 2026-10-09
fan-out whose reasoning sits in `_artist_recipients`' own docstring four
lines above it. A list comprehension forces every send before `any` looks.
No source assertion can see this: the loop IS there, it just stops early,
so the test needs a three-person band and a count of what the TRANSPORT
was handed. Escaping is the caller's job on both --
`payout_scheduler._render_vars` does not escape, unlike the three other
renderers -- while `action_url` is safe by its `_url` suffix and must NOT
be escaped, or the `&` in a real Stripe link becomes `&amp;` and the one
thing the email exists to deliver breaks. Four traps in testing it.
`connect_account_health` was absent from `tests/conftest.py`, the FOURTH
appearance of that shape after `venue_tax_settings`, `pro_licenses` and
`tax_1099s`. A `hasattr(CH, "_auto_suspend_artist")` guard made one test
**vacuous** -- no such function exists (it is `_maybe_auto_suspend`), so it
passed asserting nothing. `TEMPLATES[KEY]["subject"] in source` survived a
mutation because the mutated subject occurs **inside the other template's
fallback body**, so the subjects are compared out of the AST now. And the
fixture's `email_templates` table is EMPTY, so every send in that suite
renders the inline FALLBACK -- the right arm to exercise, since it is what
a fresh database hits, but it means nothing about the shipped template is
visible through the rendered body, which is why a key naming no template
at all must be pinned separately: it falls back SILENTLY and mails
correctly while the admin loses the ability to read what GigsFill says.
**How the scope was found is the transferable half**: not by reading the
20 files that mention `smtplib`, but by matching `email_log` subjects
against the template table. That split 258 untemplated-LOOKING rows into
**153 that are a logging gap** (a real template whose sender never passes
`template_key`, which `send_email` accepts) and 105 that match no
template, most of them operator mail. The first matcher was wrong in the
instructive way: a template whose subject is bare `{{subject_line}}`
becomes `^.*$` and swallowed 142 rows it had nothing to do with, so the
match is on the LITERAL fragments around the placeholders.

**And the demo thread was the last of it.** `routes/demo_requests.py` is
the only mail a prospective venue ever sees -- they have no account, so
nothing else of ours has reached them -- and all of it was f-strings until
2026-12-27. Scope first: 21 `_send_email_via_smtp` sites and 13 body
builders READS enormous, and is **five** prospect-facing builders (one is
a landing page, eight are operator mail), plus a sixth the sweep found
afterwards inside `admin_send_message`.
`_build_admin_side_cancel_email_html` is misleadingly named -- "admin
side" means cancelled BY the admin and it goes to the PROSPECT -- and is
kept, because the name is the address four call sites already use. **The
owner chose the house LIGHT shell** over keeping the Jul 2026 dark
rebrand, so `_carries_its_own_shell`, the detail-row rule and the
two-canonical-buttons rule each have one thing to reason about. The
confirmation is **three templates**, not one with a `mode` branch,
because the flavors differ in subject AND headline AND the sentence under
them; `confirmation_template_key()` is the one speller, since the five
call sites need the key for the log row too. Five lessons. The builders
return `(subject, html)` so the subject is editable too -- and one call
site **re-assigned it** two lines below the builder that produced it,
making the template's subject a value computed and thrown away, with
identical text so no behavioral test could see it. `_fmt_meeting_line` is
**shared with the admin emails, which stayed dark**, so it takes `light`
and the two admin callers pass `light=False` -- found by SCREENSHOTTING
the rendered email in headless chromium, which showed a black slab in the
middle of a white card; there is no browser in the suite, so the test pins
only that the themes do not bleed. Threading that parameter with a regex
produced `req_row.get("id", light=False)`, which parses and fails only
when the function runs -- paren-matching, third time. **`template_key`
PRESENT is not enough**: `template_key=None` satisfies a membership check
and logs exactly the NULL the change exists to end, and that mutation
survived the first draft. And `_demo_quote` carries `white-space:
pre-wrap`, or a three-paragraph note from the admin arrives as one run-on
sentence. One non-finding worth recording: the mojibake in the first
screenshot (`Â·`, `â€"`) was a PREVIEW artifact -- the file is valid UTF-8
and `MIMEText` declares the charset, while `python -m http.server` does
not.
**The attribution half was closed on 2026-12-28**, and how the scan kept
being WRONG is the transferable part. `email_log` has carried every
outbound message since 2026-11-13 and **258 of its first 447 rows had a
NULL `template_key`**, so more than half the mail could not be traced to
a template. Three separate things made the first scans wrong by a wide
margin. **Aliased imports**: `email_dispatch` does
`from backend.email_service import _smtp_send as _bk_smtp`, so a scan on
the literal name reports that file as having NO transport calls at all --
while it holds the largest group of unattributed rows. **Positional
arguments**: `pooled_send(pool, msg, template_key, user_id)` is really
called as `pooled_send(_smtp, msg, notification_type, None)`, so a
keyword-only check called 61 sites broken when 58 were and would have
"fixed" three that were already right; the index comes from
`inspect.signature` now. And **the helper, not the call**:
`payout_scheduler._send_html_email` had no such parameter, so its 14
callers had nothing to pass -- the rule was unsatisfiable until it was
threaded, and threading it is what let 13 of them name their template
(the 14th is `_send_admin_alert`, which renders nothing).
**`tests/test_every_send_names_its_template.py` DERIVES the rule rather
than listing exemptions**, because a hand-classified list of thirty call
sites is a second copy of a belief nobody re-reads -- the `TEMPLATE_VARS`
mistake. The property is: *a send whose enclosing function renders a
template must name it*, and operator mail, hand-built f-string bodies and
the SMS gateway fall outside it automatically. **Three signals, and the
third is the one that matters.** A renderer called directly; a renderer
ONE CALL DEEP (the `mark_sent` correction again -- not two, or every
route in the tree reaches a renderer eventually and the rule says
nothing); and **a literal that is a known template key**, which is the
only signal that catches `fire_cancelled_gig_blast`: it calls no renderer
at any depth, because its `render()` is a LOCAL `{{var}}` substituter and
the template row is fetched elsewhere. A mutation dropping that blast's
key survived TWICE before the third signal existed, and adding it
immediately found two more real senders
(`admin._send_thread_email` -> `admin_user_message`,
`user_messages._notify_admin_of_reply` -> `admin_user_reply_notice`).
Comments and docstrings are stripped before that check, for the fifth
time in this repo. **One gap is accepted and documented rather than
hidden**: a typo in a hand-built LABEL (`showcase_venue_pitch`) is not
caught, because a label is free text with nothing to check it against --
the cost is one mislabelled column in the admin Email Log, and no
delivery, preference or template lookup reads it. Result: **49 of 75
transport call sites name their template, up from 4**, and the 26 that do
not are operator mail, hand-built bodies and SMS.
**Adding `template_key` broke 21 tests and none of them were about the
code**: every stub of `send_email` / `_send_html_email` / `_smtp_send`
with fixed arity raises `TypeError` on a new keyword, which the senders'
own `except` swallows, so the outbox is empty and the assertions go
vacuous. `**_kw` is the fix, and the blast tests are the ones that caught
it honestly -- they carry an `assert outbox` guard that says *"nothing
was sent, so every assertion here would be vacuous"* instead of passing.
**Two tests needed repointing, and the distinction matters.**
`test_every_template_has_a_sender.py` failed on
`account_verification_missed` and was RIGHT -- a dropdown template nothing
sends is a loose end, and the apology's audience rule lived only in a
shell command. It moved into `services/outage_apology.py`, whose
`recipients()` applies the rule to live rows and whose `send()` defaults
to `dry_run=True`; the tripwire became *nothing calls the sender*. And
`test_email_send_guards.py` pinned the LITERAL text of a call that gained
a keyword -- a red suite saying nothing about the guard it protects -- so
it anchors on the property now. A test that breaks on an argument list is
not the same thing as a test that found something.

**Four renderers substitute `{{var}}`, and the allowlist of composed-HTML
keys lives in `backend/email_html_safe.py` — once.** `email_service`,
`backend/scheduler.py` and `gig_hold._render` escape by default (a value
like an artist's name reaches a real inbox); `payout_scheduler._render_vars`
does not escape at all. The three escaping ones each used to carry a
hand-copied set under a "keep this in sync" comment and drifted three
times, always the same way: a composed key reached a template through the
one renderer whose copy had never heard of it, and the recipient got
`&lt;a href=...&gt;`. `slots_table_rows`, then `dates_table_rows`, then
**`venue_address_link`** — on two lists since May 2026, never on
`gig_hold`'s, so every hold offer mailed the artist a literal Google Maps
anchor. `gig_hold`'s set now EXTENDS the shared one; a private `frozenset`
of key names in a renderer fails `tests/test_email_html_safe_keys.py`.
Membership means "this string is already safe", not "escaping is optional".

**The safe-key rule has two halves and two renderers only had one.**
`email_html_safe` exports `HTML_SAFE_KEYS` **and** `HTML_SAFE_SUFFIXES`
(`_html` / `_url` / `_href`), combined by **`is_safe_key()`** — which is
what a renderer must call. `email_service` and `scheduler` each did a
bare `key in HTML_SAFE_KEYS`, so the suffixes reached neither: 26
composed template variables were escaped, and three mailed literal
markup — the admin message pair's `body_html` (the message text) and
`history_html`, and the multi-date blast's `gigs_list_html`.
`gig_hold._render` was the one with the whole rule, the reverse of the
three previous drifts, which is why no hold offer ever showed it.
`tests/test_email_html_safe_keys.py` now drives all three renderers (a
renderer can hold the right set and consult it wrongly) and fails if one
spells out `endswith(sfx)` instead of calling the helper. Naming a
composed key `*_html` is therefore enough; adding it to the named set is
not required.

**A demo time is read on two clocks, and the stored one is always
PACIFIC.** The picker's hint said *"Times shown in Pacific"*, so a venue
in Missouri choosing 1:00 PM booked 1pm PACIFIC -- 3pm its own time --
and every email read "1:00 PM PT" back at it. Nothing was mis-stored:
the requester was being asked to do the arithmetic, and no email ever
showed their clock. Since 2026-12-09 a picked time means the
**REQUESTER's wall clock**, resolved from the state they select or, when
the state cannot answer, from a *"Choose your timezone"* pulldown the
form then shows -- and **the stored value is still naive Pacific**. That
split is the design, not an accident: nine things rest on "a stored demo
time is naive Pacific" (`_slot_is_past`, `_build_ics`'s
`TZID=America/Los_Angeles`, `_build_calendar_links`' `ctz`,
`scheduled_at`, both reminder sweeps, the admin digest, the imminent
check), so re-basing the column would have to move all of them at once
and would leave every existing row ambiguous. **Convert at the door,
once**: `_local_to_pacific` on the two PROSPECT write paths (submit and
reschedule), and never on an admin-entered time, since the admin types
Pacific already.
**The zone is MANDATORY, in both halves.** A timed slot with no zone is
refused by `_validate_slots` (2026-12-09) -- it used to be read as
Pacific, which is the silent-wrong answer the whole conversion exists to
end, and is exactly how the owner's Missouri 1 PM became a Pacific 1 PM.
The browser makes the pulldown required *while it is on screen*, which is
precisely when the State field could not answer; the guard asks the
FIELD's visibility and **not `_tzChosen`**, which is also null when the
lookup merely failed -- keying on it makes the form unsubmittable over a
network hiccup the server could have resolved from the state. So the
refusal names the state as the other way out, since the pulldown is
invisible whenever a state was given. Every ADMIN caller now passes
`_PACIFIC_TZ` **out loud**: the conversion is the same no-op either way,
and saying so is the only thing that frees a MISSING zone to mean
"nobody told us". A legacy `bucket` slot is a half-day and needs no zone,
so it is not refused. Two test traps: the sweep must read the WHOLE
calling function, because `tz_name = _resolve_requester_tz(...) or
_PACIFIC_TZ` two lines above the call restores the bug while every call
site still passes a zone (that mutation survived the first draft); and
three existing tests PINNED the old omission-means-Pacific behaviour and
were repointed, not worked around.
`demo_requests.timezone` records the resolved IANA
name; NULL means "ask the state", which is right for every older row
because the stored instant converts correctly however it was picked --
so `_row_tz` falls back to the state and a query that forgets the column
degrades instead of rendering Pacific at everybody.
**`_fmt_slot_human(slot, tz_name)` is the ONE renderer** for all 36
sites -- subjects, bodies, landing pages and the admin panel -- and
`tests/test_a_demo_time_is_in_two_clocks.py` sweeps the AST for a call
that forgot its second argument, because the renderer is the easy half
and a single stale site prints Pacific at whoever reads it. Same clock
means **one** clock, tested by UTC OFFSET and not by name: a California
requester is the obvious case, but `_zone()` forgivingly falls back to
Pacific for a name it cannot load, and comparing the string shipped
*"1:00 PM PST (1:00 PM PST)"* -- the number repeated beside itself. The
collapsed form carries the REQUESTER's abbreviation (Phoenix in July is
MST while Pacific is PDT: same number, different name), and only a zone
we genuinely do not know keeps the generic `" PT"`. **The window is the
ADMIN's**, 9 AM - 6 PM Pacific (`_ALLOWED_START_HOURS`, widened from 9-5
on 2026-12-09), so it is enforced AFTER conversion and quoted back
through `_pacific_window_in_local` -- refusing a 9 AM Eastern pick while
naming Pacific hours explains nothing, and that helper is the only
spelling of the arithmetic, which is why the browser FETCHES the hint
rather than computing it. The state-to-zone map stays in
`backend/utils.US_STATE_TIMEZONES` alone and reaches the modal through
`GET /api/demo-request/timezones`; an explicit pulldown value is checked
against that map's own values rather than trusted, the form being public
and unauthenticated. **The picker is ONE dropdown of real bookable
starts**, not an hour select: three selects cannot express a window whose
valid hours differ per zone (noon-9 PM Eastern, 7 AM-4 PM Hawaii, which
spans both meridiems), and the hour list stopping at 5 was the first
symptom -- an Eastern venue saw 9 AM, picked it, and was refused. The
options come from **`_allowed_local_times`**, served by the same
endpoint, built from **`_allowed_pacific_starts()`** -- the one list the
validator also checks -- so the dropdown cannot offer a time that will
be refused. That list is hours 9-17 at each quarter **plus 18:00
exactly**: the old hour-only test let 18:45 through, and six means six.
The zone pulldown carries the familiar `(GMT-05:00)` prefix, sorted west
to east, **one row per CLOCK** -- `_zone_year_fingerprint`, the zone's
twelve monthly UTC offsets, because six of the fourteen zones a state
resolves to ARE another zone under a different name (Boise is Denver;
Detroit and Indiana are New York; Saipan is Guam) and a pulldown row
that repeats the row above it reads as a rendering fault. The keeper is
the zone covering the most states, which needs no second hand-written
list, and the STATE map still resolves to the exact zone -- only the
pulldown, which nobody who gave a state ever sees, is collapsed.
Deduping on the LABEL was the first version and is **deleted rather than
left beside this one**: it caught Boise (already labelled "Mountain
Time") and neither Indiana nor Saipan, and a mutation proved the
fingerprint subsumed it entirely, so it was a filter reading as the
thing keeping the list clean. A duplicate label can now only come from a
mistake in `_TZ_LABELS`, which is a label to fix rather than a row to
hide, and the suite fails on one. The fingerprint spans the YEAR and not
the requested date, which is the whole point: `America/Phoenix` carries
Mountain's offset every January and its own every July, so a same-day
key collapses Arizona for half the year and books an Arizona requester
an hour out. All of it is computed for a DATE rather than tabulated,
because an offset is a different number half the year. A test that merely greps the
JS for `_repopulateTimeSelects` passes on the function's own definition,
so the call is pinned INSIDE `_refreshTzNote` by brace-matched slice --
a mutation deleting it survived the first draft, and that deletion IS
the reported bug (the dropdown keeping the previous zone's numbers).

**A BLANK SMTP password is the correct production state, so no sender
may refuse over it.** DigitalOcean blocks outbound SMTP, so production
sends through the Zoho Mail HTTPS API, which authenticates with OAuth
from `.env` and never reads `platform_email_password` -- only the SMTP
fallback does. So that setting is legitimately EMPTY, and a guard
demanding it skips the send while the path that would have worked is
never reached. **`email_service.transport_needs_password()` is the one
answer** and must appear in the same condition; the USERNAME stays
required unconditionally, being the From address rather than a
credential. The only legitimate holdout is `scheduler.py`'s IMAP bounce
check, which says so on the line: reading a mailbox is not sending.
Found FIVE times now -- the 40-hour outage of 2026-10-14 was the fourth
-- and the fifth (2026-12-08) is the instructive one. One guard in
`routes/demo_requests.py` gated ALL 21 senders in that module, and three
in `routes/contact.py` gated the contact-form admin alert, the
prospect-reply alert and `_send_reply_email`, which is the admin's REPLY
to whoever wrote in. **None had ever delivered anything**: `email_log`
starts 2026-11-13 and holds not one row from either module, and the
symptom reaching the owner was a demo request that saved, appeared in
admin, and mailed nobody. **Why the existing sweep missed them is the
transferable part**: `test_per_lineup_pay.py` already swept for this and
was careful about two shapes, but it matched LINES against a pattern
naming `smtp_pass*` / `email_pass*` / `settings['password']` /
`self.smtp_password` -- and these four spell it `smtp.get("password")`,
which is none of them, while the CORRECT form spans two lines with the
transport check on the first and the password test on the second, so a
line sweep cannot even see its own exemption.
`tests/test_a_blank_password_is_not_a_broken_mailer.py` reads the AST
and takes each `if`'s whole test expression, so neither the receiver's
spelling nor the line breaks matter; it carries the raw source lines
too, because the IMAP exemption is a TRAILING COMMENT that
`get_source_segment` of a test expression does not include. Same family
as the aliased-import blindness in
`test_every_notification_knows_its_side.py`: a sweep reports full
coverage of exactly the spellings it can see.

**Automated mail is HELD by default, and the hold is at the transport.**
`services/dev_mail_hold.py` + `automated_email_mode` (`hold` | `live`):
in `hold`, every send through `_smtp_send` (and the pooled path) is
diverted to the admin with `[HELD -> real@person]` on the subject, the
same treatment a demo address gets. It fails toward holding in every
direction — missing row, garbage value, unreadable DB, an exception in
the check itself — because guessing `live` mails real people.
`ALWAYS_LIVE` is a short list of mail somebody is waiting on
(password reset, verification); a digest or blast in it is a test
failure. **Why it is not per-sender:** on 2026-12-01 a scheduler restart
mailed seventeen real artists a brand-new weekly email. The venue digest
HAD been held back by hand; the artist digest had not, because it was not
new — and the change shipped with it turned seventeen people who received
nothing into recipients. Flip to `live` in Platform Settings to send for
real. A guard that depends on remembering which sender is new has the
same hole.

**One user owns several acts, so name them all.** `join_act_names` is the
one joiner for the artist digest's salutation. The populated digest
always merged every act's gigs into one email; the quiet-week path named
`artists[0]`, which under `ORDER BY a.id` means the LOWEST id, so a user
with three bands got an email about one of them picked arbitrarily (the
`_artist_for_user` trap again, 2026-12-01). A test for this must assert
on the GREETING: the gig rows name each act anyway for a multi-act user,
so a body-wide search for the names passes while the greeting names one.

**No sub-tab bar is out of flow, and that is the whole fix for a class of
bug that got three different patches.** The top of these pages is
`.app-header` sticky 0–61 (in flow) and `.tabs` fixed 60–110 — **but
only above 1024px**: since 2026-12-07 the header wraps to two rows below
that, and those two numbers are `--gf-header-h` / `--gf-tabs-h` (100/50,
and 86/40 on a viewport under 500px tall, i.e. a phone in landscape).
`.tabs`' `top`, the sub-tab bars' `top` and the containers'
`padding-top` are all DERIVED from them in the media query at the end of
`gigsfill.css`, so there is still exactly one place the stack's
arithmetic lives. Two things that block holds and must keep holding:
it sits AFTER the base `.app-header` rule, because both are plain
`.app-header` and the later one wins — placed before it, the variable
still resolves, `.tabs` still moves (its own rule is `!important`) and
the header silently stays 60px with its contents spilling out; and
`.header-actions` is `flex-wrap: nowrap` with `overflow-x: auto`, which
is the only thing capping the header at TWO rows and so the only reason
`--gf-header-h` is a fact rather than a guess. The container reserves the
TAB row alone (`var(--gf-tabs-h) + 16px`), because a sticky header stays
in flow and the container already starts below it — adding the header's
height there pushes the calendar down by it.
**On a viewport under 500px tall — a phone in LANDSCAPE — the chrome
scrolls away instead**: `.app-header` stops being sticky and `.tabs`
goes FIXED → STICKY so it rests at top 0, which took a 390px-tall
screen from 264px of content to 350px. Three things move with it, and
each is load-bearing: the containers stop RESERVING space for a bar
that is now in flow (an in-flow bar occupies its own space, so
reserving more leaves a hole), `#venueHiddenBanner` stops being fixed
at the header's height or it floats over the calendar once the header
scrolls out from under it, and the sub-tab bars follow the tab row
down. **And `mobile.css` has a 769–1024 band**, because everything
else in that file stops at 768 while the header's wrap starts at 1024
— so an iPad in PORTRAIT (820) got the two-row header and none of the
component treatment, while an iPad mini (744) was fine only because it
falls under 768. One thing lives in that gap: `entity-users.js`'s
Team Members grid. **Touch rules are keyed on `(pointer: coarse)`,
never a width** — a narrow desktop window is still a mouse — and
`pointer: coarse` CANNOT be emulated with CDP's
`Emulation.setEmulatedMedia`; Chrome derives it from touch emulation,
so a sweep that only resizes the window reads every rule behind that
query as absent.
`tests/js/the_header_fits_the_phone.js` pins all of that. A sub-tab
bar used to be a THIRD, fixed 110–148 and opaque (148, not 149: global
`* { box-sizing: border-box }` puts the 1px border inside the declared
38px). A container starting at 61 with the shared 66px of padding puts
its first child at 127 — clear of `.tabs`, 21px inside the sub-tab band —
so **a banner in normal flow above `.tabs` was fine on a tab with no
sub-tabs and clipped on a tab with them**. It happened three times, to
three banners, and each got a different patch: admin raised its own
container padding to 104; the hidden-venue banner pushed every bar down
by a measured `--hidden-banner-h`; and the artist "requested you" banner
got the owner's design — *"put the two tabs under the banner, so the
banner never moves"* — swept across all four bars on *"yes do the sweep
on others"* (2026-12-01). The first two were workarounds and are gone
(admin is back to 66px); the third is the cause, so `.ec-subtabs`,
`.legal-subtabs`, `.ps-subtabs` and `.artist-legal-subtabs` share ONE
rule, `position: sticky; top: 110px`, and the 48px
`.tab-content:has(...)` reservation died with them — an in-flow bar
occupies its own space, so reserving more leaves a 48px hole. The
`body.venue-hidden` push STAYS: it moves `.tabs` too, and a sticky `top`
must clear `.tabs` wherever that is. Three traps. **A page may not place
these bars** — `venue-create-gigs.html` had declared `.ec-subtabs`
sticky at `60 + 48 = 108` since Aug 2026, 2px above `.tabs`' real bottom
edge, kept alive and invisible because the shared rule's `!important`
beat it; a page `<style>` wins against everything that is not
`!important`, so the drift returns the moment the shared rule stops
shouting. **`sticky` degrades to `static` silently** inside any ancestor
whose `overflow` is not `visible`; `body` here is NOT one, because `html`
sets no overflow in this tree so the body's value propagates to the
viewport and the body's own used value becomes `visible` — add an
`overflow` to `html` and all four bars quietly stop pinning while every
banner still looks right. **A test that pins the old numbers is pinning
the leftovers**: two checks asserting the other three bars AS FIXED, and
a `>= 88` admin floor, all had to be repointed the same day (the shape
`test_review_gate.py` had when it pinned `date('now')`). There is no
browser here and jsdom has no layout engine, so
`tests/js/every_subtab_row_is_in_flow.js` pins declarations, document
order and the overflow ancestry, and says plainly that none of it
measures rendering.

**That sideways scroll CLIPS, and the user menu was the casualty.**
`overflow-x: auto` beside an `overflow-y: visible` makes the VISIBLE
axis compute to `auto` too, so `.header-actions` became a scroll
container on BOTH axes at <=1024px -- and a scroll container clips every
descendant whose containing block is inside it. `.user-dropdown-menu`
hangs entirely BELOW that row, so from 2026-12-07 to 12-08 the whole
user menu, Sign Out included, was clipped away on every phone and every
iPad in portrait: reachable only by dragging the header row itself
upward, and `scrollbar-width: none` two rules up means nothing hinted at
it. The owner read it as a stacking bug (*"the pulldown is not on top so
it is hidden under the tabs below it"*) and it is not --
**clipping is not stacking**: `z-index: 9999` inside `.app-header`, a
stacking context at 100 against `.tabs`' 90, had always painted above
the tab bar and still does. The fix is `position: fixed`, which an
ancestor's overflow does not clip because that ancestor is not in a
fixed box's containing-block chain. **The origin is MEASURED, not
assumed**, and that is the half not to tidy away: eight of the nine
pages carrying `user-dropdown.js` load `gigsfill.css`, while
`notifications-all.html` loads `gigsfill-modern.css`, whose
`.app-header` has `backdrop-filter: blur(20px)` -- and a
`backdrop-filter` makes that element the containing block for its fixed
descendants. So `top: 0` is the viewport's edge on eight pages and the
header's on the ninth; `positionUserDropdownMenu` parks the menu at
0,0, reads back where that landed, and offsets by the difference, which
is self-correcting and also right on a landscape phone where
`.app-header` is `position: static`. The naive version -- writing
`rect.bottom + 4` straight in -- passes eight pages and lands a header's
height too low on the ninth, which is the mutation
`tests/js/the_user_menu_escapes_the_header_scroller.js` exists for
(jsdom has no layout, so it stubs the rects and tests the arithmetic ON
them, twice, once per origin). Do not re-derive that page list by
grepping the sheet's NAME: `artist-book-gigs`, `venue-create-gigs` and
`venue-discovery` all discuss `gigsfill-modern.css` in a COMMENT and
link no such sheet, so a plain `grep -l` reports four where one is real
-- match on `href=`. Second casualty of the same rule, far smaller: the
Messages `.msg-unread-badge` at `top: -4px` lost its top 4px, because
overflow past a scroll container's TOP is never scrollable while
overflow past its inline END is -- so only `top` needed correcting, and
with `!important`, the offsets being inline on three pages' spans.

**And that fix shipped broken, because `transition: all` animates a
position JS writes.** The owner came back the same day --
*"i cant see full pulldown menu"* -- and the cause is the reason the
origin is read back at all: the rule had carried `transition: all 0.2s
ease` since long before any of this, harmless while `top`/`left` came
from the stylesheet and **fatal** once JS writes them. The positioner
parks the menu at 0,0 and reads the rect, and MID-TRANSITION
`getBoundingClientRect` reports where the box IS, not where it was just
sent -- so the origin came back overstated by the previous offset, and
every open AFTER THE FIRST put the menu at roughly the containing
block's corner. The first open was perfect, there being no previous
offset to travel from, which is exactly why testing it once by hand
passed. The transition now names `opacity`, `visibility` and
`transform` only, and the measurement sets `transition: none` across
itself regardless. **jsdom runs no transitions, so nothing can catch
this behaviorally** -- both halves are pinned as source facts, the same
shape as a stale `?v=`. Three more from that pass. The height cap reads
**`visualViewport.height`, not `innerHeight`**: on iOS `innerHeight` is
the LAYOUT viewport and includes the strip behind the collapsible
toolbar, so capping to it puts the end of the menu -- Sign Out -- under
that toolbar. A scroll whose target is INSIDE the menu is skipped,
since the menu is a scroll container itself and re-placing it mid-drag
means parking it at 0,0 and back under the finger every frame. And
**nothing in this menu was a touch target**: `mobile.css`'s
`(pointer: coarse)` block lists `.btn`, `button.tab` and the form
fields, while `.user-dropdown-trigger` is a bare `<button>` with
neither class and the rows are anchors -- so the trigger was 37px, a
row 41, and a SUBMENU row, which is the venue or band name and the
thing actually aimed at, 33. Raised to 44 with padding and
`line-height`, never `display: flex` + `align-items: center`, which
would silently drop the `text-overflow: ellipsis` that the fixed-width
decision above rests on.

**And THAT still did not work, because `fixed` does not escape a legacy
iOS scroller.** Third report the same morning: *"the arrow changed but
i cant see the menu options at all"* -- the menu placed perfectly,
painted, and clipped to a 50px row. `.header-actions` carries
`-webkit-overflow-scrolling: touch`, which on iOS promotes it to a
legacy accelerated scrolling layer, and a `position: fixed` descendant
of one of those **is** clipped to the scroller. That is the one case
where fixed does not escape an ancestor's overflow, and no amount of
arithmetic reaches it. **`initUserDropdown` MOVES the menu to
`document.body`** -- once, at init, not per open -- which rests on
nothing about how an engine treats fixed-inside-a-scroller. Three
consequences, each of which broke something on the way: the visible
state must be **`.user-dropdown-menu.open`** and not
`.user-dropdown.open .user-dropdown-menu`, since the menu is no longer
a descendant -- getting only the dropdown's half IS the reported
symptom, the arrow turning over an invisible menu; **the open state now
lives in two places**, so the four menu items that closed it by
clearing the dropdown's class alone (Help, Send Feedback, Recommend,
Invite Artists) would turn the arrow back and leave the menu on screen,
hence one `closeUserDropdown()`; and **anything asking "was this click
inside the dropdown" must ask the menu too**, or the click-away handler
treats every selection as an outside click and closes the menu out from
under its own navigation. A re-init also has to clear a stray
`body > .user-dropdown-menu`, or two menus answer `querySelector`. The
lesson for the suite is the sharper one: a harness that keeps the menu
INSIDE the dropdown passes all of this without testing any of it, which
is the second vacuous pass this one file produced -- it portals the
menu exactly as `init` does.

**A Teams meeting cannot be joined from a phone browser, which is why
demos are on Google Meet.** Microsoft supports no mobile browser for
joining; a phone following the link lands on "Get Teams" with no way to
continue. `platform_settings.demo_meeting_url` held a permanent
`teams.live.com` room and was emptied on 2026-12-09, leaving the per-demo
`admin_set_meeting_url` override — which the owner kept — as the only way
in; **a reusable Meet code went back into the setting on 2026-12-15**, so
the one-step flow is live again and the per-row override still wins over
it. Keep knowing the EMPTY case, because it is one paste away and is a
designed state rather than a fault: callers promise the link separately,
`_build_ics` says *"Video call (link sent before the demo)"*, the row's
button goes amber *"Set URL"*, and `#demoMeetingUrlWarn` states it on the
settings page. Two things about the value that is in there. It came from
Meet's *"create a meeting for later"*, whose expiry Google documents
inconsistently — an idle code may quietly stop working and this side
cannot tell — which is survivable ONLY because the empty case above is
designed: the worst outcome is a reversion to promising the link
separately, not a broken demo, and a link on a **recurring Google
Calendar event** carries no such risk and is what to paste if this one
dies. And it must be stored with **no `?authuser=N`**, which Meet and
Calendar both append when a link is copied from a signed-in browser: that
parameter names a position in the COPIER's account list, so it forces
whichever account is first for the RECIPIENT — the wrong one at any venue
with two Google logins. **Nothing
Teams-specific is dead and none of it was deleted** — `is_teams` gates
the App Store nudge, the Meeting ID / Passcode block and
`_teams_app_link` on the URL rather than on an era, so a pasted Teams
link brings them all back. The one thing wrongly inside that gate was
`trouble_line`, the *"reply if you cannot get in"* line, which is true of
every platform: a Meet confirmation carried a Join button and no way to
say it had not worked. `_fmt_meeting_line`'s docstring records an Aug
2026 pass that tried a landing page and Copy-link / Open-in-Chrome
fallbacks for this same iOS error and reverted them — *"most iPhone users
don't have Chrome installed, so those workarounds just moved the
problem"* — which is the evidence that it is not fixable from this side.

**A longer string is a layout change, and a custom scheme is a dead end
on a phone.** The admin Demo Requests card (`admin-demos.js`) renders
every control as a bare `<button>`/`<a>` with INLINE styles, so none is
reached by `mobile.css`'s `(pointer: coarse)` list (`.btn`, `button.tab`,
the form fields) and every rule aimed at one needs `!important` to beat
the element's own style. Reported from an iPhone on 2026-12-09 and two
separate faults. (1) The scheduled slot row is `display:flex` with **no
`flex-wrap`** and a `flex-shrink:0` right-hand group of `nowrap` links --
fine while the date read *"Sat, Dec 12 - 12:00 PM"*, impossible once the
dual-clock change made it *"...12:00 PM CST (10:00 AM PST)"*, about 70%
wider, on a 390px screen: it could neither fit nor break. (2) Seven
~26px buttons spaced by **`margin-right`, which cannot space ROWS**, so
the moment they wrapped the lines touched; the footer is a `flex-wrap`
row with a `gap` now and the margins are GONE rather than kept beside it
(gap plus margin is double on one axis and still nothing on the other).
Four classes carry the 44px rules, and the sweep in
`tests/js/the_admin_demo_card_fits_a_phone.js` is per CONTROL -- a new
button added without one ships at 26px and nobody notices, which is how
all seven got there. The outcome PILL is the one exemption, named with
its reason. **And `msteams://` is hidden on a coarse pointer**: iOS
answers an unclaimed custom scheme with *"Safari cannot open the page
because the address is invalid"*, nothing in a page can ask whether an
app is installed, and the https link beside it is a universal link that
reaches the app anyway -- so the scheme link only ever earned its place
on a desktop. It is marked by its OWN `isApp` argument, never inferred
from the solid/outline styling flag, or restyling the browser button
would silently hide the one link that always works. The rule must name
`.ad-join-app` and not `.ad-join-btn`, which would leave a phone with no
way into the meeting at all.

**A quiet period is silent for the operator and the venue, and NOT for
an artist.** `services/daily_digest.py` and `venue_digest` both send
nothing when there is nothing — an email saying "0 and 0" trains you to
stop opening it. The artist digest is the deliberate exception
(2026-12-01): an act with nothing matching gets `artist_weekly_nothing_new`
anyway, because that email is reach, not reporting — *"this way all
artists see gigsfill weekly even if not using it"*. It is gated on the
WEEKLY beat (`build_digest_for_user(allow_empty=)`, passed only when a
weekday is configured): reverting the platform to `daily` must not mail
an empty page every morning, and that distinction is invisible to a test
of `build_digest_for_user` alone. Every weekly digest carries the
Recommend block, which names a **VENUE** (the only signup affiliate
credit follows) and promises no commission (the program is retired
behind a switch); its two copies — the template's and
`open_gig_digest.RECOMMEND_BLOCK_HTML` — are pinned against each other.
The digest also now passes an unsubscribe header, which it never had.

**Both update emails are weekly, Monday at the READER's 6am.** The artist
digest (`open_gig_digest.send_daily_artist_digest`) was daily until
2026-12-01; the venue had none at all, which is the honest answer to "are
we spamming them". `open_gig_digest_frequency` (`weekly`|`daily`) and
`weekly_digest_weekday` (shared by both) are the knobs. Three things not
to undo. The hour gate is **`>=` with a one-day catch-up tail**, never
`== hour`: one qualifying tick a week is lost outright to a restart
(`send_availability_reminders`, 2026-10-05) — but a DAILY beat keeps
`==`, or it mails everyone at whatever hour the process came up. The
artist duplicate guard is **per period, not per day** (`DATE(sent_at) >=
today - 6`), or the catch-up tick sends a second copy to everyone who got
Monday's. And the venue send is claimed by an atomic `INSERT OR IGNORE`
on `venue_digest_log`'s `UNIQUE(venue_id, week)` **before** anything is
mailed — not `_claim_once`, which needs an anchor gig, and a digest's
anchor would move mid-week. `services/venue_digest.py`'s gap list is
mode-dependent on purpose: a draft either way, *"nobody has booked it"*
at `artist_books`, *"nobody picked yet"* plus *"picked, offer never
sent"* at `venue_books`. `venue_now()` is its one clock resolver, and it
falls back to the **platform** clock for a zoneless venue rather than to
`VenueClock`'s own fallbacks — `wall_time`'s `"00:00"` is right for "has
the set started" and is never `>= 6`, so reusing it would skip such a
venue every week for ever.

**The band digest computes who is away and threw it away.**
`build_digest_for_user` has attached `members_off` to every row since the
band calendar shipped, and that is the stated POINT of its soft blackout
-- a member marking a day off must not make the ACT unavailable, so *"the
band still hears about the gig, and the email says who cannot make it so
they can judge the line-up themselves."* Only the legacy
`_render_digest_email` ever printed it; `_render_digest_email_live`
ignored the key, so from 2026-08-24 to 2026-12-05 the band heard about
the gig and was never told the drummer was away. It is drawn now between
the title and the urgency badge. **The test is the lesson**:
`test_the_digest_names_who_is_away` was `assert "Away:" in src`, and that
string was in the dead function, so a source-text assertion reported a
feature nobody had received -- the same inertness as a stale `?v=` or a
`typeof` guard that never resolves. It RENDERS now, and asserts a date
nobody is away on carries no `Away:` label at all, since an empty one on
every row would satisfy the first assertion for the wrong reason. The
corollary is worth keeping: **deleting dead code is a way to find this**,
because the assertion then has nothing left to hold onto, so a removal
that reddens an unrelated test is usually a discovery. Check which before
weakening the test -- weakening it pins the loss.

**The paragraph that tells a venue who we are contacting is built in two
shapes, and only one of them ran.** `email_dispatch.send_cancellation_emails`
answers the venue's one question about a cancelled night -- *is somebody
else going to play this, and who?* -- and the SEVERAL-artists shape raised
`NameError` from the day it was written: `_deadline_str` was assigned
inside the `len(names) == 1` arm and the `else` arm read it anyway. The
raise lands in the `except Exception as _wl_err` wrapping the whole block,
which logs a warning and leaves `waitlist_message` empty, and an empty one
then hits `if not waitlist_message:` and is replaced by the GENERIC
paragraph: *"An email blast will be sent to your Preferred Artists..."*.
So the failure is not a blank but **an accurate-sounding sentence saying
the opposite of the truth** -- a blast is not what happens to a gig with a
waitlist, since `_send_sequential_offer` works the queue one act at a
time, so the venue read that its night had gone out to everyone in radius
while three named acts were being offered it in order. The working shape
is the ONE-artist one, which is what anybody testing by hand reaches
first. Both shapes also named a flat **"24 hours"** whenever the clock
time could not be built, and `_offer_hours` directly above them is TIERED
by how soon the night is (0.5 inside 36 hours, 2 inside a week, 24 beyond)
-- wrong in two tiers of three, and wrong in the direction that costs the
gig: a date cancelled the day before gives the act THIRTY MINUTES.
`gig_hold._window_label` is the one speller and says *"less than an hour"*
rather than *"0 hours"*. Four traps in testing it.
`tests/test_the_waitlist_paragraph_tells_the_truth.py` renders the REAL
template and reads the VENUE's body, because the paragraph arrives as
`{{waitlist_message}}` and a variables-dict assertion passes even if the
template stops carrying the row; **two** waitlisted artists needs its own
case, since an off-by-one like `len(names) <= 2` leaves a three-act test
green; the no-waitlist gig must assert the generic paragraph is CORRECT,
or a fix that merely deleted the fallback passes everything else; and the
distant night must still say "24 hours", or the fix could hardcode *"less
than an hour"*. Suppressing the clock time to reach the fallback means
breaking **`zoneinfo.ZoneInfo`**, not `email_dispatch._text` -- that name
is a function-local `from sqlalchemy import text as _text`, so a
module-level setattr is invisible and both duration tests silently
exercise the clock-time arm instead.

**The ask cooldown is ONE number, and five sentences wrote it out by
hand.** `venue_lineup.NUDGE_COOLDOWN_HOURS = 48` is the gate, and the
server has interpolated it into its own refusals since they were
written -- so the constant was always free to move, and moving it would
have changed what the gate DID and not one word of what the venue was
told it did. The literal "48 hours" sat in `gf-lineup-row.js`'s
`TEXT.askedTitle` / `askRowAsked` / `askTheseNote`, in `gig-modal.js`'s
ask report, and in `venue.create-gigs.js`'s multi-date dialog -- whose
note repeats `askTheseNote`'s tail word for word, which is how a fourth
file came to hold the number. A sixth site, the modal's per-row Ask
handler, was the only one reading the live `cooldown_hours` off the POST,
and did it by writing the sentence out a FIFTH time.
`COOLDOWN_HOURS` + **`cooldownText`** are the one JS copy,
**`venue_lineup.cooldown_label`** is the Python twin, and
`tests/js/the_ask_cooldown_is_one_number.js` compares the constants and
then the two spellers value by value. The three `TEXT` keys are
**derived** from `askSkipTail` / `askedTitleText` / `askRowAskedText` at
the default rather than written out; they stay because the four render
sites read them when they have no live number, and a stale row module
beside a fresh consumer has no function to call (`_esc(undefined)` puts
the word "undefined" into a title attribute). Deliberately **not a field
on every feed**: this is one platform number, not a venue's or a gig's,
and the four surfaces naming it draw from four different feeds -- four
payload additions and four `typeof` guards is four chances for a surface
to be forgotten and fall back silently, the inert-fix shape. And
deliberately **not `offerWindowText`**, which answers 48 with *"2
days"*: that spells the OFFER window, picked from a list named in days
and weeks, while this is a short fixed gap the owner named in hours
(*"48 hours is default time"*) and all four sentences read *"in the last
N hours"* -- so the test pins `cooldownText(48) === '48 hours'` AND
`offerWindowText(48) === '2 days'`, because unifying the two spellers is
the tidy-looking change that would silently re-word three sentences.
Two traps. **`Math.round` is not Python's `round`** -- Python rounds a
half to EVEN, so 60 hours (2.5 days) read *"2 days"* on the server and
*"3 days"* in the browser until `_round_half_up`; any JS/Python speller
pair compared value by value will find this. And **an unusable number
reads as the default, never as nothing**: these sentences are the
explanation beside a greyed-out name, and an empty one leaves the venue
wondering where the act went, which is the complaint the chase list
exists to answer. The source sweep that catches the literal coming back
strips block comments first (all four files discuss the "48-hour
cooldown" in prose on purpose, and the hyphen is why a `48\s*hour`
pattern finds it in only two of them) and carries a PRESENCE half --
four absence assertions are vacuous if the search itself breaks.

**The pages you land on from an email are the only GigsFill screens
seen before signing in, and three were still light.** Eight route modules
serve them and each had its own hand-rolled shell, so when the platform
went dark five got darkened by hand and `gig_reminders` (the availability
answer page), `unsubscribe` and `availability` did not — the last still
serving `gigsfill-logo_light.png`, the variant drawn FOR a light
background. **`services/splash_page` is the one shell**: `page()`,
`html()`, `button()`, `ghost()`, and the palette taken from
`app/static/css/gigsfill.css` rather than invented (`#0f1419` body to
match the five already-dark ones, `#151b28` card which is exactly
`--card`). The two answers keep the documented pair — `#10b981` with
BLACK, `#ef4444` with WHITE — and now share one geometry, because a
difference in SIZE between them reads as one being the real answer; they
sit in a `flex-wrap` row so they wrap on a phone instead of one hanging
off the edge, at `min-height:48px` with `box-sizing:border-box` (without
it the padding adds to the declared height). **An email body is NOT a
splash page**: every `<table role="presentation">` block in `routes/` and
`main.py` is mail, read in mail clients, light on purpose — and the first
version of `tests/test_every_landing_page_is_dark.py` got this wrong,
because an email in this tree DOES open a styled `<body style="…#f8f9fa…">`
before its table. The discriminator is the TABLE, not the body. Two more
traps that file hit, both this repo's standing ones: the light-logo sweep
matched the comment EXPLAINING the fix until it stripped `#` comments,
and a `<body style=…>` regex that only matched plain double quotes let a
re-introduced light card through a mutation — it takes single-quoted and
backslash-escaped forms now, since both occur inside Python string
literals. There is no browser in the suite, so nothing there measures
rendering; the look was confirmed by screenshotting against the Playwright
Chromium at `/root/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome`.

**A signature page says WHOSE signature it is, and one template served
both.** `contracts._generate_signature_page_pdf` was written for the
venue countersignature and every word on it was the venue's — the
header, the four lines of legal language, the party line, the signature
label, the "Countersigned:" timestamp. The download path appends **two**
of these, one per signature, and handed the artist's name to the venue's
page: so a fully-executed contract carried two pages a reader could not
tell apart, with the artist's own signature under *"Venue Signature:"*
beneath a line reading *"Venue: <the venue>"* (reported off a real
download of contract 130, 2026-12-06). **`party="artist"` / `"venue"`**
picks the wording; the default stays `"venue"` because two of the three
callers mean the countersignature and say nothing. Three faults the
single template had been hiding. The second signature block rendered
`artist_name`, which on the download path is the ACT's **billing name**
— so a band name appeared in a cursive font under *"Artist Signature:"*
as though somebody had signed it, on both pages; it is
**`counterparty_sig`**, the other side's real signature name, which
`_stamp_venue_signature_on_pdf` had always passed, so the two paths
already disagreed about what that block meant. The green **FULLY
EXECUTED** stamp was unconditional, so an artist's page generated before
the venue countersigned asserted an executed contract — the one thing on
that page that reads as a legal claim rather than a record of who
clicked what; `fully_executed=False` stamps the waiting state, and the
font size steps down **by label length** so a reworded stamp cannot
overflow its 290pt box. And the details box was a fixed 130pt: not
actually overflowing (a mutation putting 130 back failed nothing, and
that is the honest record), but two rows from the edge with the border
drawn BEFORE the rows, so the first row to fall outside it would do so
silently — it is counted from the same row list it draws now. **The bug
was in the CALL SITE, not the helper**, so
`tests/test_each_signature_page_names_its_own_party.py` reads the three
calls out of the AST as well as rendering the pages: deleting
`party="artist"` from the download path survived every behavioral test
in that file, because they all pass `party` themselves. The pages are
**read back** through the `Tj` operators rather than grepped — the
content is a raw PDF stream built by concatenation, where a source-text
assertion passes against a page that never renders.

**A preserved audit row still occupies the unique index, and retiring it
is keyed on TYPE not status.** `idx_transactions_gig_artist` is
`UNIQUE(gig_id, artist_id) WHERE status NOT IN ('cancelled',
'payment_cancelled')`, and the 2026-08-21 policy keeps a cancelled
booking's `status='free_trial'` row so support can prove the booking
existed. `free_trial` is not in that exclusion list, so the retired row
went on holding the slot: re-book the same act on the same night and the
new booking's audit INSERT hit the constraint, was swallowed by its own
`try` into `[FREE_TRIAL] could not record audit row`, and **the live
booking ended with no financial record at all** (gig 790, 2026-12-06 —
the surviving row was stamped *"| Booking cancelled"* and dated the
FIRST countersign). `gig_cleanup._retire_free_trial_row` closes it out as
**`payment_cancelled`**, not `cancelled`: both leave the index, but
`payment_cancelled` is the status this tree already uses for a money row
kept as a record (`stripe_connect` writes one *"for audit (no charge was
ever scheduled)"*) and is already counted by the admin tally's cancelled
bucket, `analytics.cancelled_payments` and `stripe_connect`'s
settled-or-closed list — `cancelled` appears in none of them, so the row
would show in no column anywhere. **`transaction_type` is never
touched**, because `billing_mode.TXN_TYPES_SELF_PAID` and
`recorded_payer` identify a trial night by TYPE; the one reader keyed on
`status='free_trial'` is `admin.py`'s trial-cutover scan, which SHOULD
skip a cancelled booking. The trap that cost a second pass: the DELETE
beside it read `status != 'free_trial'`, which spared retired rows only
while they kept that status — so retiring them put them straight in its
path and **the second cancel on a night erased the first booking's
record**, three bookings leaving one row. It is
`COALESCE(transaction_type,'') != 'free_trial'` now, which never changes;
a `self_pay_fee` row is still removed, deliberately, since a cancelled
booking must not accrue a platform fee. The note carries a timestamp,
because *"Gig cancelled"* with no date records that something happened
rather than being an audit trail. **Schema divergence worth knowing**:
production's `idx_transactions_gig_artist` is created by NO code in this
repo — `db.py` makes `idx_transactions_gig_artist_unique` and then DROPs
it as a *"redundant duplicate"*, which it is not (a UNIQUE index is a
constraint, not a copy of the non-unique one beside it) — so a fresh
database has no such rule and the live one does.
`tests/test_a_cancelled_booking_frees_the_night.py` builds the real index
itself rather than passing vacuously, the same reason its sibling asserts
`PRAGMA foreign_keys` is on: the constraint IS the bug.

**A save refreshes the page, and the signal is a successful non-GET —
not a modal close.** 2026-12-07, the owner: *"whenever a modal closes, we
refresh the page. many times, after doing an action, the modal closes but
the calendar doesn't refresh or the activity center doesn't auto update
so it looks like nothing happened"*, narrowed to *"maybe only after user
saves or clicks submit"*. `app/static/js/gf-reload-after-save.js` wraps
`window.fetch` ONCE and schedules a debounced reload on a successful
write. The two obvious signals were tried first and neither works:
`gf-modals` keeps `_stack` private and its own comment counts ~15 inline
modals outside it (`#gigModal`, where most of these actions happen), and
wrapping `api*Safe` reaches a minority of traffic — `gig-modal.js` and
`hold-mgmt.js` use raw `fetch` for ALL 24 of their writes,
`venue.create-gigs.js` for 57 of 64. Per-handler wiring is ~90 call
sites, where the ones missed are the ones nobody tested. **Two rules it
must never break.** A FAILED write does not refresh — `res.ok` is
required — because the error the handler just wrote is the only
explanation the person gets, and wiping it is the dead-button failure
this tree has shipped twice. And a write whose RESPONSE the screen
renders does not refresh: `/lineup/finalize` and `/lineup/ask-dates`
return a report naming the nights that were SKIPPED, so a blanket
refresh would destroy the one summary the venue needs — they are on the
SKIP list and confirm in place, calling **`window.gfReloadNow()`** from
their Close button. The rest of SKIP is not guesswork: every entry came
from an hour of real production traffic doing something other than
saving — analytics (112 calls/hour), the Payments tab's `setup-intent`
on page load, and the notification read/dismiss endpoints, where a
refresh would throw away the list position the person is reading from.
The wrapper returns the ORIGINAL promise and reads only `res.ok`, so it
never consumes a body, and its `.then` carries its own `.catch` so a
rejected request cannot surface as an unhandled rejection from this
branch. It must load BEFORE `api-globals.js` — a script that captured
`window.fetch` first would bypass it — which
`tests/js/a_save_refreshes_the_page.js` pins by document order.
**The Finalize report is a DIALOG now** for the same reason the reload
exists: it was a bordered box at the top of `#lineupBody`, correct and
unseen (*"nothing happened, the modal closed and the gig bubbles changed
color"*). Not auto-closing after three seconds, which the owner also
offered — that races the reader, and the skipped list is the half that
cannot be missed.
**And a dialog on screen DEFERS it rather than cancelling it** (2026-12-24,
the owner: *"after booking, a popup shows but instantly goes away because
page refreshes ... so these alerts don't get buried and refresh instantly
so user can't read them or interact with them"*). The booking POST is a
real save and the page genuinely has to catch up, so the SKIP list is the
wrong instrument: a confirmation is a property of the HANDLER, not of the
URL — the same POST sometimes opens one and sometimes does not. So the
question is asked of the SCREEN when the reload would land, and if a
dialog is up the refresh WAITS for it (polled, because there is no one
close path: `gf-modals` keeps its own stack, `#gigModal`/`#modalOverlay`
toggle a class, ~15 inline modals do neither). **Which way it fails is the
whole of it**: a dialog wrongly read as OPEN kills the refresh site-wide
and silently, which is the original complaint restored, so an unreadable
DOM, a probe that throws and anything with no box all resolve toward
reloading. The test is nonzero width AND height, never `offsetParent`,
which is null for a `position: fixed` element however visible — and every
overlay here is fixed. `gfReloadNow` deliberately does NOT wait: it is
called FROM a dialog's own Close button, which `gf-modals` removes 160ms
later. Measured in headless chromium on both real pages rather than
reasoned about, because `.hidden` alone is declared in
`gigsfill-modern.css`, which NEITHER calendar page loads — each carries
its own `.modal-overlay.hidden { display: none }` in a page `<style>`,
and at rest all 15 overlays are 0x0 while either dialog shape measures
769px wide. jsdom cannot see any of that: it has no layout engine, so
every real `getBoundingClientRect()` is 0x0 and every case would pass for
the wrong reason — `a_save_refreshes_the_page.js` gives the rects and
tests the decision made ON them, and pins the CSS declaration separately.

**A re-booked night asks the venue to countersign again, and the guard's
own comment claimed that before it was true.**
`email_dispatch.send_contract_sign_email` keyed its idempotency on
`contract_sign_needed_{artist_id}` scoped to the gig — identical on a
re-book — while its comment said *"allows re-send after cancel+rebook"*.
Nothing on the cancel paths that KEEP the gig row cleared it (only
`delete_gig_completely` wipes `gig_email_log` wholesale), so cancelling a
booking and re-booking the same act left the venue never prompted and the
contract stuck at `artist_signed` with the artist waiting (gig 790,
2026-12-06: the first booking's row from 21:21 was still there at 22:33).
Somebody had already hit it on ONE of the four call sites and patched it
there — `routes/contracts.py`'s artist-uploads-signed-PDF branch DELETEs
this exact key first, commented *"Clear idempotency so venue gets notified
fresh"* — which left the other three broken and the shared guard still
wrong. **The key names the CONTRACT now** (`..._c{id}`), resolved inside
the sender, so no caller clears anything and a fifth call site cannot
reintroduce it: each booking mints a contract, so a double-click dedupes
and a re-book does not. `ORDER BY id DESC` is defensive, not load-bearing
— a cancel marks the row `cancelled` and `cleanup_gig_records` DELETEs
it, so only one ever exists per (gig, artist) and a mutation to ASC
survives. A pre-fix log row must not suppress the next booking for ever,
which is its own test.

**A member marked off is INFORMATION, not a veto — and for two months
the block sat on the wrong gesture.** The 2026-10-05 pass removed the
hard blackout gate from `_run_prebooking_checks`, `book_gig`, `book_slot`
and `respond_to_hold_offer` (*"a four-piece whose drummer is away is
still a trio"*) and left `everyone_off` as a hard block in three places.
The three were backwards: declaring availability — which commits nothing
and is reversible — **refused**, while booking, slot-booking and
accepting an offer, which create a real obligation, waved it through with
a warning. And `finalize`'s copy was worse than a refusal: `invite_to_slot`
goes through `finalize`, so the venue's **Offer Slot** button wrote the
pick, logged `picked ... (not sent)`, hit the skip, rolled the whole thing
back and 409'd — leaving the board unchanged and the journal recording a
pick that does not exist (gig 790, 2026-12-06; the act's one member had
marked the week off from his own profile, `member_days_off.artist_id = 0`,
which covers every band he plays in and so is invisible to a query scoped
to one `artist_id`). The owner ended all three at once: *"the entire thing
be a soft block, where the band is notified and loudly reminded ...
regardless, the band is notified and can make a decision ... uniform
across the entire site"*. **Nothing refuses on `everyone_off` now.** It
still picks the SEVERITY of the sentence, and it still suppresses the
venue's BULK ask — kept deliberately, because that is a mass send the
venue is told about by name rather than a gesture of the band's.
**`member_availability.members_off_notice` is the one sentence** and
`gfMembersOffNotice` in `gig-modal.js` is its twin, pinned value by value
by `tests/js/a_member_off_is_a_warning.js`; three surfaces say it (the
booking dialog, the offer email, the in-app offer row). Four things worth
keeping. The offer vars **fall toward SILENCE** on a lookup failure,
unlike the gates that fall open — an offer headed *"nobody in your
line-up is free"* because a lookup broke talks an act out of a night it
could have played. `members_off_any` is a **positive** flag, because this
renderer has no `{{^var}}` pass. The first-person switch (`is_self` →
*"you"*) lives in the **JS only**, because the offer email goes to every
member of the band where *"you"* would be wrong about all but one of
them — so the shared speller stays name-based. And the recheck sweep no
longer **withdraws**: `_withdraw_stale` DELETEd the band's own answer and
told them it had gone, which is the most destructive form of the same
mistake; `recheck_standing_availability`'s `withdrawn` key is now always
empty and kept so a test asserting that is asserting the rule. The venue
is still told nothing about **who** is away, which the deleted skip
reason was right about.

**A deadline in an email is a duration, and the duration is on the ROW.**
`venue_lineup.finalize` takes the offer window per SEND and writes it to
`gig_waitlist.offer_expires_at`, deliberately leaving
`gigs.hold_offer_window_hours` alone — that column is the cancellation
rotation's window, read in four places, where a week per act would mean
three weeks for three acts. So anything naming an offer's deadline reads
the row's own `offer_sent_at`/`offer_expires_at`: the reminder midpoint,
`gig_hold._window_label`, and the two vars the templates interpolate
(`offer_window_label`, `time_left_label`). The literal "24 hours" and
"12 hours" survived in **four** places for two days after the window
became venue-chosen — a template body, a template subject, an h1, and an
in-app notification — because a sentence is not a code path and nothing
fails when it lies. `tests/js/the_offer_window_is_one_list.js` now
compares `_window_label` against `gf-lineup-row.js`'s `offerWindowText` /
`remainingText` value by value, and
`tests/js/email_template_dropdown_completeness.js` fails if either offer
template names a fixed number of hours or days again. A stored timestamp
is naive UTC: parse it with `_utcMs` (`timezone-utils.js`), never
`new Date(str)`, which reads it as local and tells a Pacific act its
offer has eight hours MORE than it does.

**Whether an offer is a SERIES offer is a fact about the offer, not the
gig.** `_send_next_series_offer_for_type` stamps ONE token across every
eligible gig in a `recurring_group_id`; `venue_lineup.finalize` mints one
PER GIG. Both sweeps in `gig_hold` asked `bool(recurring_group_id)`, so a
line-up offer on one night of a weekly residency was reminded with the
series email (listing nights it was never offered), declined "the
series", and advanced into `_mark_series_exhausted_and_notify` — which
flips `hold_status='exhausted'` on **every gig in the group**, live
offers included. `_offer_is_series` is the discriminator: `finalized_at`
(the line-up marker) and the token's gig count.

**A venue's PICK is binding, and five things answer "which slots is this
act offered?"** `gig_waitlist.picked_slot_id` is written by
`venue_lineup.pick`, carried by `finalize`, and enforced by
`respond_to_hold_offer` — which REFUSES any other slot. So
`_list_matching_open_slots` (*which slots could this act play*) is the
wrong question for anything artist-facing, and
**`gig_hold.offered_slots(db, gig_id, artist_id, token=)` is the right
one**: the type filter narrowed to the pick, returning
`(slots, picked_slot_id, unavailable)`. It was enforced in the handler and
the email only, so the Pending Offers banner, the gig modal's Pending
Offer panel and `/hold/respond/{token}`'s picker each drew a Book button
on a slot the server refuses — and the refusal's own advice ("open the
link in your email again") landed back on the picker that offered both.
`picked_slot_id IS NULL` is the OTHER kind of `source='hold'` row, a
rotation hold ("you are next, choose a slot"), which must keep seeing
every slot it matches. Two traps when narrowing: `/hold/respond/{token}`
books in one shot on a bare GET when exactly one slot is bookable, so the
fast-book gate has to ask the PRE-narrowing question or a mail client's
link preview books the act; and the picker's copy ("pick the one you
want", "we'll move on to the next artist") is false for a hand-picked
offer, as is the empty state "no slots match your artist type" when the
truth is the one offered slot was filled.

**An offer that is out points at a slot row, and that row is rebuilt on
every save.** `update_gig` DELETEs every open slot and re-INSERTs it (the
renumber-by-`start_time` pass needs them rebuilt), so `picked_slot_id`
dangles unless something re-aims it by **slot_number**, the only stable
handle across a rebuild. `repoint_picks` does that for a pick and
`repoint_live_offers` for an offer already sent; they are separate because
the stranded case resolves differently. A pick whose number is gone is
DROPPED. A live offer's cannot be — `picked_slot_id IS NULL` on a
`source='hold'` row **means** the rotation hold, the kind that may take
any matching slot — so the offer is withdrawn through `revoke_offer`
instead, and only then is the pick cleared. All four editors in
`routes/gigs.py` need both snapshots plus `notify_offers_of_edit` after
the last commit; the two recurring ones were wired for the availability
notice and nothing else until 2026-11-27. An act holding an offer gets
the change by email with **its own Accept and Decline links**, never a
reaffirm — an offer is already a yes, a no and a deadline — and the
comparison is per act and per **slot**, carrying pay as well as the hours.
What no editor can see (another door books the picked slot, the venue
re-types it) is `gig_hold._sweep_stale_picked_slots`' job, first in the
10-minute pass, asking the question the acceptance handler asks so a new
write site cannot escape it. Note the direction the old failure ran:
`offered_slots` conflated *gone* with *filled*, so a night the venue
merely RE-TIMED was announced to the act as a set somebody else had
taken — an accurate-sounding sentence saying the opposite of the truth,
which is worse than silence. The three reasons and their sentences are
`_PICKED_SLOT_MESSAGES` and `gf-lineup-row.js`'s `gfOfferedSlot`, pinned
against each other.

**"Has not answered" and "answered no" are two states, and
`gig_artist_declines` is where the second one lives.** The table has
existed since the venue-fired reminder shipped — written by that email's
*"Can't play this one"* link through `gig_reminders.record_decline` /
`clear_decline` / `has_declined`, which are the ONLY writers — and the
three automatic blasts, the digest, the batch blast and the reminder
cooldown have all respected it for months. What it lacked until 2026-12-02
was an artist-facing door (`POST|DELETE /api/gigs/{id}/unavailable`) and
any venue-facing READER: `awaiting_reply` showed a declined act as "no
reply yet" with a live Ask beside it, so the venue's own screen was the
last place treating a no as a silence. It now carries `said_no`, sets
`can_nudge` false, and LISTS the act rather than dropping it — a chase
list that silently shrinks makes a venue wonder where somebody went.
THREE states, and the middle one is the point: pressing the lit button
returns to silence, never to the opposite answer. The two id sets are read
independently, never one derived from the other, so a half-applied write
shows as neither lit rather than as the opposite answer; the server keeps
them exclusive by withdrawing any availability row FIRST, through
`withdraw_availability` so a venue that had picked the act is told. Four
states refuse with the control that would work instead: booked on the
night, holding a live offer, cancelled, or past on the VENUE's clock.
Clearing is ungated beyond access — un-saying it is always safe.
**FILLED means pressable, HOLLOW means "this is what is true"** -- on the
bulk list the status badges are hollow and the two answer BUTTONS are
solid, and that distinction is load-bearing: they were briefly given the
buttons' geometry and then their fills, and the owner's report is the
consequence (*"the notification on the left 'You Said You Can't Play'
looks exactly like the 'Can't Play', so user will think they are all
buttons to push"*). A badge that matches its button is a button to the
eye. The badge tints and geometry are `my-venues-redesign.js`'s
`statusBadge` pair (the "Preferred" and "Denied" bubbles), so its green is
`#22c55e` and NOT the buttons' `#10b981` -- deliberately different, and
the shape and weight differ too, which is what a colour-blind reader has
to go on. Pin the RULE (no badge carries a solid fill; the buttons do),
not the literals.

**The two answers an artist gives are `#10b981` and `#ef4444`, solid, on
both surfaces.** **The fill decides the text**: black
(`#000000`) on the green and white on the red, which is the calendar's
own pair copied -- `.calendar .gig.open` sets black on this same green
and `.calendar .gig.booked` sets none at all, because black on a dark red
is unreadable and light text on this green is washed out. Named
`ON_GREEN` / `ON_RED` beside the fills so the two cannot be changed
apart, and the test reads the RENDERED badge: that declaration is built
from the constants, so a source search for the hex finds only their
names. That green IS "like other pages" — `.gig.open` on all
three calendars and the artist page's CONNECTED pill — and the red is
`.gig.booked`'s; copied, never picked again, with a test asserting the
page still holds the value. **Solid for an ANSWER, tinted for a fact
about the night**: a "Booked — <act>" badge stays tinted so a venue's
booking does not shout as loudly as the act's own decision. The badge and
the button it becomes share one declaration (`TONES.yes` / `TONES.no`),
because two shades that nearly match read as a rendering fault. The gig
modal's footer uses `_gig-btn-green` / `_gig-btn-red` from
`gig-modal.css`, NOT inline (its own test forbids a footer button that
paints itself) and NOT `_gig-btn-danger`, which is the tinted red of a
destructive action — saying you cannot play is the other half of an
answer, not a cancellation. Bump `gig-modal.css?v=` on both pages.

**On the bulk list, `r.cls` is not "what this act answered".** Every
status there is a button-shaped badge (2026-12-03, the owner: *"put these
in a button looking button, colored, so the user can easily see what the
status is of each"*) and `badges` is kept separate from `action`, which
holds only real buttons — a dead "Booked" chip used to sit in the action
slot above the live one, duplicating the named badge below. Each badge
spells its state in words: the owner is colour-blind, so colour is the
second cue. "Nothing said" gets no badge, because a label on every
untouched night in a year of them is noise. **And ask the SETS, not the
class**: `marked = r.cls === 'available-mine'` stopped meaning "this act
said yes" the moment a booked night came to outrank the act's own answer,
so on a filled row the class is `booked-other` and the yes was invisible
— the badge the act pressed for vanished. `isUnavailable` always read its
set directly, and that asymmetry is what hid it; there is an
`isAvailable(gid)` now and both halves ask the sets.

**Only the answer NOT given is on screen** (2026-12-02, revised the same
day): both buttons on a blank slate, one after either answer. The owner
collapsed the two labels — *"Un-Available and 'Can't Play' are the same
thing"* — which RETIRED `Mark as Un-Available`, his own 2026-11-21 label
with `tests/test_gig_modal_buttons.py` written to pin it; an owner
decision reversing an owner decision, repointed rather than worked around.
Three availability controls were what pushed the footer past its width.
That makes declaring availability the ONLY way to turn a no into a yes, so
`join_waitlist` calls `clear_decline` unconditionally — wrapped, since the
availability row commits first and a raise would lose the answer just
given. Two traps the harness caught and reading did not: the decline
button was gated on `typeof window._abgSetUnavailable`, a global from
another file, and on an ANSWERED night that is the footer's only control,
so a stale script was a dead end (the write lives in `gig-modal.js` as
`gfSetUnavailable` now); and its id `gmCantPlayBtn` was already the
REAFFIRM arm's *"No, Can't play now"* (it is `gmCantPlayDateBtn`). One
speller, `window.gfCantPlayTitle`, read by both surfaces with no local
fallback, and no `lit` variant — unreachable once the chosen answer is
never drawn. There is no longer a way back to "said nothing" from the UI;
both DELETE doors still do it.

**An export at the bottom of an async IIFE runs after every `await` above
it.** `artist.book-gigs.js` is one such module, and `Object.defineProperty
(window, '_abgAllGigs', …)` sat ~300 lines below `await loadGigs()` with
the rest of the exports — so the first paint's
`_abgSyncAvailBulkBtn()` read it as `undefined`, found no venue behind the
"Mark Available Dates" button and hid it, and the property was defined a
moment later, so the 60-second poll or any interaction revealed it. That
is the whole of *"sometimes shows up and sometimes doesn't; when I refresh
it goes away"* (2026-12-02). `window._abgGigClass` was one line further
down and is worse than a missing button: `artist-availability-bulk.js`
falls back to `cls = 'open'` when it cannot reach that function, so a bulk
list opened in that window offers "I'm Available" on every row, booked and
blocked alike. The three exports the other modules read are published
BEFORE the first `await` now; they are `get:` accessors over `let`
bindings, so hoisting cannot capture an empty array. A test for this has
to measure a POSITION — both orderings contain the same lines, so every
"is it exported?" check passes against the bug — and must anchor on a
string that occurs ONCE: `await loadGigs();` appears eleven times in that
file, ten of them inside functions.

**A night somebody else filled outranks this act's own answer about it.**
`getGigClass`'s `available-mine` branch claimed to run *"after the
booked/pending states"*; that was true of `pending_contract` and
`pending_venue_approval`, which branch higher up, and false of a plain
booked night, whose branch is BELOW it — so answering a night turned it
teal and hid that it was gone (2026-12-02). Worst direction for this
screen: the act reads its own answer as the state of the night and stops
looking for work that evening. `_nightTakenByOthers` asks `gig.slots` and
`gigs.artist_id`, never `gigs.status` (which stays `open` while every slot
sits in `pending_venue_approval`) and **never `total_slots_count` /
`booked_slots_count`, which `GET /gigs` does not select** — they are on
`/api/artists/{id}/booked-gigs`. The first version read those two, so
`total > 0` was false for every real gig and nothing was ever taken; the
test passed because its fixture invented them. `getGigClass`'s
`status === 'booked'` branch reads them too and is harmless when absent
(it returns `'booked'` either way), which is how they looked legitimate.
A fixture richer than the feed tests a different program. The legacy
fallback is still needed: `gigs.artist_id` holds the act on a single-slot
gig that may have no `gig_slots` rows, and is NULL on every slot-booked
one. The viewer's own slot must be excluded explicitly — `isMyGig` above
reads `myGigs`, a SEPARATE fetch, and a paint between the two feeds
landing would otherwise call the act's own booked night somebody
else's. FULLY taken, not partly
— a two-slot night with one act on it still needs filling. The answer is
outranked, not lost: the bulk list's row keeps it, and keeps the way to
withdraw it.

**A slot with an offer out is `status='open'`, and that made it offerable
to everybody.** Accepting is what books a slot, so the row stays open
while the offer is live — which is why `_list_open_hold_slots` reads it
as free, and why **`pick`'s clash check could not see it either**: that
check filters `source = 'availability'` and `finalize` flips a sent row
to `source = 'hold'`. Pick A, finalize, pick B on the same slot,
finalize, and two acts hold live offers for one slot; the first to accept
books it and the second meets `offered_slots`' *"already filled"* about a
slot the venue promised twice (2026-12-02). The 2026-11-24
`source='availability'` blindness, this time somewhere it could MIS-SEND.
**`venue_lineup.promised_slot_ids` is the one answer** and is derived from
`offers_for_gig` — the single place `state == 'out'` is worked out — not
from a sixth copy of the four liveness conditions. It falls OPEN on a read
failure, loudly: `pick` asks again at click time, and emptying every row's
offerable list at once renders as *"nothing fits this act"* on the whole
panel. A rotation hold (`picked_slot_id IS NULL`) promises no particular
slot and reserves nothing here; that night is held shut by `hold_status`.
Consulted in four places: `pick`, `_why_not_sendable` (its own sentence —
*"no longer matches that slot"* would be a false explanation of a true
refusal), and `_offerable_slots`, which narrows `matching_slots` in
`roster_for_gig` and `awaiting_reply`. **Narrow `matching_slots` and
NOTHING else**: `askState`'s own comment is the rule — *"canOffer is
separate from kind on purpose: Offer Slot is offered whether or not Ask
is"* — so `canOffer` reads the narrowed list and `matches_a_slot` /
`can_nudge` read the unnarrowed one. Narrow those too and the row reads
*"Does not fit this night"*: no Ask, no Offer Slot and a false reason,
when asking an act whether it is free is honest however the night is
promised (a decline is exactly when the venue needs the answer). The empty
list now has two opposite meanings, hence `blocked_by_offer` and
`gf-lineup-row`'s `promisedLabel` / `promisedTitle` / `promisedNote` —
*"No matching slot"* about a night the act fits perfectly sends the venue
hunting a fault in the act's profile. `pick` resolves the slot ITSELF when
exactly one matches, off the unnarrowed `_open_slots_matching`, so the
gate has to be in `pick` and not only in the feeds. The Ask email
(`venue_availability_nudge`) says it is **not an offer**, that nothing is
held, that several acts may be in the running, and that the OFFER email is
the answerable one; it deliberately does not narrow its slot table, since
it describes the shape of the evening rather than offering any of it.

**The artist calendar's reds and blues answer a different question from
the venue's, and syncing them cost the only distinction it has.** Made red
to match the venue on 2026-12-01 and reverted on 2026-12-02 on the
owner's own reasoning: *"Now I know why we had Blue as this artist's
booked gigs, so they stand out from Red that show booked gigs with OTHER
artists booked."* On the VENUE calendar every booked night is the venue's
own, so one red means *filled*. On the ARTIST calendar the bubble's text
is an icon, a time and a venue name — it never says who is playing — so
`booked-mine` versus `booked-other` is carried by colour alone.
`booked-mine` is `#00d9ff → #00a8cc`, black text, `#a5f3fc` edge (the
values from before the sync, not new ones); an offer out to this act is
`#3b82f6 → #2563eb` blinking, edge `#93c5fd` — blue as asked and
deliberately NOT the booked blue, because **a still screenshot cannot see
an animation** and two states differing only by blinking are two a report
cannot tell apart. Three sites, far apart, and a colour change forgets the
last two: the stylesheet in `artist-book-gigs.html`, the `--gig-edge` map
a hundred lines below it, and the day-list accent chain in
`artist.book-gigs.js`. `public-gigs.html`'s `.gig.partial` shares the cyan
on purpose — neither class exists on the other's page.

**A held night is not locked for everybody, and the discriminator is the
booking MODE.** `getGigClass`'s first branch returned `'started'` —
grey-black, struck through — for any gig with `hold_status` set, and that
paint means *"there is nothing you can do here"*. True of a CANCELLATION
rotation: `book_gig` and `book_slot` both 403 a held gig, so green there
would be a Book button that cannot work. False of a line-up offer at a
`venue_books` venue, where nobody books anything — the only gesture is
"I'm Available", `declare_availability` takes it whatever the hold state
is, and a fallback for a decline is what the venue wants. So `venue_books`
decides (it is on the `/gigs` payload already, for the bulk availability
list), and the OFFEREE alone keeps the locked base, with the blue blink
over it. The same mode split was missing from the gig modal's
`other_booked` / `other_pending_approval` arm: a booked night offered
*"Join Waitlist — Get notified if this slot opens up"*, a row only the
hold rotation reads and mail nothing sends. It is the one arm of six whose
control is not a Book button, which is why the 2026-11-21 sweep missed it.
`_availabilityBtn` also early-returned on a night with no open slot, so
the honest replacement was suppressed too and the footer rendered empty —
although `join_waitlist`'s own `venue_books` branch says *"availability is
the point here, so the booked/open distinction does not apply"*. The bulk
list (`artist-availability-bulk.js`) is the SECOND surface offering this
gesture and had the same dead chip; its button is gated on a positive list
(`booked`, `booked-other`, `pending-contract`) rather than on "not open",
so a new class arriving there gets the chip and not a button that may 409.
Both surfaces' tooltips come from **`window.gfAvailabilityTitle(full,
multi)`** in `gig-modal.js`, which owns the gesture; neither keeps a local
spelling, not even as a fallback — a second wording that appears only
when a script is missing is the drift the shared one exists to stop.

**A BOOKED night is the state after that, and three feeds go quiet at
once.** The Gig Line-Up board (`get_venue_availability` ->
`venue-lineup.js:_gigCard`) drew the plain undecided grey card for a fully
booked date and its counts line read *"Nobody available yet · nobody on
your list to ask · 0 open slots"* about a night with an act on stage:
`available` filters `source='availability'` and a booked act's row is
`source='hold'`, `offers_for_gig` reports an accepted offer as `accepted`
rather than `out`, and `open_slots` is 0. `gig.booked` is the fourth feed
(2026-12-02), from **`gig_artists.slots_on`**, so the bubble names the act
the calendar and the booking email name. The red is
`.calendar .gig.booked`'s own pair (`239,68,68` / `#fca5a5`) and booked
outranks picked and offered the way the calendar resolves its classes.
**The state test needs BOTH halves** — `booked.length && !open_slots`:
`open_slots` alone is 0 on a legacy single-slot gig that is wide open, and
`booked` alone is non-empty on a part-booked night that still needs
filling, where reddening says *finished* about work that remains. NOT
`gigs.status === 'booked'`, which the calendar uses: it stays `open` while
every slot sits in `pending_venue_approval`, and a second definition of
the same question drifts — so it is deliberately absent from the payload.
A single-slot gig keeps its act on `gigs.artist_id` and may have **no
`gig_slots` rows at all**, so `slots_on` correctly answers nobody; without
the fallback the card reddens an empty-looking night and names no act,
which reads as a rendering failure rather than a data one. Two sentences
had to stop giving advice about a date nothing can be added to (the counts
line, and the disclosure label's *"Add artists"*), and making the label
true needed `_bookedBlock` — `_offersBlock` only covers a night booked
THROUGH the line-up, since an artist who booked directly leaves no offer
row. `gf-lineup-row.js`'s `BOOKED_SLOT_NOTES` is the one JS copy of
`gig_artists._STATUS_NOTE`, and `tests/js/a_booked_night_is_red.js`
compares them key for key.

**An Activity Center row says whose SIDE it is written for, and that is
not the same question as its context ids.** In-app copy is second person,
so a row reads correctly to exactly one audience — and `notifications` is
keyed on `user_id`, while one account can own a venue AND an act (every
demo does), so both pages showed both sides' rows. The act's withdrawn-
offer line, read on the venue's page: *"The date is no longer held for
you. You are still on their list"* — correct, and about the wrong party,
because "you" and "their" swap places (2026-11-28). A row carries
`venue_id` AND `artist_id` whenever it is about a booking, so **neither
id says who it was written for**; `entity_type`/`entity_id` do.
`activity-center.js` has filtered on them since 2026-11-17, when the same
bug was found and fixed for ONE feature (`preferred_artists`, via its own
raw INSERTs) — the shared `create_notification` took no such argument, so
all 39 other rows were unstamped, and an unstamped row is deliberately
**not** filtered. Prefer `notify_artist_team` / `notify_venue_team`, which
stamp their own side once for ~34 call sites between them. A typo'd
audience is worse than none — it reads as *neither* page. **`admin`** is
never filtered (an operator alert, carrying no `entity_id`; `_wrongSide`
lets an id-less row through).

**There is no row for both sides.** `notify_gig_booked` and
`notify_gig_cancelled` used to MERGE their two rows for a human who owns
the venue and the act — one sentence, `entity_type='both'` on one branch
and `'artist'` on the other — so that one action did not read as two
events. A merged row cannot survive the filter, because it can only carry
ONE side's second person: stamped `'artist'` it put the venue's sentence
on the act's page and dropped the booking from the venue's, and `'both'`
put it on the artist page of anyone managing this venue and some
unrelated act. Worse, the merged *cancellation* read *"{artist} cancelled
gig at {venue}"* whichever side had cancelled, so a venue cancelling its
own gig was told its act had walked away. Both now write one framed row
per side (2026-11-30); each page filters before it renders **and** before
it counts unread (`activity-center.js` sets `this.notifications` only
after `_wrongSide`), so nobody sees the event twice. `'both'` is still
passed by the renderer, for rows already in a database, and written by
nothing.

**`create_notification` is not the only door.** 17 rows were hand-rolled
`INSERT INTO notifications` with no `entity_type` COLUMN — ten payment
rows in `stripe_connect.py`, the contract-status pairs and three artist
rows in `contracts.py`, preferred approve/deny in `venues.py` — and an
unstamped row is deliberately not filtered, so all of them showed on both
pages. `contracts.py`'s pair also suppressed the artist row for anyone on
the venue, which handed the owner *"Awaiting their signed contract"* in
place of *"Download, sign, and upload within 24 hours"*.
`routes/notifications.py` held a SECOND `create_notification` — same
name, no audience parameter, called by nothing including its own file —
removed with them.

**A suppressed side is the same bug as a merged row, and there were
three more.** `preferred_artists.py`'s approve / deny / revoke each
dropped the VENUE's row when the venue's owner and the act's owner are
the same person. That was right while this Activity Center told the two
sides apart by `notification_type`; with the side filter the artist's
row no longer reaches the venue page at all, so dropping the venue's
loses the event there — which is the complaint *"Venue activity center
I don't see any of the approved/revoked notices"* restored. One framed
row per side, always; let the filter hide. Those venue rows were also
addressed to `venues.user_id`, so a manager approving an artist left
the OWNER holding *"You approved …"* for something they had not done
and the manager who did it with nothing. **The shape for anything a
venue user DOES**: the receipt to `user.id` through
`create_notification`, then `notify_venue_team(...,
exclude_user_id=user.id)` with the same news in the third person. The
five money routes in `stripe_connect.py` had the two-row shape aimed at
`venues.user_id` on both halves, and were re-addressed the same day;
`tests/test_the_receipt_reaches_the_actor.py` runs all five as a
MANAGER, which is the only configuration the fault is visible in — an
owner pressing the button is the case that passes either way, and is
the case the sibling test happened to exercise. `reinstate_gig_payment`
had no second person in its receipt at all, so the split did nothing
there. The act's side needs no such split — a sentence about
what the venue did reads correctly to every member — so it is one
`notify_artist_team` call. A money-path call is WRAPPED: the money has
moved by that line, and a notification that raises rolls the recorded
payment change back while the Stripe side stands.

One live bug came out of that pass and is worth knowing as a class: a
cleanup DELETE scoped `WHERE user_id = ...` is scoped to one person on
one side. `preferred_artists.py`'s cleared the pending
`preferred_request` row for the act's owner only — while the VENUE
team's copy carries the same `notification_type` and
`activity-center.js` draws APPROVE and DENY on it, so every venue user
kept a live pair of buttons for a decision already made. Scope such a
DELETE to the thing decided (the artist/venue pair), not to a user.

**The ACT is a team on every door too, and the sweep for it is per
CALL SITE.** The 11-24 venue sweep produced `notify_venue_team` and a
per-FUNCTION test; the artist side got the same pass on 2026-11-30 and
needed a finer one. Ten sites, in four shapes, each hiding from a
different kind of checking. (1) **The email fans out and the in-app row
does not** — `preferred_artists.ban_artist`, whose email comment says it
fans out ten lines above a row that did not, and
`waitlist._send_sequential_offer`. The Wolfe Canyon finding inverted, so
confirming "the notice went out" confirms nothing. (2) **The venue half
fans out and the artist half does not**, twenty lines apart —
`gigs.delete_gig_with_slots`, which is the button the venue UI's Cancel
Gig calls, and `scheduler.process_review_requests`, whose venue half was
fixed on 11-24. (3) **Neither side does** —
`entity_delete._notify_cancelled_gigs_for_venue`, `gigs.delete_gig`'s
waitlist-offer row, `waitlist._blast_waitlist_and_nearby`'s two emails,
and `venues.resolve_preferred_request`, a SECOND door into preferred
approve/deny that the same morning's pass missed because it was scoped to
`preferred_artists.py`. (4) **A fan-out that asks the wrong person's
permission**: `send_notification_email` passes `user_id` to
`user_has_email_enabled(user_id, type)`, so the id decides whether the
mail is sent at all, and `_send_sequential_offer` varied the address while
fixing the owner's id — an owner who had switched waitlist offers off
silenced them for bandmates who had not. Addresses and ids now come
paired out of `waitlist._artist_addresses`.

Three of the ten sit in functions that fan out elsewhere, so function
granularity reports them as fine — the same correction
`tests/test_modal_backdrop.py` made on 11-25, when one `closeAllModals`
anywhere in a file passed every handler in it.
`tests/test_the_act_is_a_team_everywhere.py` asks the AST instead: for
each call site, is the recipient a loop variable, and is the thing looped
a fan-out, resolving names **only inside the enclosing function** —
module-wide resolution let `booked_slots`, assigned in seven functions of
`routes/gigs.py`, borrow a fan-out from an unrelated one, and the first
draft passed the Cancel Gig button because of it. There is no receipt on
the artist side (nobody on the act presses the venue's buttons), so a
single-recipient artist row is always wrong; a single-recipient VENUE row
is allowed only as `user.id` with `exclude_user_id=user.id` in the same
function. **One venue-side bug came out of it**: `entity_delete`'s
`create_notification` sat INSIDE `for _vp in _venue_people` while naming
`gig["venue_user_id"]`, so a two-person venue got the owner's row twice
and the manager none. A duplicate row is what a fan-out looks like when
the thing inside it is really a receipt.

**An aliased import is invisible to a sweep that reads the helper's
name.** Eleven `create_notification` call sites import it `as _cn` /
`_cnw` / `_cnd` — eight in `payout_scheduler`, the chargeback
webhook's pair, the affiliate cleanup — and ten of them said nothing
about whose side they were. The sweep in
`test_every_notification_knows_its_side.py` matched the literal string
`create_notification(`, so the audience column was added everywhere the
sweep could see and nowhere it could not: nine unstamped money-path
rows (every payout, every charge failure, the suspension warning, the
ACH settlement, the chargeback), each shown on BOTH pages, reported as
full coverage. `_calls()` now folds every `import ... as` alias in each
file into the scan. Eight became `notify_artist_team` /
`notify_venue_team` calls, which also deleted eight hand-rolled
`get_all_entity_users` loops; the admin alert keeps the raw door with
`entity_type="admin"`, and `affiliate_link_removed` is deliberately
UNSTAMPED — an affiliate is neither side of a booking, `_wrongSide`
passes an unstamped row, and a fourth value the renderer does not know
would hide it from both pages. It is named in `NO_SIDE` so the
exemption is a decision rather than a gap.

`tests/test_every_notification_knows_its_side.py` fails if any call site
omits the declaration, if any raw INSERT omits the column, if a sender
writes `'both'` again, or if either contract closure skips a side; the
wording itself still needs a person. It strips comments and docstrings
via `ast` before scanning, because `notification_service`'s own module
docstring quotes the SQL it replaced.

**An in-app line about one act must name the act, because one user owns
several.** `create_notification` takes `artist_id` as a column and
`gig_hold._create_artist_notification` took it only as the fan-out key,
so every hold-offer line read *"Offer from <venue> — <date>"* with no act
named — and `/api/notifications`, which joins `artists.name` off that
column, had nothing to hyperlink either. The owner of three acts could
not tell which one had been offered the night (2026-11-28). Three
consequences worth knowing: the **title** is rendered escaped with no
substitution, so a name has to be IN it, not merely available; the
**message** is the only string either renderer links into, so the name
belongs in both; and `hold_offer` is **not the act's type alone** —
`venue_lineup` writes rows of it to the venue team, and both pages load
`activity-center.js`, so the Respond link is gated on `!this.isVenue`
rather than on the row having an `artist_id`. A series offer is one token
across many nights and so carries **no `gig_id`** — pointing the link at
one of them offers a date the act was never offered alone. Same rule as
`_artist_for_user`: name the resolved act on screen.

**A venue taking a date away is two chokepoints, not eight call sites.**
`gig_cleanup.cleanup_hold_records` has invalidated in-flight offers since
the Jun 2026 audit — its own docstring names the stale Accept link as the
reason — so the code always knew an offer was in flight and the act
holding it was the one party never told (fixed 2026-11-27). The notice is
hooked at `delete_gig_completely` (eight callers: the series shrink,
Delete Recurring, the venue UI's Cancel Gig, …) and at
`cleanup_hold_records` (the two cancel paths, which keep the gig row —
and keep its waitlist rows, for audit history; it had a `delete_rows=True`
mode documented for the full-gig path and called by nothing, since
`delete_gig_completely` does those DELETEs itself, removed 2026-11-28).
Four constraints, each load-bearing:
the notice runs **before** the rows it describes are touched, since every
variable is read off them; the body carries **no per-gig link**, because
a button on a deleted gig is a 404 and a dead link is the failure it
exists to end; the in-app line carries **no `gig_id`**, because
`delete_gig_completely` runs `DELETE FROM notifications WHERE gig_id` and
would erase its own row; and an act **booked** on the night is skipped,
because `send_cancellation_emails` already tells it. One related lie worth
knowing: the cancel path sets `offer_declined = 1`, so until that date
`respond_to_hold_offer` told the act *"You already responded to this
offer"* — check the gig's status before that branch.

**The hover card is ONE file on three pages, and its per-slot lines are
where an offer out becomes visible.** `gig-hover-card.js` serves
venue-create-gigs, artist-book-gigs and public-gigs, so a change there is
"consistent" for free — and a cache-buster bumped on two of the three is
the usual way that is lost. Its header used to be a SUMMARY
(*"Open — 2 slots"*), which is wrong the moment the slots disagree, and
it could not have known better: a slot with an offer out is
`status='open'` with a `source='hold'` row pointing at it, so every
branch read it as Open. Since 2026-12-02 it draws one block per slot
(number + hours, then the state) and the summary is GONE rather than kept
beside them; a single-slot gig keeps its header, having nothing to
disagree with. Two rows per slot because the card's width is **fixed at
336px** — `positionCard` needs the exact size before it measures, so the
card cannot grow — and a long act name therefore needs
`overflow-wrap: anywhere`, not `break-word`, which does nothing to a
single unbroken token. **Consistent in shape, not in disclosure**: the
venue feed selects `offered_artist_name` and the card names the act; the
artist-facing `/gigs` answers only `offer_out` / `offer_is_mine` and
never the name, because another act's private invitation is not every
artist in radius's business. The card renders what it is handed and
invents nothing, so that boundary lives in the two SQL subqueries, whose
four liveness conditions (sent, not declined, not expired, not
tombstoned) are copied from each other deliberately — a drift there
shows one calendar a locked slot and the other an open one. An offered
act's name needs `offered_artist_id` to be a profile link, since
`artist_id` is NULL on a slot nobody has booked.

**THREE branches answer "what is this gig", and the per-slot bubble takes
the one nobody looks at.** `payloadFromGig` branches on
`slots.length > 1`, then on `total_slots_count > 1` (the *"slots were
never hydrated"* fallback), then single-slot. `venue.create-gigs.js`
draws one bubble PER SLOT on a multi-slot night and hands the card
`slots: [slot]` — its own comment says the trim is meant to reach the
SINGLE-slot branch — but the fallback's guard was the slot COUNT alone,
which a trimmed payload still satisfies. So slot 2's own bubble
announced the whole night's *"Open — 2 slots"*. That guard now also
requires the slots to be genuinely absent. Both the summary branch and
the single-slot branch produce the sentence *"Open — N slots"* / "Open",
so a report quoting it does not say which branch you are in: check
whether the bubble is the gig's or a slot's before fixing one of them.

**A venue-facing surface that reads `source='availability'` is blind to a
sent offer.** `venue_lineup.finalize` flips the picked `gig_waitlist` row
to `source='hold'` and stamps `finalized_at`, and `roster_for_gig`,
`get_venue_availability` and the per-slot `picked_artist_name` subquery all
filter on `'availability'` while `has_active_waitlist` excludes `'hold'`.
So the act left four screens at the instant its offer went out and each one
fell back to an empty state reading *nobody has answered* — the worst shape
of this failure, an accurate query stating the opposite of the truth. The
fourth state has its own feed: `venue_lineup.offers_for_gig`, with
`revoke_offer` as the way back out and `notify_offer_revoked` telling the
act. Acceptance is read off `gig_slots`, never inferred from the waitlist
row. `hold-mgmt.js` stands down when `hold-status` reports `from_lineup`,
because its Release Hold button opens the night to every artist in radius.

**A night whose pick was never sent: nothing happens to it, and that
used to include the record of it.** 2026-11-30, the owner, about gig
776: *"if the date passes without it being finalized, what do we do
about the gig?"* Traced: the pick lives on the `gig_waitlist` row, so
both waitlist sweeps (`process_waitlist_expirations` hourly,
`_run_started_gig_waitlist_cleanup`) deleted it at the gig's START —
and then `_prune_expired_unbooked_gigs` deleted the GIG two days later
through `delete_gig_completely` (status `open`, no booked slot, no
transactions). So there was a two-day window where a passed night sat on
the calendar with no trace of what had been arranged for it, and then
nothing at all. `list_venue_gigs` has no date filter, which is why the
passed night shows at all. The act was never told at either step, because
`notify_offers_date_removed` only fires for `source='hold' AND
offer_sent = 1`. Two changes: a row carrying `picked_slot_id` now
outlives those sweeps **while the night went unfilled**, so the record
and the gig go together — scoped to unfilled because once a slot is
booked the waitlist data really is spent, and keeping it would pile rows
onto every past booked gig forever. **And the WEEKLY venue update is the one thing that tells the venue** —
`venue_digest`'s gap list renders *"Picked, offer never sent"* off
`_picked_but_unsent`, the same predicate, over the same 30 days, for
every venue. `payout_scheduler.remind_unfinalized_picks` chased it on
the hourly beat from 11-30 and was **deleted 2026-12-06**: the digest
line shipped one day after it, so there were two senders for one fact,
and the owner got one of its emails — *"the venue user is gonna get
spammed if they have tons of dates they've picked but haven't finalized
... I think these should be only sent as update emails, like once a
week, which I think we currently have"*. He was right that we had it.

The spam was real and the shape generalizes: it claimed
`pick_unfinalized` keyed on the **soonest** unsent pick's gig id, so the
anchor **advanced** every time the front night was finalized, cancelled
or simply passed — a run of consecutive picked dates produced roughly
one email a day, each legitimately claiming a key nothing had claimed
before. **A per-entity claim keyed on something that moves is not a rate
limit**; the digest's `UNIQUE(venue_id, week)` cannot drift. Its
seventeen tests went WITH it rather than being repointed, because every
one described a window or a claim key that no longer exists — a test
kept alive against a deleted mechanism is the `test_review_gate.py`
mistake. What survives in `tests/test_a_pick_nobody_sent.py` is the
pick-outlives-the-sweeps half plus one tripwire, since a second sender
can only come back by somebody writing one.

**Nothing happens to a night nobody is picked for, and saying so is
load-bearing.** Three things hold an unpicked night shut at a
`venue_books` venue, none of them in the UI:
`booking_mode.block_direct_booking` 409s an artist on all three booking
doors, the three automatic blasts and the 6am digest are gated off by
`not_venue_books_sql`, and `finalize` only ever iterates
`picks_for_venue` — a night with no pick is not in its loop. Neither
send path said this until 2026-11-30, and the instinct it corrects is
the expensive one: a venue that believes Finalize publishes the rest of
its calendar to whoever books first does not press Finalize. Every
sentence either path says lives in `gf-lineup-row.js`'s `TEXT`
(`sendNightTitle`, `finalizeTitle`, `unpickedNoteTail`, `untickedNote`,
plus `unpickedNote(n)` for the counted one) and is read by **three**
surfaces — the gig modal's per-night button, `venue-lineup.js`'s bar
and confirmation, and the send dialog both of them open. `unpickedNote`
is built by CONCATENATION around a real number, so it reads its tail
through a `||`: a stale copy of one file beside a fresh copy of another
otherwise prints the literal word "undefined" next to a count of real
nights.

**A template body carries its own branded shell; a fallback does not.** Every template in `email_templates.py` opens with the full `<table role="presentation">` (logo, white card, footer), and `EmailService` attaches it with no wrapper. `payout_scheduler._send_html_email` adds a dark-header shell, so until 2026-11-19 the five templates it rendered went out with **two** headers and two cards. `_carries_its_own_shell()` is the branch; the fragments it must keep wrapping are the `<p>`-shaped fallbacks. A detail row's label has to be in `tools/normalize_template_rows.py` `ORDER` or in `UNRANKED` in `tests/test_email_template_editor.py`, and any template mentioning `{{date}}`/`{{pay}}` must carry the `{{artist_type}}` / `{{band_formats}}` rows — supply them with `gig_pay.email_lineup_vars(conn, gig_id, artist_id=...)`, per artist when the lineup is per booking. A row also has to be in the right TABLE, and that is not
visible in the row: `venue_contract_sign_needed`'s `{{#title}}` row sat in the
**outer card table** between the logo and the body copy, whose other rows are
single full-width `<td>`s, so a two-cell row among them made that table
two-column and rendered the label above the headline with its value pushed
right (2026-12-03). The row's own HTML was well-formed and identical in shape
to the fourteen correct copies elsewhere in the file. The rule
`tests/test_a_detail_row_sits_in_a_detail_table.py` pins is the plain HTML
one — **within one `<table>`, every `<tr>` spans the same number of
columns** — plus the specific decision that the Title/Event row shares a
table with Date. Note the rendered order is not the source order when the
sender omits a var: the three `{{#artist_type}}` / `{{#band_formats}}` /
`{{#repertoire}}` rows are deleted by the section pass and `slots_html`
emits Time / Pay / Type / Lineup / Styles instead, so a report quoting the
reading order does not tell you where in the body to look.

**Four axes describe an act, and each list is defined exactly once.** `artist_type` (Live Band / DJ / Comedian / Trivia Host / Open Mic MC / Karaoke MC, single-select, `gig_pay.ARTIST_TYPES`), `band_formats` = Lineup (Solo/Duo/Trio/Full Band), **`repertoire`** (Covers / Originals / Tribute, 2026-11-19) and `styles` = genre. All four are comma-separated multi-select except `artist_type`, all four exist on `artists`, `gigs` AND `gig_slots`, and the last three are Live-Band-only. Display order everywhere is Lineup → **Repertoire** → Styles; the editors put Repertoire above Styles.

Repertoire is **not** a style, and the reason is load-bearing: `styles` drives a real overlap filter in the blast (`routes/gigs.py:_cb_slot_matches`), so a repertoire value inside a genre list breaks the overlap both ways — a cover band tagged only `Covers` stops matching a `Rock` gig, and a gig tagged `Covers,Rock` matches any act with either. Its overlap rule is deliberately **more lenient** than styles': `gig_pay.repertoire_overlaps` passes an artist who has not answered, because excluding existing artists from blasts over a new field is the worse failure. `Tribute` carries a companion free text, `artists.tribute_to`, cleared automatically when Tribute is unticked.

**The option lists live in `app/static/js/gf-taxonomy.js` and `backend/services/gig_pay.py` — nowhere else.** Changing "Indie" to "Rap" took six edits, because the Styles list had been pasted into four JS files (`artist.edit.js`, `artist.book-gigs.js`, `venue.create-gigs.js` twice, `artist-external-gigs.js`), the signup page's hand-written checkboxes and `artist_external_gigs._STYLES`. `tests/js/taxonomy_one_list.js` fails if a copy returns or the JS and Python drift. Note `_STYLES` is a **validation superset** that still accepts retired values (`Indie`) that rows carry — rejecting one there drops it on the next save.

**The lit row in a radio list is the one that was CHOSEN, and a
highlight baked in at render time never moves.** `askLineupIfNeeded`'s
amber was written into each `<label>` off `rec`
(`c.lineup === info.recommended`), so it marked the highest-paying
lineup for ever; because the recommended row is also the one that starts
`checked`, the two coincided on the first paint and parted company the
instant anybody chose anything else (2026-12-24). That is the shape to
watch for: the bug survives being looked at and only appears when
somebody clicks. It matters more here than it looks — this dialog's own
words are *"this is what you are agreeing to"*, the rung decides the fee
($200 as a solo, $400 as a full band) and the booking is written with
it, so the loudest cue on screen was disagreeing with the radio at the
moment of consent. `_paintLineupRows` repaints EVERY row from its own
`input.checked`, never from the event's target, because the browser
clears the previously-checked radio **without firing anything on it** —
a handler that touched only `e.target` lights the new row and leaves the
old one lit. Nothing is lost by repurposing the colour: `recommended` is
`gig_pay.best_for`, simply the lineup that pays most, and every row
already prints its figure, which is the cue a colour-blind reader has
anyway. The listener is scoped to the overlay `showStyledModal` hands
back (it appends synchronously), not to the document.

**Adding one of these fields means ~15 write sites in `routes/gigs.py`.** Four slot INSERTs, three gig UPDATEs, the gig INSERT and the recurring-series inherit (`_series_defaults` SELECT + `_fld`). Miss a binding and gig creation raises; miss a **SELECT** and you get the worse failure — `tests/test_repertoire.py` exists mainly for that one: a filter reading a column its query never selected looks perfectly correct and filters nothing, because `.get()` returns None and None means "not answered". That was the real state of the repertoire matcher until the tests caught it, and the same trap hit `email_lineup_vars`.

**And the pay LADDER is that trap on a feed, in two halves.** The four
rungs live on the **GIG**, so a slot with no rung of its own is priced
against the gig's ladder or not at all (the same all-or-nothing rule as
`gig_pay.ladder_for`). Reaching it needs BOTH `g.pay_solo, g.pay_duo,
g.pay_trio, g.pay_full_band` in the SELECT **and** `gig_row=` passed to
`_enrich_pay_summary` — `_ladder_src` is built from the ARGUMENT, so a
perfect SELECT with no `gig_row=` still prices the slot alone. Three
endpoints had one half or neither until 2026-12-07: `my_gigs` (the
artist's OWN gig list) had neither, `get_gig_detail` had neither, and
`get_gig_slots` selects no gig row at all, so it fetches the rungs
separately with `gig_pay.LADDER_SELECT`. The rungs are almost never on the
slot — 16 live gigs carry a ladder and exactly ONE slot does — so 15 of
them depended entirely on the inheritance those three could not do, and
quoted the flat $200 where `list_gigs` quoted $200–$400 for the same
night. **The rungs are CENTS and `gigs.pay` is DOLLARS**
(`pay=200, pay_solo=20000`); a fixture in dollars makes a range assertion
pass or fail for reasons unrelated to what it is testing. Two things NOT
to assume: a booked row is **not** left alone — `pay_low_cents` /
`pay_high_cents` / `pay_lineups` are set BEFORE `row_says_booked` is
asked, and only `pay_summary` is then overwritten with the settled figure,
which is the half that matters because `window.formatPaySummary` renders
`pay_summary` verbatim; and only the RUNGS are inherited, so `pay_lineups`
stays empty for a slot whose own `band_formats` is NULL. Two call sites
are exempt and `tests/test_every_pay_summary_can_see_the_ladder.py` names
them with the reason — `preferred_artists` and `artists` both filter to
`deal_type='door'` first, where the guarantee is the contract rather than
a rung. **`gig_pay`'s runtime warning is not a test**: it fires once per
site per process, only once a real request arrives, into a log nobody
reads — and until the same morning it walked back to the first frame
outside `gig_pay.py`, which is the shared enricher, so every warning
blamed one line holding no query at all. A missing column in a SELECT is a
property of the source and has to be swept there.

**A refusal that explains nothing reads as a broken screen, and the `catch`
is the half that makes the fix real.** 34 sites answered a failed `fetch`
with a hardcoded string — `if (!res.ok) throw new Error('Delete failed')` —
throwing away the `{"detail": …}` in which the server had already said why.
**Only 11 of the 34 enclosing `catch` blocks ever surfaced the thrown
message**, so at the other 23 fixing the throw alone changes nothing on
screen: the same inertness as a stale `?v=` or a `typeof` guard that never
resolves. Throw and catch move TOGETHER.
**`gf-error-text.js`'s `window.gfErrText(res, fallback)` is the one reader**
and handles what a hand-rolled one does not: a 422's `detail` is a **LIST**
(rendering it raw prints `[object Object]` at a user), nginx's HTML error
page is not a sentence for a person, and a missing detail gets `(HTTP n)`
appended rather than one sentence for a 403, a 502 and a dropped connection.
It **never throws** — it runs inside a failure path. It is a separate file
and not a function in `api-globals.js` because `index.html`,
`artist-profile.html` and `public-gigs.html` do not load that one, and the
first carries **resend-verification-email**: printing *"failed"* at somebody
trying to get back into their account is where a generic refusal costs most.
Call sites read `await window.gfErrText?.(res, 'X') || 'X'`, so an absent
script degrades to the old literal instead of a `ReferenceError` inside a
catch — but the script's presence on all seven hosting pages, ahead of its
callers, is PINNED rather than trusted. Remaining exemptions are **per SITE**
in `tests/js/a_refusal_says_why.js` (a per-file exemption waves through every
future site in that file, the `test_modal_backdrop.py` mistake): innerHTML
placeholders need an escaper before taking a server string, three `{}`
catches drop the message entirely, two degrade silently on purpose, and
`venue-profile-init.js` is loaded by no page at all. That sweep strips
comments first — `venue-lineup.js` discusses this very rule in prose and the
first version counted it as a 35th site.

**Frontend**: vanilla JS, no build step. Use the `window.apiGetSafe`/`apiPostSafe`/`apiPutSafe`/`apiDeleteSafe` helpers in `app/static/js/api-globals.js` (loaded on the 10 main app pages) — they read FastAPI's `{"detail": "..."}` body and surface real error messages. Raw `fetch()` patterns like `if (!res.ok) throw new Error('Failed')` discard backend messages; many older sites still do this and can be migrated incrementally as bugs surface.

**Auth**: signed session cookies via `itsdangerous` (HMAC, 7-day rolling). `routes/auth.py` is the source of truth; `app/static/js/auth.guard.js` is the frontend gate. State-changing endpoints use `check_venue_access` / `check_artist_access` helpers from `backend/utils.py` so secondary entity users (multi-user accounts) are authorized correctly.

## Where to look first

Hot spots — these files are large and hold most of the surface area:

| Concern                          | File                                          |
|----------------------------------|-----------------------------------------------|
| Booking, cancel, recurring, blast| `backend/routes/gigs.py` (~4.7k lines)        |
| Contracts (sign, countersign, PDF)| `backend/routes/contracts.py` (~3.1k)        |
| Stripe (cards, Connect, webhooks)| `backend/routes/stripe_connect.py` (~2k)      |
| Admin endpoints                  | `backend/routes/admin.py` (~2k)               |
| Schema                           | `backend/db.py` (~1.6k, one big function)     |
| Email templates                  | `backend/email_templates.py` (~2.6k, ~80 templates) |
| Venue calendar + gig modal       | `app/static/js/venue.create-gigs.js` (~252 KB)|
| Flyer canvas editor              | `app/static/js/flyer-editor.js` (~130 KB, Fabric.js)|
| Artist calendar                  | `app/static/js/artist.book-gigs.js` (~127 KB) |

Cross-cutting helpers worth knowing:
- `backend/services/notification_service.py` — `create_notification`, `notify_gig_booked/cancelled/edited`
- `backend/services/email_dispatch.py` — `send_booking_emails`, `send_cancellation_emails`, etc.
- `backend/services/gig_artists.py` — `slots_on`/`slots_on_raw`, `name_list`, `artists_block`, `email_vars`:
  **who is on a gig, all of them.** Never read `gigs.artist_id` (NULL on a slot-booked gig)
  or a `venue_charge`'s `artist_id` (NULL on every such row) to find out who played.
- `backend/services/gig_cleanup.py` — `cleanup_gig_records`, `delete_gig_completely`
- `backend/sms_service.py` — `notify_entity`: the SMS fan-out for senders that do
  **not** go through `EmailService`, which is otherwise the only place SMS is sent
  from (so `payout_scheduler`'s own transport needs this). Pass **plain** values,
  never the `html.escape()`'d ones an email body gets. `texting_enabled` is the
  admin master switch and gates the sending, not just the setup UI.
- `backend/utils.py` — `check_venue_access`, `check_artist_access`, `get_all_entity_users`, `US_STATE_TIMEZONES`.
  **Import the two access gates, never restate them.** `flyers.py` kept its own copy
  that was missing `deleted_at IS NULL`, so all 13 of its gates accepted a tombstoned
  venue; a local copy of a gate is correct exactly until the real one is tightened.
  **Five more copies were found on 2026-12-21** and the way they survived is the
  transferable part. `tax.py`'s two carry a 2026-11-18 audit comment naming
  `venue_emails._venue_access_ok` as their precedent — whose own docstring says
  *"`deleted_at IS NULL` matches utils: a tombstoned venue sends no mail and changes
  no settings"* — so that audit read the right precedent, copied its ARGUMENT-ORDER
  lesson and left the tombstone one behind. `media.py`'s pair and
  `artists.artist_access_check` had neither. `media.py`'s were invisible to
  `test_access_helper_signatures.py` because its name regex knows `check_*_access`
  and `*_access_ok` and not **`user_can_access_*`** — a sweep reports full coverage
  of exactly the spellings it can see, the same blindness as the aliased imports in
  `test_every_notification_knows_its_side.py`. Three shapes matter when adding one:
  a bool-returning helper is legitimate (`media.py`'s is asked of an artist **OR** a
  venue, which a 403-raising gate cannot express), a route HANDLER cannot take `db`
  first because FastAPI fixes its order from the URL, and either way the clause is
  still required. **Severity was measured, not assumed**: the tombstone path has
  NULLed `user_id` and deleted the `entity_users` rows since 2026-07-26, so for a
  properly tombstoned entity both arms of an inline gate already fail — production
  holds exactly one pre-migration row with its owner intact (venue 9, tombstoned
  2026-07-21, owner user 1, the platform owner), so the live gap was one row wide and
  it was the admin's own. `tests/test_a_tombstoned_entity_refuses_every_gate.py`
  pins all nine helpers, carries a LIVE-entity control beside every refusal (a gate
  that refuses everything satisfies the tombstone half on its own), and holds the
  roster against discovery so a tenth helper cannot be added unnoticed.

When you change a backend route, the dispatch layer (`notification_service`, `email_dispatch`) almost always needs touching too — most actions have email/notification side effects.
