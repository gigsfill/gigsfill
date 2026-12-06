"""The shell every email-link landing page shares.

2026-12-06, the owner, after pressing "I can play" in a reminder email and
landing on the availability answer page: *"Let's make this page look like
the rest of the site, black background, everything looks nice, the
buttons, etc... check other splash pages too, just be sure they all look
good."*

These pages are the ONLY part of GigsFill a person sees before signing in,
and three of them were still the light card the platform was built with
before it went dark -- `gig_reminders`, `unsubscribe` and `availability`.
The other five (`contact`, `auth`, `demo_requests`, `me`,
`user_messages`) had each been darkened by hand, which is how three got
missed: eight ad-hoc shells and no shared one. This is that shared one,
and the values are the site's own tokens from `app/static/css/gigsfill.css`
rather than new ones.

WHAT IS NOT IN SCOPE HERE. Every `<table role="presentation">` block in
`routes/` and `main.py` is an EMAIL body, and those stay light: they are
read in mail clients, the whole template library is built light, and a
dark email is a different design decision from a dark website. The two
are easy to confuse because both are HTML in a Python string -- an email
has the presentation table, a splash page has a `<body style>` and is
returned as `HTMLResponse`.

The shell is deliberately plain: a logo, a card, and whatever the caller
puts inside. It carries no navigation, because a person here is not
signed in and every link would bounce them to the login screen -- the
fault CLAUDE.md records about calendar links that do not name the act.
"""
import html as _html

from fastapi.responses import HTMLResponse

# The site's palette. `--bg` is #0a0e17 in the stylesheet and the five
# hand-darkened splash pages settled on #0f1419; this keeps #0f1419 so
# the eight pages match each other, which is what the owner was asking
# for, and the card is exactly `--card`.
BG = "#0f1419"
CARD = "#151b28"
BORDER = "rgba(148, 163, 184, 0.14)"
TEXT = "#f8fafc"            # --text
TEXT_GRAY = "#94a3b8"       # --text-gray
TEXT_MUTED = "#8794a8"      # --text-muted, 5.6:1 on CARD
PURPLE = "#8b5cf6"          # --purple
CYAN = "#06b6d4"            # --cyan

# The two answers, and the text colour each one takes. CLAUDE.md: #10b981
# carries BLACK and #ef4444 carries WHITE -- the calendar's own pair,
# copied rather than chosen again, because black on this red is
# unreadable and light text on this green washes out. Named in pairs so
# the two cannot be changed apart.
GREEN, ON_GREEN = "#10b981", "#000000"
RED, ON_RED = "#ef4444", "#ffffff"

#: On a phone, which is where most of these are opened -- a thumb needs
#: ~44px and these used to be 12px of padding on a 15px font.
BTN = ("display:inline-block;box-sizing:border-box;padding:14px 26px;"
       "border-radius:10px;font-size:16px;font-weight:700;border:0;"
       "cursor:pointer;line-height:1.2;min-height:48px;"
       "font-family:inherit;text-decoration:none;text-align:center;")


def button(label: str, bg: str, fg: str, extra: str = "") -> str:
    """A submit button in one of the site's two answer colours.

    `label` is NOT escaped here: every caller passes its own literal, and
    a caller that needs to interpolate a name escapes it itself. Values
    that reach a style attribute are never interpolated at all.
    """
    return (f'<button type="submit" style="{BTN}background:{bg};'
            f'color:{fg};{extra}">{label}</button>')


def ghost(href: str, label: str) -> str:
    """The quiet way onward -- an outline link, not a third coloured
    button. Two solid buttons and a third would read as three answers."""
    return (f'<a href="{_html.escape(href, quote=True)}" '
            f'style="{BTN}background:transparent;color:{TEXT_GRAY};'
            f'border:1px solid {BORDER};font-weight:600;">{label}</a>')


def html(title: str, inner: str) -> str:
    """The page as a string, for a caller that wraps it itself."""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<link rel="preconnect" href="https://fonts.googleapis.com">'
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2'
        '?family=Inter:wght@400;600;700;800&display=swap">'
        f'<title>{_html.escape(title)} — GigsFill</title>'
        # `color-scheme: dark` so the browser's own form controls and
        # scrollbars follow, rather than drawing a light scrollbar down
        # the side of a dark page.
        '<style>'
        f':root{{color-scheme:dark}}'
        f'body{{margin:0;background:{BG};color:{TEXT};'
        "font-family:'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',"
        'Roboto,sans-serif;-webkit-font-smoothing:antialiased;}'
        # The 16px side gutter is on the WRAPPER, so the card never
        # touches the edge of a phone screen.
        '.gf-wrap{max-width:560px;margin:0 auto;'
        'padding:clamp(24px,6vw,56px) max(16px,env(safe-area-inset-left))'
        ' clamp(24px,6vw,56px) max(16px,env(safe-area-inset-right));}'
        f'.gf-card{{background:{CARD};border:1px solid {BORDER};'
        'border-radius:14px;padding:clamp(22px,5vw,34px);'
        'box-shadow:0 10px 40px rgba(0,0,0,.45);}'
        f'.gf-card h1{{margin:0 0 12px;font-size:21px;font-weight:800;'
        f'color:{TEXT};line-height:1.3;}}'
        f'.gf-card h2{{margin:0 0 10px;font-size:19px;font-weight:700;'
        f'color:{TEXT};line-height:1.3;}}'
        f'.gf-card p{{margin:0 0 14px;font-size:15px;line-height:1.65;'
        f'color:{TEXT_GRAY};}}'
        f'.gf-card a{{color:{CYAN};}}'
        f'.gf-note{{font-size:13.5px;color:{TEXT_MUTED};line-height:1.6;}}'
        f'.gf-foot{{margin:22px 0 0;font-size:12px;color:{TEXT_MUTED};}}'
        f'.gf-rule{{border:0;border-top:1px solid {BORDER};margin:24px 0 0;}}'
        # Buttons wrap instead of overflowing on a narrow screen, and the
        # gap replaces per-button margins.
        '.gf-actions{display:flex;flex-wrap:wrap;gap:10px;margin:18px 0 0;}'
        '.gf-actions form{margin:0;display:inline-block;}'
        '</style></head>'
        '<body><div class="gf-wrap"><div class="gf-card">'
        '<img src="/app/static/img/gigsfill-logo.png" alt="GigsFill"'
        ' width="150" style="display:block;height:auto;margin:0 0 20px;">'
        f'{inner}'
        '<hr class="gf-rule">'
        '<p class="gf-foot">GigsFill — Live music, booked right.</p>'
        '</div></div></body></html>'
    )


def page(title: str, inner: str, status: int = 200) -> HTMLResponse:
    """The page as a response. `status` so an expired-link page can still
    answer 400 while looking like everything else."""
    return HTMLResponse(html(title, inner), status_code=status)
