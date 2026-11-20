# Per-lineup gig pay — build spec

Status: **Phase 1 built and deployed 2026-11-15.** Two things changed during
the build, both for the better:

* **The gig keeps its own ladder** (`gigs.pay_*`) rather than the
  `gig_lineup_fees` table proposed below, so a venue editing its rate card
  cannot re-price gigs it has already published. No `gig_cleanup`
  registration needed either — the columns die with the gig row.
* **The ladder only prices.** The spec had an unpriced lineup mean "not
  accepting that lineup"; the venue's own objection was that this is
  confusing, and it is right. `band_formats` decides what a gig accepts, as
  it always did, and an accepted-but-unpriced rung falls back to the flat
  `pay`.

The rest of this document is the original spec, kept for the reasoning.

A venue posts 7–10pm, $200, open to Solo/Duo/Trio/Full Band. A full band
won't play for $200, sees the number, and moves on — even when the venue
would happily have paid $400 for a full band. One published figure is doing
two incompatible jobs: it is both the **offer** and the **filter**.

## Why this is the modal case, not an edge case

From production, 2026-11-15:

- **62 of 67 gigs** carry `band_formats = 'Solo,Duo,Trio,Full Band'` — the
  default. Venues are not choosing "any lineup"; they are accepting a default
  that pairs one price with four very different cost structures.
- **10 of 27 artists declare `Full Band` only.** 11 declare all four, 4 are
  solo-only. So a $200 all-lineups gig is shown to ten acts that structurally
  cannot take it.
- `band_formats` is **decorative today**. It is stored, displayed and written
  into contracts, but there is no `WHERE band_formats` anywhere in gig search
  or blast recipient selection. Nothing filters or prices on it.
- `preferred_artists.pay_dollars_override` already solves this — but only for
  artists a venue has **already approved** (`_get_effective_pay_for_slot`
  returns `MAX(posted, override)`). It does nothing for discovery, which is
  the whole problem.

## Vocabulary — 9 fee cells, not 24

Already defined, in a route module that should not own it
(`backend/routes/artist_external_gigs.py:65`):

```python
ARTIST_TYPES = {"Live Band", "DJ", "Comedian", "Trivia Host", "Open Mic MC", "Karaoke MC"}
LINEUPS      = {"Solo", "Duo", "Trio", "Full Band"}
```

Only **Live Band** expands into lineups. The other five are one fee each.
So the venue fee matrix is 4 + 5 = **nine cells**.

**Move both constants to a shared module first** (`backend/constants.py` or
`backend/utils.py`). Keying a fee table off a copy is how the self-pay check
ended up with `TRIM` on the Python side and not the SQL side.

## Schema

`backend/db.py:setup_database()`, mirrored by hand into `backend/models.py`.

1. **`venue_default_fees`** — the venue's standing rate card.
   ```
   id, venue_id, artist_type, lineup (NULL for non-Live-Band), pay_cents
   UNIQUE(venue_id, artist_type, lineup)
   ```
2. **`gig_lineup_fees`** — the per-gig override ladder.
   ```
   id, gig_id, lineup, pay_cents
   UNIQUE(gig_id, lineup)
   ```
   **Register in `backend/services/gig_cleanup.py`.** It deletes by explicit
   table list (`gig_artist_declines`, `gig_reminder_log`, contracts,
   transactions), so an unregistered table orphans rows on every cancelled gig.
3. **`gig_slots.booked_lineup TEXT`** — via the additive `_add_columns()`
   helper. The lineup the artist locked in, and the new source of truth for
   both pay and the contract term.

Narrow tables, **not** a JSON column. Reason is specific to this codebase:
`_PgCompatConn` only rewrites `?` → `%s`; it does not normalize JSON
functions, so SQLite's `json_extract` and Postgres's `->>` would diverge the
day the Postgres port happens.

Every gig in production today is `is_multi_slot = 1` (67 gigs, 72 slot rows),
and `gig_slots` rows exist for single-slot gigs too — the contract generator
notes the slot times are "a harmless echo" there. So `gig_slots` is the right
home for both shapes, with `gigs.pay` as the final fallback.

## The resolver — one function, not a parallel path

Extend `_get_effective_pay_for_slot`. Do not add a second resolver; two pay
resolvers is how two surfaces come to disagree about the same gig.

```
base = gig_lineup_fees[gig_id][lineup]
    ?? venue_default_fees[venue_id][artist_type][lineup]
    ?? gig_slots.pay
    ?? gigs.pay                      # today's value — makes this additive
return MAX(base, approved preferred_artists override)
```

Match lineup strings with `TRIM` **and** `LOWER` on both the SQL and Python
sides. Pay already has more than one shape here (flat and door deals), which
is another reason it belongs in the existing resolver.

**The property that keeps this cheap:** at booking, write the resolved number
into `gig_slots.pay` exactly as today. Everything downstream — `transactions`,
`_recompute_gig_fees`, `generate_auto_contract`, `payout_scheduler` — keeps
reading `slot.pay` unchanged. The ladder is a *pre-booking* concern plus one
new column, which is what keeps it clear of the ~70 single/multi-slot branch
points.

## Venue edit page

Nine inputs where the single gig fee is set now. One row per artist type;
the Live Band row expands into four. Prefill every cell from the existing
`venues.default_pay_dollars`.

