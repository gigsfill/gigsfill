// Auto-extracted from index.html inline scripts
// Generated for CSP compliance (Phase 5)

// ── Part 10p: Artist-invitation token banner on login ───────────────────────
// When the page is loaded as /app/index.html?invite=<token>, fetch the
// invitation details and show a banner above the login form. Pre-fills the
// email field so the user just enters their password. After login the
// pending-invite popup (loaded from user-dropdown.js on the next page) takes
// over and shows the "Request Preferred Status at:" prompt.
(function _loginInviteBanner() {
  try {
    const params = new URLSearchParams(window.location.search);
    const token = params.get('invite');
    if (!token) return;
    fetch('/api/artist-invitations/by-token/' + encodeURIComponent(token), { credentials: 'include' })
      .then(r => r.ok ? r.json() : null)
      .then(inv => {
        if (!inv) return;
        const emailEl = document.getElementById('email');
        if (emailEl && inv.invited_email) emailEl.value = inv.invited_email;
        const inviter = inv.inviter_name || 'A venue';
        const venueNames = (inv.venues || []).map(v => v.venue_name).filter(Boolean);
        const venuesPhrase = venueNames.length === 0 ? 'their venue'
          : venueNames.length === 1 ? venueNames[0]
          : venueNames.length === 2 ? (venueNames[0] + ' and ' + venueNames[1])
          : (venueNames.slice(0, -1).join(', ') + ', and ' + venueNames[venueNames.length - 1]);
        const escHtml = s => String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
        const banner = document.createElement('div');
        banner.id = '_inviteLoginBanner';
        banner.style.cssText = 'background:rgba(6,182,212,0.10);border:1px solid rgba(6,182,212,0.35);border-radius:6px;padding:12px 14px;margin:0 auto 14px;max-width:420px;font-size:13px;color:#a5f3fc;line-height:1.5;text-align:center;';
        banner.innerHTML = '🎶 <strong>' + escHtml(inviter) + '</strong> from <strong>' + escHtml(venuesPhrase) + '</strong> invited you. Log in to accept.';
        function _insertBanner() {
          // Insert just above the email input
          if (emailEl && emailEl.parentNode && emailEl.parentNode.parentNode) {
            emailEl.parentNode.parentNode.insertBefore(banner, emailEl.parentNode);
          }
        }
        if (document.readyState === 'loading') {
          document.addEventListener('DOMContentLoaded', _insertBanner);
        } else {
          _insertBanner();
        }
      })
      .catch(() => {});
  } catch (e) { /* non-fatal */ }
})();

