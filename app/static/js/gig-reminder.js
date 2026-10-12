/* Remind artists about one open gig.
 *
 * The venue could already blast gigs — but only in the modal that appears
 * immediately after bulk creation, and never again. The calendar bubble
 * has been telling venues to "check Email Center to blast this gig",
 * which the Email Center cannot do: it is a free-text broadcast to
 * hand-picked preferred artists, not a gig blast. This closes that.
 *
 * The dialog shows how many artists each group would actually reach
 * before anything is sent, and disables a group that is still cooling
 * down — asking someone to write a note and then refusing to send it is
 * the worst order to do those two things in.
 *
 * Backend: backend/routes/gig_reminders.py
 */
(function () {
  'use strict';

  const BTN_ID = 'gigRemindBtn';
  let _preview = null;
  let _gig = null;

  const esc = (t) => String(t == null ? '' : t)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');

  function relTime(iso) {
    if (!iso) return '';
    const then = new Date(iso.endsWith('Z') ? iso : iso + 'Z');
    const hrs = Math.max(0, Math.round((then - Date.now()) / 36e5));
    if (hrs < 1) return 'shortly';
    if (hrs < 48) return `in ${hrs} hour${hrs === 1 ? '' : 's'}`;
    return `in ${Math.round(hrs / 24)} days`;
  }

  /* Where the button goes.
   *
   * Not `.modal-actions`: for an OPEN gig the modal is the long "Edit
   * Gig" form, and that container sits at the very bottom of it — the
   * button rendered a screen and a half below the fold, which is
   * indistinguishable from not existing.
   *
   * `#venue-blast-banner` is the nicest home when there is one: it is the
   * block already telling the venue what went out and when the next
   * automatic blast fires, which is exactly the moment someone decides
   * not to wait. But it is conditional — no banner on a held gig, a gig
   * with a live waitlist, or one with no blast sent and none scheduled —
   * so it cannot be the only host or the button vanishes on most gigs.
   *
   * `.modal-section` is the anchor the banner itself is positioned
   * against, and it is present for every gig. Falling back to it means
   * the button lands in the same place either way.
   */
  function findHost(staleBanner, timeoutMs = 6000) {
    const start = Date.now();
    return new Promise((resolve) => {
      (function look() {
        const banner = document.getElementById('venue-blast-banner');
        // Must be a banner built for THIS gig. `sync()` runs at the top of
        // openGigModal, while the previous gig's banner is still on the
        // page — attaching to that one worked exactly once, because the
        // modal then re-rendered and replaced the banner, taking the
        // button with it. Hence: button on the first gig you open, and
        // never again until a reload.
        if (banner && banner !== staleBanner) return resolve({ el: banner, mode: 'append' });
        const section = document.querySelector('#gigModal .modal-section');
        // Give the banner a moment to appear before settling for the
        // section — it is rendered after the modal's data arrives.
        if (section && Date.now() - start > 1200)
          return resolve({ el: section, mode: 'before' });
        if (Date.now() - start > timeoutMs) {
          const actions = document.querySelector('#gigModal .modal-actions');
          return resolve(actions ? { el: actions, mode: 'prepend' } : null);
        }
        setTimeout(look, 120);
      })();
    });
  }

  /* Called from openGigModal.
   *
   * Shown on EVERY open gig. Cooldowns are explained in the dialog, not
   * expressed by hiding the control: a button that is sometimes missing
   * teaches people it is unreliable, where a button that opens and says
   * "you reminded them yesterday, you can send again tomorrow" teaches
   * them how it works.
   */
  async function sync(gig) {
    _gig = gig || null;
    const old = document.getElementById(BTN_ID);
    if (old) old.remove();
    const wrap = document.getElementById(BTN_ID + 'Wrap');
    if (wrap) wrap.remove();

    // `status === 'open'` is not enough on its own: a gig nobody booked
    // stays open until the scheduler prunes it two days after the date.
    const stale = gig && gig.date &&
      String(gig.date).slice(0, 10) < new Date(Date.now() - 864e5).toISOString().slice(0, 10);
    if (!gig || !gig.id || stale ||
        String(gig.status || '').toLowerCase() !== 'open') return;

    const gigAtCall = gig.id;
    const host = await findHost(document.getElementById('venue-blast-banner'));
    // The venue clicked a different gig while we were waiting.
    if (!host || !_gig || _gig.id !== gigAtCall) return;
    if (document.getElementById(BTN_ID)) return;

    const btn = document.createElement('button');
    btn.id = BTN_ID;
    btn.type = 'button';
    btn.textContent = 'Remind Artists Now';
    btn.style.cssText =
      'padding:7px 14px;font-size:0.78rem;font-weight:600;cursor:pointer;' +
      'border-radius:6px;background:rgba(6,182,212,0.18);color:#06b6d4;' +
      'border:1px solid rgba(6,182,212,0.45);';
    btn.onclick = openDialog;

    if (host.mode === 'append') {
      btn.style.marginTop = '10px';
      host.el.appendChild(btn);
    } else if (host.mode === 'prepend') {
      host.el.insertBefore(btn, host.el.firstChild);
    } else {
      const box = document.createElement('div');
      box.id = BTN_ID + 'Wrap';
      box.style.cssText = 'margin: 0 0 16px 0;';
      box.appendChild(btn);
      host.el.insertAdjacentElement('beforebegin', box);
    }

    // `light=1`: just the decline count and the cooldown. Building the
    // full recipient list is several queries per artist, and this runs on
    // every gig-modal open — the dialog asks for the real thing when it
    // actually opens.
    try {
      const r = await window.apiGetSafe(
        `/api/venues/${window.venueId || gig.venue_id}/gigs/${gig.id}/reminder-preview?light=1`);
      if (!document.getElementById(BTN_ID)) return;
      // A date already gone is the one case worth hiding for: there is
      // nothing left to fill and no message that would make sense.
      if (r && r.is_past) {
        btn.remove();
        const w = document.getElementById(BTN_ID + 'Wrap');
        if (w) w.remove();
        return;
      }
      if (r && r.declined_count > 0) {
        btn.textContent = `Remind Artists Now · ${r.declined_count} said no`;
        btn.title = `${r.declined_count} artist${r.declined_count === 1 ? ' has' : 's have'} ` +
                    `said they can't play this date.`;
      }
    } catch (e) { /* the button still works without the badge */ }
  }

  function closeDialog() {
    const ov = document.getElementById('gigRemindOverlay');
    if (ov) ov.remove();
  }

  async function openDialog() {
    if (!_gig) return;
    const vid = window.venueId || _gig.venue_id;
    closeDialog();

    try {
      _preview = await window.apiGetSafe(
        `/api/venues/${vid}/gigs/${_gig.id}/reminder-preview`);
    } catch (e) {
      alert(e.message || 'Could not load the reminder details.');
      return;
    }
    const p = _preview;
    const cp = p.cooldown.preferred, cr = p.cooldown.radius;

    const row = (id, label, count, cool, sub) => `
      <label style="display:flex;gap:10px;align-items:flex-start;padding:12px;
                    border:1px solid var(--border,#2d3548);border-radius:8px;
                    margin-bottom:10px;cursor:${cool.allowed ? 'pointer' : 'not-allowed'};
                    opacity:${cool.allowed ? 1 : 0.55};">
        <input type="checkbox" id="${id}" ${cool.allowed ? '' : 'disabled'}
               style="accent-color:#06b6d4;margin-top:2px;">
        <span style="flex:1;">
          <span style="display:block;color:#e2e8f0;font-size:0.9rem;font-weight:600;">
            ${label} <span style="color:#06b6d4;font-weight:500;">· ${count} artist${count === 1 ? '' : 's'}</span>
          </span>
          <span style="display:block;color:var(--text-gray,#94a3b8);font-size:0.76rem;margin-top:3px;">
            ${cool.allowed ? sub : (cool.last_source === 'cancellation'
                ? `Already emailed when a slot opened up — you can send again ${relTime(cool.next_allowed)}.`
                : `Already reminded — you can send again ${relTime(cool.next_allowed)}.`)}
          </span>
        </span>
      </label>`;

    const ov = document.createElement('div');
    ov.id = 'gigRemindOverlay';
    ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.65);z-index:20000;' +
                       'display:flex;align-items:center;justify-content:center;padding:20px;';
    ov.innerHTML = `
      <div style="background:var(--card,#1a1f2e);border:1px solid var(--border,#2d3548);
                  border-radius:12px;max-width:470px;width:100%;max-height:90vh;
                  overflow-y:auto;padding:22px;">
        <div style="font-size:1.05rem;font-weight:600;color:#e2e8f0;margin-bottom:4px;">
          Remind artists about this gig
        </div>
        <div style="font-size:0.78rem;color:var(--text-gray,#94a3b8);margin-bottom:16px;">
          ${esc(p.date_label || p.date)} · ${p.open_slots} open slot${p.open_slots === 1 ? '' : 's'}
        </div>

        ${row('remPreferred', 'Your preferred artists', p.counts.preferred, cp,
              'Artists you have already approved.')}
        ${row('remRadius', `Every artist within ${p.radius_miles} miles`, p.counts.radius, cr,
              'Artists near you who are not preferred yet.')}

        <div style="font-size:0.7rem;font-weight:700;color:var(--cyan,#06b6d4);
                    text-transform:uppercase;letter-spacing:.05em;margin:16px 0 6px;">
          Your message
        </div>
        <textarea id="remNote" rows="4" maxlength="1200"
                  style="width:100%;background:rgba(0,0,0,0.25);color:#e2e8f0;
                         border:1px solid var(--border,#2d3548);border-radius:8px;
                         padding:10px;font-size:0.86rem;font-family:inherit;
                         resize:vertical;">${esc(p.suggested_note)}</textarea>
        <div style="font-size:0.7rem;color:var(--text-gray,#64748b);margin-top:6px;line-height:1.5;">
          The date, times and pay are added automatically. Every artist also gets a
          &ldquo;can&rsquo;t play this one&rdquo; button &mdash; if they use it, nothing
          emails them about this date again.
        </div>
        ${p.declined_count ? `
        <div style="margin-top:12px;padding:10px 12px;border-radius:8px;
                    background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.3);
                    font-size:0.78rem;color:#fbbf24;line-height:1.5;">
          ${p.declined_count} artist${p.declined_count === 1 ? ' has' : 's have'} said
          they can&rsquo;t play this date. If that keeps happening, the pay or the day
          may be the problem rather than the reach.
        </div>` : ''}

        <div id="remError" style="display:none;margin-top:12px;padding:10px 12px;
                                  border-radius:8px;background:rgba(239,68,68,0.12);
                                  border:1px solid rgba(239,68,68,0.35);color:#fca5a5;
                                  font-size:0.8rem;line-height:1.5;"></div>

        <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:18px;">
          <button type="button" id="remCancel" class="btn">Cancel</button>
          <button type="button" id="remSend" class="btn primary">Send Reminder</button>
        </div>
      </div>`;
    document.body.appendChild(ov);
    ov.addEventListener('click', (e) => { if (e.target === ov) closeDialog(); });
    ov.querySelector('#remCancel').onclick = closeDialog;
    if (cp.allowed) ov.querySelector('#remPreferred').checked = true;

    ov.querySelector('#remSend').onclick = async () => {
      const pref = ov.querySelector('#remPreferred').checked;
      const rad = ov.querySelector('#remRadius').checked;
      const err = ov.querySelector('#remError');
      const show = (m) => { err.textContent = m; err.style.display = 'block'; };
      if (!pref && !rad) return show('Pick at least one group to remind.');

      const btn = ov.querySelector('#remSend');
      btn.disabled = true;
      btn.textContent = 'Sending…';
      try {
        const res = await window.apiPostSafe(
          `/api/venues/${vid}/gigs/${_gig.id}/remind`,
          { preferred: pref, radius: rad, note: ov.querySelector('#remNote').value });
        closeDialog();
        _preview = null;
        // Sending runs in the background, so this reports what was
        // queued. `artists` is acts, `emails` is inboxes — a band with
        // three people handling bookings is one act and three emails,
        // and the act count is what the venue is actually asking about.
        const acts = res.artists || 0;
        const msg = acts
          ? `Reminder on its way to ${acts} artist${acts === 1 ? '' : 's'}.`
          : 'Nobody was eligible for this reminder.';
        if (typeof window.showToast === 'function') window.showToast(msg);
        else alert(msg);
      } catch (e) {
        btn.disabled = false;
        btn.textContent = 'Send Reminder';
        show(e.message || 'Could not send the reminder.');
      }
    };
  }

  window.GigReminder = { sync, openDialog };
})();
