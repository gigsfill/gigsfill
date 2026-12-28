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
| 2 | 0:08.0 | "You can search venues up to 100 miles from your city." | The mile-radius control. |
| 3 | 0:13.5 | "Open the night and you see the pay, the set times, and what the room wants." | The gig modal. |
| 4 | 0:20.0 | "If the venue has you as a preferred artist, you book it yourself. Right here." | The **Book** button. |
| 5 | 0:26.0 | "If you're not a preferred artist of a venue, ask them here." | The request-preferred control. |
| 6 | 0:31.5 | "If they book their own line-up, for all of their published gigs, tell them you're available, and wait to hear from them." | The availability control on a `venue_books` night. |
| 7 | 0:40.0 | "Mark a whole run of dates at once." | The bulk availability list. |
| 8 | 0:45.0 | "GigsFill is free for artists. We never take anything out of your pay." | Settling. |
| — | 0:51.0 | *(silence)* | **Close card** — logo, gigsfill.com, the artist CTA line. |
