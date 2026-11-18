"""Verizon shut down email-to-text, so GigsFill stops pretending it works.

2026-11-18, the owner, after booking a gig and getting a bounce instead of a
text:

    550 - 5.1.0 Blocked. Decommission of Email to Text Vtext/VZWPix.
    Contact your Verizon sales rep ... AUP#MXRT

Every attempt now costs a bounce to the platform's own From address, and a
bounce is the one thing the recipient never sees — which is why this ran for
days with nothing on screen to say so. Three carriers ride `vtext.com`
(Verizon, Xfinity Mobile, Visible), so all three are off.
"""
import pathlib

from backend import sms_service as sms

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_the_dead_gateways_are_named_with_a_reason():
    assert "vtext.com" in sms.DEAD_GATEWAYS
    assert "vzwpix.com" in sms.DEAD_GATEWAYS
    for reason in sms.DEAD_GATEWAYS.values():
        assert "email-to-text" in reason
        assert "email notifications" in reason, (
            "the message has to say what to do instead")


def test_every_carrier_on_a_dead_gateway_is_off():
    """Not just Verizon: `xfinity` and `visible` ride the same domain, and
    leaving them on would have been the same bug under two other names."""
    dead = {c["value"] for c in sms.dead_carriers()}
    assert dead == {"verizon", "xfinity", "visible"}, dead
    live = {c["value"] for c in sms.live_carriers()}
    assert not (live & dead)
    # The ones that still work are still offered.
    for still_live in ("att", "tmobile", "googlefi", "mint"):
        assert still_live in live, still_live


def test_a_dead_carrier_is_refused_before_any_send(monkeypatch):
    """A refusal, not a failure: nothing is handed to the transport, because
    the message cannot arrive and the attempt generates a bounce."""
    svc = sms.SmsService.__new__(sms.SmsService)
    svc.enabled = True
    svc.from_email = "noreply@gigsfill.com"
    svc.smtp_server, svc.smtp_port = "localhost", 25
    svc.smtp_username, svc.smtp_password = "u", "p"
    monkeypatch.setattr(svc, "user_has_sms_enabled", lambda *a, **k: True)

    sent = []
    import backend.email_service as es
    monkeypatch.setattr(es, "_smtp_send", lambda *a, **k: sent.append(a))

    out = svc.send_sms(1, "8052310046", "verizon", "artist_gig_booked",
                       {"venue_name": "The Room", "date": "Nov 18",
                        "start_time": "7pm", "pay": "10"})
    assert out is False
    assert sent == [], "nothing may be handed to the transport"


def test_a_live_carrier_still_sends(monkeypatch):
    """The guard must not have switched SMS off altogether."""
    svc = sms.SmsService.__new__(sms.SmsService)
    svc.enabled = True
    svc.from_email = "noreply@gigsfill.com"
    svc.smtp_server, svc.smtp_port = "localhost", 25
    svc.smtp_username, svc.smtp_password = "u", "p"
    monkeypatch.setattr(svc, "user_has_sms_enabled", lambda *a, **k: True)

    sent = []
    import backend.email_service as es
    monkeypatch.setattr(es, "_smtp_send",
                        lambda server, port, u, p, msg: sent.append(msg["To"]))

    out = svc.send_sms(1, "8052310046", "tmobile", "artist_gig_booked",
                       {"venue_name": "The Room", "date": "Nov 18",
                        "start_time": "7pm", "pay": "10"})
    assert out is True
    assert sent == ["8052310046@tmomail.net"]


def test_the_picker_cannot_offer_a_dead_carrier():
    """The endpoint answers live carriers and names the dead ones separately,
    so a user whose carrier was switched off is TOLD rather than left
    wondering why their phone went quiet."""
    src = (ROOT / "backend/routes/emails.py").read_text()
    fn = src[src.index("def get_sms_carriers"):]
    fn = fn[:fn.index("\n@router")]
    assert "live_carriers" in fn and "dead_carriers" in fn
    assert "CARRIER_NAMES" not in fn, (
        "the raw name map includes the dead ones")
    assert '"unavailable"' in fn

    js = (ROOT / "app/static/js/user-profile.js").read_text()
    assert "carrierBody.carriers" in js
    assert "carrierBody.unavailable" in js
    assert "Array.isArray(carrierBody)" in js, (
        "a cached copy of this script must keep working against the new shape")
    assert "(no longer available)" in js, (
        "the selected-but-dead carrier stays visible, labelled")
    page = (ROOT / "app/user-profile.html").read_text()
    assert 'id="smsCarrierGone"' in page


def test_the_shutdown_is_written_down_where_it_bit():
    """The next person to wonder why Verizon is missing should find the 550
    text rather than re-discover it."""
    src = (ROOT / "backend/sms_service.py").read_text()
    head = src[:src.index("CARRIER_GATEWAYS = {")]
    assert "Decommission of Email to Text" in head
    assert "AUP#MXRT" in head
    assert "Twilio" in head or "EMAG" in head, (
        "and what a real SMS rail would take, since that is the open decision")
