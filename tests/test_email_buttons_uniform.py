"""Every button in every email looks like the same button.

2026-11-16. The owner, on receiving their own venue-user invitation:
*"I've always hated the buttons on our email templates. can we make these
buttons look uniform and like the rest of the website?"*

They had drifted a long way. Across 68 buttons there were **fourteen**
background colors (#1a1a2e, #8b5cf6, #059669, #16a34a, #dc2626, #f59e0b,
#06b6d4, #1d4ed8, #635bff, #7c6bff, #0ea5e9, #7c3aed, #d97706, #f3f4f6),
seven paddings, two radii, two font weights and three font sizes — every
template styled its own, because each was written on the day it was needed.
Nothing was wrong with any one of them; together they looked like eight
different products.

**The site is the spec**, not a new invention: `app/static/css/gigsfill.css`
defines `.btn.primary` as the purple-to-cyan gradient and `.btn.danger` as an
outlined red that its own comment says "reads as secondary". Emails now carry
exactly those two, and nothing else.

Two details that are easy to lose:

* `background-color` is set BEFORE `background-image`, so a client that drops
  CSS gradients (Outlook's Word engine; Gmail in some views) still renders
  brand purple rather than an unstyled link.
* the primary carries a 1px border in its own gradient-start color. It is
  invisible, and it is there so that a primary and a back-out button sitting
  in one row are the same height to the pixel — which is the specific thing
  that made the Accept/Decline pair look homemade.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "app" / "static" / "css" / "gigsfill.css"

from backend.email_templates import TEMPLATES  # noqa: E402

GRADIENT = "linear-gradient(135deg,#8b5cf6,#06b6d4)"
BUTTON_RE = re.compile(
    r'<a\s+href="[^"]*"[^>]*?style="([^"]*)"[^>]*?>(.*?)</a>', re.S)


def buttons():
    """(template key, style, label) for every button-like anchor.

    A link wrapping the logo also carries display:inline-block, so the
    presence of an <img> is what tells a button from a picture.
    """
    out = []
    for key, tpl in TEMPLATES.items():
        for m in BUTTON_RE.finditer(tpl["body"]):
            style = " ".join(m.group(1).split())
            inner = m.group(2)
            if "inline-block" not in style or "<img" in inner:
                continue
            label = " ".join(re.sub(r"<[^>]+>", "", inner).split())
            out.append((key, style, label))
    return out


def test_there_are_still_buttons_to_check():
    """A regex that matches nothing passes every other test in this file."""
    assert len(buttons()) >= 60, len(buttons())


def test_every_button_is_one_of_the_two_canonical_styles():
    strays = {}
    for key, style, label in buttons():
        primary = GRADIENT in style
        back_out = "border:1px solid #dc2626" in style and "#ffffff" in style
        if not (primary or back_out):
            strays.setdefault(key, []).append((label[:40], style[:70]))
    assert not strays, "non-canonical buttons:\n" + "\n".join(
        f"  {k}: {v}" for k, v in strays.items())


def test_the_two_styles_are_byte_identical_everywhere():
    """Uniform means one string, not two strings that look alike. This is
    what stops the next button from being 12px 24px instead of 13px 28px."""
    seen = {}
    for key, style, label in buttons():
        role = "primary" if GRADIENT in style else "back_out"
        seen.setdefault(role, {}).setdefault(style, []).append(key)
    for role, variants in seen.items():
        assert len(variants) == 1, (
            f"{role} has {len(variants)} variants: " +
            "; ".join(f"{sorted(set(v))[:3]}" for v in variants.values()))


def test_a_gradient_that_fails_still_shows_the_brand_color():
    """Outlook's Word engine drops background-image. Without a
    background-color BEFORE it, the button renders as plain text on white."""
    for key, style, label in buttons():
        if GRADIENT not in style:
            continue
        assert "background-color:#8b5cf6" in style, key
        assert style.index("background-color") < style.index("background-image"), \
            f"{key}: the fallback color must come first"


def test_both_buttons_are_the_same_height():
    """The Accept/Decline pair sits in one table row. A border on one and
    not the other makes them different heights — the exact thing that made
    the pair look homemade."""
    metrics = set()
    for key, style, label in buttons():
        pad = re.search(r"padding:([^;]+)", style).group(1)
        border = re.search(r"border:([^;]+)", style)
        size = re.search(r"font-size:([^;]+)", style).group(1)
        metrics.add((pad, bool(border), size))
    assert len(metrics) == 1, f"buttons differ in box metrics: {metrics}"


def test_it_matches_the_site_rather_than_inventing_a_look():
    """If someone restyles .btn.primary on the site, this fails and the
    emails get looked at — which is the point of the complaint."""
    css = CSS.read_text()
    primary = css[css.index(".btn.primary {"):][:260]
    assert "linear-gradient(135deg, var(--purple), var(--cyan))" in primary
    # The brand values those two variables hold.
    root = css[:css.index(".btn {")]
    assert "--purple: #8b5cf6" in root, "brand purple moved; update the emails"
    assert "--cyan: #06b6d4" in root, "brand cyan moved; update the emails"
    assert "border-radius: 6px" in css[css.index(".btn {"):][:300]


def test_backing_out_is_outlined_not_filled():
    """`.btn.danger` on the site is outlined and its comment says it reads
    as secondary. A filled red Decline next to a filled green Accept is two
    shouting buttons, which is what this looked like before."""
    outs = [(k, s, l) for k, s, l in buttons() if GRADIENT not in s]
    assert outs, "no back-out buttons found at all"
    for key, style, label in outs:
        assert "background-color:#ffffff" in style, key
        assert "color:#dc2626" in style, key
        assert "background-image" not in style, f"{key}: an outline has no fill"


def test_only_backing_out_gets_the_outlined_style():
    """A refusal is outlined; everything else is the primary. Guards against
    a later edit quietly turning a call to action into a decline."""
    BACK_OUT_WORDS = ("decline", "deny", "not available", "play this one",
                      "no thanks", "not now",
                      # 2026-11-23: the changed-night email's No button,
                      # *"No - I can't play now"*. Added to the registry
                      # rather than the button being reworded to match an
                      # existing phrase: the RULE under test is "a refusal
                      # is outlined", and this is a refusal. Both
                      # spellings, because the label reaches this test
                      # HTML-escaped.
                      "can't play", "can&rsquo;t play")
    for key, style, label in buttons():
        looks_like_refusal = any(w in label.lower() for w in BACK_OUT_WORDS)
        is_outlined = GRADIENT not in style
        assert looks_like_refusal == is_outlined, \
            f"{key}: {label!r} is {'outlined' if is_outlined else 'primary'}"


def test_the_markup_survived_the_restyle():
    """68 style attributes were rewritten by script. A dropped quote or an
    eaten </a> would ship broken HTML to every recipient."""
    for key, tpl in TEMPLATES.items():
        body = tpl["body"]
        for tag in ("table", "tr", "td", "a"):
            opened = len(re.findall(rf"<{tag}[\s>]", body))
            closed = len(re.findall(rf"</{tag}>", body))
            assert opened == closed, f"{key}: <{tag}> {opened} open, {closed} closed"
        for marker in set(re.findall(r"\{\{#([a-z_]+)\}\}", body)):
            assert body.count(f"{{{{#{marker}}}}}") == body.count(f"{{{{/{marker}}}}}"), \
                f"{key}: unclosed {{{{#{marker}}}}}"
        assert 'style=""' not in body, f"{key}: emptied a style attribute"
