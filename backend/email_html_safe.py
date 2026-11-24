"""The one allowlist of template variables that carry composed HTML.

Four renderers substitute `{{var}}` into an email template body:

  * `email_service.EmailService.render_template` — most senders
  * `backend/scheduler.py:render_template`      — the blast loop
  * `backend/services/gig_hold.py:_render`      — hold offers / availability
  * `backend/payout_scheduler.py:_render_vars`  — the money emails

The first three HTML-escape every value by default, because the bodies
interpolate `{{artist_name}}` / `{{venue_name}}` / `{{title}}`, which are
self-set text (Jul 2026 audit E-C1: an artist named
`<img src=x onerror=...>` rendered live in every venue's inbox). A value
the dispatch layer has already composed — a link, a table of rows, a
pre-wrapped note — must NOT be escaped again, or the recipient sees
literal `&lt;a href=...&gt;` where the markup should be.

Each renderer used to carry its own hand-copied set with a "keep this in
sync" comment, and they drifted three times, every time the same way: a
key reached a template through a renderer whose copy had never heard of
it, and the email shipped with tags showing.

  * `slots_table_rows`  — escaped in `gig_hold` since the day
    `hold_offer_artist` shipped (fixed 2026-11-22).
  * `dates_table_rows`  — same renderer, found while adding it.
  * `venue_address_link` — on the `email_service` and `scheduler` lists
    since May 2026, never on `gig_hold`'s. Every hold offer and
    availability nudge mailed the artist a literal
    `<a href="https://www.google.com/maps/...">11119 Johnson Drive</a>`
    in its Address row (reported 2026-11-24).

So the set lives HERE, once, and each renderer references it instead of
restating it. `tests/test_email_html_safe_keys.py` fails if a renderer
grows a private copy again.

Membership means **"this string is already safe"**, not "escaping is
optional". A key only belongs here when the code that builds it escapes
every user-controlled value inside it before composing the markup.

This module imports nothing, deliberately: the renderers live in four
modules that import each other lazily to dodge cycles, and a shared
constant must not reintroduce one.
"""

# Keys ending in one of these are composed HTML / URLs by convention.
HTML_SAFE_SUFFIXES = ("_html", "_url", "_href")

HTML_SAFE_KEYS = frozenset({
    # Email Center body — pre-sanitized by venue_emails.py.
    "body",
    # Action links.
    "approve_url", "deny_url", "reset_url", "verify_url", "accept_url",
    "decline_url", "manage_url", "calendar_url", "profile_url",
    "stripe_url", "support_url", "all_clear_url", "prefs_url",
    # Pre-built blocks the dispatch layer assembles.
    "waitlist_message", "blast_message", "slot_times_html",
    "open_slots_html", "booked_slots_html", "artist_list_html",
    "gig_summary_html", "venue_logo_html", "artist_logo_html",
    # The contract-sign dispatch's own name for the slot table.
    "slots_html",
    # `<a href="https://www.google.com/maps/...">789 Main St</a>`, built in
    # email_dispatch._fetch_venue_detail_vars with `html.escape` on both
    # the visible text and the href. ~8 templates use it.
    "venue_address_link",
    # The affiliate "recommend" email: a pre-wrapped <p> block and a
    # leading ", Name" fragment, both escaped inside by affiliate.py.
    "personal_note", "recipient_greeting",
    # Entity-invitation callout <div>, escaped inside by entity_users.py.
    "personal_message_block",
    # Far-away-booking notices, pre-styled tables from email_dispatch.
    "far_notice_artist", "far_notice_venue",
    # A multi-act night's bill and one review button per act, from
    # gig_artists.py, every name escaped inside the wrapper.
    "artists_block", "review_buttons",
    # The availability reminder's date list — entirely our own formatted
    # dates, no user input reaches it.
    "marked_days_html",
    # A self-pay invoice's itemised rows, from self_pay_billing.py, which
    # escapes every value inside.
    "line_items",
    # `<tr>` blocks built in gig_hold for hold offers, the availability
    # nudge (per slot) and the multi-date ask (per night). Times and
    # figures, plus a gig title that `_multi_ask_vars` escapes itself.
    "slots_table_rows", "dates_table_rows",
})


def is_safe_key(key: str) -> bool:
    """True when `key`'s value is composed markup and must not be escaped."""
    return (key in HTML_SAFE_KEYS
            or any(key.endswith(sfx) for sfx in HTML_SAFE_SUFFIXES))
