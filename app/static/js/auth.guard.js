// Report being thrown off a page BEFORE navigating away.
//
// Why this exists: `app-activity.js` fires on script execution, this guard
// decides after an async /api/me. So opening a bookmarked or emailed app URL
// with no valid session records `app_page_view {"page":"user-profile"}` and
// only THEN redirects — a trail that reads "Opened their profile" for
// somebody who never got in and may not even have an account. Seen on
// 2026-10-29 with a visitor from Rochester, NY, and in Oct 2026 with Katluna
// on the verify-email wall. The bounce is the interesting event, and it was
// the one event going unrecorded.
//
// sendBeacon, not fetch: the redirect is on the very next line and a normal
// request would be cancelled mid-flight. Fire-and-forget, fully wrapped, and
// never allowed to delay or block the redirect.
function __gfAuthBounce(to, why) {
  try {
    var sess = null;
    try { sess = localStorage.getItem("gf_session_id") || null; } catch (_) {}
    var body = JSON.stringify({
      event_type: "auth_bounce",
      session_id: sess,
      event_data: {
        to: to,
        why: why,
        from: window.location.pathname.replace(/^.*\//, "") || "/"
      }
    });
    if (navigator.sendBeacon) {
      navigator.sendBeacon("/api/analytics/track",
        new Blob([body], { type: "application/json" }));
    }
  } catch (_) { /* tracking must never stop the redirect */ }
}

(async function authGuard() {
  // Pages an unverified user can still reach. 2026-09-16: user-profile.html
  // was removed from this list — unverified users must not get past the
  // verify wall. The verify-email page itself now has an inline "change
  // email address" form so signup-typo recoveries don't need the profile.
  const VERIFY_EXEMPT = [
    '/app/verify-email.html',
  ];

  const currentPath = window.location.pathname;
  const isExempt = VERIFY_EXEMPT.some(p => currentPath.endsWith(p.replace('/app/', '')));

  // UX fix (Jun 2026): show a small "checking session…" overlay if /api/me
  // hasn't resolved within 600ms. Without this, slow networks gave users
  // up to 12s of blank-white page (the pre-paint script sets
  // visibility:hidden on <html>, which would normally hide our overlay
  // too — we use visibility:visible !important to break out of that).
  let _guard_overlay = null;
  const _guard_overlay_timer = setTimeout(() => {
    try {
      if (!document.body) return;
      const o = document.createElement('div');
      o.id = '__gf_auth_loading__';
      o.setAttribute('style', [
        'position:fixed', 'inset:0',
        'background:#0a0a14',
        'display:flex', 'flex-direction:column', 'align-items:center', 'justify-content:center',
        'gap:14px',
        'z-index:2147483647',
        'visibility:visible !important',
        'opacity:1',
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif",
        'color:rgba(255,255,255,0.65)',
        'font-size:0.85rem', 'letter-spacing:0.04em',
      ].join(';'));
      o.innerHTML = `
        <div style="width:36px;height:36px;border-radius:50%;
                    border:3px solid rgba(124,107,255,0.18);
                    border-top-color:#a855f7;
                    animation:__gf_auth_spin__ .9s linear infinite;"></div>
        <div>Checking session&hellip;</div>
        <style>@keyframes __gf_auth_spin__ { to { transform: rotate(360deg); } }</style>
      `;
      document.body.appendChild(o);
      _guard_overlay = o;
    } catch (_) {}
  }, 600);
  function _hideOverlay() {
    clearTimeout(_guard_overlay_timer);
    if (_guard_overlay) { try { _guard_overlay.remove(); } catch (_) {} _guard_overlay = null; }
  }

  // Audit fix (May 2026 part 7): timeout fallback. The protected-page inline
  // pre-paint hide sets visibility:hidden synchronously; this script flips it
  // back on success / navigates away on failure. If the fetch hangs (offline,
  // slow network, broken backend), the page stays invisible forever with no
  // spinner or error. After 12s, treat that as a network failure and route
  // the user to the login page so they're not staring at a white screen.
  const _guard_timeout = setTimeout(() => {
    _hideOverlay();
    try {
      document.documentElement.style.visibility = 'visible';
    } catch (_) {}
    // Pass pathname+search+hash (NOT full URL with origin) so the
    // login page's _safeRedirect — which requires the decoded value
    // to start with /app/ — accepts it. Previously we encoded
    // window.location.href which decodes to "https://gigsfill.com/…"
    // and got rejected, so post-login the user landed on the default
    // profile page no matter what URL they clicked.
    const _ret = encodeURIComponent(window.location.pathname + window.location.search + window.location.hash);
    __gfAuthBounce("login", "timeout");
    window.location.href = `/app/index.html?redirect=${_ret}`;
  }, 12000);

  // Why this bounce happened, set by whichever arm actually failed.
  //
  // Every arm below still redirects -- behavior is unchanged, and must be:
  // the pre-paint script hides <html>, so a failure that does NOT navigate
  // leaves a blank screen. Only the REPORTED reason changes.
  //
  // It changes because the reason was a guess. Every failure here reported
  // `no_session`, which the admin trail prints as "not signed in" -- so a
  // 502 while the API restarts, or a phone losing signal mid-navigation,
  // was recorded as somebody who was not logged in. Reading those rows on
  // 2026-12-13 raised "can people get back into their accounts?" about a
  // population that was mostly bots and mostly signed straight back in.
  //
  // The `timeout` count being zero was the same artifact, not good news:
  // `_ctrl.abort()` fires at 10s and `_guard_timeout` at 12s, so the abort
  // ALWAYS wins and its rejection was labelled `no_session`. A real hung
  // request could not be reported as one.
  let _why = null;

  try {
    const _ctrl = ('AbortController' in window) ? new AbortController() : null;
    if (_ctrl) setTimeout(() => { try { _ctrl.abort(); } catch (_) {} }, 10000);
    let res;
    try {
      res = await fetch("/api/me", {
        credentials: "include",
        signal: _ctrl ? _ctrl.signal : undefined
      });
    } catch (netErr) {
      // Never reached the server, so nothing was learned about the session.
      _why = (netErr && netErr.name === 'AbortError') ? 'timeout' : 'network';
      throw netErr;
    }
    clearTimeout(_guard_timeout);

    if (!res.ok) {
      // 401/403 is the only status that means "not signed in". Anything
      // else is the server failing, and the session may be perfectly good.
      _why = (res.status === 401 || res.status === 403)
        ? 'no_session' : ('server_' + res.status);
      throw new Error("Not authenticated");
    }

    let user;
    try {
      user = await res.json();
    } catch (bodyErr) {
      _why = 'bad_payload';
      throw bodyErr;
    }

    if (!user || !user.id) {
      _why = 'bad_payload';
      throw new Error("Invalid user");
    }

    // ── Email verification gate ──────────────────────────────────────────
    // If the user has not verified their email and this page is not exempt,
    // block access and redirect to the verify-email wall page.
    // Admins are always exempt so they can never be locked out.
    // Audit fix (May 2026): handle every form `is_admin` has had — true,
    // 'true', 1, '1'. The May 8 column migration normalized stored values to
    // 0/1 but raw API responses can still return either form depending on
    // SQLite affinity. Tighter than the previous two-form check.
    const isAdmin = user.is_admin === true || user.is_admin === 'true'
                 || user.is_admin === 1 || user.is_admin === '1';
    if (!user.email_verified && !isExempt && !isAdmin) {
      __gfAuthBounce("verify_email", "unverified");
      window.location.href = '/app/verify-email.html';
      return;
    }

    // ✅ AUTH + VERIFICATION OK — SHOW PAGE
    _hideOverlay();
    document.documentElement.style.visibility = "visible";
  } catch (err) {
    clearTimeout(_guard_timeout);
    _hideOverlay();
    console.warn("Auth failed — redirecting", err);

    // The two `document.cookie` deletions that used to sit here were both
    // inert and are gone rather than left looking load-bearing.
    // `session_token` is set `httponly=True` (routes/auth.py), so script
    // cannot read or clear it; and nothing in the tree has ever SET a
    // `user_id` cookie -- only `clear_session_cookie` names it, for a
    // browser that might still hold a pre-2026 one. That is the good news
    // in this file: a network blip or a restart cannot destroy a valid
    // session, which is why the people in these rows are almost all signed
    // in again a minute later.

    // Preserve current URL so login can redirect back. pathname+search+hash
    // only (same reason as the timeout path above): _safeRedirect on the
    // login page requires the decoded value to start with /app/.
    const returnUrl = encodeURIComponent(window.location.pathname + window.location.search + window.location.hash);
    __gfAuthBounce("login", _why || 'no_session');
    window.location.href = `/app/index.html?redirect=${returnUrl}`;
  }
})();
  

async function logout() {
  // `/api/logout` is what actually ends the session: `clear_session_cookie`
  // expires `session_token` AND the legacy `user_id`, server-side. The two
  // `document.cookie` deletions that used to follow could not have helped
  // if it failed -- `session_token` is httpOnly, and nothing in this tree
  // has ever SET a `user_id` cookie -- so they were inert while reading as
  // the thing logging you out.
  await fetch("/api/logout", { method: "POST" });
  window.location.href = "/app/index.html";
}
