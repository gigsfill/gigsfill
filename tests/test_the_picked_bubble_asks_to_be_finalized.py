"""A pick nobody sent blinks, because it is waiting on the venue.

2026-12-01, the owner: *"when venue user has selected an artist but
hasn't finalized it in Line-up tab or sent them a direct offer yet, so
only they know they selected an artist, right now the gig bubble is blue.
let's make it a blinking blue, so user can easily tell that they need to
do something with these blinking gig bubbles."*

THIS REVERSES A DELIBERATE DECISION, which is why it is pinned with the
reason. `.calendar .gig.picked` carried `animation: none !important` and a
comment arguing that *"a pick is a quiet decision, not an action item"*.
That was right about the decision and wrong about the state it leaves
behind: a pick nobody sent is the one thing on this calendar waiting on
the venue and on nothing else, and it expires simply by the date
arriving. `payout_scheduler.remind_unfinalized_picks` was added on
2026-11-30 to chase exactly this by email -- the same admission, one step
later and less visible.

THE COLOR DOES NOT CHANGE. Violet is `picked` and cyan is `offer-out`,
and the owner's own word for that pair was "differentiate" (2026-11-24).
Recolouring this to a literal blue would walk into `offer-out`'s cyan or
`open`'s green. The blink is the new signal; the hue still says which
state it is.

NOT WHAT THIS CHECKS: that anything actually blinks. There is no browser
here and jsdom has no layout engine or animation clock, so this reads
declarations and the arithmetic around them -- see
`no_browser_so_no_css_geometry`. The banner's behaviour is real and runs
in `tests/js/a_pick_nobody_sent_is_on_the_calendar.js`.
"""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAGE = ROOT / "app" / "venue-create-gigs.html"


def _css():
    """The page's <style> blocks with CSS comments blanked.

    The new rule's own comment quotes `animation: none !important` while
    explaining why it is gone, so an unstripped search finds the
    explanation and calls it the bug -- the trap that has bitten this
    repo repeatedly. Newlines are kept so line numbers still hold.
    """
    src = PAGE.read_text(encoding="utf-8")
    css = "\n".join(m.group(1) for m in
                    re.finditer(r"<style[^>]*>([\s\S]*?)</style>", src))
    return re.sub(r"/\*[\s\S]*?\*/",
                  lambda m: re.sub(r"[^\n]", " ", m.group(0)), css)


def _rule(css, selector):
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    return m.group(1) if m else None


def test_the_picked_bubble_animates():
    css = _css()
    body = _rule(css, ".calendar .gig.picked")
    assert body, "the .picked rule is gone"
    assert "animation: none" not in body, (
        "the picked bubble is back to no animation; the owner asked for a "
        "blinking one so an unfinalized pick is visible on the calendar")
    m = re.search(r"animation:\s*([\w-]+)", body)
    assert m, "no animation on .picked: %r" % " ".join(body.split())
    name = m.group(1)
    assert name != "none", name
    # The keyframes it names must exist, or the declaration is inert and
    # nothing on screen changes -- a green test over a dead animation.
    assert re.search(r"@keyframes\s+" + re.escape(name) + r"\s*\{", css), (
        "`animation: %s` names keyframes that are not defined on this "
        "page, so the bubble does not move" % name)


