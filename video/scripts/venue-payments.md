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

A line starts a beat *before* the thing it describes.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / VENUES / Payments. Music at full strength. |
| 1 | 0:03.4 | "GigsFill can pay artists directly after a gig, so you don't have to remember to do it later." | The calendar, then the **Payments** tab opening. |
| 2 | 0:09.0 | "Add a credit card or connect a bank account, and GigsFill handles the rest." | **Payment Method** — the card and bank controls. |
| 3 | 0:14.5 | "The day after the gig is played, we collect from the payment method on file." | **Upcoming** / Billing History. |
| 4 | 0:20.5 | "The artist is paid exactly what you posted. We don't take anything out of their fee." | **Who Pays the Artist**. |
| 5 | 0:27.0 | "Your fee is ten percent, and it drops on higher priced gigs." | Billing History rows. |
| 6 | 0:32.5 | "Every charge is listed here, with the night it paid for." | Billing History scrolled. |
| 7 | 0:38.0 | "No monthly fees. No subscriptions. You pay when somebody plays." | The tab, settling. |
| — | 0:44.0 | *(silence)* | **Close card** — logo, gigsfill.com, the venue CTA line. |
