"""Artist tip jar — handles in, QR codes out.

GigsFill deliberately does **not** process tips. A $5 tip costs 2.9% + $0.30
to run through Stripe (8.9%), plus ~$2/month per active Connect account, and
a single chargeback on a $10 tip costs the $10 plus a ~$15 dispute fee. The
platform fee model assumes large transactions — `platform_min_fee` is $20 —
so small-dollar pass-through is structurally unprofitable. Rather than take a
cut of tips (which artists rightly resent), we surface the artist's own Venmo
and PayPal so the money goes direct and we touch none of it: no fees, no
chargebacks, no money-transmission exposure, and tips stay off the artist's
1099-K.

So we store a *handle*, never a URL and never an uploaded QR image. Handles
let us render crisp vector QR at any size — the same code works on a phone
screen and on a printed flyer — and they stay correct if the provider ever
changes its link format. An uploaded screenshot gives us neither.
"""

import io
import re

import segno

# Artists paste whatever their phone gave them: a profile URL, an app share
# link, an "@name", or the bare handle. Each provider lists the URL shapes we
# strip down to a handle, plus the charset the provider actually allows.
PROVIDERS = {
    "venmo": {
        "label": "Venmo",
        # venmo.com/u/name is the current profile form; venmo.com/name is the
        # older one and still what the iOS share sheet produces.
        "url_patterns": [
            r"^(?:https?://)?(?:www\.)?venmo\.com/(?:u/)?([A-Za-z0-9_-]+)",
            r"^(?:https?://)?account\.venmo\.com/u/([A-Za-z0-9_-]+)",
        ],
        "charset": r"^[A-Za-z0-9_-]{3,30}$",
        "template": "https://venmo.com/u/{handle}",
        "hint": "Your Venmo username, e.g. @band_name",
    },
    "paypal": {
        "label": "PayPal",
        "url_patterns": [
            r"^(?:https?://)?(?:www\.)?paypal\.me/([A-Za-z0-9]+)",
            r"^(?:https?://)?(?:www\.)?paypal\.com/paypalme/([A-Za-z0-9]+)",
        ],
        # PayPal.me handles are strictly alphanumeric — no dots or hyphens.
        "charset": r"^[A-Za-z0-9]{3,20}$",
        "template": "https://paypal.me/{handle}",
        "hint": "Your PayPal.Me name, e.g. bandname",
    },
}


class TipHandleError(ValueError):
    """Raised when a pasted handle can't be read as one for that provider."""


def normalize_handle(provider, raw):
    """Reduce whatever the artist pasted to a bare handle.

    Returns None for empty input, which callers treat as "clear this field"
    rather than as an error — that's how an artist removes a tip link.
    Raises TipHandleError when the input is non-empty but unusable, so the
    UI can say why instead of silently storing something that won't scan.
    """
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise TipHandleError(f"Unknown tip provider: {provider}")

    if raw is None:
        return None
    handle = str(raw).strip()
    if not handle:
        return None

    # A pasted URL wins over the raw string: "venmo.com/u/band" must not be
    # read as the literal handle "venmo.com/u/band".
    for pattern in spec["url_patterns"]:
        m = re.match(pattern, handle, re.IGNORECASE)
        if m:
            handle = m.group(1)
            break
    else:
        # Not a URL. Strip the @ people type out of habit, and a trailing
        # slash from a half-pasted link.
        handle = handle.lstrip("@").rstrip("/")

    # Reject anything still carrying URL structure — otherwise a typo'd
    # paste like "venmo.com/u/" would sail through as a handle.
    if not re.match(spec["charset"], handle):
        raise TipHandleError(
            f"That doesn't look like a {spec['label']} username. {spec['hint']}"
        )
    return handle


def tip_url(provider, handle):
    """Public payment link for a stored handle, or None if there isn't one."""
    spec = PROVIDERS.get(provider)
    if spec is None or not handle:
        return None
    return spec["template"].format(handle=handle)


def read_uploaded_qr(path):
    """Best-effort: read an uploaded QR image back to (provider, handle).

    Used to auto-fill the username when an artist uploads the code Venmo or
    PayPal generated for them, and to catch a PayPal code dropped in the
    Venmo row. Strictly an assist — decoding needs the zbar shared library,
    which not every deploy target has, so a missing decoder, an unreadable
    image, or a link shape we don't recognise all return None and the upload
    is accepted anyway. Never let this block an artist from uploading.
    """
    try:
        from PIL import Image
        from pyzbar import pyzbar
    except Exception:
        return None
    try:
        results = pyzbar.decode(Image.open(path))
    except Exception:
        return None
    for result in results:
        try:
            payload = result.data.decode("utf-8", "replace")
        except Exception:
            continue
        for provider, spec in PROVIDERS.items():
            for pattern in spec["url_patterns"]:
                m = re.match(pattern, payload, re.IGNORECASE)
                if m and re.match(spec["charset"], m.group(1)):
                    return provider, m.group(1)
    return None


def qr_svg(url):
    """Vector QR for a payment link.

    Error correction 'm' (~15%) is the practical floor for a code that gets
    printed on a flyer and photographed across a dark room; 'l' saves a few
    modules but stops scanning as soon as the paper creases.

    Emitted with a viewBox and no width/height so one response scales from a
    40px profile tile to a full-bleed flyer without regenerating. Explicit
    black-on-white because scanners need the contrast — `currentColor` would
    inherit the site's light-on-dark theme and produce an inverted code that
    many phone cameras refuse to read.
    """
    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    qr.save(
        buf,
        kind="svg",
        scale=1,
        border=2,          # the quiet zone; below 2 modules scanning degrades
        unit="",
        omitsize=True,
        dark="#000000",
        light="#ffffff",
        svgclass=None,
        lineclass=None,
        xmldecl=False,
        svgns=True,
    )
    return buf.getvalue().decode("utf-8")
