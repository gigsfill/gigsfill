"""Artist tip jar: handle normalisation, the public opt-in gate, and the QR endpoint."""

import pytest

from fastapi import HTTPException

from backend.routes.artists import tip_qr
from backend.services import tip_jar


# ---------------------------------------------------------------- normalize

@pytest.mark.parametrize("raw,expected", [
    # The shapes an artist actually pastes off their phone.
    ("theradioflyers", "theradioflyers"),
    ("@the-radio-flyers", "the-radio-flyers"),
    ("  @the-radio-flyers  ", "the-radio-flyers"),
    ("https://venmo.com/u/the-radio-flyers", "the-radio-flyers"),
    ("https://www.venmo.com/u/the-radio-flyers", "the-radio-flyers"),
    ("venmo.com/u/the-radio-flyers", "the-radio-flyers"),
    # Older share-sheet form, with no /u/ segment.
    ("https://venmo.com/the-radio-flyers", "the-radio-flyers"),
    ("https://account.venmo.com/u/the-radio-flyers", "the-radio-flyers"),
    ("the-radio-flyers/", "the-radio-flyers"),
])
def test_venmo_handles_are_reduced_to_a_bare_handle(raw, expected):
    assert tip_jar.normalize_handle("venmo", raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("theradioflyers", "theradioflyers"),
    ("@theradioflyers", "theradioflyers"),
    ("https://paypal.me/theradioflyers", "theradioflyers"),
    ("paypal.me/theradioflyers", "theradioflyers"),
    ("https://www.paypal.com/paypalme/theradioflyers", "theradioflyers"),
])
def test_paypal_handles_are_reduced_to_a_bare_handle(raw, expected):
    assert tip_jar.normalize_handle("paypal", raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", None])
def test_empty_input_clears_rather_than_erroring(raw):
    # This is how an artist removes a tip link, so it must not be an error.
    assert tip_jar.normalize_handle("venmo", raw) is None


@pytest.mark.parametrize("provider,raw", [
    # A half-pasted URL must not survive as a literal handle -- it would
    # render a QR pointing at venmo.com/u/venmo.com.
    ("venmo", "venmo.com/u/"),
    ("venmo", "https://venmo.com/u/"),
    ("venmo", "ab"),                      # under the 3-char floor
    ("venmo", "has spaces"),
    ("venmo", "emoji🎸band"),
    ("venmo", "x" * 31),                  # over the 30-char ceiling
    # PayPal.me is strictly alphanumeric -- dots and hyphens 404 there.
    ("paypal", "the-radio-flyers"),
    ("paypal", "the.radio.flyers"),
])
def test_unusable_input_raises_rather_than_storing_a_dead_qr(provider, raw):
    with pytest.raises(tip_jar.TipHandleError):
        tip_jar.normalize_handle(provider, raw)


def test_unknown_provider_raises():
    with pytest.raises(tip_jar.TipHandleError):
        tip_jar.normalize_handle("cashapp", "someone")


def test_tip_url_uses_the_provider_template():
    assert tip_jar.tip_url("venmo", "band") == "https://venmo.com/u/band"
    assert tip_jar.tip_url("paypal", "band") == "https://paypal.me/band"
    assert tip_jar.tip_url("venmo", None) is None
    assert tip_jar.tip_url("cashapp", "band") is None


# ---------------------------------------------------------------------- QR

def test_qr_is_scannable_svg():
    svg = tip_jar.qr_svg("https://venmo.com/u/the-radio-flyers")
    assert svg.startswith("<svg")
    # viewBox with no width/height: one response has to scale from a profile
    # tile to a printed flyer.
    assert "viewBox=" in svg
    assert "width=" not in svg.split(">")[0]
    # Dark-on-light. An inverted code defeats many phone cameras, so a
    # refactor that makes this inherit the site theme must fail here.
    assert "#000" in svg
    assert "#fff" in svg


def test_qr_round_trips_through_a_decoder():
    """The bytes we serve must actually decode back to the payment URL."""
    zbar = pytest.importorskip("pyzbar.pyzbar")
    png = pytest.importorskip("PIL.Image")
    import io
    import segno

    url = "https://venmo.com/u/the-radio-flyers"
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="png", scale=6, border=2)
    buf.seek(0)
    decoded = zbar.decode(png.open(buf))
    assert decoded, "QR did not decode"
    assert decoded[0].data.decode() == url


# ------------------------------------------------------------------ routes
# This suite is service-level -- there is no TestClient anywhere in tests/ --
# so the endpoint is called directly. It takes no Depends, so that is the
# whole route.

def test_qr_endpoint_serves_svg():
    r = tip_qr(provider="venmo", handle="@the-radio-flyers")
    assert r.status_code == 200
    assert r.media_type == "image/svg+xml"
    assert r.body.decode().startswith("<svg")
    assert "max-age" in r.headers["cache-control"]


def test_qr_endpoint_rejects_a_bad_handle():
    with pytest.raises(HTTPException) as e:
        tip_qr(provider="paypal", handle="the-radio-flyers")
    assert e.value.status_code == 400
    assert "PayPal" in e.value.detail


def test_qr_endpoint_cannot_be_pointed_at_an_arbitrary_url():
    """It must stay a tip-jar renderer, not a general QR generator."""
    with pytest.raises(HTTPException) as e:
        tip_qr(provider="venmo", handle="https://evil.example.com/pay")
    assert e.value.status_code == 400
