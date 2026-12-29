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

**Say:** GigsFill -> Gigs Fill

(2026-12-28, the owner: *":07 and :09, voiceover sounds like its saying
"Gigs Fuel", needs to be "GigsFill"."* The camel case has no pronunciation
to look up, so the model guessed -- and guessed differently here than in
the other five videos. Splitting it for the SPEAKER only; the written word
is untouched. Every line below that contains it is re-spoken, which is why
the rule is per script and not global.)

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / ARTISTS / Getting Paid. |
| 1 | 0:03.4 | "Venues can choose to either pay you directly, or automatically through GigsFill. If they choose to pay you through GigsFill, you get paid the day after you play." | The **Payments** tab opening. |
| 2 | 0:12.3 | "Connect your payout account once. It goes straight to your bank." | **Payout Account** → Active. |
| 3 | 0:15.9 | "The venue is charged, and the money moves to you." | **Pending Payout**. |
| 4 | 0:19.7 | "GigsFill takes nothing out of artist pay. The venue covers our fee." | **Payout Summary**. |
| 5 | 0:24.4 | "Every gig you’ve played is listed here: what it paid, and when it landed." | **Earnings History**. |
| 6 | 0:29.4 | "Need to track who in the band gets paid what? Press Band Splits and it works out the shares for you. It doesn’t touch the payment — it’s just a simple way to keep your own record of who gets what." | The cursor clicking **Band Splits**, and the panel opening on the amount to divide with every member listed. |
| 7 | 0:38.9 | "And your tax form comes from Stripe at the end of the year." | Switching to **Legal/Taxes**. |
| 8 | 0:42.7 | "Click the Tax Information tab to fill out your W-9 information, or click Open Stripe Tax Center to log in to your Stripe page and look at your 1099 form." | The cursor clicking **Tax Information**; W-9 on file, then **1099-K & Tax Documents** and the **Open Stripe Tax Center** button. |
| 9 | 0:52.2 | "GigsFill simplifies the entire payment process if venues choose to use it." | Settling. |
| — | 0:57.7 | *(silence)* | **Close card** — logo, gigsfill.com, the artist CTA line. |
