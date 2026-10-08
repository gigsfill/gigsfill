/**
 * Optional note when an artist asks a venue for preferred status.
 *
 * Its own file because two live pages fire that request — the booking
 * calendar (artist.book-gigs.js) and venue discovery (venue.discovery.js) —
 * and a venue deciding on a cold request should see the same prompt whichever
 * route the artist came by.
 *
 * Resolves to the note text (possibly ""), or null if the artist backed out.
 * Optional by design: the venue gets context when there is some, and nobody
 * is made to write a pitch just to ask.
 */
// Resolves to the note text (possibly ""), or null if the artist backed out.
// Optional by design: the venue gets context when there is some, and nobody
// is made to write a pitch just to ask.
// Generic optional-note prompt. Used for the artist's request and for the
// venue's reply when they approve or deny — same shape, different wording.
// Resolves to the text, "" if sent empty, or null if they backed out.
window.askForOptionalNote = function (opts) {
  const o = opts || {};
  return new Promise((resolve) => {
    if (typeof window.showStyledModal !== 'function') { resolve(''); return; }
    const id = 'optNoteBox_' + Math.random().toString(36).slice(2, 8);
    const content =
      '<p style="margin:0 0 10px;font-size:0.86rem;line-height:1.6;color:#cbd5e1;">' +
        (o.blurb || '') + '</p>' +
      '<textarea id="' + id + '" rows="4" maxlength="1000" ' +
        'placeholder="' + (o.placeholder || 'Optional') + '" ' +
        'style="width:100%;box-sizing:border-box;padding:10px 12px;border-radius:7px;' +
        'border:1px solid rgba(255,255,255,0.14);background:#0f172a;color:#e2e8f0;' +
        'font-family:inherit;font-size:0.85rem;resize:vertical;"></textarea>';

    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };

    window.showStyledModal(o.title || 'Add a note', content, [
      { text: o.cancelLabel || 'Cancel', style: 'ghost', onClick: () => finish(null) },
      { text: o.confirmLabel || 'Send', style: o.confirmStyle || 'primary',
        onClick: () => {
          const ta = document.getElementById(id);
          finish(((ta && ta.value) || '').trim());
        } },
    ], { size: 'sm', tone: o.tone });

    // Closing with the X or Escape is a cancel, not an empty note — the
    // modal's own buttons are the only paths that proceed.
    const overlay = document.querySelector('.gfm-modal-overlay');
    if (overlay) {
      const obs = new MutationObserver(() => {
        if (!document.body.contains(overlay)) { obs.disconnect(); finish(null); }
      });
      obs.observe(document.body, { childList: true, subtree: true });
    }
  });
};

window.askForPreferredNote = function () {
  return new Promise((resolve) => {
    if (typeof window.showStyledModal !== 'function') { resolve(''); return; }
    const id = 'prefNoteBox';
    const content =
      '<p style="margin:0 0 10px;font-size:0.86rem;line-height:1.6;color:#cbd5e1;">' +
        'Want to add a note? Venues see this next to your request — a line about ' +
        'who you are, where they might have seen you, or what you play.' +
      '</p>' +
      '<textarea id="' + id + '" rows="4" maxlength="1000" ' +
        'placeholder="Optional — e.g. We played your Thursday series last summer. 4-piece, we bring our own PA." ' +
        'style="width:100%;box-sizing:border-box;padding:10px 12px;border-radius:7px;' +
        'border:1px solid rgba(255,255,255,0.14);background:#0f172a;color:#e2e8f0;' +
        'font-family:inherit;font-size:0.85rem;resize:vertical;"></textarea>';

    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); } };

    window.showStyledModal('Ask for preferred status', content, [
      { text: 'Cancel', style: 'ghost', onClick: () => finish(null) },
      { text: 'Send request', style: 'primary', onClick: () => {
          const ta = document.getElementById(id);
          finish(((ta && ta.value) || '').trim());
      } },
    ], { size: 'sm' });

    // Closing with the X or Escape is a cancel, not an empty note — the
    // modal's own buttons are the only paths that send.
    const overlay = document.querySelector('.gfm-modal-overlay');
    if (overlay) {
      const obs = new MutationObserver(() => {
        if (!document.body.contains(overlay)) { obs.disconnect(); finish(null); }
      });
      obs.observe(document.body, { childList: true, subtree: true });
    }
  });
};
