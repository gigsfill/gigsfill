/* A Yes/No question is a button, not a dropdown.
 *
 * 2026-12-15, the owner: *"any Yes/No dropdowns, lets change these to
 * just buttons that togglt back and forth, no reason for dropdown menue
 * on these"*. There are thirteen of them and they are all the same four
 * questions about the room -- Stage, Sound Equipment, Sound Engineer,
 * Lighting -- asked on three pages plus the per-gig override panel.
 *
 * WHY THIS IS AN ENHANCEMENT AND NOT A MARKUP CHANGE.
 *
 * The thirteen selects do not agree on their values. `venue-edit.html`
 * and `gig-spec-overrides.js` use "false"/"true"; `signup-new.html` and
 * the venue modal in `user-profile.html` use "0"/"1". They are read by
 * roughly forty call sites spelled `=== "true"`, `=== '1'` and
 * `parseInt(...)`, they are WRITTEN by bare `.value =` assignments that
 * fire no event, and four of them carry an inline `onchange` that
 * reveals a details panel. Swapping the markup for buttons would mean
 * touching every one of those, and the ones missed are the ones nobody
 * tests.
 *
 * So the <select> stays, as the value. It is hidden, a button is drawn
 * beside it, and:
 *
 *   * every existing READER keeps working, because it still reads a
 *     real <select>'s `.value`, in that select's own spelling;
 *   * every existing WRITER keeps working -- and the `value` property
 *     is intercepted per element so a write repaints the button, which
 *     a MutationObserver cannot do (`.value` is a property, not an
 *     attribute);
 *   * pressing the button dispatches a real bubbling `change`, so the
 *     inline `onchange="toggleStageDetails()"` handlers and
 *     `venue.edit.js`'s own `addEventListener("change", ...)` fire
 *     exactly as they did for the dropdown.
 *
 * ONE MODULE, not a copy per page, for the reason `gf-taxonomy.js` and
 * `cooldownText` exist: the Styles list was pasted into four files and
 * took six edits to change one word.
 *
 * COLOUR IS THE SECOND CUE. The owner is colour-blind, so the button
 * says "Yes" or "No" in words and the tint only agrees with it. The
 * greens and reds are the pair this tree already uses for an answer
 * (`.gig.open` / `.gig.booked`), and the fill decides the text colour:
 * black on the green, white on the red.
 */
