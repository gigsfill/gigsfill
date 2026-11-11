/*
 * ============================================================================
 * GigsFill Modal Helpers — single source of truth (PREVIEW)
 * ============================================================================
 * Replaces every per-page helper:
 *   - modals.js:showModal/closeModal/showSuccess/showError/showConfirm (legacy)
 *   - artist.book-gigs.js:showStyledModal (purple-bordered)
 *   - artist.book-gigs.js:showSuccessModal
 *   - venue.create-gigs.js:showAlert
 *   - inline `document.createElement` modal builders scattered around
 *
 * All helpers render gfm-modal-* classes from app/static/css/modals.css.
 * Once approved, this file is loaded on every page and the duplicates above
 * become thin window.* assignments at the top (already done in this file).
 *
 * ─── Public API ─────────────────────────────────────────────────────────────
 *   showStyledModal(title, content, buttons, opts)  — generic dialog
 *   showAlert(message, title)                       — single-button OK
 *   showConfirm(title, message, onConfirm, onCancel)— Cancel/Confirm pair
 *   showSuccessModal(title, message, onClose)       — green-stripe success
 *   showErrorModal(title, message, onClose)         — red-stripe error
 *   closeAllModals()                                — clear stack
 *
 * `buttons` array entries: { text, style?: 'primary'|'ghost'|'danger', onClick?, id? }
 *   - onClick may return false to prevent the modal from closing (useful for
 *     async confirmation that needs to leave the modal open until done)
 *
 * `opts` object (all optional): {
 *     size:        'sm' | 'md' | 'lg' | 'xl' | 'full',  // default 'md'
 *     tone:        'success' | 'error' | 'warning',
 *     dismissible: boolean,                              // default true; false hides X + esc + backdrop click
 *     onClose:     fn,                                   // fired after any close path
 *   }
 *
 * Security:
 *   - title is set via textContent (XSS-safe; will render `<script>` as text)
 *   - content is set via innerHTML (callers are responsible for escaping
 *     user-supplied strings; use the global esc() helper from security.js)
 *   - showAlert / showConfirm / showSuccess / showError auto-escape their
 *     message argument since they're convenience wrappers for plain strings
 * ============================================================================
 */

