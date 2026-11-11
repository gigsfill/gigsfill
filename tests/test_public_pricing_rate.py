"""The pricing panel quotes the rate, not the payer's share of it.

2026-11-11, the owner, reading For Venues: "change '100% per booked gig'
to say '10% of gig fee' and make the 10 auto adjust if admin changes it
in admin settings."

Two different numbers had been conflated:

  * `platform_fee_venue_percent` is the venue's SHARE of the fee. With
    artists free that share is 100, which is correct and which the panel
    printed as "100% per booked gig".
  * The RATE comes from `platform_fee_tiers` — what `gross_fee_cents`
    actually charges whenever tiers are set. Today that is 10% on the
    first $1,000.

The endpoint was also reading a hand-written subset of settings that did
not include the tiers, so it could not have known the rate even if it had
wanted to. It now reads the same keys the fee code does.

Nothing about what anyone is charged changed here; this is the display
catching up with the charge.
"""
import importlib
import os
import tempfile
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / "app" / "index.html"


@pytest.fixture(scope="module")
def Session():
    import backend.db as bdb

    path = Path(tempfile.gettempdir()) / f"gigsfill-price-{uuid.uuid4().hex[:8]}.db"
    previous = os.environ.get("GIGSFILL_DB_PATH")
    try:
        os.environ["GIGSFILL_DB_PATH"] = str(path)
        importlib.reload(bdb)
        bdb.setup_database()
    finally:
        if previous is None:
            os.environ.pop("GIGSFILL_DB_PATH", None)
        else:
            os.environ["GIGSFILL_DB_PATH"] = previous
        importlib.reload(bdb)

    yield sessionmaker(bind=create_engine(f"sqlite:///{path}"))
    try:
        path.unlink()
    except OSError:
        pass


@pytest.fixture(scope="module", autouse=True)
def no_rate_limit():
    from backend.rate_limiter import limiter
    was, limiter.enabled = limiter.enabled, False
    yield
    limiter.enabled = was


@pytest.fixture
def db(Session):
    s = Session()
    yield s
    s.close()


def setting(db, key, value):
    db.execute(text("DELETE FROM platform_settings WHERE setting_key = :k"), {"k": key})
    db.execute(text("INSERT INTO platform_settings (setting_key, setting_value) "
                    "VALUES (:k, :v)"), {"k": key, "v": str(value)})
    db.commit()


def pricing(db, **over):
    """The live settings, as the owner's database has them, plus overrides."""
    base = {"platform_fee_venue_percent": 100, "platform_fee_artist_percent": 0,
            "platform_fee_percent": 100, "platform_min_fee": 5,
            "platform_max_fee": 0, "platform_fee_tiers": "1000:10,2500:7.5,0:5"}
    base.update(over)
    for k, v in base.items():
        setting(db, k, v)
    from backend.routes import pricing as p
    return p.get_public_pricing(request=None, db=db)


def test_the_venue_rate_is_the_schedules_first_tier(db):
    """What the owner asked to see: 10, from platform_fee_tiers."""
    assert pricing(db)["venue_rate_percent"] == 10.0


def test_the_share_is_still_reported_separately(db):
    """It is not wrong, it is a different fact, and other callers may yet
    want it. The panel stopped printing it; the field stays."""
    out = pricing(db)
    assert out["venue_fee_percent"] == 100.0
    assert out["venue_rate_percent"] == 10.0


def test_the_artist_pays_nothing_and_is_told_so(db):
    assert pricing(db)["artist_rate_percent"] == 0.0


def test_changing_the_schedule_changes_the_number(db):
    """"Make the 10 auto adjust if admin changes it in admin settings."""
    assert pricing(db, platform_fee_tiers="1000:12,0:6")["venue_rate_percent"] == 12.0
    assert pricing(db, platform_fee_tiers="500:8,0:4")["venue_rate_percent"] == 8.0


def test_a_flat_schedule_is_quoted_flat(db):
    """Clearing the tiers goes back to the flat percentages, which is what
    the fee code does too -- and then there is no step to mention."""
    out = pricing(db, platform_fee_tiers="", platform_fee_venue_percent=7,
                  platform_fee_artist_percent=0)
    assert out["venue_rate_percent"] == 7.0
    assert out["rate_steps_down"] is False


def test_a_split_rate_is_divided_the_way_the_fee_is(db):
    """If artists are ever charged again, each side must be quoted its own
    part of the rate rather than the whole of it."""
    out = pricing(db, platform_fee_venue_percent=60, platform_fee_artist_percent=40)
    assert out["venue_rate_percent"] == 6.0      # 60% of a 10% rate
    assert out["artist_rate_percent"] == 4.0


def test_the_page_says_when_the_rate_steps_down(db):
    """Quoting the first tier and saying nothing quotes the highest rate
    anyone ever pays as though it were the only one."""
    out = pricing(db)
    assert out["rate_steps_down"] is True
    assert out["rate_step_dollars"] == 1000.0
    flat = pricing(db, platform_fee_tiers="0:10")
    assert flat["rate_steps_down"] is False
    assert flat["rate_step_dollars"] == 0.0


def test_the_endpoint_reads_the_same_settings_the_fee_code_does(db):
    """The old hand-written list left out platform_fee_tiers, so the page
    could not have quoted the real rate even in principle."""
    src = (ROOT / "backend/routes/pricing.py").read_text()
    assert "_pf.SETTING_KEYS" in src
    assert "'platform_fee_percent', " not in src     # the old subset


def test_a_zero_rate_is_still_free(db):
    """A platform deliberately set to charge nothing must not have a
    minimum fee resurrect a number on the pricing panel."""
    out = pricing(db, platform_fee_tiers="", platform_fee_venue_percent=0,
                  platform_fee_artist_percent=0)
    assert out["venue_rate_percent"] == 0.0
    assert out["artist_rate_percent"] == 0.0


# ── the page that prints it ───────────────────────────────────────────────

def test_the_panel_asks_for_the_rate():
    src = HOME.read_text()
    assert "p.venue_rate_percent" in src
    assert "p.artist_rate_percent" in src


def test_it_reads_as_a_rate():
    src = HOME.read_text()
    assert "% of gig fee" in src
    assert "per booked gig" not in src


def test_the_old_fields_remain_the_fallback():
    """An API that has not been redeployed must not blank the panel."""
    src = HOME.read_text()
    fn = src[src.index("async function _renderPricing"):]
    fn = fn[:fn.index("function openFeatureModal")]
    assert "p.venue_fee_percent" in fn and "p.artist_fee_percent" in fn


def test_the_panel_does_not_describe_the_schedule():
    """The panel briefly carried "On the first $1,000 of each gig; less
    above that", built from `rate_step_dollars`. The owner read it against
    the bands they had set and called it wrong (2026-11-11): one of three
    thresholds cannot describe a schedule, and a public panel that
    half-describes the price list is worse than one that quotes the rate
    and stops. The rate, the minimum and the stock note are all it says.

    The fields stay on the endpoint (the test above still holds them) for
    anything that wants them; this is about what the page prints."""
    src = HOME.read_text()
    fn = src[src.index("async function _renderPricing"):]
    fn = fn[:fn.index("function openFeatureModal")]
    code = "\n".join(ln for ln in fn.splitlines() if not ln.strip().startswith("//"))
    assert "rate_step_dollars" not in code
    assert "rate_steps_down" not in code
    assert "less above that" not in src
