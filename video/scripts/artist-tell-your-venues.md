# ARTISTS · Tell Your Venues

**Length:** target ~63s · **Audience card:** ARTISTS · **Feature card:** Tell Your Venues

**Times are estimates until a take exists** — the real ones come from
`out/artist-tell-your-venues-timing.json`.

**Say:** GigsFill -> Gigs Fill

**This is the only video in the set that ASKS for something**, and the
owner's reason is the measured state of the marketplace (2026-12-29):
**23 real artists, 2 real venues of which 1 is live, and ZERO open gigs at
a real live venue.** The acts are here and there is nothing for them to
book. His framing: *"imagine if your city's venues were all using GigsFill
and you as the artist could book your own calendar, no more emails, calls,
texts, begging for the venue to return your calls ... artists need to
drive this thing."*

**It ends on a real button.** `Recommend GigsFill` is in the user menu on
every page (`user-dropdown.js:openRecommendModal`) and takes a name, an
email and a note — `#recName`, `#recEmail`, `#recMessage`,
`#recSubmitBtn`. Its own copy already says what line 7 says: *"Know a
venue that books live music? Send them an invite — the email explains what
GigsFill is, so they don't need to know us already."*

**Line 8 promises NOTHING, and that is checked rather than assumed.** The
affiliate program was retired behind a switch in Oct 2026 and production
holds no `affiliate*` row in `platform_settings` at all, so there is no
commission to offer. Saying so out loud is also the point: an ask like
this dies the moment it sounds like an MLM, and *"no commission and no
catch"* is what makes the rest credible.

**Send is never pressed.** The demo's SMTP host is a closed port so
nothing could leave, but the shot wants the filled dialog, not a result
banner — the same decision as not picking a rail in Payments and not
pressing Confirm in the showcase announcement.

A line starts a beat *before* the thing it describes.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / ARTISTS / Tell Your Venues. |
| 1 | 0:03.4 | "Here's how booking usually goes. You email the venue. You call. You text. You wait." | The artist calendar, a month scrolling by. |
| 2 | 0:10.2 | "And if they ever get back to you, you do the whole thing again next month." | Still on the calendar. |
| 3 | 0:16.0 | "Now imagine every room in your city was on GigsFill." | The calendar, open nights drawn across it. |
| 4 | 0:20.8 | "One calendar. Every open night near you. You book the ones you want, yourself — and nobody has to call anybody back." | A gig opening; the **Book** button. |
| 5 | 0:29.6 | "That only happens if the venues know about it. And you're the one who knows them." | Settling on the calendar. |
| 6 | 0:35.4 | "Open the menu and hit Recommend GigsFill." | The user menu opening; the cursor on **Recommend GigsFill**. |
| 7 | 0:39.8 | "Their name, their email, and a line in your own words. We send the invite and explain the rest — they don't need to have heard of us." | The dialog, filled in, the cursor on **Send Recommendation**. |
| 8 | 0:49.6 | "There's no commission and no catch. The payoff is simpler than that: more rooms on here means more open nights for you." | Settling. |
| 9 | 0:58.4 | "Tell the rooms you already play. This only works if we build it together." | Settling. |
| — | 1:04.0 | *(silence)* | **Close card** — logo, gigsfill.com, the artist CTA line. |