(function () {
  'use strict';

  // ── HTML-escape helper (mirrors security.js esc; defined locally so this
  //    file works even if security.js loaded after) ──────────────────────────
  function _esc(s) {
    if (s == null) return '';
    return String(s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  // ── Track modal stack for closeAllModals + Esc handling ────────────────
  const _stack = [];

  // ── Auto-tone heuristic ────────────────────────────────────────────────
  // If a caller doesn't explicitly pass opts.tone, infer it from the title.
  // Negative-action keywords → 'error' (red), positive → 'success' (green),
  // "are you sure" verbiage → 'warning' (amber). Caller-supplied tone always
  // wins. Set opts.tone = '' (empty string) explicitly to force neutral
  // purple if you want to override the inference. This runs centrally so
  // every page in the app gets consistent tone semantics without each
  // call site having to pass {tone:'error'} manually.
  const _ERROR_RX   = /(error|fail|cancel(led|lation)?|unavailable|invalid|denied|could ?not|cannot|expired|rejected|declined|not found|not authorized|forbidden|no access|missing|conflict|incorrect|wrong|exhausted|remove|delete|ban\b|block(ed)?|abort|leave|kick|stop|please (select|enter|provide|fill|choose)|is required|must (be|have|enter|select)|needs to|🚫|✕|❌|⛔|⚠️)/i;
  const _SUCCESS_RX = /(success|saved|booked|confirmed|sent|completed|published|reset successfully|signed|transferred|paid|approved|welcome|done|ok!|✓|🎉|🎊)/i;
  const _WARNING_RX = /^(are you sure|warning|caution|heads up|review|verify|double-check|please confirm)/i;
  // Inspect both title and message body — many alerts have a generic
  // "Alert" title but a clearly negative message ("Please select..." /
  // "X is required"). Title takes precedence; if it's neutral or generic,
  // fall back to scanning the message for keywords.
  function _inferTone(title, message) {
    const t = String(title || '');
    if (_WARNING_RX.test(t)) return 'warning';
    if (_ERROR_RX.test(t))   return 'error';
    if (_SUCCESS_RX.test(t)) return 'success';
    // Fallback: scan message body for tone keywords.
    if (message) {
      const m = String(message);
      if (_WARNING_RX.test(m)) return 'warning';
      if (_ERROR_RX.test(m))   return 'error';
      if (_SUCCESS_RX.test(m)) return 'success';
    }
    return null;
  }

  // ── Core builder ───────────────────────────────────────────────────────
  function _buildModal(opts) {
    // Auto-tone: only fires when caller didn't specify tone at all
    // (undefined). To force neutral, caller can pass {tone: ''} or
    // {tone: 'info'}. Inference scans title first, then message body —
    // catches validation alerts like "Please select an Artist Type" that
    // have a generic title ("Alert") but a clearly negative body.
    let tone = opts.tone;
    if (tone === undefined) {
      const messageText = (typeof opts.content === 'string') ? opts.content : '';
      tone = _inferTone(opts.title, messageText);
    }

    const overlay = document.createElement('div');
    overlay.className = 'gfm-modal-overlay';

    const modal = document.createElement('div');
    let cls = 'gfm-modal';
    if (opts.size) cls += ' gfm-modal--' + opts.size;
    if (tone) cls += ' gfm-modal--' + tone;
    modal.className = cls;

    // Header (rendered if title given, OR if dismissible to show the X)
    if (opts.title || opts.dismissible !== false) {
      const header = document.createElement('div');
      header.className = 'gfm-modal-header';

      const title = document.createElement('h3');
      title.className = 'gfm-modal-title';
      title.textContent = opts.title || '';   // textContent is XSS-safe
      header.appendChild(title);

      if (opts.dismissible !== false) {
        const close = document.createElement('button');
        close.className = 'gfm-modal-close';
        close.setAttribute('aria-label', 'Close');
        close.type = 'button';
        close.textContent = '✕';
        close.onclick = () => _closeOne(overlay, opts);
        header.appendChild(close);
      }
      modal.appendChild(header);
    }

    // Body
    const body = document.createElement('div');
    body.className = 'gfm-modal-body' + (opts.bodyFlush ? ' gfm-modal-body--flush' : '');
    if (opts.content instanceof HTMLElement) {
      body.appendChild(opts.content);
    } else if (typeof opts.content === 'string') {
      body.innerHTML = opts.content;
    }
    modal.appendChild(body);

    // Footer
    if (Array.isArray(opts.buttons) && opts.buttons.length) {
      const footer = document.createElement('div');
      footer.className = 'gfm-modal-footer';
      opts.buttons.forEach((b) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn ' + (b.style === 'ghost' ? 'ghost'
                                : b.style === 'danger' ? 'danger'
                                : 'primary');
        btn.textContent = b.text || 'OK';
        // Optional `id`, so a dialog whose body changes what the button
        // should say can find it. Nothing else here is addressable from
        // the body's own script.
        if (b.id) btn.id = b.id;
        btn.onclick = () => {
          let stayOpen = false;
          // Accept both `onClick` (new convention) and `action` (legacy convention
          // used by gig-modal.js and the artist.book-gigs.js local adapter). A
          // multi-slot waitlist confirm modal silently dropped its handler because
          // it passed `action:` and gf-modals only checked `onClick:`.
          const _handler = (typeof b.onClick === 'function') ? b.onClick
                         : (typeof b.action  === 'function') ? b.action
                         : null;
          try {
            if (_handler) {
              const r = _handler();
              // Async handler (returns a Promise) → KEEP MODAL OPEN.
              // The handler is responsible for calling closeAllModals()
              // (or _closeOne) on success, AND for surfacing errors
              // inline so the user can retry. Without this guard the
              // sync close happened immediately on click and async
              // validation that returned `Promise<false>` was racing
              // against an already-closed modal → user saw the modal
              // disappear and a calendar refresh, with nothing actually
              // saved on the backend. Surfaced via the contract-sign
              // empty-name regression (Jun 2026).
              if (r && typeof r.then === 'function') stayOpen = true;
              else if (r === false) stayOpen = true;
            }
          } catch (e) { console.error('[gfm-modal] button onClick error:', e); }
          if (!stayOpen) _closeOne(overlay, opts);
        };
        footer.appendChild(btn);
      });
      modal.appendChild(footer);
    }

    // Backdrop click (when dismissible)
    if (opts.dismissible !== false) {
      overlay.onclick = (e) => { if (e.target === overlay) e.stopPropagation(); };
    }

    overlay.appendChild(modal);
    document.body.appendChild(overlay);

    // Esc-to-close (only on the topmost modal)
    if (opts.dismissible !== false) {
      const onKey = (e) => {
        if (e.key === 'Escape' && _stack[_stack.length - 1] === overlay) {
          _closeOne(overlay, opts);
        }
      };
      overlay._gfKeyHandler = onKey;
      document.addEventListener('keydown', onKey);
    }

    _stack.push(overlay);
    return overlay;
  }

  function _closeOne(overlay, opts) {
    if (!overlay || !overlay.parentNode) return;
    overlay.classList.add('gfm-modal-closing');
    if (overlay._gfKeyHandler) document.removeEventListener('keydown', overlay._gfKeyHandler);
    setTimeout(() => {
      if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
      const i = _stack.indexOf(overlay); if (i >= 0) _stack.splice(i, 1);
      try { if (opts && typeof opts.onClose === 'function') opts.onClose(); } catch (e) {}
    }, 160);
  }

  // ── Public helpers ─────────────────────────────────────────────────────

  // showStyledModal(title, content, buttons, opts)
  //   buttons: [{ text, style: 'primary'|'ghost'|'danger', onClick, id? }]
  //   opts:    { size, tone, dismissible, onClose, bodyFlush }
  window.showStyledModal = function (title, content, buttons, opts) {
    const o = Object.assign({ title, content, buttons }, opts || {});
    return _buildModal(o);
  };

  // showAlert(message, title?, opts?)
  //   opts: { tone: 'success'|'error'|'warning', size, dismissible, onClose }
  // Pass tone:'error' for cancellations/failures, 'success' for confirmations,
  // 'warning' for "are you sure" prompts. Default = neutral purple.
  window.showAlert = function (message, title, opts) {
    return _buildModal(Object.assign({
      title: title || 'Notice',
      content: '<p>' + _esc(message) + '</p>',
      buttons: [{ text: 'OK', style: 'primary' }],
      size: 'sm',
    }, opts || {}));
  };

  // showConfirm(title, message, onConfirm, onCancel?, opts?)
  //   opts: { tone, size, confirmLabel, cancelLabel, confirmStyle, dismissible }
  // Use tone:'warning' for destructive confirmations (cancel payment, delete
  // gig); tone:'error' for already-failed states needing user ack.
  window.showConfirm = function (title, message, onConfirm, onCancel, opts) {
    opts = opts || {};
    return _buildModal(Object.assign({
      title: title,
      content: '<p>' + _esc(message) + '</p>',
      buttons: [
        { text: opts.cancelLabel  || 'Cancel',  style: 'ghost',   onClick: onCancel },
        { text: opts.confirmLabel || 'Confirm', style: opts.confirmStyle || 'primary', onClick: onConfirm },
      ],
      size: 'sm',
    }, opts));
  };

  // showSuccessModal(title, message, onClose?)
  window.showSuccessModal = function (title, message, onClose) {
    return _buildModal({
      title: title || 'Success',
      content: '<p>' + _esc(message) + '</p>',
      buttons: [{ text: 'OK', style: 'primary', onClick: onClose }],
      size: 'sm',
      tone: 'success',
    });
  };

  // showErrorModal(title, message, onClose?)
  // message may be a plain string (escaped) or HTMLElement (used as-is).
  window.showErrorModal = function (title, message, onClose) {
    let content;
    if (message instanceof HTMLElement) content = message;
    else content = '<p>' + _esc(message) + '</p>';
    return _buildModal({
      title: title || 'Error',
      content: content,
      buttons: [{ text: 'OK', style: 'primary', onClick: onClose }],
      size: 'sm',
      tone: 'error',
    });
  };

  // closeAllModals() — drain the stack
  window.closeAllModals = function () {
    [..._stack].forEach((o) => _closeOne(o));
  };

  // NOTE: this file deliberately does NOT alias window.showModal /
  // window.closeModal / window.showSuccess / window.showError to the new
  // helpers. Those globals are owned by the legacy modals.js (still loaded
  // on reset_password.html / support-ticket.html / review.html). Aliasing
  // would silently switch those pages to the new look, which we want to do
  // only deliberately during Phase 2 migration.

})();

