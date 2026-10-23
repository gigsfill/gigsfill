#!/opt/gigsfill/venv/bin/python
"""Attack digest — one email when something is genuinely abnormal, never per ban.

WHY A DIGEST. Measured on this host 2026-10-13: 396 fail2ban bans in 24h,
hourly median 15, p90 26, max 28. That is ordinary internet background noise.
One mail per ban would be ~360 emails a day, which trains you to ignore all of
them — so the alert that matters arrives in a folder you no longer read.

THRESHOLDS are set from that measurement, not from taste:
  bans/hour        > 60    (>2x the observed maximum of 28)
  nginx peak req/m > 1000  (normal peak measured at 230/min)
Either one alone fires the digest.

COOLDOWN. A sustained attack must not become a sustained mailbox. After one
digest, no further mail for COOLDOWN_HOURS; the next digest says how long it
has been going on instead.

TRANSPORT. DigitalOcean blocks outbound SMTP from this droplet, so anything
using sendmail or fail2ban's own mail actions fails silently. This goes out
over the same Zoho HTTPS API the application uses.

READABILITY. fail2ban's database is 600 root:root and nginx's log is
640 www-data:adm, so this must run as root — run with --selftest to prove it
can actually read both rather than reporting zero forever.

    gigsfill-attack-digest.py              # hourly, from cron
    gigsfill-attack-digest.py --selftest   # prove it can read its sources
    gigsfill-attack-digest.py --force      # send now regardless, to test delivery
"""
import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, "/opt/gigsfill")

F2B_DB = "/var/lib/fail2ban/fail2ban.sqlite3"
NGINX_LOG = "/var/log/nginx/access.log"
STATE = "/var/lib/gigsfill-attack-digest.json"

BAN_THRESHOLD = 60       # bans in the last hour
RPM_THRESHOLD = 1000     # peak nginx requests in any single minute
COOLDOWN_HOURS = 6


def _state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save(d):
    try:
        with open(STATE, "w") as f:
            json.dump(d, f)
        os.chmod(STATE, 0o600)
    except Exception as e:
        print(f"warn: could not persist state: {e}", file=sys.stderr)


def recent_bans(hours=1):
    """(count, [(ip, jail, count)]) for the window. Raises if unreadable."""
    con = sqlite3.connect(f"file:{F2B_DB}?mode=ro", uri=True, timeout=10)
    try:
        cur = con.execute(
            "SELECT ip, jail FROM bans WHERE timeofban > strftime('%s','now',?)",
            (f"-{hours} hour",))
        rows = cur.fetchall()
    finally:
        con.close()
    per = Counter((ip, jail) for ip, jail in rows)
    top = [(ip, jail, n) for (ip, jail), n in per.most_common(10)]
    return len(rows), top


def peak_rpm():
    """Peak requests-in-one-minute, counting only what was actually SERVED.

    2026-10-23: this used to count every line in the log regardless of status,
    so a scanner that threw 1331 requests in 14 seconds and was answered with
    301s every time registered as a 1332/min peak and mailed an alert. Nothing
    was served to it and the box never noticed — load average was 0.05 and the
    site answered in 50ms throughout.

    A flood of redirects and 404s is not load, it is noise, and it is exactly
    what the new gigsfill-webscan jail now bans. What is worth waking someone
    for is real traffic: 2xx responses, where the app did work and sent bytes.

    Both numbers are returned, because the raw count is still worth SEEING in
    the email even when it is not worth alerting ON.
    """
    served, total = Counter(), Counter()
    with open(NGINX_LOG, "r", errors="replace") as f:
        for line in f:
            m = re.search(r"\[(\d{2}/\w{3}/\d{4}:\d{2}:\d{2})", line)
            if not m:
                continue
            minute = m.group(1)
            total[minute] += 1
            st = re.search(r'"\s+(\d{3})\s', line)
            if st and st.group(1).startswith("2"):
                served[minute] += 1
    when, best = (served.most_common(1)[0] if served else ("", 0))
    # The RAW peak is reported from its own busiest minute, not from the
    # served-peak minute — otherwise the one number worth seeing (the burst
    # that was ignored, and why) never appears in the email at all.
    raw_when, raw = (total.most_common(1)[0] if total else ("", 0))
    return best, when, raw, raw_when


def top_offenders():
    counts = Counter()
    with open(NGINX_LOG, "r", errors="replace") as f:
        for line in f:
            ip = line.split(" ", 1)[0]
            if ip:
                counts[ip] += 1
    return counts.most_common(5)


def ssh_failures(hours=1):
    try:
        out = subprocess.run(
            ["journalctl", "-u", "ssh", "--since", f"-{hours} hour", "--no-pager"],
            capture_output=True, text=True, timeout=30).stdout
        return out.count("Failed password") + out.count("Invalid user")
    except Exception:
        return -1


def selftest():
    ok = True
    print(f"running as uid {os.geteuid()} ({'root' if os.geteuid() == 0 else 'NOT root'})")
    for label, fn in (("fail2ban database", lambda: recent_bans(24)[0]),
                      ("nginx access log", lambda: peak_rpm()[0]),
                      ("ssh journal", lambda: ssh_failures(24))):
        try:
            v = fn()
            if v == -1:
                print(f"  FAIL  {label}: unreadable"); ok = False
            else:
                print(f"  PASS  {label}: read ok (value {v})")
        except Exception as e:
            print(f"  FAIL  {label}: {type(e).__name__}: {e}"); ok = False
    print("\n  " + ("all sources readable" if ok else
                    "SOME SOURCES UNREADABLE — this alerter would report zero forever"))
    return 0 if ok else 1


