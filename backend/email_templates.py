"""
Email Templates for GigsFill
=============================
Auto-generated from database via Admin > Export All.
Do not edit manually - changes will be overwritten on next export.
"""
import logging
import sqlite3
from datetime import datetime
logger = logging.getLogger("gigsfill.admin")

TEMPLATES = {

    # ── Payment trouble ──────────────────────────────────────────────
    # 2026-11-19. These five were hardcoded f-strings inside
    # payout_scheduler.py, which meant the whole payment-failure
    # conversation -- the one that decides whether an artist gets paid
    # and whether a venue keeps trading -- was the only user-facing mail
    # on GigsFill that admin could not read or edit. The owner's rule is
    # that EVERY communication to a user is a template here.
    #
    # The scheduler renders these through its own `_render_vars`, so
    # `{{#var}}...{{/var}}` sections work and every value is passed
    # already `html.escape()`'d by the caller. Money arrives as a plain
    # formatted string ("25.00"), never pre-wrapped in markup.
    #
    # Admin alerts are deliberately NOT here: `_send_admin_alert` and
    # `_notify_admins_of_suspension` mail the operator, who is the person
    # reading this file.
    # 2026-11-20. The owner asked for this unprompted: *"also think about
    # alerting venue user if they forget they put gigs draft and never
    # published"*. The in-app banner on the venue calendar is the primary
    # alert; this is the backstop for a venue that is not looking at the
    # page, and it deliberately only fires when a draft is close enough to
    # its date that publishing late COSTS something -- the open-gig blast
    # windows are 4w / 2w / 1w / 36h, so a date published inside four
    # weeks has already missed at least one of them.
    #
    # Templated, per the owner's standing rule: *"all communications to
    # users should be in email templates so I can always see what is going
    # out to all the users of gigsfill."*
    "venue_unpublished_drafts": {
        "subject": '{{draft_count}} unpublished gig(s) — artists cannot see them yet',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your calendar has unpublished dates</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}}, you saved <strong>{{draft_count}}</strong> gig(s) as drafts and they have not been published.{{#artist_books}} Artists cannot see them and cannot book them.{{/artist_books}}{{#venue_books}} Artists cannot see them, so nobody can mark themselves available and you have nobody to pick from.{{/venue_books}}</p>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>{{soon_count}}</strong> of them fall within the next four weeks \u2014 the soonest is <strong>{{soonest_date}}</strong>.{{#artist_books}} We send your open gigs to nearby artists four weeks, two weeks, one week and 36 hours before the date, so publishing late means fewer artists hear about it.{{/artist_books}}{{#venue_books}} You pick your own line-up, so no open-gig emails go out either way \u2014 but your artists cannot answer a date they cannot see, so a late publish is less time for them to tell you they are free.{{/venue_books}}</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr><td style="padding: 16px 20px; font-size: 14px; color: #4b5563;">
<strong style="color:#111827;">Unpublished gigs:</strong> {{draft_count}}<br>
<strong style="color:#111827;">Within 4 weeks:</strong> {{soon_count}}<br>
<strong style="color:#111827;">Soonest date:</strong> {{soonest_date}}
</td></tr>
</tbody>
</table>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Open your calendar and press <strong>Publish All Gigs</strong> on the banner at the top. If you meant to leave these unpublished, you can ignore this \u2014 we will only mention it again if a draft gets close to its date.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 8px 0;">
<tbody><tr><td style="background-color:#10b981;border-radius:6px;">
<a href="{{calendar_url}}" target="_blank" style="display:block;padding:12px 24px;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;">Review my calendar</a>
</td></tr></tbody>
</table>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    # 2026-12-23. The owner, having asked for licenses the venue can add
    # itself: *"we could add a simple alert system, that the user can check
    # for each row, send me an email and notification in the Activity
    # Center, that this license is expiring, renew now. Default this setting
    # as on, so the user is reminded that this license is expiring"*.
    #
    # ONE email per venue per sweep, listing every license that crossed a
    # threshold, rather than one per license -- a venue carrying four PROs
    # that renew together would otherwise get four. The spam shape this
    # avoids is recorded in `payout_scheduler`'s `remind_unfinalized_picks`
    # tombstone.
    #
    # `licenses_html` ends in `_html`, which is how
    # `email_html_safe.HTML_SAFE_SUFFIXES` tells all four renderers not to
    # escape it. `any_expired` / `all_future` are POSITIVE flags carrying
    # "1" or "", because there is no `{{^var}}` inverted pass and a nested
    # section mails as literal text (CLAUDE.md).
    "venue_pro_license_expiring": {
        "subject": 'Your {{soonest_name}} license {{soonest_phrase}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{#any_expired}}A performance license has expired{{/any_expired}}{{#all_future}}Time to renew a performance license{{/all_future}}</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}}, you asked us to remind you before your public performance licenses run out. Here is where they stand:</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr><td style="padding: 16px 20px; font-size: 14px; color: #4b5563; line-height: 1.8;">{{licenses_html}}</td></tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Renewing is between you and the PRO &mdash; GigsFill does not do it for you and does not check whether you have. Once it is renewed, open <strong>Settings &rarr; PRO Licensing</strong> and change the expiry date; that is what arms the next reminder.</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Maintaining the licenses your venue needs is the venue&rsquo;s own responsibility, and nothing on GigsFill is held up by this date. If you would rather not be reminded, untick <strong>Remind Me</strong> on that license.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 8px 0;">
<tbody><tr><td style="background-color:#10b981;border-radius:6px;">
<a href="{{settings_url}}" target="_blank" style="display:block;padding:12px 24px;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;">Open PRO Licensing</a>
</td></tr></tbody>
</table>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    # 2026-12-01: the venue's Monday-morning update. It is SENT weekly and
    # REPORTS 30 days, which the first draft's "Your week at ..." got wrong
    # in both the subject and the h1 -- the owner: *"venue update says Your
    # week at...but then says the next 30 days...change wording."* The
    # cadence now lives in a sentence of its own ("This lands every Monday
    # morning") and the headings name the window they actually cover.
    #
    # The owner, after asking
    # whether the venue was being mailed every night: *"ONce a week, update on
    # things, like the artist gets, gigs coming up over the next month, and, a
    # list of gigs that are unpublished or unbooked depending on the venue
    # user setting would be good to add."*
    #
    # `has_booked` / `has_gaps` are POSITIVE flags carrying "1" or "", because
    # there is no `{{^var}}` inverted pass and a count of "0" is a truthy
    # STRING to the renderer -- so `{{#booked_count}}` would keep the empty
    # section open on exactly the week it should close (CLAUDE.md).
    # `upcoming_html` / `gaps_html` end in `_html`, which is how
    # `email_html_safe.HTML_SAFE_SUFFIXES` knows not to escape them in any of
    # the four renderers.
    # 2026-12-01: the quiet week. The owner: *"artist update, should we send a
    # weekly update also, even when nothing is booked? add a reminder text in
    # it saying, if you know any venues that would benefit from gigsfill,
    # recommend them using the Recommend Gigsfill button... this way all
    # artists see gigsfill weekly even if not using it."*
    #
    # So an artist with nothing matching gets this instead of silence. It is a
    # real template, unlike the populated digest's hand-built body, precisely
    # because this is the one whose wording the owner said "or something like
    # that" about -- it has to be editable in admin without a deploy.
    #
    # 2026-12-01, second pass: it LEADS with the recommend ask now. The first
    # draft opened with "it is worth a look at your profile: your artist
    # type, the styles you play..." -- good advice when a badly-filled
    # profile is the problem, and the wrong advice here. The owner, asked
    # about it: *"im still testing, trying to get real venues on board!!"*
    # With one real venue on the platform, that paragraph sent artists to
    # fiddle with settings that cannot help and implied the gap was theirs.
    # The ask is the part that can change anything, so it is the headline and
    # the button; the profile hint survives as one line in the summary box,
    # where it is true without being the lede.
    #
    # That line also NAMED A SETTING THAT DOES NOT EXIST. It said "how far
    # you will travel" decides which gigs reach you; the owner, reading the
    # preview: *"We don't have a setting where they can say how far they
    # will travel."* He is right -- there is no travel/radius/distance
    # column on `artists` and no field for one anywhere. So the line now
    # names only things an artist can actually change, plus Preferred
    # Artist status, which is the real lever for a venue's calendar.
    # Telling somebody to adjust a control that is not there is the same
    # failure as a button the server refuses.
    #
    # 2026-12-03: `artists.calendar_radius_miles` now exists -- the "Mile
    # Radius (1-100)" box on the act's calendar -- and the digest's
    # nearby block reads it. That does NOT make the old sentence true,
    # and the reason is scope: the box sets how far the act LOOKS, while
    # every blast measures outwards from the VENUE's own `radius_miles`.
    # Who can reach the act is still the venue's decision, so the copy
    # must not go back to promising otherwise.
    # `test_the_update_is_weekly.py` holds the tripwire.
    #
    # What it recommends is always a VENUE. "Recommend GigsFill" sits in the
    # dropdown for every user, and a venue signup is the only one affiliate
    # credit has ever followed, so the copy must never say "or artists". It
    # also promises no commission: the affiliate program is retired behind a
    # switch, and the modal's own perk callout is hidden while it is.
    "artist_weekly_nothing_new": {
        "subject": 'No new gigs near {{subject_name}} this week',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Know a venue that should be on GigsFill?</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; nothing new matched you this week, and the honest reason is that we are still signing venues up. More rooms is what turns a quiet week into a full calendar, and the quickest ones to reach are the rooms you already play.</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Open the menu under your name in the top right of any page and choose <strong>Recommend GigsFill</strong>. We send them an invite that explains what GigsFill is, so they do not need to know us already &mdash; and you can add a line of your own about the room.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 28px 0;">
<tbody><tr><td style="background-color:#10b981;border-radius:6px;">
<a href="{{recommend_url}}" target="_blank" style="display:block;padding:12px 24px;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;">Recommend a venue</a>
</td></tr></tbody>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 8px 0;">
<tbody><tr><td style="padding: 16px 20px;">
<p style="margin: 0 0 8px 0; font-size: 14px; font-weight: 600; color: #111827;">This week, in short</p>
<p style="margin: 0 0 8px 0; font-size: 14px; line-height: 1.6; color: #4b5563;">No open gigs matched you in the next four weeks and nothing new has been booked. That covers every act on your account, in one email, and we look again every Monday morning.</p>
<p style="margin: 0; font-size: 14px; line-height: 1.6; color: #4b5563;">Worth a once-over if you have not lately: your <a href="{{profile_url}}" style="color: #3b82f6;">artist profile</a> decides which gigs can reach you at all &mdash; your artist type, the styles you play, the line-ups you can bring and the town you are based in. The other lever is asking a venue to make you a <strong>Preferred Artist</strong>, which opens their calendar to you directly.</p>
</td></tr></tbody>
</table>
<p style="margin: 20px 0 0 0; font-size: 13px; color: #6b7280; line-height: 1.5;">To change which notifications you receive &mdash; including turning this weekly update off &mdash; go to <a href="{{prefs_url}}" style="color: #3b82f6;">your notification preferences</a>.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    # 2026-12-01: the venue's quiet week. The owner: *"venue user should
    # also get a weekly update email even if nothing happening...again,
    # keep gigsfill in front of them"* -- the artist side's rule applied to
    # the venue, and the same deliberate break from `daily_digest.py`, where
    # silence is correct because it mails one operator.
    #
    # A venue reaches this state only with NOTHING in the next 30 days: no
    # bookings, no drafts, no open nights, no picks. So the message is not
    # "here is your week", it is "there is nothing for an artist to book",
    # and the action is putting dates up. `{{mode_note}}` says what happens
    # once they do, which differs completely by booking mode and is the
    # sentence a `venue_books` venue most needs (nothing publishes itself).
    # 2026-12-01: the in-platform showcase ask, to a venue that is already
    # on GigsFill. A real template, unlike the showcase feature's other
    # mail (the blast, the cold pitch and the confirmation are all
    # hand-assembled, labelled for the Email Log rather than templated) --
    # because this one is plain prose around the act's own message, which
    # is exactly what the owner's rule is for: *"all communications to
    # users should be in email templates so I can always see what is going
    # out to all the users of gigsfill."*
    #
    # `{{message}}` is the act's own words. It MUST be here: the member
    # path's notification carries a generated sentence, so without this the
    # artist types a message that reaches nobody. `{{headcount}}` is
    # phrased by `venue_pitch.headcount_line`, the only place the figures
    # are worded, and is empty until somebody has answered.
    "showcase_member_ask": {
        "subject": '{{artist_name}} is asking about {{when}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{artist_name}} is asking about {{when}}</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}} &mdash; <strong>{{artist_name}}</strong> would like to play {{when}} and has asked you through GigsFill. {{headcount}}</p>
{{#message}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-left: 3px solid #8b5cf6; border-radius: 0 7px 7px 0; margin: 0 0 20px 0;">
<tbody><tr><td style="padding: 14px 18px; font-size: 15px; line-height: 1.6; color: #4b5563;">{{message}}<div style="margin-top: 8px; font-size: 13px; color: #6b7280;">&mdash; {{artist_name}}</div></td></tr></tbody>
</table>
{{/message}}
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Open the request to see the night and set what it pays. Saying yes puts it on your calendar and offers the slot to them &mdash; they still have to accept, so nothing is booked behind your back.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 8px 0;">
<tbody><tr><td style="background-color:#10b981;border-radius:6px;">
<a href="{{reply_url}}" target="_blank" style="display:block;padding:12px 24px;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;">Open the request</a>
</td></tr></tbody>
</table>
<p style="margin: 18px 0 0 0; font-size: 13px; color: #6b7280; line-height: 1.5;">It is waiting in your Activity Center too, with an Approve button.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    "showcase_cancelled_venue": {
        "subject": '{{artist_name}} cancelled {{when}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{artist_name}} cancelled {{when}}</h1>
{{#said_yes}}
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}} &mdash; <strong>{{artist_name}}</strong> has cancelled the {{when}} showcase you said yes to. We have taken it off your calendar so you are not left holding a date for it.</p>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Nothing was booked and you owe nothing &mdash; no gig was created, so there is no charge and no payout.</p>
{{/said_yes}}
{{#not_answered}}
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}} &mdash; <strong>{{artist_name}}</strong> has cancelled the {{when}} showcase they asked you about, so there is nothing left to answer. We have taken the request out of your Activity Center.</p>
{{/not_answered}}
<p style="margin: 0 0 8px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">They can ask you about another night, and you can book them any time from your own calendar.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    "venue_weekly_nothing_new": {
        "subject": 'Nothing on the calendar at {{venue_name}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Nothing on the calendar</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}} &mdash; there is nothing on your calendar for the next {{window_days}} days: no bookings, no open nights, no drafts.{{#not_suspended}} Nothing reaches an artist until a date is up there, so this is the one thing worth five minutes.{{/not_suspended}}</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">{{mode_note}}</p>
{{#not_suspended}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 28px 0;">
<tbody><tr><td style="background-color:#10b981;border-radius:6px;">
<a href="{{calendar_url}}" target="_blank" style="display:block;padding:12px 24px;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;">Add dates to my calendar</a>
</td></tr></tbody>
</table>
{{/not_suspended}}
{{#suspended}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 28px 0;">
<tbody><tr><td style="background-color:#dc2626;border-radius:6px;">
<a href="{{payments_url}}" target="_blank" style="display:block;padding:12px 24px;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;">Sort out payment</a>
</td></tr></tbody>
</table>
{{/suspended}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 8px 0;">
<tbody><tr><td style="padding: 16px 20px;">
<p style="margin: 0 0 8px 0; font-size: 14px; font-weight: 600; color: #111827;">Know another venue that books live music?</p>
<p style="margin: 0; font-size: 14px; line-height: 1.6; color: #4b5563;">More rooms means more acts worth booking, for all of us. Open the menu under your name in the top right of any page and choose <strong>Recommend GigsFill</strong> &mdash; we send them an invite that explains what it is, so they do not need to know us already.</p>
</td></tr></tbody>
</table>
<p style="margin: 20px 0 0 0; font-size: 13px; color: #6b7280; line-height: 1.5;">To change which notifications you receive &mdash; including turning this weekly update off &mdash; go to <a href="{{prefs_url}}" style="color: #3b82f6;">your notification preferences</a>.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    "venue_weekly_update": {
        "subject": 'The next {{window_days}} days at {{venue_name}}: {{booked_count}} booked, {{attention_count}} still to fill',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 8px 0; font-size: 22px; font-weight: 600; color: #111827;">The next {{window_days}} days at {{venue_name}}</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>{{booked_count}}</strong> booked, and <strong>{{attention_count}}</strong> night(s) with nobody on them yet. This lands every Monday morning.</p>
{{#has_booked}}
<h2 style="margin: 0 0 4px 0; font-size: 15px; font-weight: 600; color: #111827;">Coming up</h2>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 24px 0;">
<tbody><tr><td style="padding: 8px 14px;">{{upcoming_html}}</td></tr></tbody>
</table>
{{/has_booked}}
{{#has_gaps}}
<h2 style="margin: 0 0 4px 0; font-size: 15px; font-weight: 600; color: #111827;">Still to fill</h2>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 24px 0;">
<tbody><tr><td style="padding: 8px 14px;">{{gaps_html}}</td></tr></tbody>
</table>
{{/has_gaps}}
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">{{mode_note}}</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 8px 0;">
<tbody><tr><td style="background-color:#10b981;border-radius:6px;">
<a href="{{calendar_url}}" target="_blank" style="display:block;padding:12px 24px;font-size:15px;font-weight:600;color:#ffffff;text-decoration:none;">Open my calendar</a>
</td></tr></tbody>
</table>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    "venue_charge_failed_retry": {
        "subject": '⚠️ Payment failed for your {{date}} gig — action required',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">⚠️ Payment failed</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi there, we tried to charge your card for the gig below and it was declined. Nothing is cancelled, and we will try again — but it needs a working card on file before the last attempt.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 16px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;" width="130">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Gig date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Amount due</td>
<td style="padding: 6px 0; font-size: 16px; color: #dc2626; font-weight: bold;">${{amount}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 18px 20px;">
<p style="margin: 0 0 8px 0; font-size: 15px; line-height: 1.55; color: #92400e; font-weight: 600;">Attempt {{attempt}} of {{max_attempts}}. We will retry tomorrow.</p>
<p style="margin: 0 0 0px 0; font-size: 14px; line-height: 1.55; color: #92400e; font-weight: 400;">If the last attempt also fails, your venue is suspended: hidden from artists, and blocked from posting, editing, booking, blasting and approving until it is resolved.</p>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Please update your payment card now. Log in and open your <strong>Payments</strong> tab.</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">The artists you have already booked are expecting to be paid for the nights they played. Fixing the card is what pays them — as soon as a working card is on file, every charge we could not collect is retried automatically.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "venue_suspended_payment": {
        "subject": '🚫 {{venue_name}} is suspended — payment issue',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">🚫 Your venue is suspended</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi there, we were not able to collect payment for <strong>{{venue_name}}</strong> after {{max_attempts}} attempts, so the account is now <span style="color:#dc2626;font-weight:700;">suspended</span>.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 16px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;" width="130">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Reason</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{reason}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fef2f2; border: 1px solid #fca5a5; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 18px 20px;">
<p style="margin: 0 0 8px 0; font-size: 15px; line-height: 1.55; color: #991b1b; font-weight: 600;">While suspended:</p>
<ul style="margin: 0; padding: 0 0 0 20px; color: #991b1b; font-size: 14px; line-height: 1.7;">
<li>Your venue profile is hidden from artists</li>
<li>Your gigs are not visible in search results</li>
<li>You cannot post new gigs, edit gigs, book artists, approve bookings or send blasts</li>
<li>Artists with booked gigs have been notified of the payment issue</li>
</ul>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>Your existing bookings are not cancelled.</strong> Those artists keep their dates and are still expected to play &mdash; and you still owe them for any night they have already played. Cancelling and messaging stay available to you throughout, as does your profile and your Payments tab.</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">To reactivate, log in and add a valid payment method in your <strong>Payments</strong> tab. Everything is restored immediately, and any charge we could not collect is retried automatically, which pays the artists who are waiting.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "artist_venue_charge_failed": {
        "subject": 'Payment issue — {{venue_name}} gig on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">⚠️ Payment issue</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, we were unable to collect payment from <strong>{{venue_name}}</strong> for your gig after multiple attempts, so your payout has not gone out yet.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 16px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;" width="130">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Gig date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{#owed_amount}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Your Payout</td>
<td style="padding: 6px 0; font-size: 16px; color: #dc2626; font-weight: bold;">{{owed_amount}}</td>
</tr>{{/owed_amount}}
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fef2f2; border: 1px solid #fca5a5; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 18px 20px;">
<p style="margin: 0 0 0px 0; font-size: 14px; line-height: 1.55; color: #991b1b; font-weight: 400;">Reason: {{reason}}</p>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">We have suspended the venue&rsquo;s account: they are hidden from artists and cannot post, book or blast until this is resolved. The moment they add a working payment method, the charge is retried automatically and you are paid.</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>Please also reach out to the venue directly.</strong> You played the gig and they owe you for it &mdash; a message from you is often what gets the card updated. Your message thread for this gig is on the gig in your GigsFill calendar. If you get nowhere, reply to this email and we will step in.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "artist_venue_suspended_upcoming": {
        "subject": 'Heads up about your {{date}} gig at {{venue_name}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Heads up about your {{date}} gig</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi, we could not collect payment from <strong>{{venue_name}}</strong> for a recent gig, and their account is now suspended. You have a booking with them on <strong>{{date}}</strong>.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 16px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;" width="130">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Gig date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f0f9ff; border: 1px solid #7dd3fc; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 18px 20px;">
<p style="margin: 0 0 6px 0; font-size: 15px; line-height: 1.55; color: #075985; font-weight: 600;">That gig has not been cancelled and your agreement still stands.</p>
<p style="margin: 0 0 0px 0; font-size: 14px; line-height: 1.55; color: #075985; font-weight: 400;">We are telling you now rather than the morning after you play.</p>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">What we would suggest: confirm the date directly with the venue, and get a word from them about payment. If you would rather not play it, contact GigsFill support and we will help you out of it without penalty.</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">If the venue sorts their payment method out, the suspension lifts automatically and nothing about your booking changes.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    # ── the demo-request thread ───────────────────────────────────────
    # 2026-12-26/27. These seven were f-string bodies in
    # `routes/demo_requests.py` -- the last user-facing mail in `routes/`
    # outside the template system, and the ONLY GigsFill email a
    # prospective venue ever sees, since they have no account yet.
    #
    # They were DARK (`#0f1419` body, `#151b28` card, Jul 2026 rebrand)
    # while all other templates are light, and CLAUDE.md states the rule
    # they were breaking: *an email body is NOT a splash page ... read in
    # mail clients, light on purpose*. The owner's 2026-12-27 call was to
    # bring them into the house shell rather than teach this file a second
    # one, so `_carries_its_own_shell`, the detail-row rule and the
    # two-canonical-buttons rule each have exactly one thing to reason
    # about and nobody adding the next demo email has to pick.
    #
    # The confirmation is THREE templates rather than one with a `mode`
    # branch, because its flavors differ in subject AND headline and the
    # owner has to be able to read each on its own:
    #   demo_confirmed           -- first booking
    #   demo_time_changed_by_us  -- we moved it; leads with the apology
    #   demo_rebooked            -- the prospect moved it; no apology
    #
    # The composed keys are named so `email_html_safe.is_safe_key()` lets
    # them through unescaped: `*_html` for the blocks (`prior_slot_html`,
    # `message_html`, `suggested_html`, `meeting_line_html`,
    # `calendar_buttons_html`) and `*_url` for the links. Everything else
    # -- the prospect's own name, the admin's free-text message, the
    # formatted time -- is escaped by the renderer, which is
    # `gig_hold._render`, the one carrying the whole safe-key rule rather
    # than a fourth copy of it.
    #
    # There is deliberately no separator <tr>: three identical rule rows
    # per template tripped `test_no_template_repeats_any_identical_table_
    # row`, so the border sits on the section label instead.
    "demo_confirmed": {
        "subject": 'Your GigsFill demo is confirmed — {{slot_human}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your demo is scheduled</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{name}},</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Your GigsFill demo is scheduled for:</p>{{prior_slot_html}}<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f5f3ff; border: 1px solid #ddd6fe; border-radius: 6px; margin: 0 0 20px 0;"><tbody><tr><td style="padding: 16px 20px; text-align: center;"><p style="margin: 0 0 4px 0; font-size: 12px; font-weight: 600; color: #6d28d9; text-transform: uppercase; letter-spacing: 0.08em;">Confirmed time</p><p style="margin: 0; font-size: 20px; font-weight: 700; color: #111827;">{{slot_human}}</p></td></tr></tbody></table>{{meeting_line_html}}<p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Add to your calendar</p>{{calendar_buttons_html}}<p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Questions before the demo?</p><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Send us a note and we'll reply by email &mdash; handy if you cannot get into the call.</p><p style="margin: 0 0 20px 0;"><a href="{{message_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Message us</a></p><p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Need to change something?</p><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><a href="{{reschedule_url}}" style="color: #6d28d9;">Change the time</a> &nbsp;&middot;&nbsp; <a href="{{cancel_url}}" style="color: #dc2626;">Cancel the demo</a></p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "demo_time_changed_by_us": {
        "subject": 'Your GigsFill demo — time changed — {{slot_human}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">We had to change your demo time</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{name}},</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Sorry for the shuffle &mdash; something came up on our end and we had to move your GigsFill demo to a different one of your preferred times.</p>{{prior_slot_html}}<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f5f3ff; border: 1px solid #ddd6fe; border-radius: 6px; margin: 0 0 20px 0;"><tbody><tr><td style="padding: 16px 20px; text-align: center;"><p style="margin: 0 0 4px 0; font-size: 12px; font-weight: 600; color: #6d28d9; text-transform: uppercase; letter-spacing: 0.08em;">New confirmed time</p><p style="margin: 0; font-size: 20px; font-weight: 700; color: #111827;">{{slot_human}}</p></td></tr></tbody></table>{{meeting_line_html}}<p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Add to your calendar</p>{{calendar_buttons_html}}<p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Questions before the demo?</p><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Send us a note and we'll reply by email &mdash; handy if you cannot get into the call.</p><p style="margin: 0 0 20px 0;"><a href="{{message_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Message us</a></p><p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Need to change something?</p><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><a href="{{reschedule_url}}" style="color: #6d28d9;">Change the time</a> &nbsp;&middot;&nbsp; <a href="{{cancel_url}}" style="color: #dc2626;">Cancel the demo</a></p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "demo_rebooked": {
        "subject": 'Your new GigsFill demo time is confirmed — {{slot_human}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your new demo time is confirmed</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{name}},</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Thanks for the update &mdash; we have confirmed one of your new preferred times.</p>{{prior_slot_html}}<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f5f3ff; border: 1px solid #ddd6fe; border-radius: 6px; margin: 0 0 20px 0;"><tbody><tr><td style="padding: 16px 20px; text-align: center;"><p style="margin: 0 0 4px 0; font-size: 12px; font-weight: 600; color: #6d28d9; text-transform: uppercase; letter-spacing: 0.08em;">Updated time</p><p style="margin: 0; font-size: 20px; font-weight: 700; color: #111827;">{{slot_human}}</p></td></tr></tbody></table>{{meeting_line_html}}<p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Add to your calendar</p>{{calendar_buttons_html}}<p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Questions before the demo?</p><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Send us a note and we'll reply by email &mdash; handy if you cannot get into the call.</p><p style="margin: 0 0 20px 0;"><a href="{{message_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Message us</a></p><p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Need to change something?</p><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><a href="{{reschedule_url}}" style="color: #6d28d9;">Change the time</a> &nbsp;&middot;&nbsp; <a href="{{cancel_url}}" style="color: #dc2626;">Cancel the demo</a></p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "demo_reminder_today": {
        "subject": 'Your GigsFill demo is today — {{slot_human}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your demo is today</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{name}},</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Quick reminder &mdash; your GigsFill demo is scheduled for later today:</p><table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f5f3ff; border: 1px solid #ddd6fe; border-radius: 6px; margin: 0 0 20px 0;"><tbody><tr><td style="padding: 16px 20px; text-align: center;"><p style="margin: 0 0 4px 0; font-size: 12px; font-weight: 600; color: #6d28d9; text-transform: uppercase; letter-spacing: 0.08em;">Today at</p><p style="margin: 0; font-size: 20px; font-weight: 700; color: #111827;">{{slot_human}}</p></td></tr></tbody></table>{{meeting_line_html}}<p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Add to your calendar</p>{{calendar_buttons_html}}<p style="margin: 0 0 4px 0; padding-top: 20px; border-top: 1px solid #eee; font-size: 12px; font-weight: 600; color: #6b7280; text-transform: uppercase; letter-spacing: 0.06em;">Need to change something?</p><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><a href="{{reschedule_url}}" style="color: #6d28d9;">Change the time</a> &nbsp;&middot;&nbsp; <a href="{{cancel_url}}" style="color: #dc2626;">Cancel the demo</a></p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "demo_declined": {
        "subject": 'About your GigsFill demo request',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">About your demo request</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{name}},</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Thanks for asking for a GigsFill demo. We were not able to make any of the times you picked work.</p>{{message_html}}{{suggested_html}}<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">If you would still like to see GigsFill, pick a new time and we will take it from there.</p><p style="margin: 0 0 20px 0;"><a href="{{revive_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Pick a new time</a></p><p style="margin: 0 0 24px 0; font-size: 13px; color: #6b7280;">That opens the same three-slot picker on gigsfill.com, with your details already filled in.</p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "demo_cancelled_by_us": {
        "subject": 'Your GigsFill demo has been cancelled',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your demo has been cancelled</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{name}},</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">We have had to cancel your GigsFill demo. Sorry for the inconvenience.</p>{{prior_slot_html}}{{message_html}}<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">You can book a new time whenever suits you.</p><p style="margin: 0 0 20px 0;"><a href="{{revive_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Book a new time</a></p><p style="margin: 0 0 24px 0; font-size: 13px; color: #6b7280;">That opens the same three-slot picker on gigsfill.com, with your details already filled in.</p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "demo_cancel_acknowledged": {
        "subject": 'Your GigsFill demo is cancelled',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your demo is cancelled</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{name}},</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">That is done &mdash; your GigsFill demo is cancelled and nobody will be expecting you.</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">If you change your mind, you can book a new time whenever you like.</p><p style="margin: 0 0 20px 0;"><a href="{{revive_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Book a new time</a></p><p style="margin: 0 0 24px 0; font-size: 13px; color: #6b7280;">That opens the same three-slot picker on gigsfill.com, with your details already filled in.</p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "demo_admin_message": {
        # The eighth, and found by the sweep rather than by reading: a
        # sixth prospect-facing sender hiding in `admin_send_message`.
        # It was already LIGHT -- it never got the Jul 2026 dark rebrand --
        # but it was a bare `<div>` with no logo and no footer, so a
        # prospect got an unbranded note in the middle of a branded thread.
        #
        # `message_html` is the admin's own words, escaped by `_demo_quote`
        # and carrying `white-space: pre-wrap` so the line breaks they
        # typed survive; without it a three-paragraph note arrives as one
        # run-on sentence.
        "subject": 'A message about your GigsFill demo',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">A message about your demo</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{name}},</p>{{message_html}}<p style="margin: 0 0 20px 0;"><a href="{{reply_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Reply</a></p><p style="margin: 0 0 24px 0; font-size: 13px; color: #6b7280;">Or just reply to this email &mdash; it reaches us either way.</p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "account_verification_missed": {
        # 2026-12-27. The apology for the 2026-10-14 outage, which dropped
        # four signup verification emails to real people (changelog
        # 2026-10-14f). That entry fixed the CAUSE and never remediated the
        # victims: nobody re-sent, and two of the four are still unverified
        # two and a half months later, one of them having reset their
        # password and logged in since without ever being told why their
        # account was half-finished.
        #
        # **Measured before it was written.** Of the four, #43 and #45 have
        # since verified on their own, so they must NOT receive this -- an
        # apology for an email somebody evidently did get is the
        # accurate-sounding sentence saying the opposite of the truth. The
        # honest audience is the users who were inside the outage window
        # AND are still unverified, which is TWO.
        #
        # Deliberately NOT sent to every unverified user. One other
        # account (uid 41) signed up three days BEFORE the outage and is
        # also unverified; we have no evidence their mail failed, so
        # telling them "we never sent it" would be a guess dressed as a
        # fact. They want the ordinary `email_verification` re-send.
        #
        # There is deliberately NO automated sender for this. It is a
        # one-off apology for a specific, closed incident, and a scheduler
        # job that mails an apology on a timer is how one person gets it
        # four times.
        "subject": 'We owe you an apology — your GigsFill account was never finished',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">We owe you an apology</h1><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{user_name}},</p><p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">You created a GigsFill account on <strong>{{signup_date}}</strong>, and we never sent you the email that would have finished setting it up. That was a fault on our end, not anything you did &mdash; and because the email never left our system, there was no way for you to know it was missing.</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">We are sorry it has taken us this long to notice.</p><table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f5f3ff; border: 1px solid #ddd6fe; border-radius: 6px; margin: 0 0 24px 0;"><tbody><tr><td style="padding: 18px 20px;"><p style="margin: 0 0 6px 0; font-size: 15px; line-height: 1.55; color: #5b21b6; font-weight: 600;">Your account is still here.</p><p style="margin: 0; font-size: 14px; line-height: 1.55; color: #5b21b6;">Nothing was lost. Your profile and anything you set up are exactly as you left them &mdash; the only thing missing is this one click.</p></td></tr></tbody></table><p style="margin: 0 0 20px 0;"><a href="{{verify_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Confirm my email address</a></p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">That link works for the next {{link_window}}. If it has expired by the time you get to it, sign in and we will send you a fresh one straight away.</p><p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">And if you would rather we closed the account, just reply to this email and we will take care of it.</p><p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— John, GigsFill</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "artist_connect_account_action_needed": {
        # 2026-12-26. This was an f-string in
        # `services/connect_health._maybe_email_artist`, the last
        # user-facing body in that module, and it is the one-of-two-call-
        # sites shape again: the 2026-11-19 sweep that put every sender in
        # `payout_scheduler.py` behind `_render_template` was scoped to
        # THAT file, and this sibling -- which mails the same artists about
        # the same money, off the same scheduler unit -- was invisible to
        # it. The sweep in `test_a_suspension_that_actually_suspends.py`
        # section 12 is likewise scoped to `payout_scheduler`.
        #
        # Distinct from `artist_payout_onboarding_required`, which is the
        # artist who never FINISHED Stripe onboarding while a payout is
        # waiting. This one is an account that WAS working and has gone
        # unhealthy -- Stripe is asking for something new -- so it names
        # what is being asked for (`requirements_sentence`) and carries a
        # fresh AccountLink. The link is minted per send and is single-use
        # with a ~10-minute life, which is why the body must not promise it
        # keeps working; it says "opens Stripe's secure form", not "click
        # whenever".
        #
        # `payout_scheduler._render_vars` does NOT escape, unlike the three
        # other renderers, so `artist_name` and `requirements_sentence` are
        # escaped by the CALLER. `action_url` ends in `_url` and is a safe
        # key by suffix.
        "subject": 'Action needed: your GigsFill payout account',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your payout account needs an update</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, your Stripe payout account linked to GigsFill needs a quick update before we can send you future payouts. {{requirements_sentence}}</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 18px 20px;">
<p style="margin: 0 0 6px 0; font-size: 15px; line-height: 1.55; color: #92400e; font-weight: 600;">Nothing you have earned is lost.</p>
<p style="margin: 0 0 0px 0; font-size: 14px; line-height: 1.55; color: #92400e; font-weight: 400;">Any payout already scheduled stays scheduled. It is sent as soon as Stripe has what it is asking for.</p>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 24px 0;"><a href="{{action_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Complete account setup</a></p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">This link opens Stripe&rsquo;s secure form. We don&rsquo;t see or store any of the information you submit there &mdash; it goes directly to Stripe.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "artist_connect_account_final_notice": {
        # 2026-12-26, found while converting the sibling above: the SECOND
        # f-string body in `services/connect_health.py`, and the more
        # serious of the two -- it tells an artist their payouts have been
        # PAUSED after 30 days of an incomplete Stripe account, and that
        # venues booking them will see a warning.
        #
        # The red panel is deliberate and so is what it says. The escalation
        # is automatic in both directions: `_auto_suspend` clears
        # `stripe_connect_onboarding_complete`, and the next healthy audit
        # puts it back with nobody at GigsFill involved. An artist reading a
        # final notice needs that in the email, or the only visible way out
        # looks like asking us.
        #
        # Same escaping rule as its sibling: `_render_vars` does not escape,
        # the caller escapes `artist_name`, and `action_url` is safe by its
        # `_url` suffix and must not be.
        "subject": '\u26a0 Final notice: your GigsFill payout account',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Final notice: payouts are paused</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, your GigsFill payout account has been incomplete for over 30 days. We have paused new payouts to this account until it is resolved, and venues booking you after today will see a warning.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fef2f2; border: 1px solid #fca5a5; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 18px 20px;">
<p style="margin: 0 0 6px 0; font-size: 15px; line-height: 1.55; color: #991b1b; font-weight: 600;">This reverses itself the moment Stripe is satisfied.</p>
<p style="margin: 0 0 0px 0; font-size: 14px; line-height: 1.55; color: #991b1b; font-weight: 400;">Once Stripe verifies your information your account is reinstated automatically. Nothing is needed from us.</p>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 24px 0;"><a href="{{action_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Complete account setup now</a></p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">If you are stuck, reply to this email and we will help.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "artist_payout_onboarding_required": {
        "subject": 'Action required: finish your payment setup to get paid',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Finish your payment setup</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, payment for your gig has been collected from the venue, but we cannot send your payout yet &mdash; your Stripe payout account is not fully set up.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 18px 20px;">
<p style="margin: 0 0 6px 0; font-size: 15px; line-height: 1.55; color: #92400e; font-weight: 600;">Your money is not lost. It is held and waiting.</p>
<p style="margin: 0 0 0px 0; font-size: 14px; line-height: 1.55; color: #92400e; font-weight: 400;">Log in, open your Payments tab, and complete Stripe Connect onboarding. The payout is sent automatically once you do.</p>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Stripe needs this to send money to your bank, and GigsFill never sees your bank details. It usually takes a couple of minutes.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">— The GigsFill Team</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },

    # ── Self-pay billing ──────────────────────────────────────────
    # A self-pay venue pays its artists directly, so the ONLY money
    # GigsFill takes from them is the monthly platform fee. TWO emails,
    # not three: the itemised receipt after the charge, and one notice
    # when the card fails -- that one covers both the retry and the
    # final suspension through {{#suspended}}, because the facts are the
    # same and two templates meant two places to keep them straight.
    #
    # Both say plainly that the venue's artists are unaffected. A billing
    # email from the platform their artists are booked through otherwise
    # reads as a gig being at risk.
    #
    # {{line_items}} arrives as rendered HTML from
    # services/self_pay_billing.py and is on the scheduler's
    # _SCHED_HTML_SAFE_KEYS list; every value inside it is escaped there.
    "self_pay_invoice_paid": {
        "subject": "GigsFill fees for {{period_label}} — {{amount}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 600px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your GigsFill fees for {{period_label}}</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">{{venue_name}} &mdash; here&#39;s what was charged, and what it was for. You pay your artists directly, so this covers only the platform fee on the bookings you made through GigsFill. <strong>Nothing here is artist pay.</strong></p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="border-collapse:collapse;margin:0 0 8px 0;">
<thead>
<tr>
<th align="left" style="padding:0 8px 7px 0;font-size:11px;letter-spacing:0.05em;text-transform:uppercase;color:#9ca3af;font-weight:600;border-bottom:1px solid #e5e7eb;">Gig</th>
<th align="left" style="padding:0 8px 7px 8px;font-size:11px;letter-spacing:0.05em;text-transform:uppercase;color:#9ca3af;font-weight:600;border-bottom:1px solid #e5e7eb;">Artist</th>
<th align="right" style="padding:0 0 7px 8px;font-size:11px;letter-spacing:0.05em;text-transform:uppercase;color:#9ca3af;font-weight:600;border-bottom:1px solid #e5e7eb;">Fee</th>
</tr>
</thead>
<tbody>
{{line_items}}
<tr>
<td style="padding:11px 8px 0 0;font-size:14px;color:#111827;font-weight:600;border-top:2px solid #e5e7eb;">{{fee_count}} booking{{fee_plural}}</td>
<td style="padding:11px 8px 0 8px;border-top:2px solid #e5e7eb;"></td>
<td align="right" style="padding:11px 0 0 8px;font-size:18px;color:#111827;font-weight:700;border-top:2px solid #e5e7eb;">{{amount}}</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Charged on {{charged_on}}. It appears on your statement as <strong>{{descriptor}}</strong>.</p>
<a href="{{payments_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">See these bookings</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0 0 6px 0; color: #6b7280; font-size: 12px; text-align: center;">Questions about any line on this? Reply to this email.</p>
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "self_pay_invoice_failed": {
        "subject": "Card declined — GigsFill fees for {{period_label}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 600px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{#suspended}}Your venue has been paused{{/suspended}}{{#retrying}}We couldn&#39;t charge your card{{/retrying}}</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">{{venue_name}} &mdash; the card on file was declined for your {{period_label}} platform fees.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="border-collapse:collapse;margin:0 0 8px 0;">
<thead>
<tr>
<th align="left" style="padding:0 8px 7px 0;font-size:11px;letter-spacing:0.05em;text-transform:uppercase;color:#9ca3af;font-weight:600;border-bottom:1px solid #e5e7eb;">Gig</th>
<th align="left" style="padding:0 8px 7px 8px;font-size:11px;letter-spacing:0.05em;text-transform:uppercase;color:#9ca3af;font-weight:600;border-bottom:1px solid #e5e7eb;">Artist</th>
<th align="right" style="padding:0 0 7px 8px;font-size:11px;letter-spacing:0.05em;text-transform:uppercase;color:#9ca3af;font-weight:600;border-bottom:1px solid #e5e7eb;">Fee</th>
</tr>
</thead>
<tbody>
{{line_items}}
<tr>
<td style="padding:11px 8px 0 0;font-size:14px;color:#111827;font-weight:600;border-top:2px solid #e5e7eb;">{{fee_count}} booking{{fee_plural}}</td>
<td style="padding:11px 8px 0 8px;border-top:2px solid #e5e7eb;"></td>
<td align="right" style="padding:11px 0 0 8px;font-size:18px;color:#111827;font-weight:700;border-top:2px solid #e5e7eb;">{{amount}}</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Reason given: <em>{{reason}}</em></p>
{{#suspended}}
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">We tried {{max_attempts}} times. Your venue and its open gigs have stopped showing to artists until the balance clears. <strong>Nothing has been deleted</strong> &mdash; your calendar, your roster, your contracts and your history are where you left them, and they all come back as soon as this goes through.</p>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Your artists are unaffected. You pay them directly; this is only for the booking tools.</p>
{{/suspended}}
{{#retrying}}
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">We&#39;ll try again in 24 hours &mdash; this was attempt {{attempt}} of {{max_attempts}}. After the last one your venue and its open gigs stop showing to artists until the balance clears. Your artists are unaffected either way; you pay them directly.</p>
{{/retrying}}
<a href="{{billing_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Update your card</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0 0 6px 0; color: #6b7280; font-size: 12px; text-align: center;">Questions about any line on this? Reply to this email.</p>
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },


    # The promise made on the empty-search panel: "we'll email you when
    # GigsFill reaches {city}". Sent by hand from the admin demand map, once
    # per person, never automatically — see routes/coverage.py:notify_town
    # for why the obvious nightly sweep is the wrong trigger.
    "coverage_town_live": {
        "subject": "Live music is being booked in {{city}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">GigsFill is in {{city}}</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">A while back you searched {{place}} on GigsFill, found nothing, and asked us to tell you when that changed. It has.</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">There are open nights near you now. Venues post the dates they need filled, artists book them directly, and the contract and the payment are handled in between &#8211; so nobody spends a week texting to lock down one Saturday.</p>
<a href="{{gigs_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">See what&#39;s open in {{city}}</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0 0 8px 0; color: #6b7280; font-size: 12px; text-align: center;">You asked to hear about {{place}}, and this is that one email. We will not add you to a list.</p>
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_gig_booked": {
        "subject": "You're booked at {{venue_name}}!",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #059669;">You&#39;re Booked!</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, your booking at <strong>{{venue_name}}</strong> is confirmed. Here are the full details:</p>
{{#pays_artist}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px 0;"><tr><td style="background:#f9fafb;border-left:3px solid #8b5cf6;border-radius:4px;padding:12px 14px;font-size:13px;line-height:1.6;color:#374151;"><strong style="color:#1a1a2e;">{{pays_label}}:</strong><br>{{pays_artist}}</td></tr></table>{{/pays_artist}}
{{#pro_fee_applies}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px 0;"><tr><td style="background:#fffbeb;border-left:3px solid #f59e0b;border-radius:4px;padding:12px 14px;font-size:13px;line-height:1.6;color:#374151;"><strong style="color:#1a1a2e;">{{pro_fee_label}}:</strong><br>{{pro_fee_line}}</td></tr></table>{{/pro_fee_applies}}
{{far_notice_artist}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Pay</td>
<td style="padding: 6px 0; font-size: 14px; color: #059669; font-weight: 600;">${{pay}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{#styles}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Styles</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{styles}}</td>
</tr>{{/styles}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View My Gigs</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_gig_cancelled": {
        "subject": 'Gig cancelled at {{venue_name}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Gig Cancelled</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, unfortunately your gig has been cancelled.</p>
{{#pays_artist}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px 0;"><tr><td style="background:#f9fafb;border-left:3px solid #8b5cf6;border-radius:4px;padding:12px 14px;font-size:13px;line-height:1.6;color:#374151;"><strong style="color:#1a1a2e;">{{pays_label}}:</strong><br>{{pays_artist}}</td></tr></table>{{/pays_artist}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fef2f2; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{slot_times}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Reason</td>
<td style="padding: 6px 0; font-size: 14px; color: #dc2626;">{{cancellation_reason}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">Log into your account and see what else is available.</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Browse Gigs</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_preferred_request": {
        "subject": 'Preferred request sent to {{venue_name}}',
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Request Sent</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hey {{artist_name}}, your preferred artist request has been sent to <strong>{{venue_name}}</strong>.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{#artist_books}}If approved, you&#39;ll be able to auto-book gigs at this venue. We&#39;ll notify you when they respond.{{/artist_books}}{{#venue_books}}This venue books its own line-up, so approval doesn&#39;t let you book dates yourself &mdash; it means they want you on their short list. You mark the nights you&#39;re available and they choose who plays. We&#39;ll notify you when they respond.{{/venue_books}}</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Status</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    # The second half of the invitation. 2026-12-02: a venue may take
    # back an invitation the act has not answered, and the act was
    # already emailed "You've Been Invited" -- so their Review
    # Invitation link now answers 409. Silence there is the dead-link
    # failure, the same one `notify_offer_revoked` exists to end.
    #
    # DELIBERATELY SHORT AND UNAPOLOGETIC. Nothing was taken away: the
    # act never had preferred status (`invited` grants nothing -- every
    # privilege check tests `approved`), so this is not bad news about
    # anything they held. The one thing it must do is stop them
    # wondering why the link is dead, and say plainly that they can
    # still play the venue's gigs, because the natural reading of
    # "withdrawn" is that a door closed.
    "artist_preferred_invite_withdrawn": {
        "subject": "{{venue_name}} withdrew their Preferred Artist invitation",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">That invitation has been withdrawn</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">{{artist_name}} &mdash; <strong>{{venue_name}}</strong> has taken back their invitation to join their Preferred Artists, so there is nothing left for you to answer.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6; color: #6b7280;"><strong>Nothing else about your account has changed.</strong> You were never made preferred, so there is nothing here that has been taken away from you.</p>
<p style="margin: 0; font-size: 14px; line-height: 1.6; color: #6b7280;">You can still <a href="https://gigsfill.com/app/venue-profile.html?venue_id={{venue_id}}" style="color: #06b6d4; text-decoration: none; font-weight: 600;">look at {{venue_name}}</a> any time.</p></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },

    "artist_preferred_invited": {
        "subject": "{{venue_name}} wants you as a Preferred Artist",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">You&#39;ve Been Invited</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">{{artist_name}} &mdash; <strong>{{venue_name}}</strong> would like you as one of their Preferred Artists.</p>
{{#has_message}}<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;"><tbody><tr><td style="padding: 14px 16px; background-color: #f8f9fa; border-left: 3px solid #06b6d4; border-radius: 4px;"><p style="margin: 0 0 6px 0; font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; color: #6b7280;">A note from {{venue_name}}</p><p style="margin: 0; font-size: 14px; line-height: 1.6; color: #374151;">{{message}}</p></td></tr></tbody></table>{{/has_message}}
<p style="margin: 0 0 8px 0; font-size: 14px; color: #6b7280;">{{#artist_books}}Being preferred at a venue means you can book their open gigs directly, without waiting on approval each time.{{/artist_books}}{{#venue_books}}This venue books its own line-up, so being preferred doesn&#39;t let you book their dates &mdash; it means you&#39;re on their short list. You mark the nights you&#39;re available and they choose who plays.{{/venue_books}}</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;"><strong>Nothing changes until you accept.</strong> Take a look at the venue first &mdash; you can accept or decline.</p>
{{#requires_w9}}<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 14px 16px; background-color: #fffbeb; border: 1px solid #fde68a; border-radius: 6px;">
<p style="margin: 0 0 6px 0; font-size: 14px; font-weight: 600; color: #92400e;">Worth knowing: {{venue_name}} requires a W-9</p>
<p style="margin: 0; font-size: 13px; line-height: 1.6; color: #78350f;">They need an up-to-date W-9 on file before your first gig there, so they can issue your 1099 at year end. It&#39;s on your <strong>Legal/Taxes</strong> tab and takes a couple of minutes &mdash; once a year. Not every venue asks for one.</p>
</td>
</tr>
</tbody>
</table>
{{/requires_w9}}<a href="https://gigsfill.com/app/preferred-invite.html?artist_id={{artist_id}}&amp;venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Review Invitation</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_preferred_approved": {
        "subject": "You're now preferred at {{venue_name}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">You&#39;re Approved!</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Great news, {{artist_name}} - <strong>{{venue_name}}</strong> has approved you as a preferred artist.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{#artist_books}}You can now book available gigs at this venue without waiting for approval.&#160; Some Venues have frequency limitations...{{/artist_books}}{{#venue_books}}{{venue_name}} books its own line-up, so this doesn&#39;t let you book their dates &mdash; it means you&#39;re on their short list, and their frequency limit no longer applies to you. Mark the nights you can play and they pick who plays.{{/venue_books}}</p>
{{#requires_w9}}<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 24px 0;">
<tbody>
<tr>
<td style="padding: 14px 16px; background-color: #fffbeb; border: 1px solid #fde68a; border-radius: 6px;">
<p style="margin: 0 0 6px 0; font-size: 14px; font-weight: 600; color: #92400e;">One thing first: {{venue_name}} requires a W-9</p>
<p style="margin: 0; font-size: 13px; line-height: 1.6; color: #78350f;">They need an up-to-date W-9 on file before your first gig there, so they can issue your 1099 at year end. It&#39;s on your <strong>Legal/Taxes</strong> tab and takes a couple of minutes &mdash; once a year. Not every venue asks for one.</p>
</td>
</tr>
</tbody>
</table>
{{/requires_w9}}<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">{{#artist_books}}View Open Gigs{{/artist_books}}{{#venue_books}}Mark Your Available Dates{{/venue_books}}</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # The venue asking ONE act, by name, whether it can play ONE night
    # (2026-11-21). Not the blast and not the open-gig reminder: at a
    # `venue_books` venue there is nothing for the artist to book, so the
    # ask is "mark yourself available" and the button goes to their
    # availability calendar, deep-linked to the date.
    # 2026-11-22. ONE email per artist covering several nights, so a venue
    # that publishes a year does not send thirty acts three hundred
    # separate asks -- the owner: *"choose multiple new gigs to send
    # out?"*, right after the digest had been cut down for the same
    # reason. `dates_table_rows` is built in Python because the number of
    # nights is the venue's choice and a repeating block cannot be
    # expressed in the template language (one re.sub pass, no nesting).
    # 2026-12-04. Each row carries BOTH answers -- "I'm Available" and
    # "Can't Play" -- as signed links that need no login, built by
    # `venue_lineup.answer_buttons_html`. It offered only the yes until
    # then, so an act that could not play had no way to say so from the
    # inbox, and "has not answered" is a different state from "answered
    # no" (`gig_artist_declines`). The links land on a CONFIRM page and
    # the page writes on POST, because mail scanners fetch every URL in a
    # message -- `/api/availability-response/{token}`, same split and
    # same reason as the reminder's Can't-play link. The big button still
    # goes to the whole list via `avail_venue`, through the login.
    "venue_availability_multi_ask": {
        "subject": "{{venue_name}} asked about {{date_count}} {{date_word}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Which of these can you play?</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; <strong>{{venue_name}}</strong> is building its calendar and asked about you for {{date_count}} {{date_word}}.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;">
<tbody>
{{dates_table_rows}}
</tbody>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6; color: #6b7280;">{{venue_name}} books its own line-up, so there is nothing to claim &mdash; tell them which nights you can play and they pick who plays each one. Saying yes holds nothing and commits you to nothing.</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;tab=calendar&amp;avail_venue={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,\'Helvetica Neue\',Arial,sans-serif;">Mark Your Available Dates</a>
<p style="margin: 20px 0 0 0; font-size: 13px; color: #9ca3af;">Can&#39;t play one of them? Press <strong>Can&#39;t Play</strong> on that date &mdash; it tells them not to count on you for that night, and saves them chasing you about it.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px 32px 40px; border-top: 1px solid #eee; font-size: 12px; color: #9ca3af;">You are receiving this because you are a preferred artist at {{venue_name}}. <a href="https://gigsfill.com/app/user-profile.html?tab=email" style="color: #6b7280;">Notification preferences</a></td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    # 2026-11-23. The venue stopped hand-booking while acts were still
    # waiting on it. Every one of them had told the venue it was free for
    # a night and could never be answered, because the screen that sends
    # the answer is mode-specific and had just disappeared. This is not
    # an apology, it is an instruction: the date is now theirs to book.
    "venue_now_takes_direct_bookings": {
        "subject": "{{venue_name}} now takes bookings directly \u2014 your {{date_count}} {{date_word}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">You can book these yourself now</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; you told <strong>{{venue_name}}</strong> you were free for {{date_count}} {{date_word}}, and they were going to pick the line-up. They have changed how they fill their calendar: they now take bookings directly, so nobody is choosing between acts any more.</p>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>If you still want one of these nights, book it.</strong> First come, first served from here.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;">
<tbody>
{{dates_table_rows}}
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;tab=calendar&amp;avail_venue={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Book These Dates</a>
<p style="margin: 20px 0 0 0; font-size: 13px; color: #9ca3af;">Your note that you were free is still on file, so if {{venue_name}} goes back to picking its own line-up you do not have to tell them again.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px 32px 40px; border-top: 1px solid #eee; font-size: 12px; color: #9ca3af;">You are receiving this because you told {{venue_name}} you were available for one or more of their dates. <a href="https://gigsfill.com/app/user-profile.html?tab=email" style="color: #6b7280;">Notification preferences</a></td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "venue_availability_nudge": {
        "subject": "{{venue_name}} asked if you can play {{date}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Can you play {{date}}?</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; <strong>{{venue_name}}</strong> is putting together its line-up and wants to know whether you are free this date. <strong>This is not an offer and nothing is booked</strong> &mdash; they are collecting availability.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 110px;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{artist_type}}</td>
</tr>
{{slots_table_rows}}
</tbody>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6; color: #6b7280;">{{venue_name}} books its own line-up, so there is nothing to claim here &mdash; say you can play and you go on their list for this date, and they choose who plays. Nothing is held for you, no date is reserved, and you are committed to nothing. They may be asking several acts about this night, and some may already be further along, so treat it as a question rather than a hold. If they do pick you, you get a separate offer email with the set time and the pay, and <strong>that</strong> is the one you accept or decline.</p>
<div style="margin: 0 0 18px 0;">{{answer_buttons_html}}</div>
<p style="margin: 0 0 10px 0; font-size: 13px; color: #9ca3af;">Or open your calendar to see the whole picture:</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Open My Calendar</a>
<p style="margin: 20px 0 0 0; font-size: 13px; color: #9ca3af;">If you cannot make it, you can ignore this &mdash; there is nothing to decline, and it counts against you nowhere.</p></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # 2026-11-24: the venue took an offer back before the act answered.
    # `venue_lineup.revoke_offer` is the only sender. It exists because the
    # hold panel's Skip Current Artist marks the row declined and tells the
    # act nothing -- defensible in a rotation that immediately offers the
    # next artist, and not defensible for a hand-booked night, where the act
    # is holding a date for a venue that has gone quiet.
    #
    # The act stays PICKED on the venue's board, so this says they may hear
    # again rather than implying the night is gone. It must not read as a
    # rejection: nothing has been decided, and the commonest reason to
    # revoke is to re-send with a different window or slot.
    "venue_offer_revoked": {
        "subject": "{{venue_name}} took back the offer for {{date}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">The offer for {{date}} has been withdrawn</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; <strong>{{venue_name}}</strong> has taken back the offer it sent you for this date. You do not need to do anything, and the date is no longer held for you.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 110px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{artist_type}}</td>
</tr>
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{repertoire}}</td>
</tr>{{/repertoire}}
</tbody>
</table>
<p style="margin: 0 0 20px 0; font-size: 14px; line-height: 1.6; color: #6b7280;">This is not a no. {{venue_name}} books its own line-up and is still working this night out &mdash; you are still on its list as available for {{date}}, so you may well hear about it again. Venues also do this to re-send an offer with a different set time or a longer window to reply.</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">See This Date</a>
<p style="margin: 20px 0 0 0; font-size: 13px; color: #9ca3af;">If you are no longer free that night, open the date and take your availability back &mdash; that keeps their board honest.</p></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # 2026-11-23: the night an act said yes to moved. See
    # `venue_lineup.notify_availability_of_edit` for why this is a notice
    # and not a withdrawal -- the act is asked again, and Finalize still
    # takes its consent against the new time.
    "venue_availability_changed": {
        "subject": "{{venue_name}} changed the details for {{date}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Are you still free on {{date}}?</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; you told <strong>{{venue_name}}</strong> you could play {{date}}. Since then {{what_changed}}, so it is worth another look.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 110px;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{artist_type}}</td>
</tr>
{{slots_table_rows}}
</tbody>
</table>
<p style="margin: 0 0 20px 0; font-size: 14px; line-height: 1.6; color: #6b7280;">Please let {{venue_name}} know either way. They are building this night around who can play it, so an answer is what keeps you in the running &mdash; or takes you off a night you cannot make.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 18px 0;">
<tbody>
<tr>
<td style="padding-right: 10px;"><a href="{{still_ok_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Yes &mdash; I can still play</a></td>
<td><a href="{{cannot_play_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">No &mdash; I can&rsquo;t play now</a></td>
</tr>
</tbody>
</table>
<p style="margin: 0; font-size: 13px; color: #9ca3af; line-height: 1.6;">Saying yes holds nothing and books nothing &mdash; {{venue_name}} picks its own line-up and would send you an offer to accept first. You can also answer from <a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="color:#6b7280;">the date on your calendar</a>.</p></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # 2026-11-27: the night changed while this act was holding an offer
    # for it. See `venue_lineup.notify_offers_of_edit` for why the offer is
    # NOT withdrawn -- an offer is already a yes/no with a deadline, so the
    # act's consent is taken against the night as it stands when they
    # answer, provided they are told. The offer's own Accept and Decline
    # links ride along, which is what makes this a notice and not a second
    # question.
    "venue_offer_night_changed": {
        "subject": "{{venue_name}} changed {{date}} — your offer still stands",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{date}} has changed since you were offered it</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; <strong>{{venue_name}}</strong> has an offer out to you for this date, and since it was sent, {{what_changed}}. Nothing has been booked and your offer is still open &mdash; here is the set as it now stands, so you can answer with the right details in front of you.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{slots_table_rows}}
{{#notes_to_artist}}<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>{{/notes_to_artist}}
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td></tr>
</tbody>
</table>
<p style="margin: 0 0 18px 0; font-size: 14px; line-height: 1.6; color: #6b7280;">You have {{time_left_label}} left to answer &mdash; the offer closes {{offer_expires_human}}. Accepting books you for the set above, at the time and pay shown there.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 18px 0;">
<tbody>
<tr>
<td style="padding-right: 10px;"><a href="{{accept_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Accept this date</a></td>
<td><a href="{{decline_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Decline</a></td>
</tr>
</tbody>
</table>
<p style="margin: 0; font-size: 13px; color: #9ca3af; line-height: 1.6;">If the new set time does not work for you, decline &mdash; {{venue_name}} would rather know now than have you turn down a night you could have played. You can also answer from <a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="color:#6b7280;">the date on your calendar</a>.</p></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # 2026-11-27: the slot this act was offered cannot be taken any more,
    # so the offer has ended. NOT `venue_offer_revoked`, although it goes
    # through the same `revoke_offer` door: that email says the venue took
    # the offer back and may re-send it, which is true of the button and
    # false here. `{{why_ended}}` is the actual reason, from
    # `venue_lineup._STALE_CLAUSE`.
    "venue_offer_slot_gone": {
        "subject": "The offer for {{date}} has ended",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">The offer for {{date}} is no longer open</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; the offer <strong>{{venue_name}}</strong> sent you for this date has ended, because {{why_ended}}. Nothing was booked and there is nothing you need to do.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 110px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{artist_type}}</td>
</tr>
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{repertoire}}</td>
</tr>{{/repertoire}}
</tbody>
</table>
<p style="margin: 0 0 20px 0; font-size: 14px; line-height: 1.6; color: #6b7280;">This is not a no. You are still on {{venue_name}}&rsquo;s list as available for {{date}}, so if the night opens up again you are the first place they look.</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">See This Date</a>
<p style="margin: 20px 0 0 0; font-size: 13px; color: #9ca3af;">If you are no longer free that night, open the date and take your availability back &mdash; that keeps their board honest.</p></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # 2026-11-27, the venue's half of the same event. Emailed as well as
    # dropped in the Activity Center, unlike the moved-night notice: the
    # hourly sweep finds this state when another door books the slot, days
    # after the venue last looked at the night, so an in-app badge alone
    # would let a night the venue believes is settled run out empty.
    "hold_offer_slot_gone_venue": {
        "subject": "{{artist_name}}’s offer for {{date}} has ended",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">That offer is no longer open</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">The offer you had out to <strong>{{artist_name}}</strong> for {{date}} has ended, because {{why_ended}}. They did not decline it, and nothing was booked &mdash; they have been told, so the date is not being held for them any more.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 110px;">Artist</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{artist_type}}</td>
</tr>
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{repertoire}}</td>
</tr>{{/repertoire}}
</tbody>
</table>
<p style="margin: 0 0 20px 0; font-size: 14px; line-height: 1.6; color: #6b7280;">{{artist_name}} is still on your list as available for {{date}}, so nothing about your line-up has been thrown away. Open the date, pick a slot for them, and send the offer again &mdash; or pick somebody else.</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Open This Date</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # 2026-11-27, the owner: *"yes if venue deletes date, artist needs to
    # be notified"*. The date itself is gone, which is what makes this a
    # third withdrawal message and not a variant of the other two: there
    # is no date to stay on a list for, and there is **no per-gig link** in
    # this body on purpose -- the gig row is deleted microseconds after
    # this is composed, so a "See This Date" button would 404, and a dead
    # link is the failure this email exists to end.
    "venue_offer_date_removed": {
        "subject": "{{date}} is no longer available at {{venue_name}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{date}} is off</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}} &mdash; <strong>{{venue_name}}</strong> {{why_ended}}, so the offer you were sent for it is no longer open. <strong>Nothing was booked</strong> and there is nothing you need to do.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 110px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 600;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{artist_type}}</td>
</tr>
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{repertoire}}</td>
</tr>{{/repertoire}}
</tbody>
</table>
<p style="margin: 0 0 20px 0; font-size: 14px; line-height: 1.6; color: #6b7280;">If you had been holding that night open, it is yours again. Venues move dates around while they build a month, and nothing about this reflects on you &mdash; {{venue_name}} may well be in touch about another night.</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,\'Helvetica Neue\',Arial,sans-serif;">See Open Dates</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_preferred_denied": {
        "subject": 'Preferred request update from {{venue_name}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Request Denied</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> wasn&#39;t able to approve your preferred artist request at this time.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">Keep building your profile to showcase your talents and try again later.</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Browse Gigs</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_preferred_revoked": {
        "subject": 'Preferred status ended at {{venue_name}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Preferred Status Ended</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> has ended your preferred artist status.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">Any existing confirmed gigs will remain scheduled.&#160;&#160;</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View My Gigs</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_gig_booked": {
        "subject": '{{artist_name}} booked a gig',
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Gig Booked</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>{{artist_name}}</strong> has booked a gig at <strong>{{venue_name}}</strong>.</p>
{{#pays_venue}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px 0;"><tr><td style="background:#f9fafb;border-left:3px solid #8b5cf6;border-radius:4px;padding:12px 14px;font-size:13px;line-height:1.6;color:#374151;"><strong style="color:#1a1a2e;">{{pays_label}}:</strong><br>{{pays_venue}}</td></tr></table>{{/pays_venue}}
{{#is_free_trial}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px 0;"><tr><td style="background:#fffbeb;border:1px solid #fcd34d;border-radius:6px;padding:14px 16px;font-size:13px;line-height:1.5;color:#92400e;">&#127903; <strong>Free Trial venue:</strong> Your credit card on file will not be charged for this booking. Please arrange payment directly with <strong>{{artist_name}}</strong> for the amount shown below.</td></tr></table>{{/is_free_trial}}
{{far_notice_venue}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Artist</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Pay</td>
<td style="padding: 6px 0; font-size: 14px; color: #059669; font-weight: 600;">${{pay}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
</table>
</td></tr>
</table>
{{artists_block}}
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Calendar</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    "venue_booking_approval_request": {
        "subject": "{{#is_reminder}}Reminder: {{/is_reminder}}{{artist_name}} is requesting to book a gig at {{venue_name}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 8px 0; font-size: 22px; font-weight: 600; color: #d97706;">{{#is_reminder}}Reminder: {{/is_reminder}}Booking Approval Request</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>{{artist_name}}</strong> wants to book a gig at <strong>{{venue_name}}</strong> on <strong>{{date}}</strong>. Please approve or deny this request.</p>
{{#is_countdown_reminder}}<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.55; color: #92400e; background: #fef3c7; border: 1px solid #fcd34d; border-radius: 6px; padding: 12px 16px;"><strong>Heads up:</strong> this booking has been waiting for your response. The gig will stay unbooked until you approve or deny it. You'll get reminders at 3 days, 2 days, and 1 day before gig start.</p>{{/is_countdown_reminder}}
{{#is_weekly_reminder}}<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.55; color: #92400e; background: #fef3c7; border: 1px solid #fcd34d; border-radius: 6px; padding: 12px 16px;"><strong>Still waiting on you:</strong> this booking request is open and the gig stays unbooked until you approve or deny it. We'll nudge you once a week until then, and again at 3 days, 2 days, and 1 day before gig start.</p>{{/is_weekly_reminder}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Artist</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Pay</td>
<td style="padding: 6px 0; font-size: 14px; color: #059669; font-weight: 600;">${{pay}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
</table>
</td></tr>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0">
<tr>
<td style="padding-right: 12px;">
<a href="{{approve_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">&#10003; Approve</a>
</td>
<td>
<a href="{{deny_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">&#10005; Deny</a>
</td>
</tr>
</table>
<div style="margin:18px 0 0 0;padding:14px 16px;background:#fff7ed;border:1px solid #fed7aa;border-radius:6px;font-size:14px;color:#9a3412;line-height:1.55;">
&#9888;&#65039; <strong>Time-sensitive:</strong> if you don&#39;t Approve or Deny in time, GigsFill will <strong>auto-approve</strong> so the artist isn&#39;t left in limbo. Deadline depends on how close the gig is:
<ul style="margin:8px 0 0 20px;padding:0;color:#9a3412;font-size:14px;">
<li>Gig within 4 hours &rarr; <strong>30 minutes</strong></li>
<li>Gig 4&ndash;12 hours out &rarr; <strong>2 hours</strong></li>
<li>Gig 12&ndash;36 hours out &rarr; <strong>6 hours</strong></li>
</ul>
</div>
<p style="margin: 16px 0 0 0; font-size: 12px; color: #9ca3af; text-align: center;">Or manage this from your <a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="color:#6b7280;">GigsFill calendar</a>.</p>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    "artist_booking_pending_approval": {
        "subject": "Booking request sent to {{venue_name}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 8px 0; font-size: 22px; font-weight: 600; color: #d97706;">Booking Request Sent</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, your booking request for <strong>{{venue_name}}</strong> today has been sent. The venue will approve or deny shortly - we&#39;ll email you either way.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Pay</td>
<td style="padding: 6px 0; font-size: 14px; color: #059669; font-weight: 600;">${{pay}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
</table>
</td></tr>
</table>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    "artist_booking_approved": {
        "subject": "Booking approved by {{venue_name}}!",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #059669;">You&#39;re Approved!</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> has approved your booking request. You&#39;re confirmed &mdash; full gig details below.</p>
{{far_notice_artist}}
{{#pro_fee_applies}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px 0;"><tr><td style="background:#fffbeb;border-left:3px solid #f59e0b;border-radius:4px;padding:12px 14px;font-size:13px;line-height:1.6;color:#374151;"><strong style="color:#1a1a2e;">{{pro_fee_label}}:</strong><br>{{pro_fee_line}}</td></tr></table>{{/pro_fee_applies}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f0fdf4; border: 1px solid #86efac; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Pay</td>
<td style="padding: 6px 0; font-size: 14px; color: #059669; font-weight: 600;">${{pay}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{#styles}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Styles</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{styles}}</td>
</tr>{{/styles}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View My Gigs</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_booking_denied": {
        "subject": "Booking request denied by {{venue_name}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 8px 0; font-size: 22px; font-weight: 600; color: #dc2626;">Booking Request Denied</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, unfortunately <strong>{{venue_name}}</strong> has denied your booking request.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fef2f2; border: 1px solid #fca5a5; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
</table>
</td></tr>
</table>
<p style="margin: 0 0 0 0; font-size: 14px; color: #6b7280;">Check your calendar for other available gigs.</p>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    "venue_gig_cancelled": {
        "subject": '{{artist_name}} cancelled their gig on {{date}}',
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Gig Cancelled</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">A gig at <strong>{{venue_name}}</strong> has been cancelled.</p>
{{#pays_venue}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px 0;"><tr><td style="background:#f9fafb;border-left:3px solid #8b5cf6;border-radius:4px;padding:12px 14px;font-size:13px;line-height:1.6;color:#374151;"><strong style="color:#1a1a2e;">{{pays_label}}:</strong><br>{{pays_venue}}</td></tr></table>{{/pays_venue}}
{{#is_free_trial}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px 0;"><tr><td style="background:#fffbeb;border:1px solid #fcd34d;border-radius:6px;padding:14px 16px;font-size:13px;line-height:1.5;color:#92400e;">&#127903; <strong>Free Trial venue:</strong> This was a Free Trial booking &mdash; your card was not charged.</td></tr></table>{{/is_free_trial}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fef2f2; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Artist</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{slot_times}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Reason</td>
<td style="padding: 6px 0; font-size: 14px; color: #dc2626;">{{cancellation_reason}}</td>
</tr>
</table>
</td></tr>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{waitlist_message}}</p>
{{artists_block}}
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Calendar</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    "waitlist_exhausted_venue": {
        "subject": "Action needed: your gig on {{date}} is still open",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 8px 0; font-size: 22px; font-weight: 600; color: #111827;">&#9888;&#65039; Gig Still Open</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi <strong>{{venue_name}}</strong> - a gig was cancelled and all waitlisted artists have either declined or not responded. <strong>This gig is still open with no performer booked.</strong></p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fff7ed; border: 1px solid #fed7aa; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 100px;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}}{{end_time_str}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Hours Away</td>
<td style="padding: 6px 0; font-size: 14px; color: #dc2626; font-weight: 600;">{{hours_until}} hours</td>
</tr>
</table>
</td></tr>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 16px 20px;">
<p style="margin: 0 0 8px 0; font-size: 14px; font-weight: 600; color: #15803d;">&#9989; Here&#39;s what we&#39;ve already done:</p>
<p style="margin: 0 0 4px 0; font-size: 14px; color: #166534;">&#9989; All of your preferred artists have been notified</p>
<p style="margin: 0; font-size: 14px; color: #166534;">{{radius_line}}</p>
</td></tr>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6; color: #4b5563;">{{blast_summary}} If you&#39;d like to reach out to artists directly or make any changes, head to your gig page.</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Gig &#8594;</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    "venue_preferred_request": {
        "subject": '{{artist_name}} wants to be a preferred artist',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Preferred Artist Request</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>{{artist_name}}</strong> has requested to become a preferred artist at <strong>{{venue_name}}</strong>.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{#artist_books}}Preferred artists can auto-book your available gigs without requiring approval each time. Review their profile and decide, you can always revoke their preferred status later.{{/artist_books}}{{#venue_books}}You book your own line-up, so this doesn&#39;t let them book anything &mdash; approving puts them on your short list and lifts the limit on how often you can pick them. They mark the nights they&#39;re available and you choose. You can always revoke their preferred status later.{{/venue_books}}</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Review Request</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_preferred_approved": {
        "subject": "You approved {{artist_name}} as preferred",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Artist Approved</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">You&#39;ve approved <strong>{{artist_name}}</strong> as a preferred artist at <strong>{{venue_name}}</strong>.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{#artist_books}}They can now auto-book any of your available gigs but are limited to your frequency limitations set in your profile. You can always revoke this status anytime from the "My Artists" tab.{{/artist_books}}{{#venue_books}}Because you book your own line-up, they still can&#39;t book a date themselves &mdash; they&#39;ll mark the nights they&#39;re available and you pick who plays from the Line-up tab. Your frequency limit no longer applies to them. You can always revoke this status anytime from the "My Artists" tab.{{/venue_books}}</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Manage Venue</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_preferred_denied": {
        "subject": 'Preferred request declined',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Request Declined</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">You&#39;ve declined <strong>{{artist_name}}</strong>'s request to become a preferred artist at <strong>{{venue_name}}</strong>.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">You can always approve them later if you change your mind.</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Requests</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_preferred_revoked": {
        "subject": 'Preferred status ended for {{artist_name}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Status Revoked</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">You&#39;ve revoked preferred artist status for <strong>{{artist_name}}</strong> at <strong>{{venue_name}}</strong>.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{#artist_books}}They can no longer auto-book gigs.{{/artist_books}}{{#venue_books}}They&#39;re off your short list, and your frequency limit applies to them again. They can no longer mark themselves available for your dates, though your calendar stays visible to them.{{/venue_books}} Any existing confirmed bookings remain scheduled. You can cancel their remaining booked gigs individually from your Calendar if needed.</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Manage Venue</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "entity_invitation": {
        "subject": "You've been invited to manage {{entity_name}} on GigsFill",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">You&#39;re Invited</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>{{inviter_name}}</strong> has invited you to help manage the {{entity_type}} <strong>{{entity_name}}</strong> on GigsFill.</p>
{{personal_message_block}}
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">If you accept, you will have full access to create, edit, and manage gigs for <strong>{{entity_name}}</strong>.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 auto;">
<tr>
<td style="padding-right: 12px;">
<a href="{{accept_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Accept Invitation</a>
</td>
<td>
<a href="{{decline_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Decline</a>
</td>
</tr>
</table>
<p style="margin: 24px 0 0 0; font-size: 13px; color: #9ca3af;">If you didn&#39;t expect this invitation, you can safely ignore this email.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    "email_verification": {
        "subject": "Verify your GigsFill email address",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Verify your email address</h1>
<p style="margin: 0 0 20px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{user_name}},</p>
{{#intro_note}}<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 20px 0;"><tr><td style="background: #fff7ed; border-left: 3px solid #f59e0b; border-radius: 4px; padding: 14px 16px; font-size: 15px; line-height: 1.6; color: #7c2d12;">{{intro_note}}</td></tr></table>{{/intro_note}}
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Click the button below to verify your GigsFill email address. This link expires in 30 days.</p>
<div style="margin-bottom: 24px;">
<a href="{{verify_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Verify Email Address</a>
</div>
<p style="margin: 0; font-size: 13px; color: #9ca3af;">If you didn&#39;t create a GigsFill account, you can safely ignore this email.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    "password_reset": {
        "subject": "Reset your GigsFill password",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Reset your password</h1>
<p style="margin: 0 0 20px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{user_name}},</p>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">We received a request to reset the password for the GigsFill account associated with <strong>{{user_email}}</strong>. Click the button below to choose a new password. This link expires in 1 hour.</p>
<div style="margin-bottom: 24px;">
<a href="{{reset_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Reset Password</a>
</div>
<p style="margin: 0 0 12px 0; font-size: 13px; color: #6b7280;">If the button doesn&#39;t work, copy and paste this URL into your browser:</p>
<p style="margin: 0 0 24px 0; font-size: 12px; color: #6b7280; word-break: break-all;"><a href="{{reset_url}}" style="color: #1a1a2e;">{{reset_url}}</a></p>
<p style="margin: 0; font-size: 13px; color: #9ca3af;">If you didn&#39;t request a password reset, you can safely ignore this email &mdash; your password won&#39;t change.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    "affiliate_quarterly": {
        "subject": 'GigsFill Affiliate Earnings — {{quarter}}',
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#f8f9fa;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f8f9fa;"><tr><td style="padding:40px 20px;">
<table width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;margin:0 auto;background:#fff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding:32px 40px 24px;border-bottom:1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="display:block;"></a>
</td></tr>
<tr><td style="padding:32px 40px;">
<h1 style="margin:0 0 8px;font-size:20px;font-weight:600;color:#111827;">Affiliate Earnings Update</h1>
<p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#4b5563;">Hi {{user_name}},</p>
<p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#4b5563;">{{headline}}</p>
<p style="margin:0;font-size:13px;color:#6b7280;">View your full earnings breakdown in your affiliate dashboard.</p>
<div style="text-align:center;margin-top:24px;">
<a href="https://gigsfill.com/app/user-profile.html?tab=affiliates" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Affiliate Dashboard →</a>
</div>
</td></tr>
<tr><td style="padding:24px 40px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0;color:#6b7280;font-size:12px;text-align:center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color:#1a1a2e;text-decoration:none;">gigsfill.com</a></p>
</td></tr>
</table></td></tr></table></body></html>'''
    },

    "welcome": {
        "subject": 'Welcome to GigsFill — verify your email to get started',
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Welcome, {{user_name}}!</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Thanks for joining GigsFill &mdash; the easiest way to connect artists with venues.</p>
<p style="margin: 0 0 20px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">One quick step first: verify your email address so you can start using your account.</p>
<div style="margin-bottom: 24px;">
<a href="{{verify_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Verify Email Address</a>
</div>
{{#is_artist}}
<p style="margin: 0 0 8px 0; font-size: 14px; line-height: 1.6; color: #4b5563;"><strong style="color: #111827;">Once verified as an Artist:</strong> complete your profile, browse open gigs in your area, and start booking shows.</p>
<!-- 2026-11-11: artists are arriving ahead of venues, so a real one can
     verify, look at an empty calendar and never come back. A showcase is
     the one thing on GigsFill that works with no venues at all, which
     makes it the right thing to put in front of them on day one. -->
<p style="margin: 0 0 8px 0; font-size: 14px; line-height: 1.6; color: #4b5563;"><strong style="color: #111827;">No gigs near you yet?</strong> Start a <strong style="color: #111827;">showcase</strong> &mdash; pick a date, ask your own mailing list who would come, and take that headcount to a venue. Nobody is charged anything; it is a headcount, not a ticket.</p>
{{/is_artist}}
{{#is_venue}}
<p style="margin: 0 0 8px 0; font-size: 14px; line-height: 1.6; color: #4b5563;"><strong style="color: #111827;">Once verified as a Venue:</strong> finish setting up your venue, post gigs, and connect with talented performers.</p>
{{/is_venue}}
<p style="margin: 20px 0 0 0; font-size: 13px; color: #9ca3af;">This verify link expires in 30 days. If you didn&#39;t create a GigsFill account, you can safely ignore this email.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    # 2026-10-07. Triggered by the coverage horizon, not by how long it has
    # been since someone last clicked — a member who marked a whole year ahead
    # last month needs no nudge, and the horizon is what tells us apart from a
    # member whose marks run out next week.
    #
    # The "all clear" button is load-bearing, not decoration: a member who is
    # genuinely free for months has nothing to mark, and without a way to say
    # so this email would chase them forever on exactly the evidence that they
    # are available.
    "member_availability_reminder": {
        "subject": "{{subject_line}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #1d4ed8;">Is your availability up to date?</h1>
<p style="margin: 0 0 20px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{member_name}} &mdash; {{horizon_sentence}}</p>
<p style="margin: 0 0 20px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Your bandmates in <strong>{{band_names}}</strong> see these days on the band calendar, so marking them keeps everyone from booking a date you can&rsquo;t play.</p>
{{marked_days_html}}
<a href="{{calendar_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Update my availability</a>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6;"><a href="{{all_clear_url}}" style="color: #1d4ed8;">I&rsquo;m all clear &mdash; don&rsquo;t remind me for a month</a></p>
<p style="margin: 0; font-size: 13px; line-height: 1.6; color: #9ca3af;">You&rsquo;re getting this because you play in a band on GigsFill. <a href="{{prefs_url}}" style="color: #9ca3af;">Email settings</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>''',
    },
    "venue_gig_confirmation_reminder": {
        "subject": 'Gig reminder: {{venue_name}} on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #1d4ed8;">Upcoming Gig Reminder&#160;</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, this is a reminder about your upcoming gig at <strong>{{venue_name}}</strong>:</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Pay</td>
<td style="padding: 6px 0; font-size: 14px; color: #059669; font-weight: 600;">${{pay}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{#styles}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Styles</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{styles}}</td>
</tr>{{/styles}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View My Gigs</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_open_gig_4w": {
        "subject": 'Open gig available at {{venue_name}} on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #7c3aed;">Open Gig Available&#160;</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> has an open gig and you&#39;re invited. Frequency limitations are lifted for this one!</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #d97706; font-weight: bold;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{slots_html}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View This Gig</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_open_gig_2w": {
        "subject": 'Reminder: Open gig at {{venue_name}} on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #d97706;">Still Open&#160;</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> still has an open gig. Take a look before it&#39;s filled.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #d97706; font-weight: bold;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{slots_html}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View This Gig</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # Venue-fired reminder about one open gig. Unlike the 4w/2w/1w windows
    # this is sent on demand, carries a note the venue writes, and offers
    # the recipient a way out: `not_available_url` records a decline for
    # this gig and nothing — manual, scheduled or digest — mentions it to
    # them again. See backend/services/gig_reminders.py.
    # A note from a human at GigsFill to one user, sent from the admin
    # Users tab. Same chrome as every other email here — logo, white card,
    # one button — because a bare <div> from the founder looked like a
    # phishing attempt next to the rest of the platform's mail.
    #
    # `reply_url` is a signed link to a page that writes straight back
    # into the thread. Without it a reply lands in booking@gigsfill.com
    # and the conversation is split across two systems, which is the
    # problem this feature exists to solve.
    "admin_user_message": {
        "subject": '{{subject}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
{{body_html}}
{{history_html}}
<a href="{{reply_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Reply</a>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # Inbound side of admin_user_message: the user wrote back, and without
    # this nobody on our side finds out until they next open the admin page.
    "admin_user_reply_notice": {
        "subject": '{{user_name}} replied — {{subject}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<p style="margin: 0 0 6px 0; font-size: 13px; text-transform: uppercase; letter-spacing: .06em; font-weight: 700; color: #9ca3af; font-family: -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif;">Reply from {{user_name}}</p>
<p style="margin: 0 0 20px 0; font-size: 15px; color: #111827; font-weight: 600; font-family: -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif;">{{subject}}</p>
<div style="background: #f5f3ff; border-left: 3px solid #8b5cf6; padding: 12px 14px; margin: 0 0 24px;">{{body_html}}</div>
<a href="{{thread_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Open in admin</a>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_gig_reminder": {
        "subject": '{{venue_name}} still needs an artist on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{venue_name}} is still looking</h1>
<p style="margin: 0 0 20px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}},</p>
<div style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563; white-space: pre-wrap;">{{venue_note}}</div>
{{slots_html}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 28px 0 8px 0;">
<tbody>
<tr>
<td><a href="{{booking_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">See the gig</a></td>
<td style="width: 12px;">&#160;</td>
<td style="border-radius: 6px; border: 1px solid #d1d5db;"><a href="{{not_available_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Can&#8217;t play this one</a></td>
</tr>
</tbody>
</table>
<p style="margin: 14px 0 0 0; font-size: 13px; line-height: 1.6; color: #9ca3af;">&#8220;Can&#8217;t play this one&#8221; stops every further email about this date &#8212; from this reminder, the automatic ones and the weekly update. It won&#8217;t affect any other gig.</p>
</td>
</tr>
<tr>
<td style="padding: 0 40px 32px 40px;">
<p style="margin: 0; font-size: 13px; line-height: 1.6; color: #9ca3af;">{{venue_name}} &#183; {{venue_address}}</p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_open_gig_1w": {
        "subject": 'Last chance: Open gig at {{venue_name}} on {{date}}!',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #dc2626;">Last Chance to Book!&#160;</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> has an open gig coming up very soon and still needs an artist. Frequency limitations have been lifted for this one &mdash; take a look before it&#39;s filled.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fef2f2; border: 1px solid #fca5a5; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #dc2626; font-weight: bold;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{slots_html}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}&amp;blast_token={{blast_token}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View This Gig</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_open_gig_36h": {
        "subject": "Gig Still Open - {{venue_name}} on {{date}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody><tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #f59e0b;">Gig Still Open</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, this gig at <strong>{{venue_name}}</strong> is still open and starts in about 36 hours. Take a look before it&#39;s filled.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fde68a; border-radius: 6px; margin-bottom: 24px;">
<tbody><tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%"><tbody>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td></tr>
{{#title}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td></tr>{{/title}}
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td></tr>
{{#artist_type}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td></tr>{{/artist_type}}
{{#band_formats}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td></tr>{{/band_formats}}{{#repertoire}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td></tr>{{/repertoire}}
{{slots_html}}
<tr><td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td></tr>
</tbody></table>
</td></tr></tbody></table>
<div style="background: #fef3c7; border: 1px solid #f59e0b; border-radius: 6px; padding: 12px 16px; margin-bottom: 24px; font-size: 13px; color: #92400e;">
  &#9889; <strong>Frequency limits and Preferred status requirements are waived</strong> - this gig is open to any artist!
</div>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&open_gig={{gig_id}}&blast_token={{blast_token}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View This Gig &#8594;</a>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</tbody></table>
</td></tr></tbody></table>'''
    },


    "venue_payment_charged": {
        "subject": 'Payment processed - {{artist_name}} gig on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Payment Processed</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}}, {{payment_sentence}} for <strong>{{artist_name}}</strong>'s gig. Here are the details:</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Artist</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{slot_times}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Performance Fee</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{pay}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Platform Fee</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{venue_fee}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 8px 0 0 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; font-weight: 600;">Total Charged</td>
<td style="padding: 6px 0; font-size: 16px; color: #dc2626; font-weight: bold;">${{total_charged}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
{{artists_block}}
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{artists_notified}} Funds typically reach their bank within 5&ndash;7 business days of the gig.</p>
<!-- The review ask lives in the slot rows above (2026-11-21). It was a
     stacked block of buttons here, which on a two-act night the reader
     had to match back to those rows. Two rules for this comment, both
     learned the hard way: no variable braces (the renderer substitutes
     inside comments, so a table of buttons would be injected into a
     comment -- breaking it and hiding them), and no copy of the link's
     own label, which made a test counting the links find three. -->
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Calendar</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # "venue_ach_processing" -- the venue's "Bank payment started" email --
    # was here. Removed 2026-11-21, the owner: *"venue got two emails, only
    # need the final payment processed one... erase 1, so it doesn't send."*
    # The settlement email that follows says everything it said, with the
    # per-act breakdown and the review ask besides. Deleted rather than
    # orphaned: a template nothing sends is a trap in the admin dropdown,
    # which now folds in every key this file defines.
    "artist_payout_pending_settlement": {
        'subject': 'Payout scheduled - {{venue_name}} gig on {{date}}',
        'body': '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Payout Scheduled</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, your payout for the <strong>{{venue_name}}</strong> gig on {{date}} is confirmed and on its way.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; font-weight: 600;">Your Payout</td>
<td style="padding: 6px 0; font-size: 16px; color: #059669; font-weight: bold;">${{payout}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">This venue paid by bank transfer, which takes a few business days to clear. We send your payout automatically the moment it does &mdash; there's nothing for you to do, and you'll get another email when it's sent.</p>
<!-- The Rate Venue ask (2026-11-21, the owner: "on the artist emails
     saying payment is on the way, let's add the Rate Venue button in here
     too!"). `artist_payment_sent` has carried it since 2026-11-18; this
     notice reaches an act paid by a bank-transfer venue days earlier.
     Asked once across the two: `pending_artist_review` skips a key
     already logged, so whichever email goes first carries it. Renders as
     nothing when there is nothing left to ask. -->
{{review_buttons}}
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Calendar</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_payment_sent": {
        "subject": 'Payment sent - {{venue_name}} gig on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">&#128184; Payment Sent!</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Great news, {{artist_name}}! Your payment for the gig at {{venue_name}} has been transferred to your Stripe account. Stripe holds the funds while the venue's card payment settles, then releases to your bank &mdash; typically <strong>5&ndash;7 business days</strong> after the gig.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 120px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{slot_times}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Gig Pay</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{pay}}</td>
</tr>
{{fee_row}}<tr>
<td colspan="2" style="padding: 8px 0 0 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; font-weight: 600;">Your Payout</td>
<td style="padding: 6px 0; font-size: 16px; color: #059669; font-weight: bold;">${{payout_amount}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
<tr>
<td style="padding: 0 40px;">{{review_buttons}}</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    # ── Admin-initiated payment actions (refund / reverse-transfer) ────────
    # These fire automatically after a successful Stripe call from the Admin
    # Payments Console. They are NOT opt-out — affected venues / artists
    # are always notified when admin moves money.
    "payment_refunded_venue": {
        "subject": 'Refund issued — {{artist_name}} gig on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #059669;">Refund Issued</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}}, we&#39;ve issued a {{refund_type}} refund of <strong>${{refund_amount}}</strong> to your card on file for the gig at your venue with <strong>{{artist_name}}</strong>. Here are the details:</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 150px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Artist</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Gig date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Original charge</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{original_charge}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 8px 0 0 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; font-weight: 600;">Refunded</td>
<td style="padding: 6px 0; font-size: 16px; color: #059669; font-weight: bold;">${{refund_amount}} ({{refund_type}})</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Reason</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{refund_reason}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stripe refund ID</td>
<td style="padding: 6px 0; font-size: 13px; color: #4b5563; font-family: monospace;">{{stripe_refund_id}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 14px; line-height: 1.6; color: #4b5563;">Refunds typically clear back to your card within <strong>5&ndash;10 business days</strong>, depending on your card issuer.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6; color: #4b5563;">Questions? Reply to this email or reach out at <a href="mailto:support@gigsfill.com" style="color: #1a1a2e;">support@gigsfill.com</a>.</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Calendar</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "payment_transfer_reversed_artist": {
        "subject": 'Payout reversed — {{venue_name}} gig on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #dc2626;">Payout Reversed</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, GigsFill has reversed a {{reverse_type}} payout of <strong>${{reverse_amount}}</strong> previously sent to your Stripe Connect account for your gig at <strong>{{venue_name}}</strong>. Here are the details:</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 150px;">Artist</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Gig date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Original payout</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{original_payout}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 8px 0 0 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; font-weight: 600;">Reversed</td>
<td style="padding: 6px 0; font-size: 16px; color: #dc2626; font-weight: bold;">${{reverse_amount}} ({{reverse_type}})</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stripe reversal ID</td>
<td style="padding: 6px 0; font-size: 13px; color: #4b5563; font-family: monospace;">{{stripe_reversal_id}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 14px; line-height: 1.6; color: #4b5563;">The reversal pulls funds back from your Stripe Connect account to the GigsFill platform. Your next bank-account settlement from Stripe will reflect this adjustment.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6; color: #4b5563;">Questions about this reversal? Reply to this email or reach out at <a href="mailto:support@gigsfill.com" style="color: #1a1a2e;">support@gigsfill.com</a>.</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Open Dashboard</a>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_venue_payment_issue": {
        "subject": 'Payment issue with {{venue_name}} - your gig on {{date}}',
        "body": '''<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td align="center" style="padding: 20px;">
<table role="presentation" width="600" cellspacing="0" cellpadding="0" style="background-color: #ffffff; border-radius: 8px; overflow: hidden; box-shadow: 0 2px 8px rgba(0,0,0,0.1);">
<tbody>
<tr>
<td style="background-color: #1a1f2e; padding: 24px; text-align: center;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 24px;">
<h2 style="margin: 0 0 16px 0; font-size: 18px; color: #dc2626;">&#9888;&#65039; Payment Issue</h2>
<p style="margin: 0 0 16px 0; font-size: 14px; color: #374151; line-height: 1.6;">Hi {{artist_name}},</p>
<p style="margin: 0 0 16px 0; font-size: 14px; color: #6b7280; line-height: 1.6;">{{#artist_type}}{{artist_type}}{{/artist_type}}{{#band_formats}} &middot; {{band_formats}}{{/band_formats}}{{#repertoire}} &middot; {{repertoire}}{{/repertoire}}</p>
<p style="margin: 0 0 16px 0; font-size: 14px; color: #374151; line-height: 1.6;">We&#39;re reaching out because <strong>{{venue_name}}</strong> no longer has a valid payment method on file with GigsFill. Your booked gig on <strong>{{date}}</strong> ({{slot_times}}) may be affected.</p>
<div style="background: #fef2f2; border: 1px solid #fca5a5; border-radius: 8px; padding: 16px; margin: 16px 0;">
<p style="margin: 0; color: #991b1b; font-size: 14px; line-height: 1.6;">We&#39;ve notified the venue and are working to resolve this. Your gig is still on the calendar. If the venue does not resolve the payment issue, we will notify you of any changes.</p>
</div>
<p style="margin: 16px 0 0 0; font-size: 14px; color: #6b7280;">- The GigsFill Team</p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_contract_sign_needed": {
        "subject": '{{artist_name}} has booked a gig! Sign the contract to confirm.',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{artist_name}} has booked a gig!</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>{{artist_name}}</strong> has booked a gig at <strong>{{venue_name}}</strong>. Please countersign the contract to confirm the booking.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
{{#title}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Title</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td></tr>{{/title}}
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Date</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td></tr>
{{#artist_type}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Type</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td></tr>{{/artist_type}}
{{#band_formats}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Lineup</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td></tr>{{/band_formats}}{{#repertoire}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Repertoire</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td></tr>{{/repertoire}}
{{slots_html}}
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">Until you sign, the gig is not officially confirmed and booked.</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Calendar &amp; Countersign</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "venue_message_to_artists": {
        "subject": 'Message from {{venue_name}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>&#160;</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 2px 0px; font-size: 14px; color: rgb(107, 114, 128); width: 100px;">From</td>
<td style="padding: 2px 0px; font-size: 14px; color: rgb(17, 24, 39); font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 2px 0px; font-size: 14px; color: rgb(107, 114, 128);">To</td>
<td style="padding: 2px 0px; font-size: 14px; color: rgb(17, 24, 39); font-weight: 500;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 2px 0px; font-size: 14px; color: rgb(107, 114, 128);">Subject</td>
<td style="padding: 2px 0px; font-size: 14px; color: rgb(17, 24, 39); font-weight: 500;">{{subject}}</td>
</tr>
</tbody>
</table>
<div style="background: #f3f4f6; border-radius: 6px; padding: 20px; font-size: 14px; line-height: 1.6; color: #374151;">{{body}}</div>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill Support</p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "support_ticket": {
        "subject": '[GigsFill Support #{{ticket_id}}] {{subject}}',
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
<span style="font-size: 14px; color: #6b7280; margin-left: 12px;">Support Ticket #{{ticket_id}}</span>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">New Support Ticket</h1>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin-bottom: 24px;">
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 100px;">From</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{user_name}} ({{user_email}})</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Category</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{category}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Subject</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{subject}}</td></tr>
</table>
<div style="background: #f3f4f6; border-radius: 6px; padding: 20px; font-size: 14px; line-height: 1.6; color: #374151;">
{{description}}
</div>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill Support</p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    # Written for a cold reader: the recipient has never heard of GigsFill, so
    # the first lines say what it is before anything tries to sell it.
    #
    # Venue-first throughout — affiliate credit only ever comes from venue-side
    # fees (legal.html#affiliate), so recommending "a venue or an artist" would
    # be inviting people to earn nothing.
    #
    # The pitch is the roster, not the marketplace. A venue owner being sent
    # this by someone they know already has acts they trust and does not want
    # applications from strangers; what they want is those acts filling the
    # calendar without a month of texts. Discovery is mentioned once, as
    # something available when they choose it, never as the opening offer.
    #
    # No affiliate disclosure block: this goes to people the sender knows, and
    # a legal footer on a personal recommendation reads like a chain letter.
    # The terms are still linked from every signup page.
    "recommend_gigsfill": {
        "subject": '{{user_name}} recommended GigsFill for your venue',
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>@media only screen and (max-width:480px){.gf-pad{padding-left:22px !important;padding-right:22px !important;}}</style>
</head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;font-size:1px;line-height:1px;color:#f8f9fa;">Your regulars book their own dates. You approve everyone else.&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;&#8203;&nbsp;</div>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td class="gf-pad" style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<!-- Banner band.
     The background-color is the design, not a safety net. A gradient is a
     background-image and plenty of mobile clients drop it; the first version
     used a near-black fallback to protect Outlook, so those clients opened
     the message with a black bar. The fallback is now the gradient's own
     starting violet, which means a client that drops the image gets a
     violet band — on brand, white text still legible — and one that keeps
     it gets the fade to cyan. Neither outcome is a surprise. -->
<td class="gf-pad" style="background-color: #7c3aed; background-image: linear-gradient(135deg, #7c3aed 0%, #06b6d4 100%); padding: 24px 40px;">
<h1 style="margin: 0; font-size: 18px; line-height: 1.4; font-weight: 700; color: #ffffff;">Let the acts you already trust fill your calendar automatically</h1>
</td>
</tr>
<tr>
<td class="gf-pad" style="padding: 32px 40px;">
<p style="margin: 0 0 18px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi{{recipient_greeting}} &mdash; <strong>{{user_name}}</strong> thought GigsFill would be useful to you.</p>
<p style="margin: 0 0 22px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">GigsFill is a booking platform for venues that host live music, DJs, trivia nights, comedians, or other entertainment. Post your gigs, invite the artists you already use, and let them book when they are available.</p>
<p style="margin: 0 0 12px 0; font-size: 13px; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; color: #065f46;">How it works for you</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin: 0 0 24px 0;">
<tr><td style="padding: 0 0 12px 0;" valign="top">
<div style="font-weight:600;color:#111827;font-size:14px;">1. Bring your own roster</div>
<div style="font-size:14px;color:#4b5563;line-height:1.55;">Invite the acts you already book, they will be your preferred artists. Nothing changes about who plays your room &mdash; it just lets them book gigs automatically when they are available.</div>
</td></tr>
<tr><td style="padding: 0 0 12px 0;" valign="top">
<div style="font-weight:600;color:#111827;font-size:14px;">2. Your calendar fills itself</div>
<div style="font-size:14px;color:#4b5563;line-height:1.55;">Post all of your gigs, one at a time or a recurring series. Preferred artists can book them automatically; other local artists can see your schedule and ask to join your preferred list.</div>
</td></tr>
<tr><td style="padding: 0 0 12px 0;" valign="top">
<div style="font-weight:600;color:#111827;font-size:14px;">3. You set the rules</div>
<div style="font-size:14px;color:#4b5563;line-height:1.55;">Set the pay, and set how many days must pass before the same act plays again &mdash; so one act can&rsquo;t take every Friday. Anyone outside your roster still needs your approval to become a preferred artist.</div>
</td></tr>
<tr><td style="padding: 0 0 12px 0;" valign="top">
<div style="font-weight:600;color:#111827;font-size:14px;">4. Answer the questions once</div>
<div style="font-size:14px;color:#4b5563;line-height:1.55;">Publish your venue details &mdash; stage, sound, lighting, load-in, arrival time, bar and food tab &mdash; and every artist sees them on every gig you post. The same questions stop arriving one text at a time.</div>
</td></tr>
<tr><td style="padding: 0 0 12px 0;" valign="top">
<div style="font-weight:600;color:#111827;font-size:14px;">5. Pay once, we handle the rest</div>
<div style="font-size:14px;color:#4b5563;line-height:1.55;">Card or bank transfer. The artist is paid automatically the day after the show &mdash; no envelopes, no checks to write.</div>
</td></tr>
<tr><td style="padding: 0;" valign="top">
<div style="font-weight:600;color:#111827;font-size:14px;">6. Require contracts?</div>
<div style="font-size:14px;color:#4b5563;line-height:1.55;">Both sides sign online, so every booking has the same terms in writing. Nothing to print, nothing to find later. Paper contracts are also available.</div>
</td></tr>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6; color: #4b5563;">And when any artist asks about playing, simply send them to your GigsFill page. They see your open dates, your room and what the gig pays, and can ask to join your list. You see their music, video and set list &mdash; and decide in your own time.</p>
{{personal_note}}
<div style="text-align: center; margin: 0 0 14px 0;">
<a href="{{aff_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Create a free venue account</a>
</div>
<p style="margin: 0 0 16px 0; font-size: 14px; color: #4b5563; text-align: center; line-height:1.6;">Rather be walked through it first?<br><a href="https://gigsfill.com/#demo" style="color:#06b6d4;font-weight:600;">Request a live demo</a> &mdash; 20 minutes, pick a time that suits you.</p>
<p style="margin: 0 0 20px 0; font-size: 13px; color: #6b7280; text-align: center; line-height:1.6; padding: 14px 16px; background:#f9fafb; border-radius:6px;">GigsFill is new, and deliberately so &mdash; we are taking venues on one at a time and setting each one up ourselves. The acts you bring stay yours; the wider roster grows as venues like you bring theirs.</p>
<p style="margin: 0; font-size: 13px; color: #9ca3af; text-align: center;">Free to sign up &middot; No monthly fee &middot; Nothing charged until you book a gig</p>
</td>
</tr>
<tr>
<td class="gf-pad" style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },

    "transfer_failed_artist": {
        "subject": 'Payment update - {{venue_name}} gig on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Payment Update</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, we have an update on your gig payment.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fefce8; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 120px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td colspan="2" style="padding: 8px 0 0 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; font-weight: 600;">Your Payout</td>
<td style="padding: 6px 0; font-size: 16px; color: #059669; font-weight: bold;">${{payout_amount}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">The venue was successfully charged but the transfer to you failed.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">The GigsFill team is working on this issue and you will receive your payment as soon as possible.&#160; Make sure your payment account is setup and verified in the Payments tab.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "transfer_failed_venue": {
        "subject": 'Payment update - {{artist_name}} gig on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Payment Update</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi there, we have an update regarding your recent gig payment.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fefce8; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 120px;">Artist</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{start_time}} &#8211; {{end_time}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td colspan="2" style="padding: 8px 0 0 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; font-weight: 600;">You Were Charged</td>
<td style="padding: 6px 0; font-size: 16px; color: #dc2626; font-weight: bold;">${{venue_charge}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Artist Payout</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{payout_amount}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">You were charged <strong>${{venue_charge}}</strong> but the transfer to the artist failed.&#160; This usually means the artist&#39;s payment method is not correct.</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">The GigsFill team is working on this issue and the artist will receive their payment as soon as possible.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "cancelled_gig_preferred_blast": {
        "subject": '🎵 Gig just opened up at {{venue_name}} on {{date}}!',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #f59e0b;">Gig Just Opened Up!&#160;</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, a gig at <strong>{{venue_name}}</strong> just became available after a cancellation. {{#artist_books}}As a preferred artist, you have first access to book it.{{/artist_books}}{{#waive_frequency}} The venue has waived its frequency limit for this reminder, so you can book even inside your usual frequency window.{{/waive_frequency}}{{#venue_books}}{{venue_name}} books its own line-up, so there is nothing to claim — tell them you can play this date and they pick who plays.{{/venue_books}}</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #d97706; font-weight: bold;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{slots_html}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}&amp;blast_token={{blast_token}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View This Gig</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "cancelled_gig_radius_blast": {
        "subject": '🎵 Last-minute gig available near you - {{venue_name}} on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #dc2626;">Last-Minute Gig Near You!&#160;</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> has an urgent opening less than 36 hours away. This gig is within {{radius_miles}} miles of you, and preferred status is not required for it!</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fef2f2; border: 1px solid #fca5a5; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #dc2626; font-weight: bold;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{#styles}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Styles</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{styles}}</td>
</tr>{{/styles}}
{{slots_html}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&amp;open_gig={{gig_id}}&amp;blast_token={{blast_token}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View This Gig</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_gig_edited": {
        "subject": 'Gig updated at {{venue_name}} on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #f59e0b;">Gig Updated</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> has made changes to your upcoming gig. Here are the updated details:</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;"><br>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{#styles}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Styles</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{styles}}</td>
</tr>{{/styles}}
{{slots_html}}
<tr>
<td colspan="2" style="padding: 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}&open_gig={{gig_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Updated Gig</a></td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "waitlist_gig_available": {
        "subject": "🎵 A gig you're waitlisted for just opened up at {{venue_name}}!",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody><tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;"></a></td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #8b5cf6;">Waitlist Spot Available!</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, a gig you were waitlisted for at <strong>{{venue_name}}</strong> has just opened up. Take a look before it&#39;s filled.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa; border-radius: 6px; margin-bottom: 24px;">
<tbody><tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%"><tbody>
<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;width:130px;">Venue</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{{venue_name}}</td></tr>
<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Date</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{{date}}</td></tr>
<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Time</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{{start_time}}{{end_time}}</td></tr>
<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Pay</td><td style="padding:6px 0;font-size:14px;color:#059669;font-weight:600;">${{pay}}</td></tr>
<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Type</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{{artist_type}}</td></tr>
{{#band_formats}}<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Lineup</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{{band_formats}}</td></tr>{{/band_formats}}{{#repertoire}}<tr><td style="padding:6px 0;font-size:14px;color:#6b7280;">Repertoire</td><td style="padding:6px 0;font-size:14px;color:#111827;font-weight:500;">{{repertoire}}</td></tr>{{/repertoire}}
</tbody></table>
</td></tr></tbody></table>
<div style="margin:24px 0;">
<a href="{{booking_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View This Gig</a>
</div>
<p style="margin:8px 0 0;font-size:13px;color:#9ca3af;">Act fast - this gig is now open to all eligible artists. You received this because you joined the waitlist.</p>
</td></tr>
</tbody></table>
</td></tr></tbody></table>'''
    },

    "waitlist_offer": {
        "subject": "🎤 A gig just opened up for you at {{venue_name}}!",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="display:block;border:0;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">A Gig Just Opened Up!</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi <strong>{{artist_name}}</strong> &#8212; you were on the waitlist at <strong>{{venue_name}}</strong> and a slot just opened up! You have until <strong>{{offer_deadline}}</strong> to claim it before it goes to the next artist.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Date</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td></tr>
{{#artist_type}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Type</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td></tr>{{/artist_type}}
{{#band_formats}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Lineup</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td></tr>{{/band_formats}}{{#repertoire}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Repertoire</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td></tr>{{/repertoire}}
{{slots_html}}
</table>
</td></tr>
</table>
<div style="margin: 24px 0; display: flex; gap: 12px; flex-wrap: wrap;">
<a href="{{book_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">&#10003; View This Gig</a>
<a href="{{decline_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">&#10005; Not Available</a>
</div>
<p style="margin: 8px 0 0; font-size: 13px; color: #9ca3af;">This exclusive offer expires in {{expires_hours}}. After that, it goes to the next artist on the waitlist.</p>
</td></tr>
<tr><td style="padding: 20px 40px; background: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #6b7280; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>''',
    },

    "support_ticket_received": {
        "subject": "[GigsFill Support #{{ticket_id}}] {{subject}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color:#f8f9fa;">
<tr><td style="padding:40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width:560px;margin:0 auto;background-color:#ffffff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding:32px 40px 24px;border-bottom:1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding:32px 40px;">
<h1 style="margin:0 0 16px;font-size:20px;font-weight:600;color:#059669;">We got your message!</h1>
<p style="margin:0 0 20px;font-size:15px;line-height:1.6;color:#4b5563;">Hi <strong>{{user_name}}</strong> - thanks for reaching out. We&#39;ve received your support request and will get back to you as soon as possible.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background:#f0fdf4;border:1px solid #86efac;border-radius:6px;margin-bottom:24px;">
<tr><td style="padding:20px;">
<table role="presentation" width="100%">
<tr>
<td style="padding:5px 0;font-size:13px;color:#6b7280;width:100px;">Ticket #</td>
<td style="padding:5px 0;font-size:14px;color:#111827;font-weight:600;">{{ticket_id}}</td>
</tr>
<tr>
<td style="padding:5px 0;font-size:13px;color:#6b7280;">Category</td>
<td style="padding:5px 0;font-size:14px;color:#111827;font-weight:500;">{{category}}</td>
</tr>
<tr>
<td style="padding:5px 0;font-size:13px;color:#6b7280;vertical-align:top;">Subject</td>
<td style="padding:5px 0;font-size:14px;color:#111827;font-weight:500;">{{subject}}</td>
</tr>
</table>
</td></tr>
</table>
<div style="background:#f3f4f6;border-radius:6px;padding:16px;margin-bottom:24px;font-size:14px;line-height:1.6;color:#374151;white-space:pre-wrap;">{{description}}</div>
<p style="margin:0 0 16px;font-size:14px;color:#4b5563;">You&#39;ll receive an email when we reply. You can also view and respond to this ticket at any time using the link below.</p>
<div style="margin:0 0 8px;">
<a href="{{reply_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View My Ticket</a>
</div>
</td></tr>
<tr><td style="padding:20px 40px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0;color:#6b7280;font-size:12px;text-align:center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color:#6b7280;text-decoration:none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>''',
    },

    "support_ticket_reply": {
        "subject": "Re: [GigsFill Support #{{ticket_id}}] {{ticket_subject}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color:#f8f9fa;">
<tr><td style="padding:40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width:560px;margin:0 auto;background-color:#ffffff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding:32px 40px 24px;border-bottom:1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding:32px 40px;">
<h1 style="margin:0 0 8px;font-size:20px;font-weight:600;color:#0ea5e9;">Support Reply</h1>
<p style="margin:0 0 4px;font-size:14px;color:#6b7280;">Ticket #{{ticket_id}} &middot; {{ticket_subject}}</p>
<p style="margin:16px 0 20px;font-size:15px;line-height:1.6;color:#4b5563;">Hi <strong>{{user_name}}</strong>,</p>
<div style="background:#e0f2fe;border-radius:6px;padding:16px;margin:0 0 20px;font-size:14px;line-height:1.6;color:#1e293b;white-space:pre-wrap;">{{reply_body}}</div>
{{#previous_thread}}<hr style="border:none;border-top:1px solid #e5e7eb;margin:20px 0 16px;">
<p style="font-size:12px;color:#9ca3af;margin:0 0 8px;">Previous messages:</p>
{{previous_thread}}
{{/previous_thread}}
<hr style="border:none;border-top:1px solid #e5e7eb;margin:20px 0 16px;">
<p style="font-size:12px;color:#9ca3af;margin:0 0 8px;">Original ticket:</p>
<div style="background:#f3f4f6;border-radius:6px;padding:12px 16px;font-size:13px;color:#374151;line-height:1.5;">
<div style="font-size:11px;color:#6b7280;margin-bottom:4px;"><strong>{{user_name}}</strong> &middot; {{category}}</div>
<div>{{description}}</div>
</div>
<div style="margin:24px 0 8px;">
<a href="{{reply_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View &amp; Reply</a>
</div>
</td></tr>
<tr><td style="padding:20px 40px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0;color:#6b7280;font-size:12px;text-align:center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color:#6b7280;text-decoration:none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>''',
    },


    "support_ticket_admin_notification": {
        "subject": "[GigsFill Support #{{ticket_id}}] {{subject}}",
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color:#f8f9fa;">
<tr><td style="padding:40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width:560px;margin:0 auto;background-color:#ffffff;border-radius:8px;box-shadow:0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding:32px 40px 24px;border-bottom:1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding:32px 40px;">
<h1 style="margin:0 0 6px;font-size:20px;font-weight:600;color:#f59e0b;">&#128276; New Support Ticket</h1>
<p style="margin:0 0 20px;font-size:13px;color:#6b7280;">Ticket #{{ticket_id}} &middot; submitted {{submitted_at}}</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background:#fffbeb;border:1px solid #fcd34d;border-radius:6px;margin-bottom:20px;">
<tr><td style="padding:20px;">
<table role="presentation" width="100%">
<tr>
<td style="padding:5px 0;font-size:13px;color:#92400e;width:90px;font-weight:600;">From</td>
<td style="padding:5px 0;font-size:14px;color:#111827;font-weight:600;">{{user_name}}</td>
</tr>
<tr>
<td style="padding:5px 0;font-size:13px;color:#92400e;font-weight:600;">Email</td>
<td style="padding:5px 0;font-size:14px;color:#111827;">{{user_email}}</td>
</tr>
<tr>
<td style="padding:5px 0;font-size:13px;color:#92400e;font-weight:600;">Category</td>
<td style="padding:5px 0;font-size:14px;color:#111827;">{{category}}</td>
</tr>
<tr>
<td style="padding:5px 0;font-size:13px;color:#92400e;font-weight:600;vertical-align:top;">Subject</td>
<td style="padding:5px 0;font-size:14px;color:#111827;font-weight:600;">{{subject}}</td>
</tr>
</table>
</td></tr>
</table>
<p style="margin:0 0 8px;font-size:12px;color:#9ca3af;text-transform:uppercase;letter-spacing:.05em;font-weight:600;">Message</p>
<div style="background:#f3f4f6;border-radius:6px;padding:16px;font-size:14px;line-height:1.6;color:#374151;">{{description}}</div>
<div style="margin:24px 0 8px;">
<a href="{{admin_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View &amp; Reply in Admin</a>
</div>
</td></tr>
<tr><td style="padding:20px 40px;background:#f8f9fa;border-top:1px solid #eee;">
<p style="margin:0;color:#6b7280;font-size:12px;text-align:center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color:#6b7280;text-decoration:none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>''',
    },

    "new_gigs_batch_blast": {
        "subject": '🎵 New Gigs Available at {{venue_name}}!',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody><tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;display:block;border:0;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 8px 0; font-size: 22px; font-weight: 600; color: #f59e0b;">New Gigs Available!</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">
Hi {{artist_name}}, <strong>{{venue_name}}</strong> has just added new gig dates{{#artist_books}} and you're invited to book one that works for you!{{/artist_books}}{{#venue_books}}. They book their own line-up, so you can't claim one yourself &mdash; mark the nights you can play and they'll pick who plays.{{/venue_books}}
</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tbody><tr><td style="padding: 20px;">
<p style="margin: 0 0 12px 0; font-size: 13px; font-weight: 700; color: #92400e; text-transform: uppercase; letter-spacing: 0.05em;">Available Dates</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Venue</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td></tr>
{{#venue_address}}<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td></tr>{{/venue_address}}
</tbody>
</table>
{{gigs_list_html}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin-top:8px;">
<tbody>
<tr><td colspan="2" style="padding: 4px 0; border-top: 1px solid #fcd34d;"></td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 130px;">Capacity</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td></tr>
<tr><td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td><td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td></tr>
</tbody>
</table>
</td></tr></tbody>
</table>
<a href="{{booking_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">{{#artist_books}}View Open Gigs{{/artist_books}}{{#venue_books}}Mark Your Available Dates{{/venue_books}}</a>
<p style="margin: 0; font-size: 13px; color: #6b7280; line-height: 1.6;">
You're receiving this because you're a preferred artist at {{venue_name}} or within their blast radius.{{#artist_books}} Book fast - these fill up quickly!{{/artist_books}}{{#venue_books}} The sooner they know you're free, the sooner they can build the schedule.{{/venue_books}}
</p>
</td></tr>
<tr><td style="padding: 20px 40px; background-color: #f9fafb; border-top: 1px solid #eee; border-radius: 0 0 8px 8px;">
<p style="margin: 0; font-size: 12px; color: #9ca3af; text-align: center;">GigsFill &middot; <a href="https://gigsfill.com" style="color:#9ca3af;">gigsfill.com</a></p>
</td></tr>
</tbody></table>
</td></tr></tbody></table>''',
    },


    "venue_review_request": {
        "subject": "How was {{artist_names}}? Leave a review ⭐",
        "body": '''
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 8px 0; font-size: 22px; font-weight: 600; color: #111827;">How was {{artist_names}}? &#11088;</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">
  Hi <strong>{{venue_name}}</strong> - your gig <strong>{{gig_title}}</strong> on <strong>{{gig_date}}</strong> is complete. Leave a quick review to help other venues discover great talent on GigsFill.
</p>
{{artists_block}}
{{review_buttons}}
<p style="margin: 0; font-size: 12px; color: #9ca3af;">Reviews help artists grow their reputation and make GigsFill better for everyone.</p>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
''',
    },

    "artist_review_request": {
        "subject": "How was {{venue_name}}? Leave a review ⭐",
        "body": '''
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 8px 0; font-size: 22px; font-weight: 600; color: #111827;">How was {{venue_name}}? &#11088;</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">
  Hi <strong>{{artist_name}}</strong> - your gig <strong>{{gig_title}}</strong> at <strong>{{venue_name}}</strong> on <strong>{{gig_date}}</strong> is complete. Leave a quick review to share your experience with this venue.
</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0">
<tr><td style="padding-bottom: 20px;">
<a href="{{review_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">&#11088; Leave a Review</a>
</td></tr>
</table>
<p style="margin: 0; font-size: 12px; color: #9ca3af;">Your review helps other artists find great venues on GigsFill.</p>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
''',
    },

    # ── HOLD GIG (Jun 2026) ────────────────────────────────────────────
    # 5 templates wired into services/gig_hold.py for the venue-initiated
    # private offer cycle. Visual vocabulary matches the existing
    # waitlist + invitation templates above: 560px white card on
    # #f8f9fa, GigsFill logo header, padded content section, footer.
    # Accept = green (#16a34a). Decline = white w/ red border (#dc2626).
    # Matches entity_invitation pattern.
    # ────────────────────────────────────────────────────────────────────

    "hold_offer_artist": {
        "subject": "{{venue_name}} wants to book you — {{date}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #d97706;">You&#39;ve got a private offer</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> is offering you this gig before opening it to anyone else. {{slots_pitch}}</p>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">You have <strong>{{offer_window_label}}</strong> to accept{{multi_slot_pick_note}} or decline.{{#rotation_next}} If we don&#39;t hear back, the offer moves to the next artist on the venue&#39;s list.{{/rotation_next}}{{#rotation_none}} If we don&#39;t hear back, the offer lapses and the night opens back up.{{/rotation_none}}</p>
{{#members_off_any}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin:0 0 18px;"><tr><td style="padding:12px 14px;background:#fffbeb;border:1px solid #fcd34d;border-radius:8px;">
<p style="margin:0 0 6px;font-size:14px;font-weight:700;color:#92400e;">{{members_off_head}}</p>
<p style="margin:0;font-size:14px;line-height:1.6;color:#78350f;">{{members_off_body}}</p>
</td></tr></table>
{{/members_off_any}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{slots_table_rows}}
{{#notes_to_artist}}<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>{{/notes_to_artist}}
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</table>
</td></tr>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 auto;">
<tr>
<td style="padding-right: 12px;">
<a href="{{respond_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">{{accept_label}}</a>
</td>
<td>
<a href="{{decline_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Decline</a>
</td>
</tr>
</table>
<p style="margin: 24px 0 0 0; font-size: 13px; color: #9ca3af;">Offer expires {{offer_expires_human}}.</p>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    "hold_offer_reminder_artist": {
        "subject": "Reminder: {{time_left_label}} left on your offer from {{venue_name}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #d97706;">{{time_left_label}} left on your offer</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, just a heads up — the private gig offer from <strong>{{venue_name}}</strong> for {{date}} expires <strong>{{offer_expires_human}}</strong>, {{time_left_label}} from now.{{#rotation_next}} After that, it moves to the next artist on the venue&#39;s list.{{/rotation_next}}{{#rotation_none}} After that it lapses, and the venue opens the night back up.{{/rotation_none}}</p>
{{#members_off_any}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin:0 0 18px;"><tr><td style="padding:12px 14px;background:#fffbeb;border:1px solid #fcd34d;border-radius:8px;">
<p style="margin:0 0 6px;font-size:14px;font-weight:700;color:#92400e;">{{members_off_head}}</p>
<p style="margin:0;font-size:14px;line-height:1.6;color:#78350f;">{{members_off_body}}</p>
</td></tr></table>
{{/members_off_any}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Address</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_address_link}}</td>
</tr>
{{#title}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Title</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{title}}</td>
</tr>{{/title}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
{{slots_table_rows}}
{{#notes_to_artist}}<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; vertical-align: top;">Notes</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td>
</tr>{{/notes_to_artist}}
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #e5e7eb;"></td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Capacity</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_capacity}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Arrival</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{arrival_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Bar Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{bar_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Food Tab</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{food_tab}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Stage</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{stage_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Sound</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{sound_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Engineer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{engineer_info}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lighting</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{lighting_info}}</td>
</tr>
</table>
</td></tr>
</table>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 auto;">
<tr>
<td style="padding-right: 12px;">
<a href="{{respond_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">{{accept_label}}</a>
</td>
<td>
<a href="{{decline_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Decline</a>
</td>
</tr>
</table>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    # "hold_accept_venue" -- the venue's "Hold Accepted" email -- was here.
    # Removed 2026-12-16. Its sender, `_notify_venue_accept`, went on
    # 2026-12-01 because one acceptance gave the venue two emails and two
    # Activity Center rows; the owner, on both: *"Only need 1. don't need
    # this one, the hold email ... the actual booked email is good"*. A
    # successful acceptance is a BOOKING, so `notify_gig_booked` +
    # `send_booking_emails` say everything this said. The template outlived
    # the sender by two weeks, and `_populate_email_templates` re-INSERTed
    # it into the runtime DB on every startup -- so it sat in the admin
    # dropdown, which admin reads as the set of live communications. Deleted
    # rather than left orphaned, same call as `venue_ach_processing` above;
    # the production row went with it, since the file->DB sync never prunes.
    # Its body also carried two BARE vars nothing supplies
    # (remaining_slots_note, slot_info_phrase), which would have mailed as
    # literal braces had anyone wired a sender from the dropdown.

    "hold_series_offer_artist": {
        "subject": "{{venue_name}} — {{gig_count}} dates offered just to you",
        "body": '''<!DOCTYPE html>
<html>
<body style="font-family: -apple-system, BlinkMacSystemFont, sans-serif; max-width: 600px; margin: 0 auto; padding: 24px; background:#f9fafb;">
<table cellpadding="0" cellspacing="0" border="0" style="width: 100%; background: white; border-radius: 12px; padding: 24px;">
<tr><td>
<p style="margin: 0 0 8px 0; font-size: 16px; color: #111827;">Hi {{artist_name}},</p>
<p style="margin: 0 0 12px 0; font-size: 14px; color: #374151; line-height: 1.45;"><strong>{{venue_name}}</strong> just launched a recurring series and is offering it to you first — <strong>{{gig_count}} dates</strong> to pick from. You can book as many as you want; nothing happens until you confirm.</p>
<p style="margin: 0 0 14px 0; font-size: 13px; color: #6b7280; line-height: 1.4;">{{freq_note}}</p>
<table cellpadding="0" cellspacing="0" border="0" style="margin:0 0 20px 0;border-collapse:collapse;">
<thead><tr>
<th style="text-align:left;padding:4px 16px 4px 0;font-size:11px;color:#9ca3af;text-transform:uppercase;letter-spacing:0.05em;border-bottom:1px solid #e5e7eb;white-space:nowrap;">Date</th>
<th style="text-align:left;padding:4px 16px 4px 0;font-size:11px;color:#9ca3af;text-transform:uppercase;letter-spacing:0.05em;border-bottom:1px solid #e5e7eb;white-space:nowrap;">Time</th>
<th style="text-align:right;padding:4px 0 4px 0;font-size:11px;color:#9ca3af;text-transform:uppercase;letter-spacing:0.05em;border-bottom:1px solid #e5e7eb;white-space:nowrap;">Pay</th>
</tr></thead>
<tbody>{{rows_html}}</tbody>
</table>
<table cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin: 8px 0 20px 0;">
<tr><td style="padding: 16px 18px;">
<p style="margin: 0 0 10px 0; font-size: 12px; color: #92400e; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em;">Venue Details</p>
<table cellpadding="0" cellspacing="0" border="0" width="100%">
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280; width: 90px;">Address</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{venue_address_link}}</td></tr>
{{#notes_to_artist}}<tr><td colspan="2" style="padding: 4px 0; border-top: 1px solid #fcd34d;"></td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280; vertical-align: top;">Notes</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500; white-space: pre-wrap;">{{notes_to_artist}}</td></tr>{{/notes_to_artist}}
<tr><td colspan="2" style="padding: 4px 0; border-top: 1px solid #fcd34d;"></td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280;">Capacity</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{venue_capacity}}</td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280;">Arrival</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{arrival_info}}</td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280;">Bar Tab</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{bar_tab}}</td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280;">Food Tab</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{food_tab}}</td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280;">Stage</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{stage_info}}</td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280;">Sound</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{sound_info}}</td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280;">Engineer</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{engineer_info}}</td></tr>
<tr><td style="padding: 4px 0; font-size: 13px; color: #6b7280;">Lighting</td><td style="padding: 4px 0; font-size: 13px; color: #111827; font-weight: 500;">{{lighting_info}}</td></tr>
</table>
</td></tr>
</table>
<table cellpadding="0" cellspacing="0" border="0" style="margin: 4px 0;"><tr>
<td style="padding-right: 12px;"><a href="{{pick_url}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Pick Your Dates →</a></td>
<td><a href="{{decline_url}}" style="display:inline-block;background-color:#ffffff;border:1px solid #dc2626;color:#dc2626;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Decline All</a></td>
</tr></table>
<p style="margin: 16px 0 0 0; font-size: 12px; color: #9ca3af; line-height: 1.4;">You have {{window_label}} to respond. If we don't hear back, the offer moves to the next artist on the venue's list.</p>
</td></tr>
</table>
</body>
</html>'''
    },

    "hold_decline_venue": {
        # 2026-12-05: BOTH HALVES OF THE OLD SUBJECT COULD BE FALSE.
        # "declined" was fixed text on an email whose body already has
        # `decline_reason_phrase` precisely because an offer that LAPSED
        # was not declined; and "moving on" is the same promise the body's
        # `next_step_note` had to stop making -- at a hand-booking venue
        # nothing moves on, because the offer went to one artist the venue
        # picked. The phrase and the date are both already supplied by
        # `gig_hold._notify_venue_decline`, and the date is what tells a
        # venue with several open nights which one this is about.
        "subject": "{{artist_name}} {{decline_reason_phrase}} your offer for {{date}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #6b7280;">Offer Not Accepted</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;"><strong>{{artist_name}}</strong> {{decline_reason_phrase}} the private offer for the gig on <strong>{{date}}</strong>.</p>
<p style="margin: 0 0 16px 0; font-size: 14px; color: #6b7280; line-height: 1.6;">{{#artist_type}}{{artist_type}}{{/artist_type}}{{#band_formats}} &middot; {{band_formats}}{{/band_formats}}{{#repertoire}} &middot; {{repertoire}}{{/repertoire}}</p>
{{#artist_note_any}}
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="margin:0 0 20px;"><tr><td style="padding:14px 16px;background:#f9fafb;border-left:3px solid #8b5cf6;border-radius:4px;">
<p style="margin:0 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:0.06em;font-weight:700;color:#6b7280;">What they said</p>
<p style="margin:0;font-size:15px;line-height:1.6;color:#374151;white-space:pre-wrap;">{{artist_note}}</p>
</td></tr></table>
{{/artist_note_any}}
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{next_step_note}}</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Calendar</a>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    "hold_exhausted_venue": {
        "subject": "Action needed: your hold for {{date}} ran out of artists",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #d97706;">Your hold ran out of artists</h1>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{venue_name}}, every artist on your hold list for the gig on <strong>{{date}}</strong> has either declined or let the offer expire.</p>

<!-- Booked slots — what DID get filled -->
<h2 style="margin: 0 0 8px 0; font-size: 15px; font-weight: 600; color: #059669;">Already booked ({{booked_slot_count}})</h2>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f0fdf4; border: 1px solid #86efac; border-radius: 6px; margin-bottom: 18px;">
<tr><td style="padding: 16px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
{{booked_slots_html}}
</table>
</td></tr>
</table>

<!-- Open slots — what still needs an artist -->
<h2 style="margin: 0 0 8px 0; font-size: 15px; font-weight: 600; color: #d97706;">Still open ({{open_slot_count}})</h2>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #fffbeb; border: 1px solid #fcd34d; border-radius: 6px; margin-bottom: 18px;">
<tr><td style="padding: 16px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
{{open_slots_html}}
<tr>
<td style="padding: 8px 0 0 0; font-size: 13px; color: #6b7280; border-top: 1px solid rgba(212,148,6,0.25); width: 130px;">Artists tried</td>
<td style="padding: 8px 0 0 0; font-size: 13px; color: #6b7280; border-top: 1px solid rgba(212,148,6,0.25);">{{artists_tried_count}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 8px 0 0 0; font-size: 13px; color: #6b7280; border-top: 1px solid rgba(212,148,6,0.25); width: 130px;">Type</td>
<td style="padding: 8px 0 0 0; font-size: 13px; color: #6b7280; border-top: 1px solid rgba(212,148,6,0.25);">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 8px 0 0 0; font-size: 13px; color: #6b7280; border-top: 1px solid rgba(212,148,6,0.25); width: 130px;">Lineup</td>
<td style="padding: 8px 0 0 0; font-size: 13px; color: #6b7280; border-top: 1px solid rgba(212,148,6,0.25);">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 8px 0 0 0; font-size: 13px; color: #6b7280; border-top: 1px solid rgba(212,148,6,0.25); width: 130px;">Repertoire</td>
<td style="padding: 8px 0 0 0; font-size: 13px; color: #6b7280; border-top: 1px solid rgba(212,148,6,0.25);">{{repertoire}}</td>
</tr>{{/repertoire}}
</table>
</td></tr>
</table>

<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">Open it up to all artists, or cancel the slots that didn&#39;t fill — your call. Manage from your calendar:</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Decide What to Do</a>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    # ─────────────────────────────────────────────────────────────────────
    # Door-deal settlement summary (Aug 12 2026)
    # ─────────────────────────────────────────────────────────────────────
    # Fired from routes/door_settle.py after a venue enters door receipts.
    # Both venue + artist get a receipt of the math so there's a written
    # trail of how the final pay was calculated (guarantee floor + door
    # share). Small-venue door deals used to just quietly become a bank
    # transfer — this gives both sides a document to reference.
    "door_settlement_summary_artist": {
        "subject": "Settlement filed — {{venue_name}} on {{date}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a></td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #059669;">Your Door Deal Settlement</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> just filed the door receipts for your gig on <strong>{{date}}</strong>. Here&#39;s how your pay was calculated:</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f0fdf4; border: 1px solid #86efac; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 45%;">Door receipts</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{door_receipts_dollars}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 45%;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 45%;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 45%;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Your door share ({{door_pct}}%)</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{door_share_dollars}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Guarantee (floor)</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{guarantee_dollars}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #86efac;"></td>
</tr>
<tr>
<td style="padding: 10px 0 6px 0; font-size: 15px; color: #111827; font-weight: 700;">Final payout</td>
<td style="padding: 10px 0 6px 0; font-size: 15px; color: #059669; font-weight: 700;">${{final_pay_dollars}}</td>
</tr>
</table>
<p style="margin: 12px 0 0 0; font-size: 13px; color: #6b7280; line-height: 1.5;">You&#39;re paid the <strong>higher</strong> of the guarantee or (guarantee + door share). {{settlement_narrative}}</p>
</td></tr>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{platform_note}}</p>
<a href="https://gigsfill.com/app/artist-book-gigs.html?artist_id={{artist_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View My Payments</a>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    "door_settlement_summary_venue": {
        "subject": "Settlement filed — {{artist_name}} on {{date}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr><td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr><td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a></td></tr>
<tr><td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #059669;">Door Deal Settlement Filed</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{user_name}}, you filed the door receipts for <strong>{{artist_name}}</strong>&#39;s gig on <strong>{{date}}</strong>. Here&#39;s the final math for your records:</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f0fdf4; border: 1px solid #86efac; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 45%;">Door receipts</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{door_receipts_dollars}}</td>
</tr>
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 45%;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 45%;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 45%;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Artist door share ({{door_pct}}%)</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{door_share_dollars}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Guarantee (floor)</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">${{guarantee_dollars}}</td>
</tr>
<tr>
<td colspan="2" style="padding: 4px 0; border-top: 1px solid #86efac;"></td>
</tr>
<tr>
<td style="padding: 10px 0 6px 0; font-size: 15px; color: #111827; font-weight: 700;">Artist paid</td>
<td style="padding: 10px 0 6px 0; font-size: 15px; color: #059669; font-weight: 700;">${{final_pay_dollars}}</td>
</tr>
</table>
<p style="margin: 12px 0 0 0; font-size: 13px; color: #6b7280; line-height: 1.5;">Artist is paid the <strong>higher</strong> of guarantee or (guarantee + door share). {{settlement_narrative}}</p>
</td></tr>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; color: #6b7280;">{{platform_note}}</p>
<a href="https://gigsfill.com/app/venue-create-gigs.html?venue_id={{venue_id}}" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View Payments</a>
</td></tr>
<tr><td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>'''
    },

    "venue_payment_arrangement_reminder": {
        'subject': 'Tonight: {{artist_name}} at {{venue_name}}',
        'body': '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 20px; font-weight: 700; color: #1a1a2e;">{{artist_name}} plays tonight</h1>
<div style="margin: 0 0 20px 0; padding: 14px 16px; background: #f9fafb; border-left: 3px solid #8b5cf6; border-radius: 4px; font-size: 14px; line-height: 1.7; color: #374151;"><b>{{artist_name}}</b><br>{{venue_name}} &middot; {{date_label}}<br>{{time_label}} &middot; {{pay_label}}</div>
{{#self_pay}}<div style="margin: 0 0 20px 0; padding: 14px 16px; background: #fffbeb; border-left: 3px solid #f59e0b; border-radius: 4px; font-size: 15px; line-height: 1.6; color: #92400e;"><b>You are paying {{artist_name}} yourself.</b> GigsFill is not collecting this money and will not pay them &mdash; settle up with them directly after the show. We bill only our booking fee ({{fee_label}}), once a month.</div>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #374151;">Expecting us to handle it instead? You can switch before the gig ends &mdash; see below.</p>
{{/self_pay}}{{#full_service}}<div style="margin: 0 0 20px 0; padding: 14px 16px; background: #f9fafb; border-left: 3px solid #8b5cf6; border-radius: 4px; font-size: 14px; line-height: 1.7; color: #374151;"><b>GigsFill is paying {{artist_name}} for you.</b> We charge your card after the show and pay them the next day, so there is nothing to hand over on the night. <b>Please do not pay them again yourself.</b></div>
<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #374151;">Your card will be charged {{charge_label}}.</p>
{{/full_service}}<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #374151;">Whichever it is, you can change it right up until the gig ends at <b>{{ends_label}}</b>. After that, tonight is settled and the change applies to your next booking.</p>
<a href="{{settings_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">Change who pays</a>
<p style="margin: 16px 0 0 0; font-size: 13px; line-height: 1.6; color: #6b7280;">This is sent on the morning of each booked gig so the arrangement is never a surprise. <a href="{{unsubscribe_url}}" style="color:#6b7280;">Turn these off</a>.</p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "artist_payment_arrangement_changed": {
        'subject': 'How you get paid for {{venue_name}} on {{date_label}} has changed',
        'body': '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 20px; font-weight: 700; color: #1a1a2e;">How you get paid for this gig has changed</h1>
<div style="margin: 0 0 20px 0; padding: 14px 16px; background: #f9fafb; border-left: 3px solid #8b5cf6; border-radius: 4px; font-size: 14px; line-height: 1.7; color: #374151;"><b>{{venue_name}}</b><br>{{date_label}} &middot; {{time_label}}<br>{{pay_label}}</div>
{{#self_pay}}<div style="margin: 0 0 20px 0; padding: 14px 16px; background: #fffbeb; border-left: 3px solid #f59e0b; border-radius: 4px; font-size: 15px; line-height: 1.6; color: #92400e;"><b>{{venue_name}} will now pay you directly.</b> GigsFill is not collecting this money, so ask the venue for it on the night &mdash; cash, check or however they settle up. Your pay has not changed.</div>
{{/self_pay}}{{#full_service}}<div style="margin: 0 0 20px 0; padding: 14px 16px; background: #f9fafb; border-left: 3px solid #8b5cf6; border-radius: 4px; font-size: 14px; line-height: 1.7; color: #374151;"><b>GigsFill will now pay you for this gig.</b> You do not need to collect from the venue &mdash; your payout lands the day after you play, as normal. Your pay has not changed.</div>
{{/full_service}}<p style="margin: 0 0 16px 0; font-size: 15px; line-height: 1.6; color: #374151;">The venue changed this on their account. Your booking, your contract and the amount are all exactly as they were &mdash; only which hand the money comes from.</p>
<a href="{{gig_url}}" target="_blank" style="display:inline-block;background-color:#8b5cf6;background-image:linear-gradient(135deg,#8b5cf6,#06b6d4);border:1px solid #8b5cf6;color:#ffffff;padding:13px 28px;border-radius:6px;font-size:15px;font-weight:600;text-decoration:none;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">View the gig</a>
<p style="margin: 16px 0 0 0; font-size: 13px; line-height: 1.6; color: #6b7280;">Questions? Reply to this email and a person will read it. <a href="{{unsubscribe_url}}" style="color:#6b7280;">Email settings</a>.</p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },

    "showcase_pitch_reply_yes": {
        'subject': '{{venue_name}} said yes to {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{venue_name}} said yes</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, {{venue_name}} answered your showcase pitch and wants the night. It is already on your calendar with the details below, so nothing is lost &mdash; but it is not a GigsFill booking yet, and the next move is theirs, not yours.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #ecfdf5; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
{{#date}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>{{/date}}
{{#slot_times}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{slot_times}}</td>
</tr>{{/slot_times}}
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
{{#note}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 24px 0;"><tr><td style="background:#f9fafb;border-left:3px solid #8b5cf6;border-radius:4px;padding:14px 16px;font-size:14px;line-height:1.65;color:#374151;"><strong style="color:#1a1a2e;">What they said:</strong><br>{{note}}</td></tr></table>{{/note}}
<p style="margin: 0 0 16px 0; font-size: 14px; line-height: 1.65; color: #4b5563;"><strong>What happens now:</strong>{{#venue_on_gigsfill}} they already have a GigsFill venue, so they are one step from posting this night and offering you the slot &mdash; you will get that offer to accept.{{/venue_on_gigsfill}}{{#venue_needs_signup}} they are setting their venue up on GigsFill now. Once that is done they post this night and offer you the slot, and you accept it here.{{/venue_needs_signup}} Either way the offer comes to you &mdash; you do not need to chase them. If you want to say something in the meantime, do it from the showcase so it stays with the gig{{#has_venue_email}}, or write to {{venue_email}}{{/has_venue_email}}. Once the night is really on, use <strong>We Got A Venue</strong> to tell the {{yes_count}} people who said they would come.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 8px 0;"><tbody><tr><td style="background-color:#8b5cf6;border-radius:6px;" align="center"><a href="{{showcases_url}}" target="_blank" style="display:block;padding:13px 28px;color:#ffffff;text-decoration:none;font-size:15px;font-weight:600;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;white-space:nowrap;">Open my showcases</a></td></tr></tbody></table>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f9fafb; border-top: 1px solid #eee; border-radius: 0 0 8px 8px;">
<p style="margin: 0; font-size: 12px; line-height: 1.6; color: #9ca3af; text-align: center;">GigsFill &mdash; where venues post open nights and artists book them.</p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    "showcase_pitch_reply_no": {
        'subject': '{{venue_name}} passed on {{date}}',
        "body": '''<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tbody>
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tbody>
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;"><a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height: 40px; width: 160px; max-width: 160px; display: block; border: 0; outline: none;"></a></td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">{{venue_name}} passed on this one</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, {{venue_name}} answered your pitch and cannot take this date.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border-radius: 6px; margin-bottom: 24px;">
<tbody>
<tr>
<td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tbody>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 80px;">Venue</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
{{#date}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Date</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{date}}</td>
</tr>{{/date}}
{{#slot_times}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Time</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{slot_times}}</td>
</tr>{{/slot_times}}
{{#artist_type}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Type</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{artist_type}}</td>
</tr>{{/artist_type}}
{{#band_formats}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Lineup</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{band_formats}}</td>
</tr>{{/band_formats}}
{{#repertoire}}<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Repertoire</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{repertoire}}</td>
</tr>{{/repertoire}}
</tbody>
</table>
</td>
</tr>
</tbody>
</table>
{{#note}}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 24px 0;"><tr><td style="background:#f9fafb;border-left:3px solid #8b5cf6;border-radius:4px;padding:14px 16px;font-size:14px;line-height:1.65;color:#374151;"><strong style="color:#1a1a2e;">What they said:</strong><br>{{note}}</td></tr></table>{{/note}}
<p style="margin: 0 0 16px 0; font-size: 14px; line-height: 1.65; color: #4b5563;">Your headcount has not gone anywhere &mdash; {{yes_count}} people still said they would come, and the same showcase can be pitched to another room.{{#has_venue_email}} If it is worth asking them about a different date, they are at <a href="mailto:{{venue_email}}" style="color:#8b5cf6;">{{venue_email}}</a>.{{/has_venue_email}}</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 8px 0;"><tbody><tr><td style="background-color:#8b5cf6;border-radius:6px;" align="center"><a href="{{showcases_url}}" target="_blank" style="display:block;padding:13px 28px;color:#ffffff;text-decoration:none;font-size:15px;font-weight:600;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;white-space:nowrap;">Email another venue</a></td></tr></tbody></table>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f9fafb; border-top: 1px solid #eee; border-radius: 0 0 8px 8px;">
<p style="margin: 0; font-size: 12px; line-height: 1.6; color: #9ca3af; text-align: center;">GigsFill &mdash; where venues post open nights and artists book them.</p>
</td>
</tr>
</tbody>
</table>
</td>
</tr>
</tbody>
</table>'''
    },
    # A 1099-NEC is a LEGAL DOCUMENT and until 2026-12-24 it was the one
    # user-facing email in this tree built as an f-string in a route
    # (`routes/tax.py:send_1099`), wrapped in `except Exception: pass`,
    # so the venue saw "Send 1099" succeed whether or not the artist was
    # ever mailed. The audit comment ten lines below that block already
    # described exactly this failure -- it fixed the NOTIFICATION half in
    # May 2026 and left the email half doing it. The owner's rule is the
    # reason it is a template at all: *"all communications to users
    # should be in email templates so I can always see what is going out
    # to all the users of gigsfill."*
    #
    # `tax_1099_issued` is in `email_service.MANDATORY_NOTIFICATIONS`,
    # which is NOT a formality here: a payer is required to furnish the
    # recipient's copy, so a stored `email_preferences` row must not be
    # able to suppress it. Same reasoning as `password_reset` -- a thing
    # the recipient is owed, not a thing they opted into.
    #
    # The detail rows are the form's own fields in the form's own order,
    # which is why they are in `UNRANKED` in
    # `tests/test_email_template_editor.py` rather than in the gig-detail
    # ORDER. Deliberately mentions neither {{date}} nor {{pay}}: those
    # carry the artist_type / band_formats row requirement, and a tax
    # document has no lineup.
    "tax_1099_issued": {
        "subject": "Your 1099-NEC from {{venue_name}} for tax year {{tax_year}}",
        "body": '''<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin: 0; padding: 0; background-color: #f8f9fa; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f8f9fa;">
<tr>
<td style="padding: 40px 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="max-width: 560px; margin: 0 auto; background-color: #ffffff; border-radius: 8px; box-shadow: 0 1px 3px rgba(0,0,0,0.08);">
<tr>
<td style="padding: 32px 40px 24px 40px; border-bottom: 1px solid #eee;">
<a href="https://gigsfill.com" target="_blank" style="text-decoration:none;border:0;display:inline-block;"><img src="https://gigsfill.com/app/static/img/gigsfill-logo_light.png" alt="GigsFill" width="160" height="40" style="height:40px;width:160px;max-width:160px;display:block;border:0;outline:none;"></a>
</td>
</tr>
<tr>
<td style="padding: 32px 40px;">
<h1 style="margin: 0 0 16px 0; font-size: 22px; font-weight: 600; color: #111827;">Your 1099-NEC is ready</h1>
<p style="margin: 0 0 24px 0; font-size: 15px; line-height: 1.6; color: #4b5563;">Hi {{artist_name}}, <strong>{{venue_name}}</strong> has issued you a Form 1099-NEC for tax year {{tax_year}}. The figures below are what they reported.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%" style="background-color: #f9fafb; border: 1px solid #e5e7eb; border-radius: 6px; margin-bottom: 24px;">
<tr><td style="padding: 20px;">
<table role="presentation" cellspacing="0" cellpadding="0" border="0" width="100%">
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280; width: 150px;">Payer</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{venue_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Payer TIN</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{venue_tin_masked}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Recipient</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{recipient_name}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Recipient TIN</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{artist_tin_masked}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Tax Year</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827; font-weight: 500;">{{tax_year}}</td>
</tr>
<tr>
<td style="padding: 6px 0; font-size: 14px; color: #6b7280;">Gigs Performed</td>
<td style="padding: 6px 0; font-size: 14px; color: #111827;">{{gig_count}}</td>
</tr>
<tr>
<td style="padding: 14px 0 6px 0; font-size: 14px; color: #111827; font-weight: 600; border-top: 2px solid #d1d5db;">Box 1 Nonemployee Compensation</td>
<td style="padding: 14px 0 6px 0; font-size: 18px; color: #059669; font-weight: 700; border-top: 2px solid #d1d5db;">{{earnings}}</td>
</tr>
</table>
</td></tr>
</table>
<p style="margin: 0 0 24px 0; font-size: 14px; line-height: 1.6; color: #4b5563;">This is an important tax document &mdash; please keep it for your records. You can see it any time under the Taxes tab on your calendar.</p>
<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin: 0 0 8px 0;"><tbody><tr><td style="background-color:#8b5cf6;border-radius:6px;" align="center"><a href="{{taxes_url}}" target="_blank" style="display:block;padding:13px 28px;color:#ffffff;text-decoration:none;font-size:15px;font-weight:600;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;white-space:nowrap;">View my 1099s</a></td></tr></tbody></table>
<p style="margin: 20px 0 0 0; font-size: 13px; line-height: 1.6; color: #9ca3af;">GigsFill does not prepare or file tax forms. If anything here looks wrong, take it up with {{venue_name}} &mdash; they are the payer of record.</p>
</td>
</tr>
<tr>
<td style="padding: 24px 40px; background-color: #f8f9fa; border-top: 1px solid #eee;">
<p style="margin: 0; color: #6b7280; font-size: 12px; text-align: center;">&copy; 2026 GigsFill &middot; <a href="https://gigsfill.com" style="color: #1a1a2e; text-decoration: none;">gigsfill.com</a></p>
</td>
</tr>
</table>
</td>
</tr>
</table>
</body>
</html>'''
    },
}

def run_migration():
    """Populate email templates in database"""
    from backend.db import get_db_connection as _get_conn, _IS_POSTGRES
    conn = _get_conn()
    cursor = conn.cursor()

    # Check if table exists (syntax differs between SQLite and PostgreSQL)
    if _IS_POSTGRES:
        cursor.execute("SELECT 1 FROM information_schema.tables WHERE table_name='email_templates'")
    else:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='email_templates'")
    if not cursor.fetchone():
        # The SAME declaration as backend/db.py:1743, which is the authority
        # and is what production has. It used to declare
        # `notification_type TEXT UNIQUE NOT NULL` and a nullable
        # `template_key` -- the reverse -- and two declarations of one table
        # that disagree mean whichever CREATE runs first wins. In every
        # deploy that is db.py's (`main.py` calls `ensure_database()` before
        # `ensure_email_templates()`), so the legacy shape was born only by
        # running THIS module directly, which is exactly what the
        # "template not found" log lines tell a developer to do.
        cursor.execute("""
            CREATE TABLE email_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                template_key TEXT NOT NULL UNIQUE,
                subject TEXT,
                body TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()

    # Check columns.
    # Audit fix (May 2026 part 6): branch on _IS_POSTGRES; PRAGMA is SQLite-only.
    if _IS_POSTGRES:
        cursor.execute("SELECT column_name FROM information_schema.columns WHERE table_name='email_templates'")
        columns = [col[0] for col in cursor.fetchall()]
    else:
        cursor.execute("PRAGMA table_info(email_templates)")
        columns = [col[1] for col in cursor.fetchall()]
    # Only a database created by a pre-2026-12-18 copy of this file can have
    # `notification_type`, and there it is NOT NULL, so an insert must still
    # fill it. Branched rather than tried-and-caught: a failed statement
    # aborts the whole transaction on Postgres, so "try the other shape" is
    # not a fallback there, it is a second failure.
    legacy = 'notification_type' in columns
    key_column = 'notification_type' if legacy else 'template_key'

    for notification_type, template in TEMPLATES.items():
        cursor.execute(f"SELECT id FROM email_templates WHERE {key_column} = ?", (notification_type,))
        existing = cursor.fetchone()

        if existing:
            # Skip overwriting templates that have been manually customized with slots_html
            existing_body = cursor.execute(
                f"SELECT body FROM email_templates WHERE {key_column} = ?", (notification_type,)
            ).fetchone()
            if existing_body and '{{slots_html}}' in existing_body[0]:
                continue  # Preserve manually customized template
            cursor.execute(f"""
                UPDATE email_templates SET subject = ?, body = ?, updated_at = CURRENT_TIMESTAMP
                WHERE {key_column} = ?
            """, (template['subject'], template['body'], notification_type))
        elif legacy:
            cursor.execute("""
                INSERT INTO email_templates (template_key, notification_type, subject, body)
                VALUES (?, ?, ?, ?)
            """, (notification_type, notification_type, template['subject'], template['body']))
        else:
            cursor.execute("""
                INSERT INTO email_templates (template_key, subject, body)
                VALUES (?, ?, ?)
            """, (notification_type, template['subject'], template['body']))

    conn.commit()
    conn.close()
    logger.info(f"Email templates populated ({len(TEMPLATES)} templates)")

if __name__ == "__main__":
    run_migration()
