/**
 * Venue Payment Guard
 * Checks venue payment status on page load and tells the venue it is
 * suspended.
 *
 * TWO MODES, because the honest message differs by page (2026-11-18):
 *
 *   'block'  (default) — the non-dismissible wall. Correct on
 *             venue-create-gigs.html, where posting, editing, booking,
 *             approving and blasting really are refused by the server
 *             (backend/services/venue_suspension.py).
 *   'notice' — dismissible, same facts, same action button. For a page
 *             where nothing is actually gated. venue-edit.html is the
 *             case: editing the profile is DELIBERATELY still allowed
 *             while suspended, so walling it off would block something
 *             the server permits, which is worse than saying nothing.
 *
 * A page opts in with `window.VENUE_GUARD_MODE = 'notice'` before loading
 * this script.
 *
 * The action button switches to the Payments tab when the page has one and
 * NAVIGATES to it when it does not — `?tab=payments`, which both calendar
 * pages understand. (`#payments` is an inert fragment; neither page has
 * hash handling.)
 */

(function() {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get("venue_id");
  if (!venueId) return;

  const MODE = (window.VENUE_GUARD_MODE === 'notice') ? 'notice' : 'block';
  let suspensionActive = false;

  async function checkVenuePaymentStatus() {
    try {
      const res = await fetch(`/api/stripe/venue/${venueId}/payment-status`, { credentials: 'include' });
      if (!res.ok) return;
      const data = await res.json();

      // A demo venue can never have a card, and it exists to be shown to a
      // real business. `/payment-status` was taught that on 2026-10-14 --
      // "a mockup that opens on Venue Suspended is worse than no mockup" --
      // and returns `is_test` so the pages can skip this gate. The create-gig
      // gate respects it; this guard did not, and the test lives one `||`
      // away from the status it was given: `!data.has_card` fires even when
      // the status it just read says "active". So every demo venue opened on
      // "Venue Suspended -- you cannot create new gigs". 2026-11-11.
      // 2026-11-15: `card_required` extends the same escape to a FREE
      // TRIAL, which is a real venue that owes nothing yet — the owner's
      // rule, "free trial bypasses card". The server decides, so this page
      // never has to work out who gets billed; it covers `is_test` too,
      // and the older flag stays for a response cached before the deploy.
      if (data.is_test || data.card_required === false) {
        window._venuePaymentStatus = data;
        dismissSuspensionModal();
        suspensionActive = false;
        return;
      }

      if (data.payment_status === 'suspended' || !data.has_card) {
        // Check if onboarding is still incomplete — if so, let the checklist handle it
        try {
          const obRes = await fetch(`/api/onboarding/venue/${venueId}`, { credentials: 'include' });
          if (obRes.ok) {
            const obData = await obRes.json();
            if (!obData.all_complete) {
              // Onboarding checklist will guide them — skip suspension modal
              window._venuePaymentStatus = data;
              return;
            }
          }
        } catch (e) {}

        showSuspensionModal(data);
        suspensionActive = true;
      } else {
        dismissSuspensionModal();
        suspensionActive = false;
      }

      // Store status globally for other scripts to check
      window._venuePaymentStatus = data;
    } catch (e) {
      console.error('[PaymentGuard] Status check error:', e);
    }
  }

  function showSuspensionModal(data) {
    // Remove any existing modal
    const existing = document.getElementById('venueSuspensionModal');
    if (existing) existing.remove();

    const hasBookedGigs = data.booked_gigs_affected > 0;
    const bookedMsg = hasBookedGigs
      ? `<div style="background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);border-radius:8px;padding:14px;margin:16px 0;">
           <p style="color:#ef4444;margin:0;font-size:0.85rem;line-height:1.6;">
             <strong>⚠️ ${data.booked_gigs_affected} booked gig${data.booked_gigs_affected > 1 ? 's' : ''} affected.</strong>
             Artists with upcoming booked gigs have been notified that payment may not be processed.
           </p>
         </div>`
      : '';

    const reasonText = data.suspension_reason || 'No payment card on file';

    // Phase 2 migration: was a 35-line inline-styled venue-suspended
    // modal. Now uses showStyledModal — auto-toned error via the
    // "Suspended" title keyword. Non-dismissible so the user must take
    // action (go to Payments tab) rather than just dismiss the warning.
    // When they click the action button: close the modal, switch to the
    // Payments tab, then start polling for a fresh card so we can show
    // the reactivation toast when one's added.
    const bodyHtml =
      `<p>Your venue is suspended because: <strong style="color:#f87171;">${reasonText}</strong></p>` +
      `<div class="gf-bubble" style="margin-top:14px;text-align:left;">` +
        `<p style="margin:0 0 6px;color:var(--text);"><strong>While suspended:</strong></p>` +
        // 2026-11-18: this list predated any enforcement — it claimed only
        // "cannot create new gigs" when nothing on the server checked the
        // flag at all. It now matches exactly what venue_suspension.py
        // refuses, and says what stays available, because a venue that
        // thinks it cannot cancel is a venue whose artists find out at the
        // door.
        `<ul style="margin:0;padding-left:18px;line-height:1.9;">` +
          `<li>Your venue profile is <strong style="color:#f87171;">hidden</strong> from artists</li>` +
          `<li>Your gigs are <strong style="color:#f87171;">not visible</strong> in search results</li>` +
          `<li>You <strong style="color:#f87171;">cannot</strong> post or edit gigs, book artists, approve bookings or send blasts</li>` +
        `</ul>` +
      `</div>` +
      bookedMsg +
      `<div class="gf-bubble" style="margin-top:12px;text-align:left;">` +
        `<p style="margin:0;color:var(--text);line-height:1.7;">` +
          `<strong>Your booked gigs are not cancelled.</strong> Those artists ` +
          `keep their dates and are still expected to play — and you still owe ` +
          `them for any night already played. <strong>Cancelling, messaging ` +
          `and your PRO licensing records stay available</strong> to you ` +
          `throughout.` +
        `</p>` +
      `</div>` +
      `<p style="margin-top:14px;">Add a valid payment method to reactivate immediately. ` +
      `Any charge we could not collect is retried automatically, which pays the ` +
      `artists who are waiting.</p>`;

    window.showStyledModal(
      MODE === 'notice' ? '⚠️ Venue Suspended — Action Needed'
                        : '🚫 Venue Suspended',
      bodyHtml,
      [
        /* ── the one room this wall does not close ─────────────────────
           2026-12-23, the owner: *"yes let them read while suspended"*.
           The server gates none of the three `pro-licenses` endpoints --
           this wall was the only thing in the way, and it covers the whole
           page because posting, booking, approving and blasting really are
           refused. A license record is none of those: it is the venue's own
           paperwork, and a venue sorting its payment method out is exactly
           when it may need to read it.

           It closes the wall rather than weakening it. `suspensionActive`
           stays TRUE, so the gig-save gate in `venue.create-gigs.js` still
           re-opens this dialog, and a reload brings it straight back. */
        { text: '📄 PRO Licensing', style: 'ghost',
          onClick: () => {
            const settingsBtn =
              document.querySelector('.tab[onclick*="emailcenter"]');
            if (settingsBtn && typeof switchTab === 'function') {
              switchTab('emailcenter', settingsBtn);
              /* The sub-tab after the tab, and after a tick: the panel is
                 lazy and `switchEmailSubTab` is what opens it. */
              setTimeout(() => {
                if (typeof window.switchEmailSubTab !== 'function') return;
                window.switchEmailSubTab('licensing',
                  document.querySelector('.ec-subtab[onclick*="licensing"]'));
              }, 60);
              return;
            }
            /* A page with no Settings tab -- `venue-edit.html` in notice
               mode -- goes to the one that has it. `?tab=` + `&sub=` is the
               deep-link convention on this calendar; a `#hash` is inert. */
            window.location.href =
              '/app/venue-create-gigs.html?venue_id=' +
              encodeURIComponent(venueId) + '&tab=emailcenter&sub=licensing';
          }
        },
        { text: '💳 Go to Payments', style: 'danger',
          onClick: () => {
            // Switch to the Payments tab on the underlying page...
            const paymentsBtn = document.querySelector('[data-tab="payments"]') ||
                                document.querySelector('button[onclick*="payments"]');
            if (paymentsBtn) {
              paymentsBtn.click();
            } else {
              // ...or go to the page that has one. `?tab=` is the deep-link
              // convention on both calendar pages; `#payments` would be an
              // inert fragment. Nothing below this point matters once we
              // navigate, but the poll is harmless either way.
              window.location.href =
                '/app/venue-create-gigs.html?venue_id=' +
                encodeURIComponent(venueId) + '&tab=payments';
              return;
            }

            // Poll for a fresh card every 3s; show reactivation toast when
            // one appears. Auto-stops after 5 min so we don't leak intervals.
            const recheckInterval = setInterval(async () => {
              try {
                const res = await fetch(`/api/stripe/venue/${venueId}/payment-status`, { credentials: 'include' });
                if (!res.ok) return;
                const newData = await res.json();
                if (newData.payment_status === 'active' && newData.has_card) {
                  clearInterval(recheckInterval);
                  suspensionActive = false;
                  window._venuePaymentStatus = newData;
                  showReactivationSuccess();
                }
              } catch (e) {}
            }, 3000);
            setTimeout(() => clearInterval(recheckInterval), 300000);
            // modal will close automatically (no `return false`)
          }
        },
      ],
      // 'notice' pages gate nothing, so the venue must be able to close
      // this and carry on with what it IS allowed to do.
      { dismissible: MODE === 'notice' }
    );
  }

  function dismissSuspensionModal() {
    if (typeof window.closeAllModals === 'function') window.closeAllModals();
  }

  function showReactivationSuccess() {
    const toast = document.createElement('div');
    toast.style.cssText = 'position:fixed;top:20px;left:50%;transform:translateX(-50%);background:#10b981;color:white;padding:16px 32px;border-radius:10px;z-index:100001;font-weight:600;font-size:0.95rem;box-shadow:0 8px 24px rgba(16,185,129,0.4);';
    toast.textContent = '✅ Venue Reactivated! Your profile and gigs are now visible.';
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 5000);
  }

  // Also update card removal to warn about suspension
  window._originalVenueRemoveCard = window.venueRemoveCard;
  window.venueRemoveCard = function() {
    // Check how many booked gigs
    fetch(`/api/stripe/venue/${venueId}/payment-status`, { credentials: 'include' })
      .then(r => r.json())
      .then(data => {
        const bookedCount = data.booked_gigs_affected || 0;
        let warningMsg = "Removing your card will <strong style='color:#ef4444;'>suspend your venue</strong>. Your profile and gigs will be hidden from artists.";
        if (bookedCount > 0) {
          warningMsg += `<br><br><strong style="color:#ef4444;">⚠️ ${bookedCount} booked gig${bookedCount > 1 ? 's' : ''} will be affected.</strong> Artists will be notified of the payment issue.`;
        }
        warningMsg += "<br><br>Are you sure you want to remove your card?";

        // Phase 2 migration: was inline-styled confirm with raw onclick
        // attributes. Now uses showStyledModal — auto-toned error via the
        // "Remove" and "Suspend" keywords in the title.
        window.showStyledModal(
          '🚫 Remove Card & Suspend Venue?',
          warningMsg,
          [
            { text: 'Keep Card', style: 'ghost' },
            { text: 'Remove Card', style: 'danger',
              onClick: async () => {
                /* Async handler, so `gf-modals` leaves the close to it:
                   without this the "Remove Card & Suspend Venue?"
                   confirmation stayed up after the card was gone. And a
                   failure said NOTHING at all, which on this button reads
                   as "nothing happened" -- on the one action here that
                   suspends the venue. */
                if (typeof window.closeAllModals === 'function') {
                  try { window.closeAllModals(); } catch (_e) { /* none */ }
                }
                let ok = false;
                try {
                  const res = await fetch(`/api/stripe/venue/${venueId}/payment-method`, {
                    method: 'DELETE', credentials: 'include'
                  });
                  ok = res.ok;
                } catch (_e) { ok = false; }
                if (ok) {
                  if (typeof loadVenueCard === 'function') loadVenueCard();
                  setTimeout(checkVenuePaymentStatus, 500);
                } else if (typeof window.showErrorModal === 'function') {
                  window.showErrorModal('Could Not Remove Card',
                    'Your card is still on file and the venue is unchanged. '
                    + 'Please try again.');
                }
              }
            },
          ]
        );
      })
      .catch(() => {
        // Fallback to original
        if (window._originalVenueRemoveCard) window._originalVenueRemoveCard();
      });
  };

  // Run on page load (with small delay to let DOM settle)
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => setTimeout(checkVenuePaymentStatus, 500));
  } else {
    setTimeout(checkVenuePaymentStatus, 500);
  }

  // Export for other scripts
  window.checkVenuePaymentStatus = checkVenuePaymentStatus;
  window.isVenueSuspended = () => suspensionActive;
})();
