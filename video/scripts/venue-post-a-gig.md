# VENUES · Post a Gig

**Length:** ~66s · **Audience card:** VENUES · **Feature card:** Post a Gig

Draft two, cut to the footage rather than to an estimate. The times come
from `out/venue-post-a-gig-timing.json`, which the take writes down: when
each click really lands in the finished cut, after the head trim, the
1.5× body and the 3.2s open card in front of it.

A line starts a beat *before* the thing it describes. Narration that
arrives after the click is narration explaining what you just watched.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / VENUES / Post a Gig |
| 1 | 0:04 | "You need a band for Friday. Here's the whole job." | The venue's month: booked nights in red, open ones in green. |
| 2 | 0:07 | "Click the night you want to fill." | The empty Friday. The Create Gig panel opens on that date. |
| 3 | 0:10 | "Name it, set your hours, and say what the gig pays." | Title typed; end time 9 to 10; pay 300 to 350. |
| 4 | 0:19 | "Say who you're after — a band, a DJ, a trivia host — and the kind of night it is." | Live Band chosen; Full Band, Rock, Indie. |
| 5 | 0:33 | "Need two acts? Add a second slot, with its own hours and its own pay." | Slot 2: 10 to 12, two hundred, DJ. |
| 6 | 0:50 | "Anything they should know goes in the notes." | Load-in note typed. |
| 7 | 0:56 | "Post it, and it's live to every artist in range." | Create Gig. The night that was empty now carries the gig. |
| — | 1:02 | "No listing fee, nothing monthly. You pay after the gig is played." | **Close card** — gigsfill.com |

## Notes to self when cutting

* Line 7 is the one that has to land. Everything before it is setup.
* Do not say "easy" or "simple" anywhere. Show it taking a minute and
  let the viewer conclude it.
* **Nothing is charged at booking.** The venue's card is charged after
  the gig has been played, and the artist's payout fires the day after
  that. The first draft of the close card said "Pay when it's booked",
  which is the sentence a venue repeats to their boss, and it was wrong
  (the owner caught it, 2026-11-12).
* The fee line must match `platform_settings` on the day it is recorded
  (today: 10% of the gig fee, $5 minimum, charged after the gig). Quote
  the rate, never the venue's 100% *share* of the fee — that is the
  mistake the homepage made for months.
* The body is played at 1.5×. Not to oversell the speed: every click in
  the take costs about four seconds of Playwright and a CPU-starved
  Chromium encoding 1080p video in real time, which the product does not.
  1.5× puts it back at the pace the app actually runs at. If that ever
  stops being true — if the app really is slow — the speed-up becomes a
  lie and the right fix is the app.