// ── Universal modal safety-net ────────────────────────────────────────────
// (Added 2026-07-25) Both shared modal systems (this file's gfm-* + the
// legacy modals.js) already close on backdrop click and have X buttons.
// But there are ~15+ one-off inline modals scattered across the app
// (built by createElement or innerHTML injection) that don't consistently
// wire either. This global handler catches those:
//   1. When the user clicks an element that LOOKS like a modal backdrop
//      (position:fixed, covers most of the viewport, high z-index, and
//      the click target IS that element itself — not a descendant), it
//      removes the element from the DOM.
//   2. Escape key closes the topmost matching overlay.
// Deliberately conservative — only fires when the click hits the overlay
// exactly (`e.target === el`), never on button/input/text clicks inside.
(function () {
  'use strict';
  function looksLikeModalOverlay(el) {
    if (!el || el.nodeType !== 1) return false;
    // Skip elements that opted out (e.g., persistent banners).
    if (el.dataset && el.dataset.noAutoDismiss === '1') return false;
    // Already handled by their own overlay.onclick handlers — usually harmless
    // to double-dismiss (element is already gone), but skip to avoid noise.
    const cs = window.getComputedStyle(el);
    if (cs.position !== 'fixed') return false;
    if (cs.display === 'none' || cs.visibility === 'hidden') return false;
    // High z-index (matches app pattern for modals ≥ ~1000).
    const z = parseInt(cs.zIndex, 10);
    if (isNaN(z) || z < 1000) return false;
    // Covers most of viewport (excludes small toasts / dropdowns).
    const r = el.getBoundingClientRect();
    const vw = window.innerWidth, vh = window.innerHeight;
    if (r.width < vw * 0.7 || r.height < vh * 0.5) return false;
    return true;
  }
  // Dismiss, without destroying something the page expects to reuse.
  //
  // `.remove()` is right for an overlay that was built on the fly and
  // will be built again next time. It is fatal for the ones that live in
  // the page's markup — `#gigModal` and the seven others on the venue
  // calendar are shown by clearing `.hidden` and hidden by setting it,
  // so removing the node means that modal can never open again without a
  // page refresh. Symptom: open a gig, press Escape or click outside,
  // and every gig on the calendar is dead until you reload.
  //
  // `.modal-overlay` is this app's marker for that kind: those get
  // hidden, everything else still gets removed.
  // 2026-10-14: `.modal-overlay` was too narrow a test. The cover picker's
  // dialog is `.gf-cover-modal`, lives in venue-edit.html and artist-edit.html
  // as page markup, and is shown/hidden by toggling `.open` — so Escape
  // removed the node and "Set Background Image" was dead until a page reload,
  // throwing "Cannot read properties of null" from its own close(). Exactly
  // the failure the comment above describes for #gigModal, in a modal that
  // happened not to use that one class name.
  //
  // The general rule is not a class name: **anything that was in the page's
  // HTML is page markup and must never be removed**, because the page expects
  // to reuse it. Everything the app injects at runtime is built again next
  // time and is safe to remove. So the set is captured once, as soon as this
  // script runs, and membership decides.
  var _pageMarkup = (typeof WeakSet === 'function') ? new WeakSet() : null;
  function _snapshotPageMarkup() {
    if (!_pageMarkup) return;
    try {
      // Class-based, not geometry-based: a hidden dialog has no size yet, so
      // looksLikeModalOverlay() would not recognise it at this point.
      var nodes = document.querySelectorAll(
        '.modal-overlay, .gf-cover-modal, [class*="modal"], dialog');
      for (var i = 0; i < nodes.length; i++) _pageMarkup.add(nodes[i]);
    } catch (_) {}
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _snapshotPageMarkup);
  } else {
    _snapshotPageMarkup();
  }

  function dismiss(el) {
    try {
      var keep = (el.classList && el.classList.contains('modal-overlay')) ||
                 (_pageMarkup && _pageMarkup.has(el));
      if (keep) {
        // Hide it the way the page hides it. Two mechanisms are in use and
        // they do not mix: most modals here are hidden by ADDING `.hidden`,
        // while the cover dialog is shown by ADDING `.open`. Adding `.hidden`
        // to the latter wins over `.open` forever after, so the dialog stays
        // in the DOM and still never reopens — a quieter version of the same
        // bug. Use whichever marker the element is actually using.
        if (el.classList.contains('open')) el.classList.remove('open');
        else el.classList.add('hidden');
      } else {
        el.remove();
      }
    } catch (_) {}
  }

  document.addEventListener('click', function (e) {
    if (looksLikeModalOverlay(e.target)) {
      // Only when the click hits the overlay itself, not a child.
      dismiss(e.target);
    }
  }, true);
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    // Find the topmost visible modal-shaped overlay and remove it.
    // Reverse-iterate: highest z-index / latest in DOM wins.
    const candidates = Array.from(document.body.querySelectorAll('*')).reverse();
    for (const el of candidates) {
      if (looksLikeModalOverlay(el)) {
        dismiss(el);
        return;
      }
    }
  });
})();
