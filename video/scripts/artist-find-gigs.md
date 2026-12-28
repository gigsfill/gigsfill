# ARTISTS · Find Gigs

**Length:** target ~60s · **Audience card:** ARTISTS · **Feature card:** Find Gigs

**Times are estimates until a take exists** — the real ones come from
`out/artist-find-gigs-timing.json`.

**Claims checked before recording.** `platform_fee_artist_percent` is **0**,
so "we never take anything out of your pay" is the live setting and not a
promise. The radius field is `artists.calendar_radius_miles`, its range is
**1-100** (NULL reads as 20, and 0 clamps UP to 1 — the field never means
"unlimited"), and the label on the control says "Mile Radius (1-100)", which
is why the line says a hundred rather than "as far as you like".

**The two doors are a real split and the script keeps them apart.** At a
venue that lets artists book, an approved preferred artist books the night
themselves. At a `venue_books` venue nobody can book — `block_direct_booking`
409s all three doors — so the only gesture is telling them you are available,
and `block_if_not_roster` means an act that is NOT on the roster cannot even
do that yet. Hence the "ask them here" line, which points at the real
request-preferred-status control; it is a request, not a booking.

A line starts a beat *before* the thing it describes.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / ARTISTS / Find Gigs. |
| 1 | 0:03.4 | "Every open night near you, on one calendar." | The artist calendar, bubbles drawn. |
| 2 | 0:07.6 | "You can search venues up to 100 miles from your city." | The mile-radius control. |
| 3 | 0:14.5 | "Open the night and you see the pay, the set times, and what the room wants." | The gig modal. |
| 4 | 0:20.3 | "If the venue has you as a preferred artist, you book it yourself. Right here." | The gig modal, and the cursor moving onto the **Book** button and STAYING there. |
| 5 | 0:31.8 | "If you're not a preferred artist of a venue, ask them here." | The same night with no approval on it: the **Preferred Status Required** banner and the cursor on **Ask Venue for Preferred Status**. |
| 6 | 0:40.8 | "If they book their own line-up, for all of their published gigs, tell them you're available, and wait to hear from them." | Approved again at a venue that books its own line-up: the cursor on **I'm Available**. |
| 7 | 0:54.6 | "Mark a whole run of dates at once." | The bulk availability list. |
| 8 | 0:58.3 | "GigsFill is free for artists. We never take anything out of your pay." | Settling. |
| — | 1:03.5 | *(silence)* | **Close card** — logo, gigsfill.com, the artist CTA line. |

**Why these three shots are three STATES (2026-12-28).** The owner: *"make
the mouse move to the book button then, pause 2 seconds, we leave that page
too quickly"*, and *":29, voiceover says 'if you're not a preferred artist,
ask them here', but the visuals is just the calendar page."* Both were true:
the modal closed at ~25.7s and line 5 was read over a calendar.

The modal renders exactly ONE of these at a time, so the take flips the
database between opens rather than filming one screen and narrating three.
Approved at an `artist_books` venue gives the Book button; no approval gives
the `reqPref_<gig id>` button, which `gig-modal.js` only draws when
`preferred_status === null`; approved again at a `venue_books` venue gives
"I'm Available". Lines 5 and 6 CANNOT share a shot -- `_availabilityBtn`
returns nothing when `availability_block && !already`, so a non-preferred act
at a hand-booking venue has no availability control, which is correct and is
why the first attempt filmed an empty footer.

**No page reload between them.** `openGigModal` calls `fetchModalData`, a
bare `fetch` with no cache, so re-opening the night shows the new state.
Reloading cost ~8s of body each time AND reset the calendar to the opening
month, so the January night the first half had filmed was no longer on
screen -- which is what the "never rendered" warning caught.
