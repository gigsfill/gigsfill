"""The morning email: what happened on GigsFill yesterday.

Built because the numbers were only ever seen when someone remembered to
open the Analytics tab. A visitor from a Facebook post who searched
Wenonah, found nothing and left was discovered days later by scrolling a
panel — by which point there was nothing to do about it.

**Only sends when something happened.** A daily email that says "0, 0, 0"
trains you to stop opening it, and then the one that matters goes unread
with the rest. A quiet day is simply silent.

What it reports, in the order it matters:

1. **Empty searches, by town.** Someone looked for live music in a named
   place and GigsFill had none. This is the most actionable line in the
   whole product and it belongs at the top.
2. **People who asked to be told** when their town is covered, and venues
   that raised a hand. Those are names, not numbers.
3. Visits, where from, and whether the trailer got watched.

Internal traffic — an admin browsing his own site — is excluded
throughout, the same as everywhere else.
"""

import logging
import sqlite3
from datetime import datetime, timedelta

logger = logging.getLogger("gigsfill.scheduler")

ADMIN_EMAIL_DEFAULT = "jcarta@gigsfill.com"


def _rows(conn, sql, params=()):
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _one(conn, sql, params=()):
    r = conn.execute(sql, params).fetchone()
    return (r[0] if r else 0) or 0


def gather(conn, since_hours=24):
    """Everything the digest reports, as plain data so it can be tested."""
    window = f"-{int(since_hours)} hours"
    internal = "COALESCE(is_internal, 0) = 0"

    empty = _rows(conn, f"""
        SELECT COALESCE(NULLIF(city, ''), '(no town)') AS city, state, COUNT(*) AS n
        FROM public_activity
        WHERE event_type = 'empty_results' AND {internal}
          AND created_at > datetime('now', ?)
        GROUP BY LOWER(COALESCE(city, '')), LOWER(COALESCE(state, ''))
        ORDER BY n DESC LIMIT 12
    """, (window,))

    searched = _rows(conn, f"""
        SELECT COALESCE(NULLIF(city, ''), '(no town)') AS city, state, COUNT(*) AS n
        FROM public_activity
        WHERE event_type = 'city_search' AND {internal}
          AND created_at > datetime('now', ?)
        GROUP BY LOWER(COALESCE(city, '')), LOWER(COALESCE(state, ''))
        ORDER BY n DESC LIMIT 8
    """, (window,))

    places = _rows(conn, f"""
        SELECT geo_city AS city, geo_region AS state, COUNT(DISTINCT session_id) AS n
        FROM public_activity
        WHERE {internal} AND COALESCE(geo_city, '') != ''
          AND created_at > datetime('now', ?)
        GROUP BY LOWER(geo_city), LOWER(COALESCE(geo_region, ''))
        ORDER BY n DESC LIMIT 8
    """, (window,))

    def table_rows(table, sql, params=()):
        try:
            return _rows(conn, sql, params)
        except sqlite3.OperationalError:
            logger.info(f"[DIGEST] {table} not present yet; skipping that section")
            return []

    notify = table_rows("coverage_requests", """
        SELECT email, city, state, role FROM coverage_requests
        WHERE created_at > datetime('now', ?) ORDER BY created_at DESC LIMIT 20
    """, (window,))

    leads = table_rows("venue_prospects", """
        SELECT name, city, phone, email FROM venue_prospects
        WHERE source = 'inbound' AND created_at > datetime('now', ?)
        ORDER BY created_at DESC LIMIT 20
    """, (window,))

    return {
        "visits": _one(conn, f"""SELECT COUNT(DISTINCT session_id) FROM public_activity
                                 WHERE {internal} AND created_at > datetime('now', ?)""", (window,)),
        "events": _one(conn, f"""SELECT COUNT(*) FROM public_activity
                                 WHERE {internal} AND created_at > datetime('now', ?)""", (window,)),
        "empty_searches": empty,
        "searched": searched,
        "places": places,
        "notify": notify,
        "leads": leads,
        "trailer_starts": _one(conn, f"""SELECT COUNT(*) FROM public_activity
            WHERE event_type = 'trailer_play' AND {internal}
              AND created_at > datetime('now', ?)""", (window,)),
        "trailer_finished": _one(conn, f"""SELECT COUNT(*) FROM public_activity
            WHERE event_type = 'trailer_finished' AND {internal}
              AND created_at > datetime('now', ?)""", (window,)),
        "demo_requests": _one(conn, """SELECT COUNT(*) FROM demo_requests
            WHERE created_at > datetime('now', ?)""", (window,)),
    }