async function login() {
  const emailInput = document.getElementById('email');
  const passwordInput = document.getElementById('password');

  if (!emailInput.value || !passwordInput.value) {
    showError('Please enter both email and password');
    return;
  }

  // Audit fix (May 2026 part 5): disable the Sign In button + show "Signing
  // in…" so rapid double-clicks don't fire two POSTs (the second can race
  // with the first, hit brute-force lockout, or land on the wrong destination
  // after the is_admin recheck).
  const _btn = document.querySelector('button[onclick="login()"]')
            || document.querySelector('button[type="submit"]')
            || document.querySelector('#loginBtn');
  const _origLabel = _btn ? _btn.textContent : null;
  if (_btn) { _btn.disabled = true; _btn.textContent = 'Signing in…'; }
  function _restoreLoginBtn() {
    if (_btn) { _btn.disabled = false; _btn.textContent = _origLabel || 'Sign In'; }
  }

  try {
    const res = await fetch("/api/login", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: emailInput.value,
        password: passwordInput.value
      })
    });

    if (!res.ok) {
      showError('Invalid login credentials');
      _restoreLoginBtn();
      return;
    }

    // 2026-09-16: If the account exists but email hasn't been verified,
    // stop the login flow here and show a modal with a Resend link
    // instead of letting them silently land on user-profile.html (which
    // is verify-exempt and has no verification banner).
    let _loginBody = {};
    try { _loginBody = await res.clone().json(); } catch (_) {}
    if (_loginBody && _loginBody.email_verified === false) {
      _restoreLoginBtn();
      _showVerifyRequiredModal(_loginBody.email || emailInput.value);
      return;
    }

    // Redirect back to original page if we were sent here from a protected link.
    // Audit fix (May 2026): validate the redirect target. Previously any
    // ?redirect=https://evil.com would be honored as window.location.href —
    // open redirect → phishing vector. Only allow same-origin app paths
    // starting with `/app/`.
    const params = new URLSearchParams(window.location.search);
    const rawRedirect = params.get('redirect');
    function _safeRedirect(raw) {
      if (!raw) return null;
      let decoded;
      try { decoded = decodeURIComponent(raw); } catch (_) { return null; }
      // Reject anything that could route off-origin: schemes, protocol-relative,
      // backslash tricks, etc. Only accept app paths.
      if (!decoded.startsWith('/app/')) return null;
      if (decoded.includes('//') || decoded.includes('\\')) return null;
      // Audit fix (Jun 2026): defense-in-depth — normalize path via URL()
      // and re-check the prefix. Catches `/app/../admin.html` style
      // traversal that startsWith allowed (browser resolves it to
      // `/admin.html` which leaves the /app/ namespace).
      try {
        const normalized = new URL(decoded, window.location.origin).pathname;
        if (!normalized.startsWith('/app/')) return null;
      } catch (_) { return null; }
      return decoded;
    }
    let destination = _safeRedirect(rawRedirect) || '/app/user-profile.html';

    // If the redirect target is an admin page, verify the user is actually an admin
    // before following it — prevents non-admin users from being dumped on admin.html
    if (destination.includes('admin.html')) {
      try {
        const meRes = await fetch('/api/me', { credentials: 'include' });
        const me = meRes.ok ? await meRes.json() : {};
        // Audit fix (May 2026): `if (!me.is_admin)` was a latent bug — the
        // API used to return the literal TEXT string `'false'` for non-admins,
        // and `!'false'` is `false` (truthy string), so the gate failed open.
        // Migration normalized to bool, but keep this defensive across all
        // historical forms (true / 'true' / 1 / '1' all admit; everything
        // else — including 'false', 0, null, undefined — denies).
        const isAdmin = me.is_admin === true || me.is_admin === 'true'
                     || me.is_admin === 1 || me.is_admin === '1';
        if (!isAdmin) {
          destination = '/app/user-profile.html';
        }
      } catch(e) {
        destination = '/app/user-profile.html';
      }
    }

    window.location.href = destination;
  } catch (error) {
    console.error('Login error:', error);
    showError('An error occurred during login');
    _restoreLoginBtn();
  }
}

