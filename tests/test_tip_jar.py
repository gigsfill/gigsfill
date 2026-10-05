"""Artist tip jar: handle normalisation, the public opt-in gate, and the QR endpoint."""

import pytest

from fastapi import HTTPException

from backend.routes.artists import tip_qr
from backend.services import tip_jar


# ---------------------------------------------------------------- normalise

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


# ----------------------------------------------------------- QR upload

import io
import os
import shutil
from types import SimpleNamespace

import segno
from fastapi import UploadFile
from sqlalchemy import text

from backend.routes.artists import upload_tip_qr, delete_tip_qr

# A throwaway id so a failed test can never touch a real artist's uploads.
_TEST_ARTIST = 999901
_TEST_DIR = f"app/static/uploads/artist/{_TEST_ARTIST}"


def _qr_png(url):
    """A real scannable QR image, as the Venmo app would hand the artist."""
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="png", scale=6, border=2)
    buf.seek(0)
    return buf


def _upload(png, filename="qr.png"):
    return UploadFile(filename=filename, file=png,
                      headers={"content-type": "image/png"})


@pytest.fixture
def tip_db(db):
    """conftest builds its own narrow `artists` table; add the tip columns."""
    for col in ("venmo_handle TEXT", "paypal_handle TEXT",
                "venmo_qr_path TEXT", "paypal_qr_path TEXT",
                "tips_public INTEGER DEFAULT 1"):
        db.execute(text(f"ALTER TABLE artists ADD COLUMN {col}"))
    db.execute(text(
        "INSERT INTO users (id, email, password_hash) "
        "VALUES (9991, 'tipper@example.com', 'x')"))
    db.execute(text(
        "INSERT INTO artists (id, user_id, name) "
        f"VALUES ({_TEST_ARTIST}, 9991, 'Test Band')"))
    db.commit()
    yield db
    shutil.rmtree(_TEST_DIR, ignore_errors=True)


def test_upload_stores_the_image_and_reads_the_handle_out_of_it(tip_db):
    """Uploading the code the app generated should fill in the username too."""
    user = SimpleNamespace(id=9991)
    r = upload_tip_qr(_TEST_ARTIST, "venmo",
                      file=_upload(_qr_png("https://venmo.com/u/band_name")),
                      user=user, db=tip_db)
    assert r["ok"] is True
    assert r["handle"] == "band_name"
    assert r["qr_path"].startswith("/static/uploads/artist/")
    # The file is really on disk at the path we handed the browser.
    on_disk = "app" + r["qr_path"].split("?")[0]
    assert os.path.isfile(on_disk)

    row = tip_db.execute(text(
        "SELECT venmo_qr_path, venmo_handle FROM artists WHERE id=:i"),
        {"i": _TEST_ARTIST}).first()
    assert row[0] == r["qr_path"]
    assert row[1] == "band_name"


def test_a_paypal_code_in_the_venmo_row_is_rejected(tip_db):
    user = SimpleNamespace(id=9991)
    with pytest.raises(HTTPException) as e:
        upload_tip_qr(_TEST_ARTIST, "venmo",
                      file=_upload(_qr_png("https://paypal.me/bandname")),
                      user=user, db=tip_db)
    assert e.value.status_code == 400
    assert "PayPal" in e.value.detail
    # Rejected uploads must not be left lying in the uploads directory.
    assert not os.path.isdir(_TEST_DIR) or not os.listdir(f"{_TEST_DIR}/tipqr")


def test_an_unreadable_image_is_still_accepted(tip_db):
    """A code we can't decode is the artist's call, not an error."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (80, 80), "white").save(buf, format="PNG")
    buf.seek(0)
    r = upload_tip_qr(_TEST_ARTIST, "paypal", file=_upload(buf),
                      user=SimpleNamespace(id=9991), db=tip_db)
    assert r["ok"] is True
    assert r["handle"] is None


def test_reupload_replaces_rather_than_accumulating(tip_db):
    user = SimpleNamespace(id=9991)
    upload_tip_qr(_TEST_ARTIST, "venmo",
                  file=_upload(_qr_png("https://venmo.com/u/band_name")),
                  user=user, db=tip_db)
    # A different extension second time: the stored filename changes, so the
    # first file has to be cleared or it keeps being served.
    from PIL import Image
    jpg = io.BytesIO()
    Image.open(_qr_png("https://venmo.com/u/other_band")).convert("RGB").save(
        jpg, format="JPEG", quality=95)
    jpg.seek(0)
    upload_tip_qr(_TEST_ARTIST, "venmo",
                  file=UploadFile(filename="qr.jpg", file=jpg,
                                  headers={"content-type": "image/jpeg"}),
                  user=user, db=tip_db)
    left = [f for f in os.listdir(f"{_TEST_DIR}/tipqr") if f.startswith("venmo")]
    assert len(left) == 1, f"stale upload left behind: {left}"


def test_delete_clears_the_path_and_the_file(tip_db):
    user = SimpleNamespace(id=9991)
    upload_tip_qr(_TEST_ARTIST, "venmo",
                  file=_upload(_qr_png("https://venmo.com/u/band_name")),
                  user=user, db=tip_db)
    assert delete_tip_qr(_TEST_ARTIST, "venmo", user=user, db=tip_db)["ok"]
    row = tip_db.execute(text("SELECT venmo_qr_path FROM artists WHERE id=:i"),
                         {"i": _TEST_ARTIST}).first()
    assert row[0] is None
    assert not [f for f in os.listdir(f"{_TEST_DIR}/tipqr") if f.startswith("venmo")]


def test_a_stranger_cannot_upload_to_someone_elses_artist(tip_db):
    with pytest.raises(HTTPException) as e:
        upload_tip_qr(_TEST_ARTIST, "venmo",
                      file=_upload(_qr_png("https://venmo.com/u/band_name")),
                      user=SimpleNamespace(id=4242), db=tip_db)
    assert e.value.status_code == 403


def test_unknown_provider_is_rejected_before_any_file_work(tip_db):
    with pytest.raises(HTTPException) as e:
        upload_tip_qr(_TEST_ARTIST, "cashapp",
                      file=_upload(_qr_png("https://venmo.com/u/band_name")),
                      user=SimpleNamespace(id=9991), db=tip_db)
    assert e.value.status_code == 404
