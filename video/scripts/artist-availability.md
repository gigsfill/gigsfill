# ARTISTS · Availability

**Length:** target ~62s · **Audience card:** ARTISTS · **Feature card:** Availability

**Times are estimates until a take exists** — the real ones come from
`out/artist-availability-timing.json`.

**The subject is the Band Calendar, because that IS the Availability tab.**
`artist-book-gigs.html#availability-tab` holds exactly one thing,
`#bandCalendar` in `mode="band"` (`app/static/js/band-calendar.js`), and
nothing else. The other sense of the word — "I'm Available", telling one
venue you want one night — belongs to the Find Gigs video, which already
films the button and the bulk list. Two different gestures, and keeping
them in two videos is deliberate.

**Member days are SOFT, and lines 7 and 8 are the whole argument.** The
2026-10-05 pass removed the hard artist-level blackout, and the 2026-12-06
pass removed the last three `everyone_off` refusals, on the owner's own
reasoning: *"if one member is marked off, the band still might have a
different lineup they can play with ... regardless, the band is notified
and can make a decision"*. `member_availability.py`'s own module docstring
is the sentence the close is built from — *a four-piece whose drummer is
away is still a trio, and a trio whose bass player is away is still a
duo*. Nothing on screen or in the voice may suggest a mark blocks a
booking.

**What the video must NOT claim.** It does not say the venue never sees
this. The notice is artist-facing at all three surfaces (the booking
dialog, the offer email, the in-app offer row), and the venue is told
nothing about WHO is away — but `everyone_off` does still suppress the
venue's bulk ask, and the venue is told about that by name. That is one
clause too many for sixty seconds, and a flat "venues never see it" would
be false.

**The body is filmed and verified (2026-12-28); only the voice is
outstanding.** `out/artist-availability-body.mp4` is 87.4s at 1x and every
shot in it was checked on a contact sheet. The TTS quota on
`gemini-2.5-flash-preview-tts` (about ten requests a day, shared with the
other `plain`-styled videos) ran out before any of these nine lines could
be spoken, so the remaining work is: speak them, lay the cues below
against the measured clip lengths, and cut with `--from-body`. No
re-filming.

Where each shot lands, in the SPED body's clock after the `PLANS` entry,
plus the 3.4s open card -- these are the numbers the cues hang on:

| shot | video t |
|---|---|
| the Band Calendar, January, members' marks on it | ~5 |
| a day being marked | 15.1 |
| hovering a marked day; `.gfbc-detail` names who | 23.4 |
| the **All dates** list | 29.3 |
| **My Availability** on the profile (`mode="me"`) | 35.4 |
| the night opening on the calendar | 45.0 |
| **Some Of Your Line-Up Is Away**, naming all three | 53.4 |
| body ends | 72.8 |

**Line 7's shot is the "I'm Available" dialog, not the Book button**, and
that was found by filming rather than by reading. The only two callers of
`_membersOffNotice` in the tree are inside `gig-modal._gmMarkAvailable`;
the server's `members_off_notice` reaches the booking EMAIL and the in-app
offer row, so of the three surfaces CLAUDE.md names, the gig modal is not
one. A first take opened the right night and carried no warning at all.

Two things the shot therefore has to arrange, both in the database between
opens and with no reload (`fetchModalData` is a bare uncached `fetch`):
the venue set to `venue_books` with the act approved, since
`_availabilityBtn` draws at no other kind of venue -- and the act's
EXISTING availability row deleted, because `seed_availability` has already
declared it free for every open gig and the modal draws only the answer
not yet given, so the footer offered "Can't Play" and the button this shot
needs was correctly absent.

A line starts a beat *before* the thing it describes.

**Say:** GigsFill -> Gigs Fill

(The same rule the Getting Paid script carries, and for the same reason:
the camel case has no pronunciation the model can look up, so it guesses
-- *"sounds like its saying 'Gigs Fuel'"* (the owner, 2026-12-28). Line 1
contains the word, so the rule goes in BEFORE anything is spoken: a clip's
cache key includes the substitution, and adding it afterwards would spend
a second request on a line already paid for, against a quota of about ten
a day.)

| # | t | Narration | On screen |
|---|------|-----------|-----------|
| — | 0:00 | *(silence)* | **Open card** — GIGSFILL / ARTISTS / Availability. |
| 1 | 0:03.4 | "GigsFill allows artists to keep track of all members' availability. No more emails and texts back and forth between band members." | The **Availability** tab opening on the Band Calendar. |
| 2 | 0:12.0 | "Click a day you're gone. No reason needed." | A day being marked. |
| 3 | 0:16.0 | "Everyone in the band marks their own days, so you can see at a glance when you're all free." | The grid with several members' marks on it. |
| 4 | 0:22.0 | "Each square on a day is one member's initials. Hover one to see who's away." | The hover card naming a member. |
| 5 | 0:29.0 | "Or open All Dates for the whole list." | The **All dates** panel. |
| 6 | 0:33.0 | "Play in more than one band? Mark yourself off on your own profile and it covers every band you're in." | The same grid in `mode="me"` on the profile. |
| 7 | 0:40.0 | "A day somebody's away is not a wall. The booking still goes through — we warn you and name who's out." | The booking warning naming the member. |
| 8 | 0:48.0 | "Because a four-piece whose drummer is away is still a trio. You know your line-up. We don't." | Settling. |
| 9 | 0:55.0 | "If everyone keeps their availability current the band can book gigs with confidence." | Settling. |
| — | 1:02.0 | *(silence)* | **Close card** — logo, gigsfill.com, the artist CTA line. |
