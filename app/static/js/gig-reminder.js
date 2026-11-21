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

    // 2026-11-20: and never on an unpublished gig. A draft is
    // `status='open'` by design, so the line above lets one through --
    // and reminding artists about a gig they cannot see or book is the
    // same category as the past-date case handled below ("nothing left
    // to fill, and no message that would make sense"). The endpoint
    // refuses it as well; this just stops offering it.
    if (Number(gig.is_draft) === 1) return;

    /* 2026-11-21, the owner: *"Still seeing the 'Remind Artists Now'
     * button at the top... Since this venue is using the different
     * process, these blasts should not be sent out, they should not be on
     * the gig modals, etc."*
     *
     * The reminder's whole message is "this date is still open -- book
     * it", and at a hand-booking venue the platform then refuses to let
     * them: `block_direct_booking` answers 409. The venue fills the date
     * from the availability list on this same modal instead.
     *
     * Read off the gig, like the draft check above, and for the same
     * reason: `GET /api/venues/{id}/gigs` stamps `venue_books` on every
     * row, so the decision is made before the first paint. A page-level
     * fetch would race the first bubble click, and the failure would be
     * the button flashing up on exactly the venue that complained about
     * it. `POST .../remind` refuses it too; this half just stops
     * offering. */
    if (Number(gig.venue_books) === 1) return;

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

    const row = (id, label, count, cool, sub) => `
      <label style="display:flex;gap:10px;align-items:flex-start;padding:12px;
                    border:1px solid var(--border,#2d3548);border-radius:8px;
                    margin-bottom:10px;cursor:${cool.allowed ? 'pointer' : 'not-allowed'};
                    opacity:${cool.allowed ? 1 : 0.55};">
        <input type="checkbox" id="${id}" ${cool.allowed ? '' : 'disabled'}
               style="accent-color:#06b6d4;margin-top:2px;">
        <span style="flex:1;">
          <span style="display:block;color:#e2e8f0;font-size:0.9rem;font-weight:600;">
            ${label} <button type="button" class="_rem-who" data-aud="${id === 'remPreferred' ? 'preferred' : 'radius'}"
                     title="See exactly who would be emailed"
                     style="background:none;border:none;padding:0;font:inherit;font-weight:500;
                            color:#06b6d4;cursor:pointer;text-decoration:underline;
                            text-underline-offset:2px;">· ${count} artist${count === 1 ? '' : 's'}</button>
          </span>
          <span style="display:block;color:var(--text-gray,#94a3b8);font-size:0.76rem;margin-top:3px;">
            ${cool.allowed ? sub : (cool.last_source === 'cancellation'
                ? `Already emailed when a slot opened up — you can send again ${relTime(cool.next_allowed)}.`
                : `Already reminded — you can send again ${relTime(cool.next_allowed)}.`)}
          </span>
        </span>
      </label>`;

    /* Who is actually getting this.
     *
     * 2026-11-12, after a demo venue aimed a reminder at real artists:
     * "the venue can see all the artists on the list... and, a step
     * further would be a way for the user to uncheck an artist".
     *
     * Acts, not inboxes — a four-piece handled by three people is one row
     * and a "3 emails" note, because the venue is deciding about the act.
     * Unticking is remembered in `_excluded` across pages and audiences,
     * and goes to the send as `exclude_artist_ids`. */
    const _excluded = new Set();

    async function showRecipients(aud, page) {
      let data;
      try {
        data = await window.apiGetSafe(
          `/api/venues/${vid}/gigs/${_gig.id}/reminder-recipients` +
          `?audience=${encodeURIComponent(aud)}&page=${page || 1}`);
      } catch (e) {
        alert(e.message || 'Could not load the recipient list.');
        return;
      }
      const old = document.getElementById('gigRemindWho');
      if (old) old.remove();

      const redirect = data.delivery_redirected_to;
      const banner = redirect === false
        ? `<div style="margin-bottom:12px;padding:10px 12px;border-radius:8px;
                background:rgba(239,68,68,0.12);border:1px solid rgba(239,68,68,0.35);
                color:#fca5a5;font-size:0.76rem;line-height:1.5;">
             This is a demo venue and there is no admin address to send to, so
             <b>nothing would be emailed at all</b>.
           </div>`
        : (redirect
          ? `<div style="margin-bottom:12px;padding:10px 12px;border-radius:8px;
                  background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.3);
                  color:#fbbf24;font-size:0.76rem;line-height:1.5;">
               <b>Demo venue.</b> These are the real artists who match, but
               nothing is sent to them — every message goes to
               <b>${esc(redirect)}</b> instead.
             </div>`
          : '');

      const rows = (data.artists || []).map(a => {
        const on = !_excluded.has(a.artist_id);
        const extra = a.recipient_count > 1
          ? `<span style="color:#64748b;"> · ${a.recipient_count} emails</span>` : '';
        return `<label style="display:flex;gap:10px;align-items:flex-start;padding:9px 10px;
                     border-bottom:1px solid rgba(255,255,255,0.06);cursor:pointer;">
            <input type="checkbox" class="_rem-pick" data-id="${a.artist_id}"
                   ${on ? 'checked' : ''} style="accent-color:#06b6d4;margin-top:3px;">
            <span style="flex:1;min-width:0;">
              <span style="display:block;color:#e2e8f0;font-size:0.85rem;">
                ${esc(a.name)}${extra}</span>
              <span style="display:block;color:#94a3b8;font-size:0.72rem;
                           overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
                ${esc((a.emails || []).join(', '))}
                ${a.audience === 'preferred' ? ' · preferred' : ''}</span>
            </span>
          </label>`;
      }).join('') || `<div style="padding:16px;color:#94a3b8;font-size:0.82rem;">
                        Nobody matches this gig right now.</div>`;

      const pager = data.pages > 1
        ? `<div style="display:flex;align-items:center;justify-content:space-between;
                 gap:8px;margin-top:12px;font-size:0.78rem;color:#94a3b8;">
             <button type="button" id="_remPrev" ${data.page <= 1 ? 'disabled' : ''}
               style="padding:5px 12px;border-radius:6px;border:1px solid #2d3548;
                      background:none;color:${data.page <= 1 ? '#475569' : '#e2e8f0'};
                      cursor:${data.page <= 1 ? 'default' : 'pointer'};">Back</button>
             <span>Page ${data.page} of ${data.pages}</span>
             <button type="button" id="_remNext" ${data.page >= data.pages ? 'disabled' : ''}
               style="padding:5px 12px;border-radius:6px;border:1px solid #2d3548;
                      background:none;color:${data.page >= data.pages ? '#475569' : '#e2e8f0'};
                      cursor:${data.page >= data.pages ? 'default' : 'pointer'};">Next</button>
           </div>`
        : '';

      const w = document.createElement('div');
      w.id = 'gigRemindWho';
      w.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:20010;' +
                        'display:flex;align-items:center;justify-content:center;padding:20px;';
      w.innerHTML = `
        <div style="background:var(--card,#1a1f2e);border:1px solid var(--border,#2d3548);
                    border-radius:12px;max-width:460px;width:100%;max-height:85vh;
                    display:flex;flex-direction:column;padding:20px;">
          <div style="font-size:1rem;font-weight:600;color:#e2e8f0;margin-bottom:4px;">
            Who gets this reminder</div>
          <div style="font-size:0.76rem;color:#94a3b8;margin-bottom:12px;">
            ${data.total_acts} artist${data.total_acts === 1 ? '' : 's'} ·
            ${data.total_recipients} email${data.total_recipients === 1 ? '' : 's'} ·
            untick anyone you'd rather not contact
          </div>
          ${banner}
          <div style="flex:1;overflow-y:auto;border:1px solid rgba(255,255,255,0.08);
                      border-radius:8px;">${rows}</div>
          ${pager}
          <div style="display:flex;justify-content:flex-end;margin-top:14px;">
            <button type="button" id="_remWhoDone"
              style="padding:8px 18px;border-radius:6px;border:none;background:#06b6d4;
                     color:#06283a;font-weight:600;font-size:0.84rem;cursor:pointer;">Done</button>
          </div>
        </div>`;
      document.body.appendChild(w);

      // Remember every tick before leaving the page, or paging away and
      // back would silently restore people the venue had just removed.
      const remember = () => {
        w.querySelectorAll('._rem-pick').forEach(el => {
          const id = parseInt(el.dataset.id, 10);
          if (el.checked) _excluded.delete(id); else _excluded.add(id);
        });
      };
      w.addEventListener('change', e => {
        if (e.target.classList.contains('_rem-pick')) remember();
      });
      const go = (n) => { remember(); showRecipients(aud, n); };
      const prev = w.querySelector('#_remPrev'), next = w.querySelector('#_remNext');
      if (prev && data.page > 1) prev.onclick = () => go(data.page - 1);
      if (next && data.page < data.pages) next.onclick = () => go(data.page + 1);
      w.querySelector('#_remWhoDone').onclick = () => { remember(); w.remove(); };
      w.addEventListener('click', e => { if (e.target === w) { remember(); w.remove(); } });
    }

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
          Remind Artists About This Gig
        </div>
        <div style="font-size:0.78rem;color:var(--text-gray,#94a3b8);margin-bottom:16px;">
          ${esc(p.date_label || p.date)} · ${p.open_slots} open slot${p.open_slots === 1 ? '' : 's'}
        </div>

        ${row('remPreferred', 'Your preferred artists', p.counts.preferred, cp,
              'Artists you have already approved.')}
        ${row('remRadius', `Every artist within ${p.radius_miles} miles`, p.counts.radius, cr,
              'Artists near you who are not preferred yet. Opens this gig to all of them.')}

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
          // Counts and reasons, never a list of names: the reason is what
          // the bare number was missing, and a venue with thirty artists
          // in range does not want them enumerated.
          const ex = p.excluded || {};
          const nFreq = ex.frequency || 0, nOff = ex.unavailable || 0;
          const act = (k) => `${k} artist${k === 1 ? '' : 's'}`;
          const offLine = nOff
            ? ` ${act(nOff)} ${nOff === 1 ? 'has' : 'have'} nobody free that night and `
              + `${nOff === 1 ? "isn't" : "aren't"} counted above.`
            : '';
          if (!w) return (nFreq || nOff) ? note('amber',
            `${nFreq ? `${act(nFreq)} played here within ${fd} days and can't book this one, so ${nFreq === 1 ? "they're" : "they're"} not counted above. No notice window covers this date, so your frequency limit stands.` : ''}${offLine}`) : '';
          if (w.waives) return note('grey',
            `This gig is ${w.days_until} day${w.days_until === 1 ? '' : 's'} out, inside your ${w.label} notice. Those settings waive your ${fd}-day frequency limit, so artists who played here recently are still included.` + offLine);
          return note('amber',
            `This gig is ${w.days_until} day${w.days_until === 1 ? '' : 's'} out, inside your ${w.label} notice, and those settings keep your ${fd}-day frequency limit.` +
            (nFreq
              ? ` ${act(nFreq)} played here within ${fd} days, so they can't book this one and aren't counted above. Reminding everyone nearby opens the gig to all artists, which lifts the limit.`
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
          <button type="button" id="remCancel" class="btn ghost-outline">Cancel</button>
          <button type="button" id="remSend" class="btn primary">Send Reminder</button>
        </div>
      </div>`;
    document.body.appendChild(ov);
    ov.addEventListener('click', (e) => { if (e.target === ov) closeDialog(); });
    ov.querySelector('#remCancel').onclick = closeDialog;
    if (cp.allowed) ov.querySelector('#remPreferred').checked = true;

    // The counts are the way in to the recipient list. Clicking one must
    // not also toggle the checkbox it sits inside, which is what a button
    // inside a <label> does by default.
    ov.querySelectorAll('._rem-who').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        showRecipients(btn.dataset.aud, 1);
      });
    });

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
          { preferred: pref, radius: rad,
            note: ov.querySelector('#remNote').value,
            exclude_artist_ids: Array.from(_excluded) });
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