def has_anything(d):
    """True when the day is worth an email."""
    return bool(d["visits"] or d["notify"] or d["leads"] or d["demo_requests"])


def _chip(label, value, colour="#06b6d4"):
    return (f'<td style="padding:0 14px 0 0;">'
            f'<div style="font-size:22px;font-weight:800;color:{colour};line-height:1.1;">{value}</div>'
            f'<div style="font-size:10px;letter-spacing:.07em;text-transform:uppercase;'
            f'color:#959aab;margin-top:2px;">{label}</div></td>')


def _place(row):
    city = (row.get("city") or "").strip()
    state = (row.get("state") or "").strip()
    return f"{city}, {state.upper()}" if city and state else (city or state.upper() or "—")


def build_html(d, site_url="https://gigsfill.com"):
    """The email. Empty searches lead, because they are the only line that
    names something to go and do."""
    parts = []

    if d["empty_searches"]:
        rows = "".join(
            f'<tr><td style="padding:3px 0;color:#e9eaf0;">{_place(r)}</td>'
            f'<td style="padding:3px 0;text-align:right;color:#fbbf24;font-weight:700;">{r["n"]}</td></tr>'
            for r in d["empty_searches"])
        parts.append(
            '<div style="margin:22px 0 0;"><div style="font-size:11px;letter-spacing:.08em;'
            'text-transform:uppercase;color:#fbbf24;font-weight:700;">Looked here, found nothing</div>'
            f'<table style="width:100%;margin-top:6px;border-collapse:collapse;font-size:14px;">{rows}</table>'
            '<div style="font-size:12px;color:#6b7280;margin-top:5px;">'
            'Each one is someone who wanted live music in that town.</div></div>')

    if d["leads"]:
        rows = "".join(
            f'<div style="padding:4px 0;color:#e9eaf0;font-size:14px;">'
            f'<b>{r.get("name") or "A venue"}</b> · {r.get("city") or "—"} · '
            f'{r.get("phone") or r.get("email") or "no contact"}</div>'
            for r in d["leads"])
        parts.append(
            '<div style="margin:22px 0 0;"><div style="font-size:11px;letter-spacing:.08em;'
            'text-transform:uppercase;color:#34d399;font-weight:700;">A venue raised its hand</div>'
            f'<div style="margin-top:6px;">{rows}</div></div>')

    if d["notify"]:
        rows = "".join(
            f'<div style="padding:3px 0;color:#e9eaf0;font-size:14px;">{r["email"]} · {_place(r)}'
            + (f' · {r["role"]}' if r.get("role") else "") + "</div>"
            for r in d["notify"])
        parts.append(
            '<div style="margin:22px 0 0;"><div style="font-size:11px;letter-spacing:.08em;'
            'text-transform:uppercase;color:#06b6d4;font-weight:700;">Asked to be told</div>'
            f'<div style="margin-top:6px;">{rows}</div></div>')

    if d["places"]:
        rows = ", ".join(f'{_place(r)} ({r["n"]})' for r in d["places"])
        parts.append(
            '<div style="margin:22px 0 0;font-size:13px;color:#959aab;">'
            f'<b style="color:#e9eaf0;">Where from:</b> {rows}</div>')

    trailer = ""
    if d["trailer_starts"]:
        trailer = (f'<div style="margin:10px 0 0;font-size:13px;color:#959aab;">'
                   f'Trailer started {d["trailer_starts"]}×'
                   + (f', watched to the end {d["trailer_finished"]}×' if d["trailer_finished"] else "")
                   + "</div>")

    return f"""
    <div style="background:#0f1419;padding:28px 18px;font-family:system-ui,-apple-system,Segoe UI,sans-serif;">
      <div style="max-width:560px;margin:0 auto;background:#161b22;border:1px solid #2c3140;
                  border-radius:12px;padding:24px;">
        <div style="font-size:11px;letter-spacing:.09em;text-transform:uppercase;color:#06b6d4;
                    font-weight:700;">GigsFill · yesterday</div>
        <table style="margin:14px 0 0;border-collapse:collapse;"><tr>
          {_chip("Visits", d["visits"])}
          {_chip("Empty searches", sum(r["n"] for r in d["empty_searches"]), "#fbbf24")}
          {_chip("Asked to be told", len(d["notify"]))}
          {_chip("Venue leads", len(d["leads"]), "#34d399")}
        </tr></table>
        {"".join(parts)}
        {trailer}
        <table style="margin:22px 0 0;border-collapse:collapse;"><tr>
          <td bgcolor="#8b5cf6" style="border-radius:8px;">
            <a href="{site_url}/app/admin.html" style="display:inline-block;padding:11px 20px;
               color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;">Open the admin panel</a>
          </td>
        </tr></table>
        <p style="font-size:11px;color:#6b7280;margin:18px 0 0;line-height:1.5;">
          Sent only on days something happened — a silent morning means a quiet day,
          not a broken scheduler. Your own browsing isn't counted.</p>
      </div>
    </div>"""