function _escapeHtmlForModal(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function _showVerifyRequiredModal(email) {
  const safeEmail = _escapeHtmlForModal(email);
  const bodyHtml = `
    <p style="margin:0 0 10px 0;">You need to verify your email before continuing.</p>
    <p style="margin:0 0 10px 0;">We sent a verification link to <strong>${safeEmail}</strong>. Click the link in that email to activate your account. Check your spam folder if you don't see it.</p>
    <button id="loginResendBtn" onclick="loginResendVerification()"
      style="margin-top:8px;padding:10px 16px;background:#0066cc;color:#fff;border:none;border-radius:6px;cursor:pointer;font-weight:600;">
      Resend Verification Email
    </button>
    <div id="loginResendMsg" style="margin-top:8px;font-size:14px;"></div>
  `;
  showModalHTML('Please verify your email', bodyHtml, [
    { text: 'Close', onClick: null },
    { text: 'Go to Verification Page', primary: true, onClick: () => {
        window.location.href = '/app/verify-email.html';
      }
    }
  ]);
}

async function loginResendVerification() {
  const btn = document.getElementById('loginResendBtn');
  const msg = document.getElementById('loginResendMsg');
  if (!btn || !msg) return;
  btn.disabled = true;
  const _origLabel = btn.textContent;
  btn.textContent = 'Sending...';
  msg.textContent = '';
  msg.style.color = '';
  try {
    const res = await fetch('/api/resend-verification-email', {
      method: 'POST',
      credentials: 'include'
    });
    if (!res.ok) throw new Error(await window.gfErrText?.(res, 'Failed to send. Please try again.') || 'Failed to send. Please try again.');
    msg.textContent = '✓ Sent! Check your inbox (and spam folder).';
    msg.style.color = '#0a7a2f';
    btn.textContent = 'Email Sent';
    setTimeout(() => {
      btn.disabled = false;
      btn.textContent = _origLabel;
      msg.textContent = '';
    }, 30000);
  } catch (e) {
    // The server says WHY (already verified, rate-limited, no such address).
    // Printing 'failed' at somebody trying to get back into their own account
    // is the one place a generic refusal costs the most.
    msg.textContent = (e && e.message) || 'Failed to send. Please try again.';
    msg.style.color = '#b00020';
    btn.disabled = false;
    btn.textContent = _origLabel;
  }
}

function showForgotPasswordModal() {
  const modalHTML = `
    <div class="field">
      <label>Email Address</label>
      <input type="email" id="resetEmail" placeholder="you@email.com">
    </div>
  `;
  
  // Uses static template HTML (no user input) → opt in via showModalHTML
  // now that plain showModal() escapes by default (Jul 2026 audit F-M6).
  showModalHTML('Reset Password', modalHTML, [
    { text: 'Cancel', onClick: null },
    { text: 'Send Reset Link', primary: true, onClick: sendPasswordReset }
  ]);
  
  setTimeout(() => {
    const resetEmailInput = document.getElementById('resetEmail');
    if (resetEmailInput) {
      resetEmailInput.focus();
      resetEmailInput.addEventListener('keypress', function(e) {
        if (e.key === 'Enter') {
          sendPasswordReset();
        }
      });
    }
  }, 100);
}

// A modal opened from inside a footer handler is closed by the handler's
// own caller. `modals.js` wires every footer button as
// `onClick(); closeModal();`, so this dialog is already closing the moment
// it is pressed, and anything this function opens BEFORE its first `await`
// is opened inside that same call stack -- `_renderModal` removes the
// dialog and appends the alert, then the caller's `closeModal()` finds the
// alert, because it is now the dynamic modal, and closes that instead. The
// empty-email warning flashed and vanished, which is the dead-button
// failure this tree has shipped twice (see the gf-modals rule in
// CLAUDE.md). `_afterClose` defers by one tick so the alert is built after
// that `closeModal()` has run; the caller's 200ms removal timer holds the
// element it captured, which is the old dialog, so the new one survives.
function _afterClose(fn) { setTimeout(fn, 0); }

async function sendPasswordReset() {
  const email = (document.getElementById('resetEmail')?.value || '').trim();

  // No inline error row exists in this dialog -- and it could not be shown
  // if it did, the dialog being on its way out -- so the alert is the only
  // way to say this.
  if (!email) {
    _afterClose(() => showError('Please enter your email address'));
    return;
  }

  // No "Sending..." state: the dialog is already gone by the time this
  // runs, so there is no button left to disable. The code that tried was
  // reaching for `#modalOverlay`, an id this page does not have -- the
  // dynamic modal is `.modal-overlay[data-legacy-modal]` -- so it had never
  // done anything either way. Deleted rather than repointed, because a
  // re-aimed lookup would still have nothing to disable and would read as
  // the thing providing feedback.
  try {
    await fetch('/api/forgot-password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email })
    });

    // Past the first `await`, so the caller's `closeModal()` has long since
    // run and this alert is safe to open directly.
    closeModal();
    showSuccess('If an account exists with that email, a password reset link has been sent.');
  } catch (error) {
    console.error('Reset error:', error);
    closeModal();
    showError('An error occurred. Please try again.');
  }
}

