/**
 * Email Verification Banner
 * Shows a dismissible top banner if the logged-in user has not verified their email.
 * Only included on user-profile.html (the one page exempt from the hard auth gate).
 * Auto-dismisses when the user returns to the tab after verifying.
 */
(function() {
  'use strict';

  const STORAGE_KEY = 'gf_verify_dismissed';
  let _pollTimer = null;
  // The page's own paddingTop before this banner pushed it down. Captured
  // once, so a re-sync sets the padding rather than adding to it.
  let _basePadTop = 0;

  function _syncBannerPad() {
    const banner = document.getElementById('_emailVerifyBanner');
    if (!banner) return;
    document.body.style.paddingTop = (_basePadTop + banner.offsetHeight) + 'px';
  }

  /** Show a refusal from the server, on its OWN line.
   *
   * Not the button label: that is one short phrase wide, and the reason
   * that matters here -- `/api/resend-verification-email` is rate limited
   * at 3/hour -- is a sentence. And not in place of the line above it
   * either, which names the address being checked: "is that even my
   * address?" is often the real problem, so the reason is an EXTRA line
   * rather than a replacement. The banner is `position: fixed`, so a new
   * line means re-syncing the padding it pushed the page down by. */
  function _setBannerNote(text) {
    const row = document.getElementById('_verifyBannerErr');
    if (!row) return;
    row.textContent = String(text || '');
    row.style.display = text ? 'block' : 'none';
    _syncBannerPad();
  }

  async function checkVerification() {
    // Don't re-show if user already dismissed this session
    const dismissed = sessionStorage.getItem(STORAGE_KEY);
    if (dismissed) return;

    try {
      const res = await fetch('/api/me', { credentials: 'include' });
      if (!res.ok) return;
      const me = await res.json();
      if (!me || !me.id) return;

      if (me.email_verified) {
        // Already verified — remove banner if it's there and stop polling
        removeBanner();
        stopPolling();
        return;
      }

      showBanner(me.email);
    } catch (_) {}
  }

  function removeBanner() {
    const banner = document.getElementById('_emailVerifyBanner');
    if (!banner) return;
    banner.remove();
    // Restore the base rather than subtracting the measured height: the
    // banner's height can change while it is up (a refusal is a sentence),
    // so "current minus what it is now" no longer lands back where it began.
    document.body.style.paddingTop = _basePadTop + 'px';
  }

  function startPolling() {
    // Poll every 5s while tab is visible so banner disappears the moment
    // the user verifies in another tab/window without needing a full reload
    if (_pollTimer) return;
    _pollTimer = setInterval(() => {
      if (document.visibilityState !== 'hidden') checkVerification();
    }, 5000);
  }

  function stopPolling() {
    if (_pollTimer) { clearInterval(_pollTimer); _pollTimer = null; }
  }

  function showBanner(email) {
    if (document.getElementById('_emailVerifyBanner')) return;

    const banner = document.createElement('div');
    banner.id = '_emailVerifyBanner';
    banner.style.cssText = [
      'position:fixed', 'top:0', 'left:0', 'right:0', 'z-index:99999',
      'background:linear-gradient(90deg,#92400e,#78350f)',
      'border-bottom:1px solid rgba(245,158,11,0.5)',
      'padding:10px 20px',
      'display:flex', 'align-items:center', 'justify-content:space-between',
      'gap:12px', 'flex-wrap:wrap',
      'box-shadow:0 2px 8px rgba(0,0,0,0.3)',
    ].join(';');

    banner.innerHTML = `
      <span style="color:#fde68a;font-size:0.85rem;line-height:1.4;">
        ✉️ <strong>Please verify your email</strong> — check your inbox at
        <strong>${escBanner(email)}</strong> for a verification link.
      </span>
      <div style="display:flex;gap:10px;flex-shrink:0;">
        <button id="_resendVerifyBtn" style="padding:5px 14px;background:rgba(245,158,11,0.25);border:1px solid rgba(245,158,11,0.5);border-radius:6px;color:#fde68a;font-size:0.8rem;cursor:pointer;white-space:nowrap;">
          Resend Email
        </button>
        <button id="_dismissVerifyBtn" style="padding:5px 10px;background:transparent;border:1px solid rgba(245,158,11,0.3);border-radius:6px;color:#d97706;font-size:0.8rem;cursor:pointer;">
          ✕
        </button>
      </div>
      <div id="_verifyBannerErr" role="status" style="display:none;flex-basis:100%;color:#fecaca;font-size:0.82rem;line-height:1.4;"></div>`;

    document.body.prepend(banner);

    // Push page content down so banner doesn't overlap header.
    // The base is captured ONCE: the banner is `position: fixed`, so if its
    // text grows (a refusal is a sentence, the original line is two) the
    // padding has to be recomputed from the base rather than added to.
    _basePadTop = parseInt(document.body.style.paddingTop) || 0;
    _syncBannerPad();

    document.getElementById('_dismissVerifyBtn').addEventListener('click', () => {
      sessionStorage.setItem(STORAGE_KEY, '1');
      stopPolling();
      removeBanner();
    });

    document.getElementById('_resendVerifyBtn').addEventListener('click', async () => {
      const btn = document.getElementById('_resendVerifyBtn');
      if (!btn) return;
      btn.disabled = true;
      btn.textContent = 'Sending...';
      try {
        const r = await fetch('/api/resend-verification-email', {
          method: 'POST', credentials: 'include'
        });
        // The REASON goes in the NOTE, not the button label: the label is
        // one short phrase wide and the reason that matters here is a
        // sentence -- `/api/resend-verification-email` is rate limited at
        // 3/hour while this button re-enables after 10 seconds, so
        // "Failed — try again" actively invited the one thing that cannot
        // work, at somebody locked out of their own account.
        if (!r.ok) {
          throw new Error(
            await window.gfErrText?.(r, 'Could not send the email just now.')
            || 'Could not send the email just now.');
        }
        btn.textContent = 'Sent! Check your inbox';
        btn.style.color = '#6ee7b7';
      } catch (e) {
        btn.textContent = 'Resend Email';
        _setBannerNote((e && e.message)
          || 'Could not send the email just now.');
      }
      setTimeout(() => {
        if (document.getElementById('_resendVerifyBtn')) {
          btn.disabled = false;
          btn.textContent = 'Resend Email';
        }
      }, 10000);
    });

    // Start polling now that the banner is visible
    startPolling();

    // Also re-check immediately when the user returns to this tab
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') checkVerification();
    });
  }

  function escBanner(str) {
    return String(str)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  // Run after DOM is ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', checkVerification);
  } else {
    checkVerification();
  }
})();
