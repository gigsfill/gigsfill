# VENUES · Your Artist Roster

**Length:** target ~78s · **Audience card:** VENUES · **Feature card:** Your Artist Roster

**Times are estimates until a take exists** — the real ones come from
`out/venue-artist-roster-timing.json`.

**Say:** GigsFill -> Gigs Fill

(The rule the Getting Paid and Availability scripts carry, for the same
reason: the camel case has no pronunciation the model can look up, so it
guesses — *"sounds like its saying 'Gigs Fuel'"* (the owner, 2026-12-28).
Lines 1 and 10 both contain the word, so the rule is in before anything is
spoken: the substitution is part of a clip's cache key, and adding it
afterwards spends a second request on a line already paid for.)

**The subject is `My Artists`, the venue calendar's third tab.** Three
sub-tabs (`My Preferred Artists`, `Search Artists`, `Invite Artists`), a
row per act carrying its status, and two panels that open per act — the
record (`Notes — <act>`) and `Past Gigs`. The video deliberately shows
only the first: both make the same point and the second would pad it.

**Three movements, which is what the owner's reordering produced.** Who is
on the list (2–5), what being on it gets them (6–7), and the record (8–9),
then the close. The ban line was moved up from last on his instruction, so
the video does not end on its most negative sentence.

**Line 7 is checked against the mechanism, in both halves.** The pay
override is applied as a **MAX** against the gig's own figure, so it can
only ever raise what an act is paid — *"a higher payout"* is literally
true and not a turn of phrase. The frequency override is narrowed to
*"book your venue more often"* on the owner's own edit, because the
artist-frequency limit governs an ARTIST SELF-BOOKING: at a `venue_books`
room `booking_mode.frequency_waived` waives it entirely, since every
booking there is one the venue chose and there is nothing left to protect
against. "Play your venue more often" would have claimed it does something
at every venue.

**Line 8 says "every night they cancelled" and lets the screen attribute
it.** `gig_cancelled_artists` records BOTH directions — the venue-cancels
branch writes a row too, so the re-blast does not reach the act just taken
off the night — and reading it as *"they cancelled"* prints a false mark on
an act who did nothing. `cancelled_by` is what the record renders; the
narration must not over-claim past it.

A line starts a beat *before* the thing it describes.

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / VENUES / Your Artist Roster. |
| 1 | 0:03.4 | "On your GigsFill page, all of your preferred artists are listed here, in one list." | The **My Artists** tab opening on **My Preferred Artists**. |
| 2 | 0:10.0 | "Artists ask to join your roster. Approve or deny, right here." | A row badged **Pending**; the cursor on **Approve**. |
| 3 | 0:15.5 | "Or, search for an act and invite them yourself." | The **Search Artists** sub-tab, a name typed, the **Invite** button. |
| 4 | 0:20.0 | "They get an email, and you can see you're waiting on them." | A row reading **Invitation Sent**, with **Withdraw Invitation** beside it. |
| 5 | 0:25.0 | "And if an act isn't right for your room, revoke them, or ban them from seeing your gigs at all." | The cursor on **Revoke**, then **Ban**. |
| 6 | 0:32.0 | "Once they're approved, they can book your open nights themselves — or you pick them, if that's how you run your room." | The approved rows. |
| 7 | 0:40.0 | "If you really like an artist, you can override your typical gig pay with a higher payout here. You can also override their Frequency Setting so they can book your venue more often." | The **Override Settings:** block on a row — **Pay:** filled in, then **Frequency: … days**. |
| 8 | 0:53.0 | "Every act keeps a record. Every gig they played, every night they cancelled — written down for you as it happens." | **Notes — The Harbor Lights** opening; dated lines, one marked **Recorded by GigsFill**. |
| 9 | 1:01.0 | "Add your own notes to any of it. Great crowd, turned up late, ask them back." | Typing into **Add a note**. |
| 10 | 1:07.5 | "Keeping track of your artists and past performances is a breeze with GigsFill." | Settling on the roster. |
| — | 1:13.5 | *(silence)* | **Close card** — logo, gigsfill.com, the venue CTA line. |