def test_nothing_in_the_rule_blocks_what_the_keyframes_animate():
    """The reason the first version did not blink, and the reason the
    first version of this FILE passed anyway.

    2026-12-02, the owner: *"gig bubble that user has picked an artist is
    not blinking."* The animation was declared, the keyframes existed,
    and `test_the_picked_bubble_animates` above was green -- because in
    the CSS cascade an **`!important` author declaration outranks an
    animation declaration**. The rule carried
    `box-shadow: ... !important`, inherited from the static version it
    replaced, so the keyframes' box-shadow was discarded outright and all
    that survived was `opacity: 1 -> 0.82`: an 18% fade on a small
    bubble, which reads as nothing at all.

    So "an animation is declared and its keyframes exist" is not a test
    of anything. Every property a keyframe animates has to be absent from
    the rule, or present WITHOUT `!important`. The three pulses that work
    on this page -- `.blast-open`, `.pending-venue-approval`,
    `.pending-contract-venue` -- all set no box-shadow in their own
    rules, which is both the proof and the pattern.
    """
    css = _css()
    body = _rule(css, ".calendar .gig.picked")
    assert body, "the .picked rule is gone"
    m = re.search(r"animation:\s*([\w-]+)", body)
    assert m, "no animation on .picked"
    kf = re.search(r"@keyframes\s+" + re.escape(m.group(1))
                   + r"\s*\{([\s\S]*?\n\s*\})\s*\n", css)
    assert kf, "keyframes not found for %s" % m.group(1)

    animated = set(re.findall(r"([a-z-]+)\s*:", kf.group(1)))
    animated.discard("")
    assert animated, "the keyframes animate nothing"

    blocked = sorted(
        prop for prop in animated
        if re.search(r"(^|;)\s*" + re.escape(prop) + r"\s*:[^;]*!important",
                     body))
    assert not blocked, (
        "the .picked rule declares %s with !important, which outranks the "
        "animation -- these properties will not move, and if they are the "
        "only ones the keyframes touch the bubble does not blink at all. "
        "Leave them out of the rule, as .blast-open does." % blocked)

    # And the swing has to be deep enough to see. 0.82 was not.
    fades = [float(x) for x in re.findall(r"opacity:\s*([\d.]+)",
                                          kf.group(1))]
    assert fades and min(fades) <= 0.75, (
        "the deepest opacity in the pulse is %s; the first attempt used "
        "0.82 and the owner reported it as not blinking. The two pulses "
        "known to read on this calendar use 0.6 and 0.65."
        % (min(fades) if fades else None))


def test_the_pulse_uses_a_property_no_important_can_block():
    """Belt and braces, and the reason `filter` is in there.

    `background` and `color` on this rule are `!important` and have to be
    -- they are what makes the bubble violet against its neighbours. So
    the pulse leans on `filter: brightness()`, which nothing on this page
    declares at all, which is exactly why `.blast-open` is the one pulse
    nobody has ever reported as broken.
    """
    css = _css()
    body = _rule(css, ".calendar .gig.picked") or ""
    m = re.search(r"animation:\s*([\w-]+)", body)
    kf = re.search(r"@keyframes\s+" + re.escape(m.group(1))
                   + r"\s*\{([\s\S]*?\n\s*\})\s*\n", css)
    assert "filter" in kf.group(1), (
        "the pulse no longer animates `filter`, so it depends entirely on "
        "properties a future !important in the rule could silence")
    assert not re.search(r"(^|;)\s*filter\s*:", body), (
        "the rule now declares `filter` itself, which can block the "
        "animation the same way box-shadow did")


def test_it_keeps_the_color_that_says_which_state_it_is():
    """`picked` is violet and `offer-out` is cyan, and the owner asked for
    those to stay distinguishable. A blinking bubble in the wrong hue is a
    worse answer than a still one."""
    css = _css()
    picked = _rule(css, ".calendar .gig.picked") or ""
    offer = _rule(css, ".calendar .gig.offer-out") or ""
    assert "#8b5cf6" in picked, (
        "the picked bubble is no longer violet: %r" % " ".join(picked.split()))
    assert "#06b6d4" in offer, "offer-out is no longer cyan"
    assert "#8b5cf6" not in offer and "#06b6d4" not in picked, (
        "picked and offer-out now share a color, so the calendar cannot "
        "tell a private pick from an offer that has gone out")


def test_hovering_stops_it():
    """A month of blinking bubbles is unusable to aim at, so hover pauses
    the animation -- the same idiom `.blast-open` and the waitlist bubbles
    already use on this page."""
    css = _css()
    body = _rule(css, ".calendar .gig.picked:hover")
    assert body, "no hover rule for .picked"
    assert "animation: none" in body, " ".join(body.split())


def test_reduced_motion_turns_it_off():
    """Someone who has asked not to see motion still gets the violet
    bubble and the new banner above the calendar, so no information
    depends on the blink."""
    css = _css()
    assert re.search(
        r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[^}]*"
        r"\.calendar\s+\.gig\.picked[^}]*animation:\s*none", css), (
        "the blink is not disabled under prefers-reduced-motion")


def test_the_two_banners_are_in_the_right_order():
    """The section the venue can act on comes first.

    Asserted here as well as in the jsdom suite because this is the part
    an edit to the page is most likely to undo, and the order is the
    whole reason the new section exists where it does: what is waiting on
    ME, then what is waiting on an ARTIST.
    """
    src = PAGE.read_text(encoding="utf-8")
    mine = src.index('id="venuePickedBanner"')
    hold = src.index('id="venueHoldOffersBanner"')
    assert mine < hold, (
        "the picked section now renders below the pending-hold one; the "
        "venue can only act on the first")