async function findMusic() {
  const city = document.getElementById('searchCity').value.trim();
  if (!city) {
    showError('Please enter a city name');
    return;
  }
  // If already blocked by overlay, don't proceed
  if (typeof isCityBlocked === 'function' && isCityBlocked()) return;
  // Validate city before navigating
  try {
    const r = await fetch('/api/validate-city?city=' + encodeURIComponent(city) + '&_t=' + Date.now());
    const d = await r.json();
    if (!d.valid) {
      showCityError(document.getElementById('searchCity'), true);
      return;
    }
  } catch(e) {}
  // Send visitors to the clean vanity URL when possible:
  //   "Thousand Oaks" → gigsfill.com/thousandoaks
  // The resolver serves public-gigs.html with the city pre-filtered and
  // gracefully falls back if the slug doesn't match anything.
  const slug = city.toLowerCase().replace(/[^a-z0-9]+/g, '');
  if (slug && slug.length >= 2 && slug.length <= 60) {
    window.location.href = `/${slug}`;
  } else {
    window.location.href = `/app/public-gigs.html?city=${encodeURIComponent(city)}`;
  }
}

// Init shared city autocomplete + validation
initCityAutocomplete({ inputId: 'searchCity' });

// Pre-fill the city field based on the visitor's IP (best-effort,
// silently no-ops on failure, DNT/GPC opt-out, or if the user already
// typed something). Also surfaces a small "We guessed your city" note so
// the autofill isn't a silent surprise — privacy good citizenship and
// also reduces "wait, why is Phoenix in the box?" confusion.
(function autoSuggestCity() {
  const input = document.getElementById('searchCity');
  if (!input || input.value.trim()) return;
  fetch('/api/geo/suggest-city', { credentials: 'omit' })
    .then(r => r.ok ? r.json() : null)
    .then(data => {
      if (!data || !data.ok || !data.city) return;
      if (input.value.trim()) return;  // user typed during the round-trip
      input.value = data.city;

      // Add a small hint under the field. Clicking "(change)" clears it.
      const wrap = input.parentElement;
      if (!wrap || wrap.querySelector('.gf-city-guess-note')) return;
      const note = document.createElement('div');
      note.className = 'gf-city-guess-note';
      note.style.cssText =
        'font-size: 0.72rem; color: var(--text-gray);' +
        ' margin-top: 4px; line-height: 1.4;';
      note.innerHTML =
        'We guessed your city from your current location - ' +
        '<a href="#" class="gf-city-guess-change"' +
        ' style="color: var(--cyan); text-decoration: none;' +
        ' border-bottom: 1px dashed rgba(6,182,212,0.55);">change</a>' +
        ' · <a href="/app/legal.html#gf-privacy-section-marker"' +
        ' style="color: var(--text-gray); text-decoration: underline;">privacy</a>';
      wrap.appendChild(note);
      // "change" link clears the field and removes the note.
      note.querySelector('.gf-city-guess-change').addEventListener('click', (e) => {
        e.preventDefault();
        input.value = '';
        input.focus();
        note.remove();
      });
      // First real keystroke also removes the note (they're taking over).
      input.addEventListener('input', function once() {
        note.remove();
        input.removeEventListener('input', once);
      });
    })
    .catch(() => { /* ignore */ });
})();

// Enter on city input triggers search (only if autocomplete dropdown not open)
document.getElementById('searchCity').addEventListener('keypress', function(e) {
  if (e.key === 'Enter') {
    // The shared module handles Enter when dropdown is open (picks item)
    // Only findMusic if no dropdown interaction happened
    setTimeout(function() { findMusic(); }, 100);
  }
});

document.getElementById('email').addEventListener('keypress', function (e) {
  if (e.key === 'Enter') login();
});

document.getElementById('password').addEventListener('keypress', function (e) {
  if (e.key === 'Enter') login();
});