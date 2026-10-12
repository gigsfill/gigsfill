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

  /* The button lives in the page (venue-create-gigs.html, #gigRemindRow).
   *
   * Three earlier versions injected it into the DOM and all three failed
   * the same way. `.modal-actions` put it a screen and a half below the
   * fold on the Edit Gig form. `#venue-blast-banner` looked right but is
   * rebuilt on every open, and `sync()` runs while the PREVIOUS gig's
   * banner is still on the page — so the button attached to a node that
   * was about to be replaced, appeared on the first gig opened and never
   * again. Waiting for a fresh banner fixed that case and still left the
   * button dependent on an element that does not exist for held gigs or
   * gigs with a live waitlist.
   *
   * Static markup ends the whole class of problem: nothing races, nothing
   * rebuilds it, and this function only decides whether to show it.
   */
  async function sync(gig) {
    _gig = gig || null;
    const row = document.getElementById('gigRemindRow');
    const btn = document.getElementById(BTN_ID);
    const hint = document.getElementById('gigRemindHint');
    if (!row || !btn) return;

    row.hidden = true;
    btn.textContent = 'Remind Artists Now';
    btn.title = '';
    if (hint) { hint.textContent = ''; hint.style.color = ''; }
    btn.onclick = openDialog;

    // `status === 'open'` is not enough on its own: a gig nobody booked
    // stays open until the scheduler prunes it two days after the date.
    const stale = gig && gig.date &&
      String(gig.date).slice(0, 10) < new Date(Date.now() - 864e5).toISOString().slice(0, 10);
    if (!gig || !gig.id || stale ||
        String(gig.status || '').toLowerCase() !== 'open') return;

    // Shown on EVERY open gig. A cooldown is reported inside the dialog,
    // never by hiding the control: a button that is sometimes missing
    // teaches people it is unreliable, where one that opens and says
    // "you reminded them yesterday" teaches them how it works.
    row.hidden = false;

    const gigAtCall = gig.id;
    try {
      const r = await window.apiGetSafe(
        `/api/venues/${window.venueId || gig.venue_id}/gigs/${gig.id}/reminder-preview?light=1`);
      if (!_gig || _gig.id !== gigAtCall) return;   // they clicked another gig
      // A date already gone is the one case worth hiding for: nothing
      // left to fill, and no message that would make sense.
      if (r && r.is_past) { row.hidden = true; return; }
      if (r && r.declined_count > 0 && hint) {
        hint.textContent = `${r.declined_count} artist${r.declined_count === 1 ? '' : 's'} ` +
                           `said they can't play this date`;
      }
    } catch (e) { /* the button still works without the hint */ }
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

    // Up to four names, then "and N more" — enough to recognise who is
    // being contacted without turning the dialog into a list.
    const nameList = (arr) => {
      if (!arr || !arr.length) return '';
      if (arr.length <= 4) return arr.join(', ');
      return arr.slice(0, 4).join(', ') + ` and ${arr.length - 4} more`;
    };

    const row = (id, label, count, cool, sub, who) => `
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
          ${who ? `<span style="display:block;color:#e2e8f0;font-size:0.76rem;margin-top:3px;">
            ${esc(who)}
          </span>` : ''}
          <span style="display:block;color:var(--text-gray,#94a3b8);font-size:0.76rem;margin-top:3px;">
            ${cool.allowed ? sub : (cool.last_source === 'cancellation'
                ? `Already emailed when a slot opened up — you can send again ${relTime(cool.next_allowed)}.`
                : `Already reminded — you can send again ${relTime(cool.next_allowed)}.`)}
          </span>
        </span>
      </label>`;

    const note = (tone, text) => {
      const c = tone === 'amber'
        ? ['rgba(245,158,11,0.1)', 'rgba(245,158,11,0.3)', '#fbbf24']
        : ['rgba(148,163,184,0.1)', 'rgba(148,163,184,0.25)', '#94a3b8'];
      return `<div style="margin:-2px 0 12px;padding:10px 12px;border-radius:8px;
                   background:${c[0]};border:1px solid ${c[1]};font-size:0.76rem;
                   color:${c[2]};line-height:1.5;">${text}</div>`;
    };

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
              'Artists you have already approved.',
              nameList((p.names || {}).preferred))}
        ${row('remRadius', `Every artist within ${p.radius_miles} miles`, p.counts.radius, cr,
              'Artists near you who are not preferred yet. Opens this gig to all of them.',
              nameList((p.names || {}).radius))}

        ${/* Frequency limit — described, not invented.
              The reminder follows the venue's own notice window for this
              lead time: if their 1-week notice waives the limit, so does
              this, and if their 4-week notice keeps it, so does this.
              All the popup has to do is say which one is in force. */''}
        ${(() => {
          const w = p.window, fd = p.frequency_days;
          if (!fd) return '';                       // no limit configured
          if (p.frequency_already_waived) return note('grey',
            `This gig is already open to all artists, so your ${fd}-day frequency limit isn't in effect for it.`);
          const ex = p.excluded || {};
          const freqWho = nameList(ex.frequency);
          const offWho = nameList(ex.unavailable);
          const offLine = offWho
            ? ` <br><span style="opacity:.9;">${esc(offWho)} ${ex.unavailable.length === 1 ? 'has' : 'have'} nobody free that night, so they aren't counted either.</span>`
            : '';
          if (!w) return (p.frequency_blocked || offWho) ? note('amber',
            `${freqWho ? `${esc(freqWho)} played here within ${fd} days and can't book this one, so they're not counted above. No notice window covers this date, so your frequency limit stands.` : ''}${offLine}`) : '';
          if (w.waives) return note('grey',
            `This gig is ${w.days_until} day${w.days_until === 1 ? '' : 's'} out, inside your ${w.label} notice. Those settings waive your ${fd}-day frequency limit, so an act that played here recently is still included.` + offLine);
          return note('amber',
            `This gig is ${w.days_until} day${w.days_until === 1 ? '' : 's'} out, inside your ${w.label} notice, and those settings keep your ${fd}-day frequency limit.` +
            (freqWho
              ? ` ${esc(freqWho)} played here within ${fd} days, so they can't book this one and aren't counted above. Reminding everyone nearby opens the gig to all artists, which lifts the limit.`
              : '') + offLine);
        })()}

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
        // Confirm next to the button that was clicked, not in a toast.
        // The dialog is gone by now, so the acknowledgement has to live
        // where the person's attention already is — and it stays put
        // rather than timing out, so it is still there if they look back.
        const hint = document.getElementById('gigRemindHint');
        if (hint) {
          hint.textContent = (res.artists || 0) ? '\u2713 Sent' : 'Nobody was eligible';
          hint.style.color = (res.artists || 0) ? '#22c55e' : 'var(--text-gray,#94a3b8)';
        }
      } catch (e) {
        btn.disabled = false;
        btn.textContent = 'Send Reminder';
        show(e.message || 'Could not send the reminder.');
      }
    };
  }

  /* Hook ourselves onto openGigModal rather than relying only on the
     call site inside venue.create-gigs.js.
     
     That file is 252KB and cached for a day, and the `?v=` on it was not
     bumped when the call site was added — so returning browsers kept
     serving the copy without it and the button never appeared for
     anyone but a fresh session. Every headless test passed because a new
     browser context has no cache.
     
     Wrapping the global here means this feature owns its own trigger:
     changing it never requires touching the big file again, and a stale
     copy of that file can no longer switch the feature off. The inline
     call stays too — `sync()` is idempotent, so running twice is
     harmless and either path alone is enough. */
  (function hookOpenGigModal() {
    let tries = 0;
    (function look() {
      const fn = window.openGigModal;
      if (typeof fn === 'function' && !fn.__gigReminderWrapped) {
        const wrapped = function (gig) {
          try { sync(gig); } catch (e) { /* never block the modal */ }
          return fn.apply(this, arguments);
        };
        wrapped.__gigReminderWrapped = true;
        window.openGigModal = wrapped;
        return;
      }
      if (++tries < 80) setTimeout(look, 150);   // ~12s, then give up
    })();
  })();

  window.GigReminder = { sync, openDialog };
})();
