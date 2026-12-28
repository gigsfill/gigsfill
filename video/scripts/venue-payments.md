# VENUES · Payments

**Length:** target ~60s · **Audience card:** VENUES · **Feature card:** Payments

**The times below are estimates until a take exists** — the real ones come
from `out/venue-payments-timing.json`, which the take writes down, and this
table gets rewritten from it.

**Every number here was read off the live platform settings before it was
recorded**, which is the rule Section 21 sets for this series. On the day of
writing: `platform_fee_tiers` is `1000:10,2500:7.5,0:5`, so the venue's fee
is 10% of the first $1000, 7.5% of the next $1500 and 5% above that;
`platform_min_fee` is $10; `platform_max_fee` is 0, meaning no cap; and
`platform_fee_artist_percent` is **0**, which is what makes "the artist is
paid exactly what you posted" true rather than generous.
`payment_processing_hour` is 17, read in the VENUE's own timezone, which is
what "the day after the gig is played" means.

**The owner asked for the fee sentence to stay generic** rather than naming
a worked example: a line that says "three hundred and thirty" is a line that
goes stale the day the tiers move, and nothing fails when copy lies.

**What cannot be filmed, and why the script does not claim it.** The demo
instance has no Stripe keys — deliberately, because a demo that creates real
Stripe customers is a demo that bills somebody. `GET` of the saved card calls
`stripe.PaymentMethod.retrieve`, so a card cannot be shown attached. The
Payment Method section and its Add Card / connect-a-bank controls are real
and are what the line describes; the charges in Billing History are seeded
`transactions` rows, which is what that table really renders.

**The chooser is opened IN the page, and the reason is measured.** A native
`<select>` popup does not survive the capture: clicking it and taking a
`page.screenshot()` shows the option list perfectly, and the same click in a
RECORDED video shows the select closed with only its focus ring, because the
popup is browser chrome while the video is a screencast of the page surface.
Both were rendered and compared before this shot was built — a take designed
off the screenshot would have shipped a click that opens nothing. So the
flow sets the select's `size` and lets the element draw its own real
options, then puts `size` back.

**The Bank Account option is real.** It ships `hidden` and
`venueCheckAchAvailable` unhides it from the setup-intent's `ach_enabled`,
which this instance cannot answer. It is unhidden for the shot because
`ach_payments_enabled` is **'1'** in production — checked before filming it,
because showing a venue a rail it does not get is exactly the kind of claim
this series does not make.

A line starts a beat *before* the thing it describes.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / VENUES / Payments. Music at full strength. |
| 1 | 0:03.4 | "GigsFill can pay artists directly after a gig, so you don't have to remember to do it later." | The calendar, then the **Payments** tab opening. |
| 2 | 0:11.3 | "Add a credit card or connect a bank account, and GigsFill handles the rest." | **Payment Method** — the cursor reaches the chooser and it opens, both rails on screen: Credit or Debit Card, Bank Account. |
| 3 | 0:17.3 | "The day after the gig is played, we collect from the payment method on file." | The Payment Method section, settling. |
| 4 | 0:23.3 | "The artist is paid exactly what you posted. We don't take anything out of their fee." | **Who Pays the Artist**. |
| 5 | 0:29.6 | "Your fee is ten percent, and it drops on higher priced gigs." | Billing History rows. |
| 6 | 0:34.7 | "Every charge is listed here, with the night it paid for." | Billing History scrolled. |
| 7 | 0:39.5 | "No monthly fees. No subscriptions. You pay when somebody plays." | The tab, settling. |
| — | 0:45.7 | *(silence)* | **Close card** — logo, gigsfill.com, the venue CTA line. |

**Why these cues moved (2026-12-28).** The owner: *":09, voice over overlaps
each other"* — and it did, by **0.73s**: line 1 measures 6.33s against a
5.60s gap, while the later gaps carried +0.77, +0.97 and +1.25s of unused
air. Redistributing that slack at a flat ~0.45s between lines fixes the
overlap and costs the cut **nothing** — the last line now ends at 43.2s
where it used to end at 43.5s. The lesson is the one Section 21 already
states: cue times are ARITHMETIC over measured clip durations, and a table
of round numbers typed by hand is a table that will overlap somewhere.

**And the levels are balanced per clip.** The owner: *"some are louder and
sound a bit different."* Measured, the seven lines ranged **-15.2 to -21.2
LUFS, a 6 dB spread** — the TTS returns each clip at whatever level it
likes. `narrate.mix` now lifts or drops each one to -18 LUFS with PLAIN
GAIN, not `loudnorm`'s own normalization, because that compresses and
compression is exactly what makes one line sound different from the next;
an `alimiter` at -1 dBTP holds the ceiling, so a quiet line with a loud
transient is corrected by shaving the transient rather than by holding the
whole line down.
