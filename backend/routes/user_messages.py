"""The user's side of an admin conversation: a signed reply link.

Without this, the thread only works in one direction. An admin writes
from the Users tab, the user hits Reply in their mail client, and the
answer lands in booking@gigsfill.com — split across two systems, which is
the exact problem the thread was built to end.

The link is a signed token rather than a login, for the same reason the
demo-request and waitlist links are: the person is in their inbox, not in
the product, and asking them to sign in to answer a question we asked
them is how you get no answer.
"""

import html as _html
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy import text

from backend.db import get_db

logger = logging.getLogger("gigsfill.user_messages")
router = APIRouter()

_SALT = "user-msg-reply"
# Long enough that a reply to a months-old note still works; these links
# reach one person about their own account and grant nothing but the
# ability to write into that conversation.
_MAX_AGE = 60 * 60 * 24 * 180
MAX_BODY = 8000


def _serializer():
    from backend.utils import signing_keys
    return URLSafeTimedSerializer(signing_keys()[0], salt=_SALT)


def sign_reply_token(thread_id: int) -> str:
    """Addresses a conversation, not a person. A link in a year-old email
    must continue the conversation it belonged to, not whatever the most
    recent one happens to be."""
    return _serializer().dumps({"t": int(thread_id)})


def read_reply_token(token: str) -> int:
    from backend.utils import loads_rotating
    return int(loads_rotating(_SALT, token, _MAX_AGE)["t"])


def body_to_html(text_body: str, color: str = "#4b5563", size: int = 15) -> str:
    """Plain text as a human typed it, in paragraphs.

    `white-space: pre-wrap` was the first attempt and Gmail strips it, so
    a message written with blank lines between paragraphs arrived as one
    run-on block. Real `<p>` and `<br>` survive every client.

    `color`/`size` are arguments because the colour has to live on the
    `<p>` itself — an inline colour on the paragraph beats anything set on
    the block around it, so quoted history could not be darkened from the
    outside.
    """
    out = []
    for para in (text_body or "").replace("\r\n", "\n").split("\n\n"):
        para = para.strip("\n")
        if not para.strip():
            continue
        # Nothing in the send path sets a font, so a client without its own
        # default renders the message in Times. Set it here rather than on
        # the template, so the lead message and the quoted history below it
        # always match.
        out.append(f'<p style="margin:0 0 14px 0;font-size:{size}px;line-height:1.6;'
                   f'color:{color};font-family:-apple-system,BlinkMacSystemFont,'
                   f"'Segoe UI',Roboto,Helvetica,Arial,sans-serif;\">"
                   + _html.escape(para).replace("\n", "<br>") + "</p>")
    return "".join(out) or '<p style="margin:0;"></p>'


def _page(title: str, inner: str) -> str:
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_html.escape(title)} — GigsFill</title></head>
<body style="margin:0;background:#0f1419;font-family:'Inter',-apple-system,BlinkMacSystemFont,sans-serif;color:#e5e7eb;">
<div style="max-width:560px;margin:48px auto;padding:32px;background:#151b28;
            border:1px solid rgba(255,255,255,0.08);border-radius:12px;
            box-shadow:0 4px 24px rgba(0,0,0,0.4);">
  <img src="/app/static/img/gigsfill-logo.png" alt="GigsFill" width="150"
       style="display:block;margin:0 0 22px;height:auto;">
  {inner}
  <hr style="border:0;border-top:1px solid rgba(255,255,255,0.08);margin:28px 0 16px;">
  <p style="font-size:12px;color:#6b7280;margin:0;">GigsFill — Live music, booked right.</p>
