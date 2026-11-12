# GigsFill feature videos

Short videos — roughly 45–75 seconds each — that show one feature of the
real product. Every one opens and closes on the same two cards, so a
viewer who sees three of them knows the shape of the fourth before it
starts.

Built here, in this repo, with the tools already on the droplet:
Chromium (Playwright), ffmpeg, and the app itself.

## What a video is made of

    [ open card ]  ~3s   black, logo, VENUES / ARTISTS, feature name
    [ body     ]  40-60s the real app, driven and recorded
    [ close card] ~4s    logo, gigsfill.com, one line of why
    + narration (voiceover track, laid over the whole thing)

### The cards — done

`cards.html` draws them; `make_cards.py` renders and encodes them.

    systemd-run --scope -q -p MemoryMax=1400M -p MemorySwapMax=0 \
      /opt/tools/pw-venv/bin/python video/make_cards.py \
        --audience VENUES --feature "Calendar" --slug venue-calendar

Writes `out/venue-calendar-open.mp4` and `out/venue-calendar-close.mp4`
(1920×1080, 30fps, H.264/yuv420p — the combination every player and
every upload form accepts without re-encoding).

Nothing in the card animates on its own. `renderCard(opts, t)` draws the
frame at exactly `t` seconds and the renderer screenshots it, so a
rebuild produces identical frames rather than whatever the browser
happened to have painted when the screenshot landed.

The close card's two lines come from `CTA` in `make_cards.py`, one set
per audience. They differ because the questions differ: a venue wants to
know what it costs, an artist wants to know whether there is anything
here for them. Both lines have to stay true — the venue fee is the live
`platform_fee_tiers` rate with a $5 minimum, and artists pay nothing.

### The body — the real app, not a mock-up

Recorded from a **local instance running against a scratch database**,
never production:

* production holds real artists' names and email addresses, and none of
  them agreed to appear in marketing;
* a seeded database can be given exactly the gigs the story needs — a
  month with the right mix of open, booked and partly-booked nights —
  instead of whatever today's data happens to look like;
* it can be driven as any account, including a venue's, which cannot be
  done against live data at all.

It is the same code and the same CSS, so it is the same product on
screen.

    video/demo_env.py   builds the scratch DB, starts the instance on
                        :8099, signs up the cast through the real
                        signup endpoint, and deals the month
    video/cursor.js     a cursor the recording can see (Playwright moves
                        a real mouse; nothing in the frame shows it)
    video/record.py     drives a flow and assembles the cut
    video/explore.py    for writing a flow: stand it up, click around,
                        dump what the page calls its buttons

Two things the scratch instance needs that a real account does not:
`email_verified`, and the rows that say the venue is set up (a card, tax
settings, the checklist's visit log). Without them a new account opens
on the Setup Checklist, which is a different video. The demo venue is
also `is_test`, which is the product's own flag for "this exists to be
shown to a real business".

Known artifact: `/api/stripe/venue/{id}/payment-method` 500s on the
demo instance because it has no Stripe keys. It is invisible on screen
and does not happen in production, where Stripe is configured.

Run a take:

    systemd-run --scope -q -p MemoryMax=2000M -p MemorySwapMax=0 \
      /opt/tools/pw-venv/bin/python video/record.py venue-post-a-gig

A failed take screenshots itself to `out/<slug>-FAILED.png`. The reason
is always on screen -- the first three failures here were a form
validation the flow had not satisfied, a hidden element matched by a
careless selector, and a login racing a redirect.

### The narration

Written here as `scripts/<slug>.md`: the spoken lines, and beside each
one the shot it plays over. The voice itself is generated outside this
box (Google AI Studio's free tier is what Dropcue used); drop the
resulting audio in as `scripts/<slug>.wav` and the assembly step lays it
over the cut.

Write the script first and cut to it. A video assembled first and
narrated afterwards always has a line that runs past its picture.

## House rules

* **No real user's data on screen.** Seeded demo accounts only.
* **No claim the product does not keep.** Prices come from
  `platform_settings`; "artists never pay a fee" is true and must stay
  true in the video if it ever stops being true in the product.
* **Show the real thing.** If a flow is slow or ugly, that is a reason
  to fix the flow, not to fake the recording.

## The slate

Six to start — the three things a venue asks and the three an artist
asks. The rest follow if these land.

| # | Audience | Feature        | What it shows                                        |
|---|----------|----------------|------------------------------------------------------|
| 1 | VENUES   | Post a Gig     | one night, pay, flyer, live in under a minute        |
| 2 | VENUES   | Calendar       | the month at a glance: open, booked, partly booked   |
| 3 | VENUES   | Payments       | charged after the gig, artist paid the next day      |
| 4 | ARTISTS  | Find Gigs      | your city, your radius, your instrument              |
| 5 | ARTISTS  | Showcases      | ask your own list who would come, take the number    |
| 6 | ARTISTS  | Getting Paid   | Stripe Connect, day after the gig, no fee            |

Later: Contracts, Email Center, Flyer Editor, Availability, Public
Profile, Multi-venue accounts, Tip Jar.
