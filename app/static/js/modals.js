// CUSTOM MODAL SYSTEM FOR GIGSFILL

// Jul 2026 audit fix (F-M6): showModal used to interpolate title + message
// into innerHTML raw. Callers like `showError(err.detail)` inject
// backend exception strings that may contain user input — real XSS
// surface. Now: showModal() escapes both by default; showModalHTML()
// is the explicit opt-in when a caller has already sanitized markup.
function _modalEscape(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function showModal(title, message, buttons = [{ text: 'OK', onClick: null }]) {
  return _renderModal(_modalEscape(title), _modalEscape(message).replace(/\n/g, '<br>'), buttons);
}

function showModalHTML(title, messageHtml, buttons = [{ text: 'OK', onClick: null }]) {
  return _renderModal(_modalEscape(title), messageHtml, buttons);
}

// The dynamic modal this file builds is tagged, because `.modal-overlay` is
// also the class of modals written straight into page markup — 8 of them on
// venue-create-gigs, 7 on artist-book-gigs, 3 on user-profile, all sitting
// hidden near the top of the body. A bare `querySelector('.modal-overlay')`
// finds one of those first, so this file used to delete a page's Add Artist
// modal on open and, on OK, hide a hidden modal while leaving the real one
// on screen — reported as "the OK button didn't close the popup".
const _DYNAMIC = '.modal-overlay[data-legacy-modal]';

function _renderModal(titleHtml, bodyHtml, buttons) {
  // Remove a previous *dynamic* modal only; never the page's own markup.
  const existing = document.querySelector(_DYNAMIC);
  if (existing) existing.remove();

  // Create modal
  const overlay = document.createElement('div');
  overlay.className = 'modal-overlay';
  overlay.dataset.legacyModal = '1';
  overlay.onclick = (e) => { if (e.target === overlay) e.stopPropagation(); };

  const modal = document.createElement('div');
  modal.className = 'modal-content';

  // Header
  const header = document.createElement('div');
  header.className = 'modal-header';
  header.innerHTML = `
    <div class="modal-title">${titleHtml}</div>
    <button class="modal-close" onclick="closeModal()">×</button>
  `;

  // Body
  const body = document.createElement('div');
  body.className = 'modal-body';
  body.innerHTML = bodyHtml;
  
  // Footer
  const footer = document.createElement('div');
  footer.className = 'modal-footer';
  buttons.forEach(btn => {
    const button = document.createElement('button');
    button.className = btn.primary ? 'btn primary' : 'btn ghost';
    button.textContent = btn.text;
    button.onclick = () => {
      if (btn.onClick) btn.onClick();
      closeModal();
    };
    footer.appendChild(button);
  });
  
  modal.appendChild(header);
  modal.appendChild(body);
  modal.appendChild(footer);
  overlay.appendChild(modal);
  document.body.appendChild(overlay);
}

function closeModal() {
  // Prefer the modal this file built. Fall back to a *visible* overlay so the
  // handful of callers that close a page's own modal still work — hidden
  // markup is never touched, which is what caused the wrong-modal bug.
  let modal = document.querySelector(_DYNAMIC);
  if (!modal) {
    modal = [...document.querySelectorAll('.modal-overlay')]
      .find(el => el.offsetParent !== null || getComputedStyle(el).display !== 'none');
  }
  if (!modal) return;
  modal.style.opacity = '0';
  setTimeout(() => {
    if (modal.dataset.legacyModal) modal.remove();   // ours: built, so disposable
    else { modal.style.display = 'none'; modal.style.opacity = ''; }  // theirs: reusable
  }, 200);
}

// Convenience functions
function showSuccess(message) {
  showModal('Success', message, [{ text: 'OK', primary: true }]);
}

function showError(message) {
  showModal('Error', message, [{ text: 'OK', primary: true }]);
}

function showConfirm(title, message, onConfirm) {
  showModal(title, message, [
    { text: 'Cancel', onClick: null },
    { text: 'Confirm', primary: true, onClick: onConfirm }
  ]);
}