def send_daily_digest(db_path, force=False):
    """Gather, decide, send. Returns a short status string for the log."""
    conn = sqlite3.connect(str(db_path))
    try:
        data = gather(conn)
        if not has_anything(data) and not force:
            return "quiet day — nothing sent"

        admin_email = ADMIN_EMAIL_DEFAULT
        site_url = "https://gigsfill.com"
        try:
            row = conn.execute(
                "SELECT setting_value FROM platform_settings "
                "WHERE setting_key='demo_request_admin_email'").fetchone()
            if row and row[0] and "@" in row[0]:
                admin_email = row[0]
            row = conn.execute(
                "SELECT setting_value FROM platform_settings "
                "WHERE setting_key='site_url'").fetchone()
            if row and row[0]:
                site_url = str(row[0]).rstrip("/")
        except Exception:
            pass

        html = build_html(data, site_url)
        subject = f"GigsFill · {data['visits']} visit{'' if data['visits'] == 1 else 's'} yesterday"
        if data["leads"]:
            # The one thing that should pull the email open from the subject line.
            subject = f"GigsFill · a venue raised its hand ({len(data['leads'])})"
        elif data["empty_searches"]:
            top = _place(data["empty_searches"][0])
            subject = f"GigsFill · {data['visits']} visits, nothing to show in {top}"

        from backend.routes.contact import _get_smtp
        from backend.email_service import _smtp_send
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from email.utils import formataddr

        smtp = dict(_get_smtp() or {})
        mime = MIMEMultipart("alternative")
        mime["Subject"] = subject
        mime["From"] = formataddr(("GigsFill", smtp.get("from_email")
                                   or smtp.get("username") or "noreply@gigsfill.com"))
        mime["To"] = admin_email
        mime.attach(MIMEText(html, "html"))
        _smtp_send(smtp.get("server") or "smtp.gmail.com", int(smtp.get("port") or 587),
                   smtp.get("username") or "", smtp.get("password") or "", mime)
        return f"sent to {admin_email}: {subject}"
    finally:
        conn.close()
