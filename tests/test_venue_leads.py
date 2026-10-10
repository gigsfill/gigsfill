"""A venue raising its hand (2026-10-10).

The only ways a venue could reach GigsFill were a full signup — password,
payment details, artist pay defaults — or booking a demo. Both ask a bar
manager to commit before they know what this is. This form asks for a name
and one way to reach them.

The tests pin the things that decide whether a real lead survives: a
forgiving validator (nobody is bounced for leaving the city blank), a
honeypot that doesn't tell a bot it failed, and the lead landing in the
same list the outreach is worked from.
"""

import pytest
from sqlalchemy import text

from backend.routes import venue_prospects as vp


@pytest.fixture
def leads_db(db):
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS venue_prospects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tier TEXT, name TEXT NOT NULL, city TEXT, address TEXT,
            nights TEXT, fit TEXT, phone TEXT, website TEXT, email TEXT,
            contact_name TEXT, status TEXT DEFAULT '', note TEXT DEFAULT '',
            source TEXT DEFAULT 'seed',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)
    """))
    db.commit()
    return db


def _submit(db, payload, monkeypatch):
    import asyncio
    # The notifier reaches for SMTP; this is about what gets stored.
    monkeypatch.setattr(vp, "_notify_admin", lambda *a, **k: None)
    # @limiter.limit rejects a stand-in Request, so call the undecorated fn.
    fn = vp.submit_venue_lead
    fn = getattr(fn, "__wrapped__", fn)
    return asyncio.run(fn(request=object(), data=payload, db=db))


def _rows(db):
    return [dict(r) for r in db.execute(text(
        "SELECT * FROM venue_prospects ORDER BY id")).mappings().all()]


def test_a_name_and_a_phone_is_enough(leads_db, monkeypatch):
    """Somebody filling this in behind the bar should not be bounced for
    leaving the city blank."""
    out = _submit(leads_db, {"name": "The Deck", "phone": "805-555-0142"}, monkeypatch)
    assert out["ok"] is True
    rows = _rows(leads_db)
    assert len(rows) == 1
    assert rows[0]["name"] == "The Deck"
    assert rows[0]["city"] in (None, "")


def test_the_lead_lands_in_the_outreach_list_marked_inbound(leads_db, monkeypatch):
    """An inbound lead and a cold name live in one list, but the inbound one
    is marked — it outranks every cold name and goes cold fastest."""
    _submit(leads_db, {"name": "The Deck", "email": "pat@thedeck.com",
                       "city": "Thousand Oaks", "contact_name": "Pat",
                       "note": "We book Fri and Sat"}, monkeypatch)
    row = _rows(leads_db)[0]
    assert row["source"] == "inbound"
    assert row["tier"] == "inbound"
    assert row["status"] == ""          # not yet contacted by us
    assert row["contact_name"] == "Pat"
    assert "Fri and Sat" in row["note"]


def test_a_venue_with_no_name_is_asked_for_one(leads_db, monkeypatch):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        _submit(leads_db, {"phone": "805-555-0142"}, monkeypatch)
    assert e.value.status_code == 400
    assert not _rows(leads_db)


def test_no_way_to_reach_them_is_refused(leads_db, monkeypatch):
    """A lead nobody can call is not a lead."""
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        _submit(leads_db, {"name": "The Deck", "city": "Ojai"}, monkeypatch)
    assert not _rows(leads_db)


def test_a_malformed_email_is_caught(leads_db, monkeypatch):
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        _submit(leads_db, {"name": "The Deck", "email": "nope"}, monkeypatch)
    assert not _rows(leads_db)


def test_the_honeypot_succeeds_silently(leads_db, monkeypatch):
    """Telling a bot it failed teaches it what to change. This returns ok
    and writes nothing."""
    out = _submit(leads_db, {"name": "Spam Co", "phone": "1", "_hp": "bot"}, monkeypatch)
    assert out["ok"] is True
    assert not _rows(leads_db)


def test_the_public_endpoint_is_not_admin_gated(leads_db):
    """It has to work for a stranger — but the admin list beside it must
    stay closed, so both are asserted together."""
    from backend.routes.admin import check_admin
    routes = {r.path: r for r in vp.public_router.routes}
    lead = routes["/api/venue-leads"]
    assert not any(d.call is check_admin for d in lead.dependant.dependencies)

    admin_routes = {r.path: r for r in vp.router.routes}
    listing = admin_routes["/api/venue-prospects"]
    assert any(d.call is check_admin for d in listing.dependant.dependencies)