These are **defaults, not minimums.** A gig may override in either
direction. Do not clamp — clamping produces confusing failures at post time.

## Gig creation

A Live Band gig accepting more than one lineup shows the ladder, prefilled
from the venue defaults. A full-band-only gig shows one figure, $400, and
displays it as it does today.

**An unpriced lineup means "not accepting that lineup."** The field does
double duty and costs nothing extra.

## Booking

```
choices = gig.accepted_lineups ∩ artist.band_formats
```

- **1 choice** → auto-select silently, lock the fee, booking stays one-click.
  On today's roster that is 14 of 27 artists (10 full-band-only, 4 solo-only).
- **>1 choice** → one picker showing lineup and fee, defaulting to the
  highest. The only new interaction in the whole feature, and it is a question
  that pays the artist more.
- **0 choices** → block with a clear message. New condition: nothing filters
  on format today.

Then write `booked_lineup`, resolve pay, write `slot.pay`.

Constraining the menu to the intersection is also the first line of defence
against a solo act claiming Full Band: a solo-only artist physically cannot
select it. It leaves only the 11 genuinely flexible acts able to over-claim.

## Contract — the enforcement term

`backend/routes/contracts.py:303` already has the field:

```python
artist_band_fmts = _ce(artist.get("band_formats") or "")
```

It currently fills it with the artist's **declared** formats, so a contract
reads "Solo,Duo,Trio,Full Band" — useless as a term. **Change it to
`booked_lineup`.** Then arriving short-handed is a contract breach rather
than a UI problem. Small change, exactly where the hook already is.

## Display

- **`/gigs` (artist calendar)** — resolve per viewer; card reads
  `Full Band · $400`. Note this card already carries the "Venue pays you
  direct" pill, so both become viewer-dependent together.
- **`/api/gigs/public` (anonymous)** — publish the **range**. There is no
  viewer to resolve against, and a lone "$200" recreates exactly the bounce
  this feature exists to stop.
- **Blast emails** — must quote the **recipient's** figure. Same template,
  different number per recipient. This is the one most likely to be missed,
  because blasts are composed in batch, and if the email still says $200 the
  feature is void for the main artist-acquisition channel.

## Post-show correction

The venue's manager sees a "full band" arrive as a duo and needs the pay
corrected before the payout fires. **This flow already exists for door
deals — reuse its shape rather than inventing a window.**
See `backend/routes/door_settle.py`.

New endpoint, mirroring it:

```
POST /api/gigs/{gig_id}/slots/{slot_id}/relineup
     body: { "lineup": "Duo" }
     access: venue only (check_venue_access)
```

1. **Guard on money state, not time.** Parent `venue_charge` must still be
   `'scheduled'`; past that, refuse with the same message door-settle uses.
   *"Money-state, not time-state, is the canonical lock."*
2. Re-resolve pay for the new lineup.
3. `UPDATE gig_slots SET booked_lineup = :lineup, pay = :resolved`.
4. Update **only** `transactions.amount_cents`, append an audit note, then
   call `_recompute_gig_fees(db, gig_id)`. **Do not** write
   `artist_payout_cents` or `venue_charge_cents` directly — that exact bug is
   documented at `door_settle.py:127` (artist received the full gross with no
   platform fee deducted, and the parent stuck at the booking-time amount).

`booked_edit_gig` (`gigs.py:4246`) already edits slot pay and recomputes fees
correctly while the parent is `'scheduled'`, but its docstring states it
*"Does NOT change artist type/styles/lineup."* Keep lineup correction in the
separate endpoint above rather than loosening that.

**The window is real and generous.** `payment_processing_hour = 17`,
`platform_timezone = America/Los_Angeles`. A gig ending at 22:00 is charged
at 5pm the next day — roughly **19 hours**.

**Surfacing it costs the venue nothing when nothing is wrong.** Do not prompt
every venue after every gig; that is the venue inbox work that got
counter-offers rejected. Instead the existing post-gig venue email states the
booked lineup and fee with a single "Wrong lineup? Fix before 5pm" link.
Zero work in the normal case, one click in the exception.

Where no contract exists the correction window is the *only* control. Enegren
Brewing (venue 20) has no `venue_contracts` row at all, so that case is
already in the data. Consider defaulting `require_for_booking` on, since
auto-generated contracts cost nothing to produce.

## Phasing

**Phase 1** — shared constants; three schema changes; venue rate card; gig
ladder; `booked_lineup`; the resolver; the booking picker; the contract term;
the correction endpoint.

**Phase 2** — per-recipient blast figures; the anonymous range; and a warning
to the venue at post time: *"6 of the 8 bands within 20 miles only play as a
full band. At $200 most will pass."* That is the feedback loop that was
actually missing — venue-side, costing the artist nothing.

## Tests

- Resolver precedence, including `MAX` against an approved preferred override.
- Intersection: a solo-only artist cannot select Full Band.
- One valid choice auto-selects and shows no picker.
- An unpriced lineup is not bookable.
- The contract states the booked lineup, not the declared formats.
- Correction refused once the parent leaves `'scheduled'`.
- `gig_cleanup` removes `gig_lineup_fees` rows for a deleted gig.
- A blast quotes the recipient's own figure, not the gig base.
- SQL/Python parity on lineup matching (`TRIM` + `LOWER` both sides).
- Existing gigs with no ladder resolve to exactly today's pay — the
  additive guarantee.
