# ARTISTS · Getting Paid

**Length:** target ~60s · **Audience card:** ARTISTS · **Feature card:** Getting Paid

**Times are estimates until a take exists** — the real ones come from
`out/artist-getting-paid-timing.json`.

**Claims checked before recording.** `platform_fee_artist_percent` is **0**,
so "GigsFill takes nothing out of artist pay" is the live setting.

**Line 1 is the owner's, and it is the honest version of a line I had wrong.**
A venue is not obliged to pay through GigsFill: `billing_mode` has a
`self_pay` arrangement, and a TBD night (`gigs.pay` NULL) is settled by the
venue directly after the show. So "you get paid the day after you play" is
true only of the nights GigsFill is paying, which is what the line now says.
The artist's own Payments tab knows which is which — it reads the
`transactions` row, the recorded fact of who paid, not the venue's current
arrangement.

**The tax line names Stripe deliberately.** The 1099-NEC UI was removed in
Jul 2026 because Stripe is a TPSO and issues **1099-K** directly to the
payee; `tax_1099s` holds zero rows and those endpoints are kept only for
legacy record recovery. So the form comes from Stripe, not from GigsFill,
and the script says so.

A line starts a beat *before* the thing it describes.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / ARTISTS / Getting Paid. |
| 1 | 0:03.4 | "Venues can choose to either pay you directly, or automatically through GigsFill. If they choose to pay you through GigsFill, you get paid the day after you play." | The **Payments** tab opening. |
| 2 | 0:12.1 | "Connect your payout account once. It goes straight to your bank." | **Payout Account** → Active. |
| 3 | 0:16.0 | "The venue is charged, and the money moves to you." | **Pending Payout**. |
| 4 | 0:19.9 | "GigsFill takes nothing out of artist pay. The venue covers our fee." | **Payout Summary**. |
| 5 | 0:24.6 | "Every gig you've played is listed here: what it paid, and when it landed." | **Earnings History**. |
| 6 | 0:29.4 | "By month, or by venue." | Earnings by Month / By Venue. |
| 7 | 0:32.4 | "Need to track who in the band gets paid what? Press Band Splits and it works out the shares for you. It doesn’t touch the payment — it’s just a simple way to keep your own record of who gets what." | The **Band Splits** column in Earnings History, the cursor clicking the button, the panel opening with the amount to divide. |
| 8 | 0:45.0 | "And your tax form comes from Stripe at the end of the year." | **Form 1099-K**. |
| — | 0:51.0 | *(silence)* | **Close card** — logo, gigsfill.com, the artist CTA line. |