def send(subject, html):
    from backend.db import get_db_connection
    from backend.scheduler import get_smtp_settings, send_email
    from sqlalchemy import text as _t
    from backend.db import SessionLocal
    db = SessionLocal()
    try:
        to = (db.execute(_t("SELECT setting_value FROM platform_settings "
                            "WHERE setting_key='admin_alert_email'")).scalar()
              or "jcarta@gigsfill.com").strip()
    finally:
        db.close()
    conn = get_db_connection()
    try:
        smtp = get_smtp_settings(conn.cursor())
    finally:
        conn.close()
    return bool(send_email(smtp, to, subject, html)), to


def build_html(bans, top, rpm, rpm_when, offenders, sshf, ongoing_since,
               rpm_raw=None, rpm_raw_when=None):
    def row(k, v):
        return (f'<tr><td style="padding:5px 14px 5px 0;color:#6b7280;font-size:14px;">{k}</td>'
                f'<td style="padding:5px 0;color:#111827;font-size:14px;font-weight:600;">{v}</td></tr>')
    banrows = "".join(
        f'<tr><td style="padding:3px 14px 3px 0;font-family:monospace;font-size:13px;">{ip}</td>'
        f'<td style="padding:3px 14px 3px 0;font-size:13px;color:#6b7280;">{jail}</td>'
        f'<td style="padding:3px 0;font-size:13px;">{n}</td></tr>' for ip, jail, n in top)
    offrows = "".join(
        f'<tr><td style="padding:3px 14px 3px 0;font-family:monospace;font-size:13px;">{ip}</td>'
        f'<td style="padding:3px 0;font-size:13px;">{n} requests</td></tr>' for ip, n in offenders)
    ongoing = (f'<p style="margin:0 0 16px;padding:10px 12px;background:#fef3c7;'
               f'border-left:3px solid #f59e0b;font-size:14px;color:#92400e;">'
               f'Still elevated — first detected {ongoing_since}. '
               f'The next digest is suppressed for {COOLDOWN_HOURS}h.</p>') if ongoing_since else ""
    return f"""<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Helvetica,Arial,sans-serif;max-width:640px;">
<h2 style="font-size:19px;color:#111827;margin:0 0 4px;">Unusual traffic on gigsfill.com</h2>
<p style="margin:0 0 16px;color:#6b7280;font-size:14px;">{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}</p>
{ongoing}
<table style="border-collapse:collapse;margin:0 0 20px;">
{row("Bans in the last hour", f"{bans}  (normal median 15, max seen 28 — threshold {BAN_THRESHOLD})")}
{row("Peak requests/minute", f"{rpm} served at {rpm_when}  (normal peak 230 — threshold {RPM_THRESHOLD})")}
{row("Busiest minute overall", f"{rpm_raw} at {rpm_raw_when}" + (" — mostly redirects/404s, not counted: nothing was served" if rpm_raw and rpm_raw > rpm * 2 else "")) if rpm_raw and rpm_raw != rpm else ""}
{row("SSH auth failures (1h)", sshf if sshf >= 0 else "unreadable")}
</table>
<h3 style="font-size:15px;color:#111827;margin:0 0 6px;">Most-banned addresses</h3>
<table style="border-collapse:collapse;margin:0 0 20px;">{banrows or '<tr><td style="font-size:13px;color:#6b7280;">none</td></tr>'}</table>
<h3 style="font-size:15px;color:#111827;margin:0 0 6px;">Busiest addresses in the web log</h3>
<table style="border-collapse:collapse;margin:0 0 20px;">{offrows}</table>
<p style="font-size:13px;color:#6b7280;line-height:1.6;margin:0;">
fail2ban is blocking these at the firewall automatically; no action is usually needed.
Act if the site is slow or unreachable, or if one address keeps returning after its ban expires —
then block it permanently with <code>ufw insert 1 deny from &lt;ip&gt;</code>
(insert, not append, or it lands below the allow rules and never fires).</p>
</div>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--force", action="store_true", help="send regardless of thresholds")
    ap.add_argument("--dry-run", action="store_true", help="evaluate and print, send nothing")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    bans, top = recent_bans(1)
    rpm, rpm_when, rpm_raw, rpm_raw_when = peak_rpm()
    offenders = top_offenders()
    sshf = ssh_failures(1)

    triggered = bans > BAN_THRESHOLD or rpm > RPM_THRESHOLD
    st = _state()
    now = time.time()
    last = st.get("last_sent", 0)
    cooling = (now - last) < COOLDOWN_HOURS * 3600

    verdict = (f"bans={bans}/{BAN_THRESHOLD} peak_rpm={rpm}/{RPM_THRESHOLD} "
               f"triggered={triggered} cooling={cooling}")
    if args.dry_run:
        print(verdict)
        return 0

    if not (triggered or args.force):
        st["ongoing_since"] = None
        _save(st)
        return 0
    if cooling and not args.force:
        print(f"suppressed by cooldown ({verdict})")
        return 0

    ongoing_since = st.get("ongoing_since")
    html = build_html(bans, top, rpm, rpm_when, offenders, sshf, ongoing_since, rpm_raw, rpm_raw_when)
    subject = f"GigsFill: unusual traffic — {bans} bans/h, peak {rpm} req/min"
    sent, to = send(subject, html)
    print(f"{'sent to ' + to if sent else 'SEND FAILED'} ({verdict})")
    if sent:
        st["last_sent"] = now
        st.setdefault("ongoing_since",
                      datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
        _save(st)
    return 0 if sent else 1


if __name__ == "__main__":
    sys.exit(main())