</div></body></html>"""


def _thread_html(db, thread_id: int) -> str:
    rows = db.execute(text("""
        SELECT kind, body, created_at FROM user_messages
        WHERE thread_id = :t ORDER BY id DESC LIMIT 10
    """), {"t": thread_id}).mappings().all()
    if not rows:
        return ""
    out = []
    for m in list(rows):          # newest first, as everywhere else
        mine = m["kind"] == "user"
        who = "You" if mine else "GigsFill"
        when = str(m["created_at"] or "")[:16]
        # Full width, matching the admin panel. Bubbles spend a quarter of
        # the line on an alignment gutter, which is the wrong trade for
        # messages that run to paragraphs.
        skin = ('border-left:3px solid transparent;' if mine else
                'background:rgba(139,92,246,0.10);'
                'border-left:3px solid rgba(139,92,246,0.55);')
        out.append(
            f'<div style="padding:10px 12px;border-bottom:1px solid rgba(255,255,255,0.07);{skin}">'
            f'<div style="font-size:11px;margin-bottom:4px;font-weight:600;'
            f'color:{"#06b6d4" if mine else "#c4b5fd"};">{who}'
            f'<span style="color:#6b7280;font-weight:400;"> · {_html.escape(when)}</span></div>'
            f'<div style="font-size:14px;line-height:1.6;color:#e5e7eb;'
            f'white-space:pre-wrap;">{_html.escape(m["body"] or "")}</div></div>')
    return ('<div style="margin:26px 0 0;padding:16px 0 0;'
            'border-top:1px solid rgba(255,255,255,0.08);">'
            '<div style="font-size:11px;text-transform:uppercase;letter-spacing:.06em;'
            'color:#6b7280;font-weight:700;margin-bottom:10px;">Earlier in this conversation</div>'
            + "".join(out) + "</div>")


def _thread_or_none(db, thread_id: int):
    return db.execute(text("""
        SELECT t.id, t.subject, t.user_id, u.first_name
        FROM user_message_threads t JOIN users u ON u.id = t.user_id
        WHERE t.id = :t
    """), {"t": thread_id}).mappings().first()


ADMIN_FALLBACK_EMAIL = "support@gigsfill.com"


def _admin_recipient(db, thread_id: int) -> str:
    """Whoever started this conversation, else the support mailbox.

    The thread belongs to the admin who opened it — routing the reply
    anywhere else makes the answer somebody else's problem. `admin_user_id`
    is stamped on each outbound message, so the most recent one names the
    person actually in the exchange.
    """
    row = db.execute(text("""
        SELECT u.email FROM user_messages m
          JOIN users u ON u.id = m.admin_user_id
         WHERE m.thread_id = :t AND m.kind = 'admin' AND m.admin_user_id IS NOT NULL
         ORDER BY m.id DESC LIMIT 1
    """), {"t": int(thread_id)}).scalar()
    if row:
        return row
    setting = db.execute(text(
        "SELECT setting_value FROM platform_settings WHERE setting_key = 'support_email'"
    )).scalar()
    return setting or ADMIN_FALLBACK_EMAIL


def _notify_admin_of_reply(db, thread_id: int, thread_row, body: str) -> bool:
    """Tell our side that the user wrote back."""
    from backend.scheduler import get_smtp_settings, send_email
    from backend.db import get_db_connection
    from backend.email_service import site_base_url

    to = _admin_recipient(db, thread_id)
    base = site_base_url(db)
    who = db.execute(text("""
        SELECT COALESCE(u.first_name, '') || ' ' || COALESCE(u.last_name, '') AS nm, u.email
        FROM users u WHERE u.id = :u
    """), {"u": thread_row["user_id"]}).mappings().first()
    name = ((who["nm"] or "").strip() if who else "") or (who["email"] if who else "Someone")

    variables = {
        "user_name": name,
        "subject": thread_row["subject"] or "(no subject)",
        "body_html": body_to_html(body, color="#374151", size=15),
        # Lands on the User Messages sub-tab with this conversation open.
        "thread_url": f"{base}/app/admin.html#usermsg-{thread_id}",
    }
    tpl = db.execute(text("SELECT subject, body FROM email_templates "
                          "WHERE template_key = 'admin_user_reply_notice' LIMIT 1")).mappings().first()
    if not tpl:
        from backend.email_templates import TEMPLATES as _T
        tpl = _T.get("admin_user_reply_notice")
    if not tpl:
        return False

    def _render(src):
        out = src or ""
        for k, v in variables.items():
            out = out.replace("{{%s}}" % k, str(v or ""))
        return out

    conn = get_db_connection()
    try:
        smtp = get_smtp_settings(conn.cursor())
    finally:
        conn.close()
    ok = bool(send_email(smtp, to, _render(tpl["subject"]), _render(tpl["body"])))
    logger.info("[USER MSG] admin notice thread=%s to=%s ok=%s", thread_id, to, ok)
    return ok


@router.get("/m/{token}", response_class=HTMLResponse)
def reply_page(token: str, db=Depends(get_db)):
    try:
        thread_id = read_reply_token(token)
    except Exception:
        return HTMLResponse(_page("Link expired",
            '<h1 style="font-size:20px;margin:0 0 10px;">This link has expired</h1>'
            '<p style="font-size:14px;color:#9ca3af;line-height:1.6;margin:0;">'
            'Sign in and send us a message from your account instead.</p>'), status_code=400)
    t = _thread_or_none(db, thread_id)
    if not t:
        raise HTTPException(404, "Not found")
    hi = f"Hi {_html.escape(t['first_name'])}," if t["first_name"] else "Hi,"
    return HTMLResponse(_page("Reply", f"""
      <h1 style="font-size:20px;margin:0 0 6px;">{hi}</h1>
      <p style="font-size:14px;color:#9ca3af;line-height:1.6;margin:0 0 4px;">
        Re: {_html.escape(t["subject"] or "")}</p>
      <p style="font-size:14px;color:#9ca3af;line-height:1.6;margin:0 0 20px;">
        Write back below and it goes straight to us.</p>
      <form method="post" action="/m/{_html.escape(token)}">
        <textarea name="body" rows="6" maxlength="{MAX_BODY}" required
          placeholder="Your reply…"
          style="width:100%;box-sizing:border-box;background:#0f1419;color:#e5e7eb;
                 border:1px solid rgba(255,255,255,0.14);border-radius:8px;padding:11px;
                 font-size:14px;font-family:inherit;resize:vertical;"></textarea>
        <button type="submit" style="margin-top:12px;background:#8b5cf6;color:#fff;
          border:0;border-radius:8px;padding:12px 24px;font-size:15px;font-weight:600;
          cursor:pointer;">Send reply</button>
      </form>
      {_thread_html(db, thread_id)}"""))


@router.post("/m/{token}", response_class=HTMLResponse)
async def reply_submit(token: str, request: Request, db=Depends(get_db)):
    """POST, never GET: mail clients and link scanners fetch every URL in a
    message before a person sees it, so a GET that wrote a reply would file
    empty ones nobody sent. routes/waitlist.py made the same call."""
    try:
        thread_id = read_reply_token(token)
    except Exception:
        raise HTTPException(400, "This link is no longer valid.")
    t = _thread_or_none(db, thread_id)
    if not t:
        raise HTTPException(404, "That conversation no longer exists.")
    form = await request.form()
    body = (form.get("body") or "").strip()[:MAX_BODY]
    if not body:
        return HTMLResponse(_page("Nothing sent",
            '<h1 style="font-size:20px;margin:0 0 10px;">Nothing to send</h1>'
            '<p style="font-size:14px;color:#9ca3af;margin:0;">Write something and try again.</p>'))

    db.execute(text("""
        INSERT INTO user_messages
            (user_id, thread_id, kind, sender_name, body, emailed, read_by_admin)
        VALUES (:u, :t, 'user', :n, :b, 0, 0)
    """), {"u": t["user_id"], "t": thread_id,
           "n": t["first_name"] or "Them", "b": body})
    db.execute(text("UPDATE user_message_threads SET last_message_at = CURRENT_TIMESTAMP "
                    "WHERE id = :t"), {"t": thread_id})
    db.commit()
    logger.info(f"[USER MSG] reply on thread={thread_id} ({len(body)} chars)")
    try:
        _notify_admin_of_reply(db, thread_id, t, body)
    except Exception:
        # The reply is already saved and the page is about to say so. A mail
        # failure must not turn a successful reply into an error page.
        logger.exception("[USER MSG] admin notification failed thread=%s", thread_id)
    return HTMLResponse(_page("Sent",
        '<h1 style="font-size:20px;margin:0;">Thanks — got it</h1>'))
