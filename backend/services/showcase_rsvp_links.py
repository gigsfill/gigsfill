"""One-tap yes / no / maybe buttons for showcase emails.

WHY THREE BUTTONS AND NOT ONE LINK
    The ask email used to carry a single "Yes, no or maybe" link to the
    RSVP page, which meant two decisions: open the page, then answer. The
    second one happens far less often than the first. Three buttons move
    the answer into the inbox, where the person already is.

    The confirmation email -- "we got a room" -- carries the same three.
    Someone who said yes to a night in an unnamed town has not agreed to
    a Tuesday across the city, and someone who said no may well come once
    there is a venue and a time. The artist wants that second answer, and
    the only moment they will get it is the one where the details land.

WHY A CLICK DOES NOT RECORD THE ANSWER BY ITSELF
    Corporate mail scanners (Outlook SafeLinks and friends) and link
    prefetchers follow every URL in a message. If a GET recorded the
    answer, a scanner would file a yes on behalf of somebody who never
    opened the mail, and the artist would carry that number into a venue.

    So the button lands on the ordinary showcase page carrying `?a=` and
    `?t=`, and the PAGE's JavaScript posts the answer. Scanners do not run
    JavaScript. The person sees the page confirm it and can change their
    mind in the same breath, which is the behaviour we want anyway.

WHY THE TOKEN
    Without one the page would have to ask for an email address that the
    artist already has, and a one-tap button that then demands typing is
    not one tap. The token is signed with the platform key, so it cannot
    be edited to answer on someone else's behalf, and it carries no more
    than the RSVP row already holds.

    It does NOT expire. The reply deadline on the showcase is the real
    gate and the RSVP endpoint enforces it; a signature that expired
    sooner would show somebody a broken page for no benefit.

    It is signed, not encrypted, so the address is readable by anyone
    holding the link -- which is the recipient's own address in the
    recipient's own inbox. The one real consequence is that FORWARDING the
    email passes the ability to answer along with it. That is the same
    trade the unsubscribe link already makes, and the worst case is one
    wrong RSVP on a headcount the artist is told not to treat as a
    promise. Worth knowing before anything heavier is ever hung off this
    token: it is not an authentication.
"""
from itsdangerous import BadSignature, URLSafeTimedSerializer

RSVP_SALT = "showcase-rsvp-one-tap"

# What each button says, in the order they appear. The wording is the
# artist's side of a favour, not a survey: "I'll be there" and not "Yes".
ANSWER_LABELS = (
    ("yes",   "Yes &mdash; I&#39;ll be there", "#8b5cf6"),
    ("maybe", "Maybe",                         "#f59e0b"),
    ("no",    "No &mdash; can&#39;t make it",  "#6b7280"),
)


def _serializer():
    from backend.routes.auth import _SECRET_KEY
    return URLSafeTimedSerializer(_SECRET_KEY, salt=RSVP_SALT)


def rsvp_token(showcase_id, email, name=""):
    from backend.services import artist_contacts as contacts
    return _serializer().dumps({
        "s": int(showcase_id),
        "e": contacts.normalise_email(email),
        "n": str(name or "")[:120],
    })


def read_rsvp_token(token):
    """Returns (showcase_id, email, name) or (None, None, "")."""
    from backend.services import artist_contacts as contacts
    try:
        d = _serializer().loads(token)
        email = contacts.normalise_email(d["e"])
        if not email or "@" not in email:
            return None, None, ""
        return int(d["s"]), email, str(d.get("n") or "")[:120]
    except (BadSignature, KeyError, TypeError, ValueError):
        return None, None, ""


def _esc(v):
    return (str(v if v is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def answer_url(rsvp_url, answer, token):
    """The share URL plus the answer and who is answering.

    `rsvp_url` may already carry a query string one day; append with the
    right separator rather than assuming it does not.
    """
    sep = "&" if "?" in str(rsvp_url or "") else "?"
    return f"{rsvp_url}{sep}a={answer}&t={token}"


def answer_buttons(rsvp_url, token, intro=None):
    """Three buttons, in an email-client-safe table.

    One <td> per button rather than three <a>s in a paragraph: Outlook
    collapses the whitespace between inline-blocks and the buttons end up
    touching. The spacer cells are fixed-width <td>s for the same reason.
    """
    cells = []
    for i, (answer, label, colour) in enumerate(ANSWER_LABELS):
        if i:
            cells.append('<td style="width:8px;font-size:0;line-height:0;">&nbsp;</td>')
        cells.append(
            f'<td style="background:{colour};border-radius:6px;" align="center">'
            f'<a href="{_esc(answer_url(rsvp_url, answer, token))}" target="_blank" '
            f'style="display:block;padding:13px 10px;color:#ffffff;'
            f'text-decoration:none;font-size:14px;font-weight:600;'
            f'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Arial,sans-serif;'
            f'white-space:nowrap;">{label}</a></td>')

    lead = (f'<p style="margin:0 0 12px 0;font-size:15px;line-height:1.65;'
            f'color:#374151;">{_esc(intro)}</p>' if intro else "")

    return (lead +
            '<table role="presentation" cellspacing="0" cellpadding="0" '
            'border="0" style="margin:0 0 6px 0;"><tbody><tr>'
            + "".join(cells) +
            '</tr></tbody></table>\n'
            '<p style="margin:0 0 18px 0;font-size:12px;line-height:1.6;'
            'color:#9ca3af;">One tap. You can change your answer later from '
            'the same email.</p>')
