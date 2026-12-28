"""The apology for the 2026-10-14 outage, and who may receive it.

That outage dropped four signup verification emails to real people
(changelog 2026-10-14f). The entry fixed the CAUSE and never remediated
the victims: nobody re-sent, and two of the four were still unverified two
and a half months later -- one of them having reset their password and
logged in since, without ever being told why their account was
half-finished.

**The audience was measured, and it is smaller than the incident.** Of the
four named in that entry, #43 and #45 have since verified on their own.
Sending them "we never sent you the email" would be an accurate-sounding
sentence saying the opposite of the truth -- this repo's recurring failure
shape. The honest audience is: inside the outage window AND still
unverified.

**And it is NOT every unverified user.** One other account signed up three
days BEFORE the outage and is also unverified. We have no evidence their
mail failed; they simply never clicked. Telling them "it was never sent"
would be a guess dressed as a fact, and they want the ordinary
`email_verification` re-send instead.

**There is deliberately no automated sender**, and the last test here is a
tripwire for that. This is a one-off apology for a specific, closed
incident; a scheduler job that mails an apology on a timer is how one
person receives it four times. It is sent by hand, once, to a list a human
has read.
"""

import ast
import inspect
import os
import re

import pytest

from backend.email_templates import TEMPLATES


KEY = "account_verification_missed"
SUPPLIED = {"user_name", "signup_date", "verify_url", "link_window"}


def test_the_template_exists():
    assert KEY in TEMPLATES


def test_it_carries_the_house_shell():
    body = TEMPLATES[KEY]["body"].lstrip()
    assert body.startswith('<table role="presentation"')
    assert "#f8f9fa" in TEMPLATES[KEY]["body"]


def test_it_advertises_only_what_the_sender_supplies():
    """A `{{var}}` nothing fills mails literal braces to someone we have
    already let down once."""
    found = set(re.findall(r"\{\{(\w+)\}\}", TEMPLATES[KEY]["body"]))
    assert found <= SUPPLIED, f"unsupplied: {sorted(found - SUPPLIED)}"


@pytest.mark.parametrize("var", sorted(SUPPLIED))
def test_every_supplied_variable_is_used(var):
    """An unused variable here means a sentence was cut and the value is
    now computed for nothing -- the inertness shape."""
    assert "{{" + var + "}}" in TEMPLATES[KEY]["body"], var


def test_it_takes_the_blame():
    """The whole point. A version that says 'you never confirmed your
    address' is the same email we already failed to send."""
    body = TEMPLATES[KEY]["body"].lower()
    assert "fault on our end" in body
    assert "not anything you did" in body
    assert "sorry" in body


def test_it_does_not_blame_the_reader():
    body = TEMPLATES[KEY]["body"].lower()
    for phrase in ("you did not", "you never clicked", "you failed",
                   "you forgot", "please remember"):
        assert phrase not in body, f"this reads as blame: {phrase!r}"


def test_it_names_what_is_actually_there():
    """The first question a reader has: is my stuff still here.

    2026-12-27, the owner: *"did they actually set anything up yet? if
    not, lose this"*. **Checked**: both recipients filled in a real signup
    profile -- a bio of 456 and 166 characters, location, artist type,
    lineup, repertoire and styles -- so the reassurance is TRUE and stays.
    What they have NOT got is photos, video, availability or a single gig.

    So the copy names the three things that really exist rather than
    claiming "anything you set up", which was vague enough to promise a
    body of work that is not there. If a future recipient has an empty
    profile this sentence becomes false for them, which is why it names
    its contents instead of gesturing at them."""
    body = TEMPLATES[KEY]["body"]
    assert "your bio, where you are based and what you play" in body
    assert "anything you set up" not in body, (
        "vague enough to promise more than these accounts hold")


def test_the_only_action_is_the_one_link():
    """An earlier draft also offered *"reply and we'll close the
    account"*. The owner cut it (2026-12-27) -- an owner decision
    reversing my own, repointed here rather than worked around, which is
    this repo's rule for exactly that. One email, one thing to do."""
    body = TEMPLATES[KEY]["body"]
    assert "{{verify_url}}" in body
    assert "closed the account" not in body
    # One call to action, not two.
    assert body.count("<a href=") == 3, (
        "expected the logo link, the confirm button and the footer link "
        "only -- a second action dilutes the one that matters")


def test_the_link_window_is_not_written_out_by_hand():
    """`VERIFY_TOKEN_MAX_AGE_HUMAN` is derived from the constant so the
    copy cannot disagree with it. A literal "30 days" in the body goes
    stale the moment the constant moves."""
    body = TEMPLATES[KEY]["body"]
    assert "{{link_window}}" in body
    assert "30 days" not in body, "the window is hard-coded in the copy"


BACKEND = os.path.join(os.path.dirname(__file__), "..", "backend")
SENDER = "services/outage_apology.py"


def test_the_audience_rule_lives_in_code():
    """It was first applied from a shell, which is fine for one send and
    useless afterwards -- the rule is the whole of what makes this email
    honest. `tests/test_every_template_has_a_sender.py` was right to fail
    on a dropdown template nothing sends.
    """
    from backend.services import outage_apology as OA
    assert OA.TEMPLATE_KEY == KEY
    # The window is the discriminator, not a list of ids.
    assert OA.OUTAGE_START < OA.OUTAGE_END
    src = inspect.getsource(OA.recipients)
    assert "email_verified" in src and "BETWEEN" in src, (
        "the audience must be BOTH unverified AND inside the window; "
        "either half alone mails somebody the wrong sentence")


def test_it_does_not_send_on_its_default_arguments():
    """A function that mails real people by default is one tab-completion
    away from doing it by accident, and this one is only ever invoked by
    hand."""
    from backend.services import outage_apology as OA
    assert inspect.signature(OA.send).parameters["dry_run"].default is True


def test_nothing_calls_the_sender():
    """The tripwire. A scheduler tick or a route that mails this is how a
    one-off apology reaches somebody four times -- and it would reach the
    people `recipients()` deliberately excludes the moment somebody
    "helpfully" widens the query to all unverified users.
    """
    callers = []
    for dirpath, _dirs, files in os.walk(BACKEND):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, BACKEND).replace(os.sep, "/")
            if rel in (SENDER, "email_templates.py"):
                continue
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            if "outage_apology" in src or KEY in src:
                callers.append(rel)
    assert not callers, (
        f"{SENDER} is reached from {callers} -- this is a one-off apology "
        "for a closed incident; sending it on a timer is how one person "
        "receives it four times")
