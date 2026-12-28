# VENUES · Two Ways to Book

**Length:** target ~62s · **Audience card:** VENUES · **Feature card:** Two Ways to Book

Draft one. **The times below are estimates until a take exists** — the real
ones come from `out/venue-two-ways-to-book-timing.json`, which the take
writes down, and this table gets rewritten from it. The existing script
says the same thing in its own header and it is the rule, not a
formality: a video assembled first and narrated afterwards always has a
line that runs past its picture.

**Why this video exists.** The owner's words: *"bands Auto-book and
venues curate own calendar, collect availability then create own
calendar."* Those are the two shapes of the product, and a venue
deciding whether to sign up is really deciding which of them it wants.
Post a Gig showed the first; nothing showed the second.

**It must stay true to the switch's own copy**, which is already written
and already careful (`venue-create-gigs.html`, Booking Policies):

> **I book my own line-up — artists tell me when they're available
> instead of booking.** When ON: artists cannot book your gigs. They
> mark themselves available for the dates they can play, you see who is
> available for each night, and you choose who plays. Nobody is
> contacted or booked until you decide. When OFF: artists book your open
> slots directly, which is the normal GigsFill behavior.

Every line below is a plain reading of that. The narration must not
promise a third mode, must not say artists are "invited" in auto-book
(they see the gig on their own calendar), and must not say the venue is
"notified of applications" in curate mode (they are availability marks,
not applications).

**One honest omission.** At a curate venue the blasts and the weekly
digest are gated off (`not_venue_books_sql`), so those nights are not
emailed out to the radius. That is a true and useful fact and it does
not fit in sixty seconds; it belongs in the Email Center video.

**The music is the same track** (`music/BEJC_...mp3`, 106.8s), which a
~62s cut sits well inside — unlike Post a Gig, which had to speed its
body up to fit. **The voice is the same**: `Charon`, the `narrate.py`
default, no style prompt.

A line starts a beat *before* the thing it describes.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / VENUES / Two Ways to Book. Music at full strength. |
| 1 | 0:03.4 | "GigsFill books your room two ways. You pick which." | The month: open nights and booked ones side by side. |
| 2 | 0:07.4 | "By default, your preferred artists book your open slots themselves." | Still the month. |
| 3 | 0:11.2 | "You post the night, and the acts in range take it from there." | The month held; Settings opens at 14.2. |
| 4 | 0:15.4 | "If you want to pick which artists play a given night, turn this on, and nobody can auto-book your gigs." | **Booking Policies** — its own help text, held to read, then the switch is thrown at 20.8. |
| 5 | 0:23.0 | "Your Preferred Artists mark all of the nights that they can play." | The switch, now on. |
| 6 | 0:28.5 | "Then you open your calendar." | Back to the Calendar; the board opens. |
| 7 | 0:33.0 | "Every upcoming date shows which of your preferred artists are available to perform." | **Gig Line-Up** — every date, booked and open, with who has answered. |
| 8 | 0:40.0 | "Pick the act you want." | The night expanded: three acts, each with a slot and a **Pick** button. |
| 9 | 0:45.5 | "Nothing goes out until you press Finalize Calendar." | The picked act turns green; **Ready To Finalize** lights in the strip. |
| 10 | 0:50.0 | "Same calendar. Same gigs. You decide who's on it." | The board, settling. |
| — | 0:54.0 | *(silence)* | **Close card** — logo, gigsfill.com, the venue CTA line. |

---

**Draft three, cut to the take that shipped.** Times from
`out/venue-two-ways-to-book-timing.json`: Settings 14.7, the switch 19.2,
the line-up opened 33.5 and again 42.3, the night expanded 52.1 — all in
the finished cut's clock. Draft one's estimates spread ten lines over 55
seconds against a 33-second body and `narrate.py` said so outright; draft
two was re-timed to a take whose second half turned out to be wrong.

**Five things the takes taught, every one a product change this pipeline
had not caught up with:**

* The **Gig Line-Up tab does not exist** — it became a collapsible
  section at the top of the Calendar on 2026-12-04, and `?tab=lineup`
  renders nothing. Line 7 survives only because "open the line-up" is
  still literally what you do.
* The venue **opened on the Setup Checklist**: `pro_licensing` joined
  `VENUE_TASKS` on 2026-12-23 while `demo_env` seeded a hand-written list
  of three keys. Derived from the product now.
* **`networkidle` never settles** on the calendar, which polls.
* The disclosure **needs its open verified, not assumed**. One take put
  25 seconds of "see who's free for each date" over a shut panel.
* **The nights had no slots.** `deal_month` created gigs with no
  `gig_slots` rows, so the board read "0 open slots" and labelled every
  act **No Matching Slot** — under narration about picking one. A
  slotless gig is a real legacy shape; it is not what posting a night
  today produces, and it is certainly not what to film. One slot per
  night now, and the board reads "3 available · 1 open slot" with a Pick
  button on each act.

**Line 9 is the product's own sentence.** The board says *"Pick who you
want for each night — nothing is sent until you press Finalize Calendar,
so you can change your mind as often as you like."* The narration is a
plain reading of it, which is the house rule: no claim the product does
not keep.

---

**Draft four — the owner's revision notes, 2026-12-28.** Five changes, and
four of them are the same change: *say it over the thing it describes.*

* **"Hands-on rooms" is gone.** His words, and they are better than mine:
  *"If you want to pick which artists play a given night, turn this on,
  and nobody can auto-book your gigs."* It replaces draft three's lines 4
  AND 5 — one sentence that names the WANT, the gesture and the
  consequence, where I had a label ("hands-on rooms") followed by the
  half of the consequence that sounds like a threat ("nobody can book
  you"). **"auto-book" is his word too** and is worth keeping over
  "book": the switch's own copy says *artists cannot book your gigs*, and
  a venue reading that alone can hear it as *nobody can book this room at
  all*, which is the opposite of what a curate venue wants. "Auto-book"
  says which booking stops.
* **Ready To Finalize gets its own line** (*"show the Ready to Finalize
  bubble when we talk about it"*). Draft three said *"send the offer when
  you're ready"* over a board with nothing lit, which is the house
  failure: a sentence about a control that is not on screen reads as a
  product that does not have one. The line is now short enough to land
  while the bubble is up, and the pick that lights it happens first.
* **The help text is read BEFORE the switch is thrown, not after.** This
  is a product fact the pipeline had not caught up with:
  `saveVenueBookingMode` is a successful `PUT`, so
  `gf-reload-after-save.js` reloads the page about a second later. Every
  hold placed after the click was therefore filming the reload wipe the
  screen — two of the three blank `Month YYYY` stretches the owner saw at
  :19–38 were exactly that, and they are not a screenshot problem.
* **The third blank was the pick's reload**, the same mechanism one
  gesture later, and it is waited out rather than filmed.
* **The music starts its loud part at ~:34** (`BED_OFFSETS` opens the bed
  22s into the track) and the sub-bass drone under the last ten seconds
  is filtered out — see `record.py`. The close card is 6s, down from 9.

**And one thing the take taught that no amount of reading would have.**
`saveVenueBookingMode` opens with `if (!window._emailNotifLoaded) return;`
— so clicking the switch before the Email Center's own fetch has landed
moves it on screen, saves **nothing**, and reports nothing anywhere. The
flow now waits for that flag before touching it and then confirms the save
took by watching `body.dataset.gfBookingMode` go to `venue_books`, which
is the one place the server's own answer is published. Present is not
working; a switch that moves is not a switch that saved.
