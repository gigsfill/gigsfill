/**
 * Onboarding Checklist — Setup Walk-Through Modal
 * ================================================
 * Include on both venue-create-gigs.html and artist-book-gigs.html
 * Shows a to-do popup until all setup tasks are completed.
 */

(function() {
    'use strict';
  
    // ── Detect page context ──────────────────────────────────────────
    const params = new URLSearchParams(window.location.search);
    const venueId  = params.get('venue_id');
    const artistId = params.get('artist_id');
  
    if (!venueId && !artistId) return;
  
    const entityType = venueId ? 'venue' : 'artist';
    const entityId   = venueId || artistId;
  
    // ── Task navigation config ───────────────────────────────────────
    // Each task maps to a tab switch (same page) or visit_only (mark complete on click)
  
    const VENUE_NAV = {
      email_notifications: {
        action: 'tab',
        tab: 'emailcenter',
        subtab: { fn: 'switchEmailSubTab', name: 'notifications' }
      },
      payments: {
        action: 'tab',
        tab: 'payments'
      },
      contract_settings: {
        action: 'tab',
        tab: 'taxes',
        subtab: { fn: 'switchLegalSubtab', name: 'contractSettings' }
      },
      tax_settings: {
        action: 'tab',
        tab: 'taxes',
        subtab: { fn: 'switchLegalSubtab', name: 'taxSettings' }
      },
      // The panel moved to Settings -> PRO Licensing on 2026-12-23; the
      // sub-tab ADDRESS stays `licensing` while its label reads "PRO
      // Licensing", so the selector below -- which matches the onclick --
      // keys on the address and not on what the button says.
      pro_licensing: {
        action: 'tab',
        tab: 'emailcenter',
        subtab: { fn: 'switchEmailSubTab', name: 'licensing' }
      },
      edit_profile: {
        action: 'url',
        url: `/app/venue-edit.html?venue_id=${entityId}`
      }
    };
  
    const ARTIST_NAV = {
      payments: {
        action: 'tab',
        tab: 'payments'
      },
      tax_info: {
        action: 'tab',
        tab: 'taxes',
        subtab: { fn: 'switchArtistLegalSubtab', name: 'artistTaxInfo' }
      },
      edit_profile: {
        action: 'url',
        url: `/app/artist-edit.html?artist_id=${entityId}`
      }
    };
  
    const NAV_CONFIG = entityType === 'venue' ? VENUE_NAV : ARTIST_NAV;
  
    // ── State ────────────────────────────────────────────────────────
    let checklistData = null;
    let modalEl = null;

    // ── Close everything else on the page ──────────────────────────────
    // 2026-09-16: setup-incomplete users must not be able to interact with
    // any gig-management UI. When the checklist popup renders or is
    // dismissed, drain every competing modal so the user can't reach the
    // create-gig modal underneath. Previously the checklist would layer
    // over #gigModal, and clicking backdrop/X left the gig modal usable.
    function _closeCompetingModals() {
      // Bespoke overlays used by venue-create-gigs / artist-book-gigs
      ['gigModal', 'paymentRequiredModal', 'modalOverlay', 'flyerFullModal'].forEach(id => {
        const el = document.getElementById(id);
        if (el && el.classList) el.classList.add('hidden');
      });
      // gf-modals stack
      if (typeof window.closeAllModals === 'function') {
        try { window.closeAllModals(); } catch (_) {}
      }
    }
  
    // ── Fetch checklist status ───────────────────────────────────────
    async function fetchChecklist() {
      try {
        const res = await fetch(`/api/onboarding/${entityType}/${entityId}`, { credentials: 'include' });
        if (!res.ok) return null;
        return await res.json();
      } catch (e) {
        console.error('[Onboarding] Fetch error:', e);
        return null;
      }
    }
  
    // ── Mark visit-based task as complete ────────────────────────────
    async function markVisited(taskKey) {
      try {
        await fetch(`/api/onboarding/${entityType}/${entityId}/${taskKey}/visit`, {
          method: 'POST', credentials: 'include'
        });
      } catch (e) {
        console.error('[Onboarding] Visit mark error:', e);
      }
    }
  
    // ── Build & show modal ───────────────────────────────────────────
    function showModal(data) {
      if (modalEl) modalEl.remove();
      // Kill anything currently open (create-gig modal from a fast day-click,
      // payment-required prompts, gf-modals stack, etc). The setup checklist
      // is a hard gate — nothing else may coexist with it on-screen.
      _closeCompetingModals();
  
      const completedCount = data.tasks.filter(t => t.completed).length;
      const totalCount = data.tasks.length;
      const entityLabel = entityType === 'venue' ? 'Venue' : 'Artist';
  
      const overlay = document.createElement('div');
      overlay.id = 'onboardingOverlay';
      overlay.style.cssText = `
        position: fixed; inset: 0; z-index: 99999;
        background: rgba(0,0,0,0.7); backdrop-filter: blur(4px);
        display: flex; align-items: center; justify-content: center;
        animation: obFadeIn 0.25s ease;
      `;
  
      const modal = document.createElement('div');
      modal.style.cssText = `
        background: #1a1f2e; border: 1px solid #2a3040; border-radius: 14px;
        width: 94%; max-width: 580px; max-height: 88vh; overflow: hidden;
        box-shadow: 0 20px 60px rgba(0,0,0,0.5); display: flex; flex-direction: column;
        animation: obSlideUp 0.3s ease;
      `;
  
      // ─ Header ─
      const header = document.createElement('div');
      header.style.cssText = `
        padding: 24px 28px 16px; border-bottom: 1px solid #2a3040;
        display: flex; align-items: flex-start; justify-content: space-between;
      `;
      // 2026-08-15: subtitle spells out WHAT is blocked so the popup
      // does double duty — the passive nudge on page load AND the "you
      // have to complete these before booking" gate that fires from
      // checkArtistPaymentMethod. Role-aware examples so an artist sees
      // "booking gigs / requesting preferred status" and a venue sees
      // "posting gigs / inviting artists."
      //
      // 2026-11-16: the artist arm no longer says "before". Every venue
      // task really does block, but of the artist's three only Payments
      // does: the W-9 became per-venue (venue_tax_settings.require_w9 —
      // see routes/tax.py:w9_gate_state) and nothing at all gates the
      // preferred-status request any more. Promising a blockade this
      // list cannot enforce is how an artist learns to ignore it, and
      // the W-9 row carries its own "only some venues" sentence.
      const _subtitle = entityType === 'artist'
        ? 'Finish these to book gigs, request preferred artist status, and accept invitations.'
        : 'Complete these items before posting gigs, inviting artists, or managing bookings.';
      header.innerHTML = `
        <div>
          <h2 style="margin:0 0 4px; font-size:20px; font-weight:700; color:#f1f5f9; letter-spacing:-0.01em;">
            ${entityLabel} Setup Checklist
          </h2>
          <p style="margin:0; font-size:13px; color:#94a3b8; line-height:1.5;">
            ${_subtitle}
          </p>
        </div>
        <button id="obClose" style="
          background: none; border: none; color: #64748b; font-size: 22px;
          cursor: pointer; padding: 0 0 0 12px; line-height: 1;
        " title="I'll do this later">&times;</button>
      `;
  
      // ─ Progress bar ─
      const progress = document.createElement('div');
      progress.style.cssText = 'padding: 0 28px 16px;';
      const pct = Math.round((completedCount / totalCount) * 100);
      progress.innerHTML = `
        <div style="display:flex; align-items:center; gap:10px; margin-top:12px;">
          <div style="flex:1; height:6px; background:#2a3040; border-radius:3px; overflow:hidden;">
            <div style="height:100%; width:${pct}%; background: linear-gradient(90deg, #22c55e, #10b981);
                 border-radius:3px; transition: width 0.5s ease;"></div>
          </div>
          <span style="font-size:12px; color:#64748b; white-space:nowrap;">${completedCount}/${totalCount} done</span>
        </div>
      `;
  
      // ─ Task list ─
      const list = document.createElement('div');
      list.style.cssText = 'padding: 8px 28px 20px; overflow-y: auto; flex: 1;';
  
      data.tasks.forEach((task, i) => {
        const row = document.createElement('div');
        row.className = 'ob-task-row';
        row.dataset.key = task.key;
        row.style.cssText = `
          display: flex; align-items: center; gap: 14px;
          padding: 14px 0; border-bottom: 1px solid rgba(42,48,64,0.6);
          cursor: ${task.completed ? 'default' : 'pointer'};
          transition: background 0.15s;
        `;
        if (!task.completed) {
          row.addEventListener('mouseenter', () => row.style.background = 'rgba(255,255,255,0.03)');
          row.addEventListener('mouseleave', () => row.style.background = 'none');
        }
  
        // Status badge
        const badge = document.createElement('div');
        if (task.completed) {
          badge.style.cssText = `
            min-width: 90px; padding: 5px 0; text-align: center; font-size: 11px;
            font-weight: 600; border-radius: 6px; letter-spacing: 0.02em;
            background: rgba(34,197,94,0.15); color: #22c55e; border: 1px solid rgba(34,197,94,0.3);
          `;
          badge.textContent = '✓ Completed';
        } else {
          badge.style.cssText = `
            min-width: 90px; padding: 5px 0; text-align: center; font-size: 11px;
            font-weight: 600; border-radius: 6px; letter-spacing: 0.02em;
            background: rgba(245,158,11,0.15); color: #f59e0b; border: 1px solid rgba(245,158,11,0.3);
          `;
          badge.textContent = 'Need To Do';
        }
  
        // Text content
        const content = document.createElement('div');
        content.style.cssText = 'flex: 1; min-width: 0;';
        content.innerHTML = `
          <div style="font-size:14px; font-weight:600; color:${task.completed ? '#64748b' : '#f1f5f9'};
               ${task.completed ? 'text-decoration: line-through; opacity: 0.6;' : ''}">
            ${i + 1}. ${task.title}
          </div>
          <div style="font-size:12.5px; color:#64748b; margin-top:3px; line-height:1.4;
               ${task.completed ? 'opacity: 0.5;' : ''}">
            ${task.description}
          </div>
        `;
  
        // Arrow for incomplete items
        const arrow = document.createElement('div');
        if (!task.completed) {
          arrow.style.cssText = 'color: #06b6d4; font-size: 16px; font-weight: 700; flex-shrink: 0;';
          arrow.textContent = '→';
        }
  
        row.appendChild(badge);
        row.appendChild(content);
        row.appendChild(arrow);
  
        // ─ Click handler ─
        if (!task.completed) {
          row.addEventListener('click', () => handleTaskClick(task));
        }
  
        list.appendChild(row);
      });
  
      // ─ CSS animations ─
      if (!document.getElementById('obStyles')) {
        const style = document.createElement('style');
        style.id = 'obStyles';
        style.textContent = `
          @keyframes obFadeIn { from { opacity: 0; } to { opacity: 1; } }
          @keyframes obSlideUp { from { opacity: 0; transform: translateY(20px); } to { opacity: 1; transform: translateY(0); } }
        `;
        document.head.appendChild(style);
      }
  
      // ─ Assemble ─
      modal.appendChild(header);
      modal.appendChild(progress);
      modal.appendChild(list);
      overlay.appendChild(modal);
      document.body.appendChild(overlay);
      modalEl = overlay;

      // ─ Close handlers (2026-08-15 rewrite) ────────────────────────────
      // Previously: X-click closed the modal AND attached a one-shot
      // document-wide click listener that re-fired the popup on the next
      // click anywhere. That "chase you around" behavior made the
      // calendar feel frozen — click X → click a gig bubble → popup
      // re-appears simultaneously with (or on top of) whatever else the
      // click triggered, reads as broken.
      // Also: the overlay had no backdrop-click dismiss, so clicking
      // outside the card absorbed the click into a no-op void.
      // Now: the X closes cleanly. (Backdrop-click close was removed
      // again in ad30dda, "Stop every modal closing on a backdrop
      // click" — the handler below swallows the click on purpose.) The
      // checklist still re-fires on meaningful triggers (tab switches
      // via setupRecheck, page refresh, and Book-button gate via
      // checkArtistPaymentMethod → showOnboardingChecklist).
      document.getElementById('obClose').addEventListener('click', closeModal);
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) e.stopPropagation();
      });
    }


    function closeModal() {
      if (modalEl) {
        // 2026-09-16: on close (X, backdrop, or programmatic from a task
        // click), drain any competing modal the user may have opened
        // before the checklist rendered — otherwise dismissing the
        // checklist reveals a usable create-gig modal underneath and the
        // setup gate is bypassed. Idempotent, so the task-click path is
        // fine too (nothing to close there).
        _closeCompetingModals();
        // Immediately disable pointer-events so clicks during the fade
        // pass through to the underlying page — a click on the calendar
        // that lands during the 150ms fade shouldn't be swallowed by
        // the disappearing overlay.
        modalEl.style.pointerEvents = 'none';
        modalEl.style.animation = 'obFadeIn 0.15s ease reverse';
        setTimeout(() => { if (modalEl) { modalEl.remove(); modalEl = null; } }, 150);
      }
    }
  
  
    // ── Handle task click ────────────────────────────────────────────
    async function handleTaskClick(task) {
      const nav = NAV_CONFIG[task.key];
      if (!nav) return;
  
      // Mark visit-based tasks as complete immediately
      if (!task.mandatory) {
        await markVisited(task.key);
      }
  
      closeModal();
  
      // 2026-11-16, the owner: "when clicking on an item on the checklist,
      // it brings user to that page, but then immediately pops up the
      // checklist again. this is annoying. if getting to a page from the
      // popup, don't let the popup happen again."
      //
      // `_obSuppressNextRecheck` below only swallows the ONE recheck caused
      // by the popup's own programmatic switchTab. It does nothing about the
      // next thing the user does: `setupRecheck` re-fires the popup 400ms
      // after any tab click, so arriving at Payments and then touching any
      // tab brought it straight back — and for a task that navigates to
      // another page, landing there runs init() from scratch. Record where
      // they were sent so the AUTO path can stay out of the way while they
      // are there. The gates are untouched: Add Gig still refuses and still
      // opens this list on demand, so nothing can be skipped — the user is
      // just not nagged while doing what the list asked.
      rememberSentTo(nav.action === 'url' ? nav.url : window.location.pathname);

      if (nav.action === 'tab') {
        // Switch to the correct tab on this page.
        // 2026-08-23: set a suppress flag BEFORE calling switchTab so
        // the setupRecheck wrapper (installed by init on page load)
        // doesn't re-fire the popup 400ms later on top of the tab we
        // just navigated TO because of the user's task click. Only the
        // user's EXPLICIT tab clicks should trigger the recheck; the
        // programmatic click that comes from the popup itself is
        // "already handled — you're where you asked to be."
        const tabBtn = document.querySelector(`.tab[onclick*="'${nav.tab}'"]`);
        if (tabBtn && typeof switchTab === 'function') {
          window._obSuppressNextRecheck = true;
          switchTab(nav.tab, tabBtn);
        }

        // Also switch subtab if specified
        if (nav.subtab) {
          setTimeout(() => {
            const subFn = window[nav.subtab.fn];
            if (typeof subFn === 'function') {
              const subBtn = document.querySelector(
                `.legal-subtab[onclick*="${nav.subtab.name}"], .ec-subtab[onclick*="${nav.subtab.name}"], .artist-legal-subtab[onclick*="${nav.subtab.name}"]`
              );
              if (subBtn) subFn(nav.subtab.name, subBtn);
            }
          }, 100);
        }

        // Re-show checklist when user switches back to calendar tab
        setupRecheck();

      } else if (nav.action === 'url') {
        // Navigate to another page — store return URL
        sessionStorage.setItem('onboarding_return', window.location.href);
        window.location.href = nav.url;
      }
    }
  
  
    // ── "Don't pop up again, I'm doing it" ───────────────────────────
    //
    // Session-scoped and path-scoped, with an expiry: it must not silence
    // the checklist forever for a venue who clicked one item and wandered
    // off, and it must not follow them onto an unrelated page.
    const SENT_KEY = 'ob_sent_to';
    const SENT_TTL_MS = 30 * 60 * 1000;

    function rememberSentTo(dest) {
      try {
        // Store the PATH only: a task may send the user to a url carrying a
        // query string, and arriving there the query is what differs.
        const path = String(dest || '').split('?')[0].split('#')[0]
                     || window.location.pathname;
        sessionStorage.setItem(SENT_KEY, JSON.stringify(
          { path: path, at: Date.now() }));
      } catch (_) { /* private mode — fall back to nagging */ }
    }

    function wasSentHereByChecklist() {
      try {
        const raw = sessionStorage.getItem(SENT_KEY);
        if (!raw) return false;
        const mark = JSON.parse(raw);
        if (!mark || mark.path !== window.location.pathname) {
          // They have moved on; stop carrying it.
          sessionStorage.removeItem(SENT_KEY);
          return false;
        }
        if (Date.now() - Number(mark.at || 0) > SENT_TTL_MS) {
          sessionStorage.removeItem(SENT_KEY);
          return false;
        }
        return true;
      } catch (_) {
        return false;
      }
    }

    // ── Re-check after switching tabs (for mandatory items) ──────────
    // 2026-08-15: made this persistent + debounced. Was one-shot (unwrapped
    // itself on first tab click), which meant fast tab-clicking bypassed
    // the checklist entirely — the first click scheduled init, subsequent
    // clicks hit the already-restored switchTab and did nothing. Now the
    // wrapper stays installed until all tasks complete, and rapid clicks
    // collapse into a single trailing init call via clearTimeout debounce.
    // Also idempotent: multiple setupRecheck() calls no-op if already wrapped.
    function setupRecheck() {
      if (!window.switchTab || window.switchTab._obWrapped) return;
      const origSwitchTab = window.switchTab;
      const wrapped = function(tabName, button) {
        origSwitchTab(tabName, button);
        // 2026-08-23: a task-click inside the popup sets this flag right
        // before calling switchTab — swallow this one recheck so the
        // popup doesn't immediately re-render on the tab the user just
        // navigated to. Reset the flag after so any FOLLOW-ON tab click
        // (real user navigation) re-fires the popup normally.
        if (window._obSuppressNextRecheck) {
          window._obSuppressNextRecheck = false;
          return;
        }
        clearTimeout(wrapped._obTimer);
        wrapped._obTimer = setTimeout(() => init({ auto: true }), 400);
      };
      wrapped._obWrapped = true;
      window.switchTab = wrapped;
    }
  
  
    // ── Return-to-checklist banner (shown on edit pages) ─────────────
    function showReturnBanner() {
      const returnUrl = sessionStorage.getItem('onboarding_return');
      if (!returnUrl) return;
      sessionStorage.removeItem('onboarding_return');
  
      const banner = document.createElement('div');
      banner.id = 'obReturnBanner';
      banner.style.cssText = `
        position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%);
        z-index: 99998; background: #1a1f2e; border: 1px solid #06b6d4;
        border-radius: 10px; padding: 12px 24px; display: flex; align-items: center; gap: 12px;
        box-shadow: 0 8px 30px rgba(0,0,0,0.4); animation: obSlideUp 0.3s ease;
        cursor: pointer;
      `;
      banner.innerHTML = `
        <span style="color:#06b6d4; font-size:18px;">←</span>
        <span style="color:#f1f5f9; font-size:14px; font-weight:500;">Return to Setup Checklist</span>
      `;
      banner.addEventListener('click', () => {
        window.location.href = returnUrl;
      });
      document.body.appendChild(banner);
  
      // Auto-dismiss after 15 seconds
      setTimeout(() => { if (banner.parentNode) banner.remove(); }, 15000);
    }
  
  
    // ── Init ─────────────────────────────────────────────────────────
    // `opts.auto` marks the two callers that open this BY THEMSELVES: the
    // page-load bootstrap and the tab recheck. Everything else — the Add Gig
    // gate, the Book gate, a post-Stripe refresh — is a response to the user
    // asking for something, and must still open, or those buttons become
    // dead ends. An Event argument (if this is ever used as a handler) has
    // no `auto`, so it counts as asked-for, which is the safe direction.
    async function init(opts) {
      const auto = !!(opts && opts.auto === true);
      // On edit pages, just show the return banner — don't show checklist
      const isEditPage = window.location.pathname.includes('-edit.html');
      if (isEditPage) {
        showReturnBanner();
        return;
      }
  
      const data = await fetchChecklist();
      // 2026-09-16: publish setup state so page-level gates
      // (openGigModal, book-slot handlers, etc.) can short-circuit
      // BEFORE opening their own modals. Undefined = fetch pending;
      // true = incomplete (block); false = complete (allow).
      window._obNeedsSetup = !!(data && !data.all_complete);
      if (!data || data.all_complete) {
        // Finished: the marker has nothing left to suppress, and leaving it
        // behind would silence the list if a task later goes incomplete.
        try { sessionStorage.removeItem(SENT_KEY); } catch (_) {}
        return;
      }

      // Sent here by the list itself. The gate above still stands — this
      // only declines to put the popup back on top of the page the user
      // was just sent to. 2026-11-16.
      if (auto && wasSentHereByChecklist()) {
        checklistData = data;
        setupRecheck();     // still armed, so a LATER page behaves normally
        return;
      }

      checklistData = data;

      // 2026-08-15: install the tab-click recheck up front, not just after
      // a task-row click. Previously if the user closed the modal with X
      // and then navigated tabs, no wrapper was in place — the modal never
      // reappeared until page refresh. Now the wrapper is always armed
      // while the checklist has incomplete tasks, so every tab click
      // re-fires init() (debounced).
      setupRecheck();

      // Small delay to let page finish loading
      setTimeout(() => showModal(data), 600);
    }
  
    // 2026-08-15: expose init so other flows can trigger the checklist
    // popup on demand (e.g. checkArtistPaymentMethod in
    // artist-stripe-payment.js when the user clicks Book without their
    // setup complete). One popup surface — no more competing modals.
    // Explicitly asked for (a gate, a button, a post-action refresh): clear
    // the "leave me alone" marker, because the user has just asked for the
    // thing it suppresses.
    window.showOnboardingChecklist = function () {
      try { sessionStorage.removeItem(SENT_KEY); } catch (_) {}
      return init();
    };

    // Wait for DOM + page scripts, AND for the artist access check to settle.
    //
    // 2026-10-21: this used to be a flat 300ms delay guarded by
    // `if (!window._artistAccessDenied)`. On an artist page that flag is set
    // to `true` SYNCHRONOUSLY on purpose (artist.book-gigs.js, and an inline
    // block in artist-book-gigs.html) so other scripts hold off until access
    // is confirmed, and only flips to `false` when an async fetch returns —
    // reliably later than 300ms. So the guard saw `true`, init() was skipped,
    // and nothing ever re-armed it: **the artist checklist never once opened
    // by itself.** It only appeared when something called
    // showOnboardingChecklist() by hand, which is why clicking Book surfaced
    // it but simply landing on the calendar never did. Venue pages never set
    // the flag, which is why their checklist worked and this went unnoticed.
    //
    // Now it waits for the flag to resolve rather than guessing how long that
    // takes: `undefined` means the page has no access gate (venues) and runs
    // immediately; `false` means access was confirmed; `true` means still
    // pending — or genuinely denied, which is why it gives up after 10s
    // rather than polling forever.
    function startWhenAccessSettled() {
      var waited = 0;
      (function poll() {
        if (window._artistAccessDenied === true) {
          waited += 150;
          if (waited > 10000) return;   // denied, or the check never resolved
          return setTimeout(poll, 150);
        }
        init({ auto: true });
      })();
    }

    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded',
                                () => setTimeout(startWhenAccessSettled, 300));
    } else {
      setTimeout(startWhenAccessSettled, 300);
    }
  
  })();
  