(function () {
  'use strict';

  var FLAG = '__gfYesNoDone';

  /* ── styles, injected here rather than added to three stylesheets ──
     Same pattern as `user-dropdown.js`: the module is the only thing
     that needs them, and a page that loads it cannot then be missing
     them. */
  var CSS = [
    '.gf-yesno{',
    '  display:inline-flex;align-items:center;justify-content:center;gap:6px;',
    '  min-width:72px;min-height:36px;padding:7px 14px;',
    '  border-radius:6px;cursor:pointer;',
    "  font:600 0.8125rem/1 'Inter',-apple-system,sans-serif;",
    '  border:1px solid transparent;transition:background .15s ease,border-color .15s ease;',
    '}',
    /* Yes and No are an ANSWER, so they are solid -- the same rule the
       availability buttons follow. */
    '.gf-yesno[aria-checked="true"]{background:#10b981;border-color:#10b981;color:#000000;}',
    '.gf-yesno[aria-checked="false"]{background:#ef4444;border-color:#ef4444;color:#ffffff;}',
    '.gf-yesno:hover{filter:brightness(1.08);}',
    '.gf-yesno:focus-visible{outline:2px solid #a855f7;outline-offset:2px;}',
    '.gf-yesno[disabled]{opacity:.5;cursor:not-allowed;}',
    /* The arrows say "this flips" -- the one thing a dropdown's chevron
       used to say that a plain label does not. */
    '.gf-yesno .gf-yesno-swap{font-size:0.7rem;opacity:.75;}',
    /* A finger needs 44px. `mobile.css` only reaches `.btn` and
       `button.tab`, and this is neither -- the same miss the admin Demo
       card and the PRO Upload buttons each shipped with. */
    '@media (pointer: coarse){.gf-yesno{min-height:44px;}}'
  ].join('\n');

  function injectCss() {
    if (document.getElementById('gf-yesno-css')) return;
    var el = document.createElement('style');
    el.id = 'gf-yesno-css';
    el.textContent = CSS;
    (document.head || document.documentElement).appendChild(el);
  }

  /* ── is this one of ours? ──────────────────────────────────────────
     Exactly two options, labelled Yes and No in some order. The VALUES
     are deliberately not inspected: that is the whole point, since the
     four pages disagree about them. A select with a blank placeholder
     is left alone -- three states cannot be a two-state button, and
     collapsing one would silently discard "not answered". */
  function isYesNo(sel) {
    if (!sel || sel.multiple || sel.options.length !== 2) return false;
    var a = (sel.options[0].textContent || '').trim().toLowerCase();
    var b = (sel.options[1].textContent || '').trim().toLowerCase();
    return (a === 'yes' && b === 'no') || (a === 'no' && b === 'yes');
  }

  function yesIndex(sel) {
    return (sel.options[0].textContent || '').trim().toLowerCase() === 'yes' ? 0 : 1;
  }

  function isYes(sel) {
    return sel.selectedIndex === yesIndex(sel);
  }

  function paint(sel, btn) {
    var on = isYes(sel);
    btn.setAttribute('aria-checked', on ? 'true' : 'false');
    btn.innerHTML = '';
    var word = document.createElement('span');
    word.textContent = on ? 'Yes' : 'No';
    var swap = document.createElement('span');
    swap.className = 'gf-yesno-swap';
    swap.textContent = '⇄';
    swap.setAttribute('aria-hidden', 'true');
    btn.appendChild(word);
    btn.appendChild(swap);
    btn.title = on
      ? 'Yes — press to change to No'
      : 'No — press to change to Yes';
    btn.disabled = !!sel.disabled;
  }

  function enhance(sel) {
    if (!sel || sel[FLAG] || !isYesNo(sel)) return false;
    sel[FLAG] = true;

    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'gf-yesno';
    btn.setAttribute('role', 'switch');
    /* The <select> keeps the id every reader uses, so the button borrows
       its accessible name from whatever labels it rather than stealing
       the id. */
    if (sel.id) btn.setAttribute('data-for', sel.id);
    var lbl = sel.id
      ? document.querySelector('label[for="' + sel.id + '"]') : null;
    if (lbl && lbl.textContent.trim()) {
      btn.setAttribute('aria-label', lbl.textContent.trim());
    }

    /* Carry the select's own layout across: several of these sit in a
       flex row as `style="flex: 1"` or with a width, and a button that
       does not inherit that re-flows the row it is in. */
    if (sel.style && sel.style.flex) btn.style.flex = sel.style.flex;
    if (sel.className) btn.setAttribute('data-select-class', sel.className);

    sel.style.display = 'none';
    sel.setAttribute('aria-hidden', 'true');
    sel.tabIndex = -1;
    if (sel.parentNode) sel.parentNode.insertBefore(btn, sel.nextSibling);

    btn.addEventListener('click', function (ev) {
      ev.preventDefault();
      if (sel.disabled) return;
      /* selectedIndex, not `.value` -- the values differ per page and
         this module must never need to know them. */
      sel.selectedIndex = sel.selectedIndex === 0 ? 1 : 0;
      paint(sel, btn);
      /* A real bubbling `change`, so the inline onchange handlers and
         every addEventListener('change') see exactly what the dropdown
         used to give them. */
      try {
        sel.dispatchEvent(new Event('change', { bubbles: true }));
      } catch (e) {
        var legacy = document.createEvent('HTMLEvents');
        legacy.initEvent('change', true, false);
        sel.dispatchEvent(legacy);
      }
    });

    /* ── repaint when somebody else writes the value ────────────────
       Population is a bare `sel.value = venueData.x ? "true" : "false"`
       with no event -- see `venue.edit.js:565` and
       `user-profile.js:1826`. A MutationObserver cannot see it, because
       `value` and `selectedIndex` are properties rather than
       attributes. So both are intercepted ON THIS ELEMENT, delegating
       to the prototype's own accessors so the select keeps behaving
       like a select. */
    try {
      var proto = Object.getPrototypeOf(sel);
      ['value', 'selectedIndex'].forEach(function (prop) {
        var d = Object.getOwnPropertyDescriptor(proto, prop)
             || Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, prop);
        if (!d || !d.get || !d.set) return;
        Object.defineProperty(sel, prop, {
          configurable: true,
          enumerable: false,
          get: function () { return d.get.call(this); },
          set: function (v) { d.set.call(this, v); paint(sel, btn); }
        });
      });
    } catch (e) {
      /* Without the interception the button can go stale against a
         programmatic write. Still better than no button, and the
         `change` path is unaffected. */
      console.warn('gf-yesno: value interception unavailable', e);
    }

    paint(sel, btn);
    return true;
  }

  function scan(root) {
    injectCss();
    var n = 0;
    var scope = root || document;
    var list = scope.querySelectorAll ? scope.querySelectorAll('select') : [];
    for (var i = 0; i < list.length; i++) {
      if (enhance(list[i])) n++;
    }
    return n;
  }

  window.gfYesNoToggle = {
    scan: scan,
    enhance: enhance,
    isYesNo: isYesNo
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { scan(); });
  } else {
    scan();
  }
})();
