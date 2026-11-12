# VENUES · Post a Gig

**Length:** 100s · **Audience card:** VENUES · **Feature card:** Post a Gig

Draft three, cut to the footage rather than to an estimate. The times come
from `out/venue-post-a-gig-timing.json`, which the take writes down: when
each click really lands in the finished cut, after the head trim, the
1.9× body and the 3.2s open card in front of it.

**100 seconds is not a round number, it is the music.** The first cut
ran 114.2s over a bed whose file is 106.8s, so the track ended and
restarted four seconds from the end -- the one thing a bed must never
do. The body came up from 1.6× to 1.9× to fit inside it (the owner
asked for the mouse to move quicker anyway, 2026-11-12).

**And the bed is not 106.8s long, it is about 99.** The file's last
seven seconds are a decaying tail: -12 dB at 1:36, -28 at 1:40, -47 at
1:42, nothing by 1:44. A 105s cut therefore ended on silence under the
held logo, measured at -30.6 dB, which reads as the audio dropping out
-- the same fault as a restart, arrived at from the other side. So the
video is cut to where the music *plays*, not to where the file ends, and
the track's own closing bars are the ending. `record.py` measures that
length with `silencedetect` and says so when a cut outruns it.

If this video ever grows again, it is the TAKE that has to come down,
not the speed.

**The close card's length is set by the last line, not by taste.** The
voice ends at 1:36.1 and the card runs to 1:40.4 -- 3.4 seconds of music
and a held logo before the 0.9s fade, which is the hold the owner asked
for (2026-11-12). Re-speak that line in another voice and the card has
to be re-rendered to match: the British read is 2.3s longer than the
American one, and keeping the old 12s card left a two-second hold that
reads as the file running out rather than the video ending.

A line starts a beat *before* the thing it describes. Narration that
arrives after the click is narration explaining what you just watched.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / VENUES / Post a Gig. Music at full strength. |
| 1 | 0:03.3 | "You need a band for Friday. Here's the whole job." | The venue's month. The empty Friday is clicked (5.6). |
| 2 | 0:07.6 | "Name it, set your hours, and say what the gig pays." | Title typed (8.5); end time 9 to 10 (11.3); pay 300 to 350 (14.1). |
| 3 | 0:15.0 | "Say who you're after — a band, a DJ, a trivia host — and the kind of night it is." | Live Band (16.4); Full Band, Rock, Indie (19–25). |
| 4 | 0:26.8 | "Need two acts? Add a second slot, with its own hours and its own pay." | Add Slot (28.3); slot 2 hours, pay and type at 3.4× (31–36). |
| 5 | 0:37.0 | "Or skip the guarantee and split the door instead." | Door Split clicked (38.3): guarantee 100 plus 20% of the door, then switched back (49.1). |
| 6 | 0:50.6 | "Anything they should know goes in the notes." | Notes field (51.8); the load-in line typed (53.7). |
| 7 | 0:55.5 | "Hold it for the acts you already know, and they get first refusal before anyone else sees it." | Hold Gig opens (57.1): preferred artists in order, 24 hours each. |
| 8 | 1:02.0 | "Or set it to recurring and create the same gig to repeat as many times as you want." | Recurring (63.5): Friday already ticked, ends after 6 (70.2). |
| 9 | 1:12.0 | "Post it and it's live to every artist within range of your venue. Now your preferred Artists can auto-book these gigs, filling your calendar for you." | Create Gig (73.9), then the month filling with the series at 1.4× to 82.9. |
| — | 1:23.7 | "You choose if you want to pay the artists directly after gigs, or automate payments through the site. Go to GigsFill dot com to get started today." | **Close card** (82.9–97.9, 15.0s) — hold, then a quick fade. Music back up. |

## Notes to self when cutting

* Line 9 ("Post it, and it's live") is the one that has to land.
  Everything before it is setup.
* **"No listing fee" was wrong** and the owner cut it (2026-11-12).
  There is no listing fee, but saying so invites "what IS the fee?" and
  then answers a question nobody asked. The line now says what is true
  and when: no monthly fees, a small fee per gig, charged **the day
  after it is played**. That timing is real -- `routes/gigs.py` sets the
  charge for the day after the gig at the venue's local
  `payment_processing_hour`, and the artist's transfer follows it.
* Line 5 used to be narration over a control that merely sat there.
  The owner wanted it clicked (2026-11-12) and was right: "split the
  door" means nothing until you have seen the guarantee and the
  percentage appear. It is switched back afterwards, so the gig still
  posts at the flat fee.
* **Do not click the day pill in the Recurring panel.** The gig's own
  weekday is ticked when the panel opens, so clicking it turns the only
  selected day OFF -- and the first take walked into the "select a day"
  alert on camera. Point at it instead.
* **"Click the night you want to fill" was cut.** It was written as line
  2 and the measured voice would not fit: line 1 runs four seconds, the
  click lands at 5.9s, so the instruction to click arrived after the
  click. The picture says it by itself. If it is ever wanted back, the
  opening beat on the calendar has to grow by about three seconds first
  — the words have to lead the action, not label it.
* Cue times are to the tenth of a second and are set from TWO measured
  things: the clip lengths, and `out/venue-post-a-gig-timing.json`,
  which the take writes down -- where every click really lands in the
  finished cut, after the head trim and the 1.5x and the open card.
  Numbers in the right-hand column are those landings.
* The body is played at **1.9x** now: the take runs 158s at 1x because
  Door Split, Hold and Recurring were added to it, and every click on
  this droplet costs about four seconds of Playwright that the product
  does not. `narrate.py` warns
  when a line runs into the next cue; that warning is how this was
  caught.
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
* **The speed-up is not a sales trick, and it has a ceiling.** Every
  click in the take costs about four seconds of Playwright driving a
  CPU-starved Chromium that is encoding 1080p in real time — time the
  product does not spend. 1.9× puts the pace back where the app actually
  runs. If that ever stops being true — if the app really is slow — the
  speed-up becomes a lie and the right fix is the app, not the
  `setpts`.
