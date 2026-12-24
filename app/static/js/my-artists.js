// v73: My Artists Component for Venue Create Gigs Page

// Audit fix (May 2026 part 7): HTML/attr escape helpers. Artist names + cities
// are user-controlled and were interpolated raw into innerHTML + inline onclick
// args (XSS sinks). _ma_esc neutralizes HTML; _ma_attr also escapes apostrophes
// + backslashes for inline event handler string args.
function _ma_esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}
function _ma_attr(s) {
  // Safe for JS-string-literal-in-HTML-attr (escape \, ', ", &lt;, &gt;).
  return String(s == null ? '' : s)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, '\\&#39;')
    .replace(/"/g, '\\&quot;')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

/* A log entry's handle, as `venue_artist_log._key` spells it
   (`cancellation:12`). It goes into an inline onclick as a quoted string,
   so it is reduced to the alphabet the server can actually produce rather
   than escaped -- nothing downstream needs a key that is not one, and a key
   that cannot be built is better than a key that breaks out of its quotes.
   An empty result means no Edit or Delete is drawn for that line, which is
   the safe way to be wrong here. */
function _ma_key(k) {
  const v = String(k == null ? '' : k);
  return /^[A-Za-z0-9_]+:[0-9]+$/.test(v) ? v : '';
}

class MyArtists {
  constructor(venueId) {
    this.venueId = venueId;
    this.artists = [];
    // Preferred AND pending: a request waiting on this venue is the one
    // thing on this screen that needs an answer, and until 2026-11-17 no
    // bubble turned it on (see the stat bubbles in render()).
    /* `invited` joins the default set (2026-12-02, the owner: *"after
       preferred request send by venue, that artist should be listed
       under My Artists ... and it should show the status, a Revoke
       button"*). The status has existed since 2026-09-29 and no
       venue-facing surface read it: the feed returns the row, this
       filter dropped it, and `statusBadge` had no branch for it -- so
       an artist the venue had just invited vanished from the one list
       that is meant to show the venue's relationships. It belongs ON
       by default for the same reason `pending` is: a relationship
       waiting on an ANSWER is the one the venue came here to see. */
    this.activeFilters = new Set(['preferred', 'pending', 'invited']);
    this.expandedArtists = new Set();
    this.showPastGigs = false; // Track if showing past gigs
    this.collapsedGigs = new Set(); // Track collapsed gig sections
    this.gigPages = {}; // Track current page per artist: { artistId: pageNumber }
    this.GIGS_PER_PAGE = 10;
    /* How many roster rows show before "Show N more" (2026-11-24). The
       Invited Artists section now sits under this list, and a venue with
       forty preferred acts would never have seen it. */
    this.PAGE = 10;
    this.showAll = false;
    this.init();
  }

  /* Expand / collapse the roster. Re-renders rather than toggling a
     class, because the row markup is built per artist by `renderArtist`
     and there is nothing in the DOM to un-hide. */
  toggleShowAll() {
    this.showAll = !this.showAll;
    this.render();
  }

  async init() {
    await this.loadArtists();
    
    // v73: Auto-expand preferred artists with gigs
    const expandPromises = [];
    this.artists.forEach(artist => {
      if (artist.preferred_status === 'approved') {
        const gigsCount = artist.gigs_count || 0;
        if (gigsCount > 0) {
          this.expandedArtists.add(artist.artist_id);
          expandPromises.push(this.expandArtist(artist.artist_id));
        }
      }
    });
    await Promise.all(expandPromises);
    
    this.render();
  }

  async loadArtists() {
    try {
      // Load preferred artists with their gigs
      const response = await fetch(`/api/venues/${this.venueId}/preferred-artists-with-gigs`, {
        credentials: 'include'
      });
      
      if (response.ok) {
        this.artists = await response.json();
        // v93: Auto-render after loading
        this.render();
      }
    } catch (error) {
      console.error("❌ v73: Error loading artists:", error);
    }
  }

  calculateStats() {
    const stats = {
      gigsBooked: 0,
      pastGigs: 0,
      preferred: 0,
      pending: 0,
      invited: 0,
      denied: 0,
      revoked: 0,
      nonPreferred: 0,
      banned: 0
    };
    
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    
    this.artists.forEach(artist => {
      if (artist.gigs_count > 0) stats.gigsBooked++;
      
      // Count past gigs
      if (artist.gigs) {
        artist.gigs.forEach(gig => {
          const [year, month, day] = gig.date.split('-');
          const gigDate = new Date(parseInt(year), parseInt(month) - 1, parseInt(day));
          gigDate.setHours(0, 0, 0, 0);
          if (gigDate < today) {
            stats.pastGigs++;
          }
        });
      }
      
      // A ban is tested FIRST, and on `is_banned` rather than only on the
      // status string. `ban_artist` hard-DELETEs the preferred_artists row,
      // so a banned artist normally arrives as the synthetic
      // `preferred_status: 'banned'` row the endpoint appends -- but a row
      // carrying BOTH would otherwise be counted under its old status, and
      // a banned artist would sit in the Preferred bubble.
      if (artist.is_banned || artist.preferred_status === 'banned') stats.banned++;
      else if (artist.preferred_status === 'approved') stats.preferred++;
      else if (artist.preferred_status === 'pending') stats.pending++;
      else if (artist.preferred_status === 'invited') stats.invited++;
      else if (artist.preferred_status === 'denied') stats.denied++;
      // 2026-11-20, the owner: *"venue side, My Artists, we should add
      // 'Preferred Status Revoked/Banned' and put these artists in this
      // button. that way venue user can always easily see who they've
      // revoked or banned."*
      //
      // No gigs_count requirement any more. The gate added in Part 10j
      // ("only counts those WITH gigs") meant a revoked artist who had
      // never played here was reachable by no bubble at all -- and that is
      // precisely the artist a venue has just revoked, so the one thing
      // the owner asked to always see was the one thing hidden.
      else if (artist.preferred_status === 'revoked') stats.revoked++;
      // Part 10k: non-preferred artists with gig history (no preferred row, not banned).
      else if (artist.preferred_status === 'non_preferred') { if ((artist.gigs_count || 0) > 0) stats.nonPreferred++; }
    });
    
    // The merged bubble's count. Derived rather than a third counter, so
    // `revoked` and `banned` stay separately available for the tooltip and
    // for anything that wants one of them alone.
    stats.revokedOrBanned = stats.revoked + stats.banned;

    return stats;
  }

  async toggleFilter(filter) {
    // Exclusive toggle - clicking activates the filter (or turns off if already active)
    if (this.activeFilters.has(filter)) {
      // Clicking active filter turns it off, shows all
      this.activeFilters.clear();
    } else {
      // Clicking inactive filter makes it the only active filter
      this.activeFilters.clear();
      this.activeFilters.add(filter);
    }
    
    // Always clear showPastGigs when changing filters
    this.showPastGigs = false;
    
    // Auto-expand artists with gigs based on filter
    this.expandedArtists.clear();
    const expandPromises = [];
    
    if (filter === 'preferred') {
      this.artists.forEach(artist => {
        if (artist.preferred_status === 'approved') {
          const gigsCount = artist.gigs_count || 0;
          if (gigsCount > 0) {
            this.expandedArtists.add(artist.artist_id);
            expandPromises.push(this.expandArtist(artist.artist_id));
          }
        }
      });
    } else if (filter === 'pastGigs') {
      // Show past gigs view
      this.showPastGigs = true;
      
      // Expand all artists with gigs
      this.artists.forEach(artist => {
        const gigsCount = artist.gigs_count || 0;
        if (gigsCount > 0) {
          this.expandedArtists.add(artist.artist_id);
          expandPromises.push(this.expandArtist(artist.artist_id));
        }
      });
    }
    
    await Promise.all(expandPromises);
    this.render();
  }

  async toggleArtist(artistId) {
    if (this.expandedArtists.has(artistId)) {
      this.expandedArtists.delete(artistId);
    } else {
      this.expandedArtists.add(artistId);
      // Load gigs if not already loaded
      await this.expandArtist(artistId);
    }
    this.render();
  }

  async expandArtist(artistId) {
    const artist = this.artists.find(a => a.artist_id === artistId);
    if (!artist || artist.gigs) return;
    
    try {
      const response = await fetch(`/api/artists/${artistId}/gigs-at-venue/${this.venueId}`, {
        credentials: 'include'
      });
      
      if (response.ok) {
        artist.gigs = await response.json();
      }
    } catch (error) {
      console.error(`❌ v73: Error loading gigs for artist ${artistId}:`, error);
    }
  }

  filterArtists() {
    if (this.activeFilters.size === 0) return [];
    
    return this.artists.filter(artist => {
      // A banned artist answers to the Revoked/Banned filter and to
      // nothing else. Without this the Preferred bubble could read 1 and
      // list 2: `calculateStats` tests the ban first, so the COUNT was
      // right while the list below still matched on `status ===
      // 'approved'`. Two places, one rule.
      const _banned = !!(artist.is_banned || artist.preferred_status === 'banned');
      if (_banned) {
        return this.activeFilters.has('revoked') || this.activeFilters.has('banned');
      }
      if (this.activeFilters.has('gigs') && artist.gigs_count > 0) return true;
      if (this.activeFilters.has('preferred') && artist.preferred_status === 'approved') return true;
      if (this.activeFilters.has('pending') && artist.preferred_status === 'pending') return true;
      if (this.activeFilters.has('invited') && artist.preferred_status === 'invited') return true;
      if (this.activeFilters.has('denied') && artist.preferred_status === 'denied') return true;
      // One filter behind the merged "Preferred Status Revoked/Banned"
      // bubble (2026-11-20). `banned` stays accepted as an alias so an
      // older caller that turns on that key still gets the same list.
      if ((this.activeFilters.has('revoked') || this.activeFilters.has('banned')) &&
          artist.preferred_status === 'revoked') return true;
      // Part 10k: non-preferred (guest) artists with gigs.
      if (this.activeFilters.has('nonPreferred') && artist.preferred_status === 'non_preferred' && (artist.gigs_count || 0) > 0) return true;
      // Show all artists with gigs for pastGigs filter
      if (this.activeFilters.has('pastGigs') && artist.gigs_count > 0) return true;
      return false;
    });
  }

  async approveArtist(artistId) {
    // Add loading state to button
    const btn = event?.target;
    const origText = btn ? btn.textContent : '';
    // 2026-10-08: optional note back to the artist. Asked for BEFORE the
    // button goes into its loading state, so a cancel leaves the row as it
    // was rather than stuck on "Approving...".
    let decisionNote = '';
    if (typeof window.askForOptionalNote === 'function') {
      const answer = await window.askForOptionalNote({
        title: 'Approve preferred status',
        blurb: "Want to send a note with the approval? The artist sees it with the good news.",
        placeholder: 'Optional — e.g. Welcome aboard. We book Thursdays about a month out.',
        confirmLabel: 'Approve',
      });
      if (answer === null) return;
      decisionNote = answer;
    }
    if (btn) { btn.disabled = true; btn.textContent = 'Approving...'; }
    try {
      await fetch(`/api/preferred-artists/${artistId}/approve`, {
        method: 'PUT',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision_note: decisionNote }),
      });
      await this.loadArtists();
      this.render();
      this.updateBadge();
      
      // v73: Reload Activity Center on venue page
      if (window.activityCenterVenue) {
        await window.activityCenterVenue.loadNotifications();
      }
    } catch (error) {
      console.error('Error approving artist:', error);
      if (btn) { btn.disabled = false; btn.textContent = origText; }
    }
  }

  async denyArtist(artistId) {
    const btn = event?.target;
    const origText = btn ? btn.textContent : '';
    // A reason is worth more here than on an approval — "not right now, try
    // us in spring" is a different message from a flat no, and it is the
    // difference between an artist writing the venue off and trying again.
    let decisionNote = '';
    if (typeof window.askForOptionalNote === 'function') {
      const answer = await window.askForOptionalNote({
        title: 'Decline preferred status',
        blurb: "Want to tell them why? A short reason is far more useful to an artist than a flat no — and they can act on it.",
        placeholder: "Optional — e.g. We're full on regulars right now. Try us again in the spring.",
        confirmLabel: 'Decline',
        confirmStyle: 'danger',
        tone: 'warning',
      });
      if (answer === null) return;
      decisionNote = answer;
    }
    if (btn) { btn.disabled = true; btn.textContent = 'Declining...'; }
    try {
      await fetch(`/api/preferred-artists/${artistId}/deny`, {
        method: 'PUT',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision_note: decisionNote }),
      });
      await this.loadArtists();
      this.render();
      this.updateBadge();
      
      // v73: Reload Activity Center on venue page
      if (window.activityCenterVenue) {
        await window.activityCenterVenue.loadNotifications();
      }
    } catch (error) {
      console.error('Error denying artist:', error);
      if (btn) { btn.disabled = false; btn.textContent = origText; }
    }
  }
  
  updateBadge() {
    const badge = document.getElementById('artistsBadge');
    if (badge && this.artists) {
      const approvedCount = this.artists.filter(a => a.preferred_status === 'approved').length;
      badge.textContent = `(${approvedCount})`;
    }
  }
  
  // Phase 2 migration (May 2026): three confirm-then-act modals (revoke
  // preferred / ban / unban) used to be inline-styled DOM builders. Replaced
  // with showStyledModal calls so they pick up the unified modal look. Each
  // wires its primary button via an async onClick that returns false to
  // keep the modal open while the network request is in flight, then
  // closes via closeAllModals on success.
  // Note: the bare alert() fallback on network errors was kept in spirit
  // by routing failures through showErrorModal — visible feedback rather
  // than the legacy native alert.
  // 2026-09-29: this now sends an INVITATION rather than granting
  // preferred status outright. The artist accepts or declines — preferred
  // status changes real things for them (bypasses the venue's booking
  // approval gate, can carry pay/frequency overrides), so it shouldn't be
  // applied to someone who was never asked. Optional note goes in the email.
  async makePreferred(artistId, artistName) {
    const safeName = (artistName || 'this artist').replace(/[<>&"']/g,
      c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[c]);
    window.showStyledModal(
      'Invite as Preferred Artist',
      `<p style="margin:0 0 12px 0;">Invite <strong>${safeName}</strong> to become a Preferred Artist at your venue.</p>` +
      `<p style="margin:0 0 14px 0;color:var(--text-gray);font-size:0.85rem;">They'll get an email and can review your venue before accepting. They become preferred only once they accept.</p>` +
      `<label style="display:block;font-size:0.75rem;text-transform:uppercase;letter-spacing:0.04em;color:var(--text-gray);margin-bottom:6px;">Add a note (optional)</label>` +
      `<textarea id="prefInviteMsg" rows="3" maxlength="500" placeholder="Loved your set — we'd like you on our regular list."
         style="width:100%;box-sizing:border-box;padding:9px 11px;border-radius:6px;border:1px solid var(--border);background:var(--bg-dark,#0f1419);color:var(--text);font-size:0.85rem;resize:vertical;"></textarea>`,
      [
        { text: 'Cancel', style: 'ghost' },
        { text: 'Send Invitation', style: 'primary', onClick: async () => {
            const msgEl = document.getElementById('prefInviteMsg');
            const message = msgEl ? msgEl.value.trim() : '';
            /* Read the note BEFORE closing -- the close removes the node --
               and close before the await, because this handler is async and
               `gf-modals` leaves the close to the handler. Without it the
               "Invitation Sent" modal stacked on top of the invite dialog,
               whose Send button was still live underneath it. */
            if (typeof window.closeAllModals === 'function') {
              try { window.closeAllModals(); } catch (_e) { /* none open */ }
            }
            try {
              const r = await fetch(`/api/venues/${this.venueId}/artists/${artistId}/make-preferred`, {
                method: 'POST',
                credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message })
              });
              if (!r.ok) {
                const d = await r.json().catch(() => ({}));
                window.showErrorModal && window.showErrorModal('Could not send invitation', d.detail || 'Please try again.');
                /* Plain `return` now: `false` meant "keep the dialog open",
                   and the dialog is already gone. */
                return;
              }
              const d = await r.json().catch(() => ({}));
              await this.loadArtists();
              this.render();
              if (d.already) {
                window.showSuccessModal && window.showSuccessModal('Already Preferred',
                  `${safeName} is already a Preferred Artist at your venue.`);
              } else {
                window.showSuccessModal && window.showSuccessModal('Invitation Sent',
                  `${safeName} has been invited and will get an email. They'll appear as preferred once they accept.`);
              }
            } catch (e) {
              console.error('makePreferred failed', e);
              window.showErrorModal && window.showErrorModal('Could not send invitation', 'Please try again.');
              return false;
            }
          }
        }
      ]
    );
  }

  async withdrawInvitation(preferredId, artistName) {
    /* Take back an invitation the artist has not answered.
     *
     * 2026-12-02, the owner asked for "a Revoke button" on an invited
     * row and, asked what it should do, chose **withdraw and email
     * them**. The wording here is "Withdraw", not "Revoke", because the
     * act never had preferred status to revoke -- `invited` grants
     * nothing, every privilege check tests `approved` -- so the only
     * thing being taken back is the ASK.
     *
     * The dialog says the email will go, because that is the part the
     * venue cannot see and might not expect. It closes BEFORE the
     * request (async handler, so `gf-modals` leaves the close to us);
     * without that the result modal stacks on a dialog still offering
     * to withdraw the same invitation again -- the mistake the sibling
     * invite handler records having made.
     */
    const safeName = this.escapeHtml ? this.escapeHtml(artistName) : artistName;
    if (!window.showStyledModal) return;
    window.showStyledModal(
      'Withdraw This Invitation',
      `<div class="gf-notice gf-notice--warning" style="margin-bottom:14px;">`
      + `Take back your Preferred Artist invitation to <strong>${safeName}</strong>?</div>`
      /* NO CLAIM ABOUT BOOKING. 2026-12-02, the owner: *"lose the line
         'and they can still find and play your gigs.' not true"*. At a
         `venue_books` venue it is flatly false -- `block_direct_booking`
         409s an artist on all three booking doors, which is the whole
         point of that mode -- so the reassurance was wrong for exactly
         the venue that prompted this feature. What is true in every mode
         is the narrower thing: an invitation grants nothing, so
         withdrawing it takes nothing away. */
      + `<p>They are emailed to say the invitation has been withdrawn, so a `
      + `dead "Review Invitation" link does not leave them guessing. `
      + `<strong>Nothing else changes:</strong> they were never made `
      + `preferred, so there is nothing to take away. You can invite them `
      + `again later.</p>`,
      [
        { text: 'Cancel', style: 'ghost' },
        {
          text: 'Withdraw & Notify', style: 'danger',
          onClick: async () => {
            if (typeof window.closeAllModals === 'function') {
              try { window.closeAllModals(); } catch (_e) { /* none open */ }
            }
            try {
              if (window.apiPostSafe) {
                await window.apiPostSafe(
                  `/api/preferred-artists/${preferredId}/withdraw-invitation`, {});
              } else {
                const r = await fetch(
                  `/api/preferred-artists/${preferredId}/withdraw-invitation`,
                  { method: 'POST', credentials: 'include' });
                if (!r.ok) throw new Error(await r.text());
              }
              await this.loadArtists();
              this.render();
              window.showSuccessModal && window.showSuccessModal(
                'Invitation Withdrawn',
                `${safeName} has been emailed. They are off your list and can be invited again any time.`);
            } catch (error) {
              console.error('Error withdrawing invitation:', error);
              window.showErrorModal && window.showErrorModal(
                'Could Not Withdraw',
                (error && error.message)
                  ? `Could not withdraw this invitation: ${error.message}`
                  : 'Could not withdraw this invitation. Please try again.');
            }
          }
        }
      ]
    );
  }

  async forgetPreferred(preferredId, artistName) {
    /* The trashcan on a revoked / denied row.
     *
     * 2026-11-20, the owner: *"on each row we should give the venue user a
     * delete/trashcan button so they can remove artists they don't want to
     * see there anymore?"*
     *
     * It deletes the preferred-artist RECORD and nothing else. Past gigs,
     * contracts and the artist's own notifications are their history; a
     * venue tidying its own list does not get to edit that. The server
     * refuses a pending or approved row with a message saying which button
     * to use instead, and `apiDeleteSafe` is what surfaces that message.
     */
    const safeName = (artistName || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[c]);
    window.showStyledModal(
      'Remove From This List',
      `<div class="gf-notice gf-notice--warning" style="margin-bottom:14px;">Remove <strong>${safeName}</strong> from your Revoked/Banned list?</div>` +
      `<p>This clears the record of the request and your decision. Any gigs they have played at your venue are unaffected, and they can ask to be a preferred artist again later.</p>`,
      [
        { text: 'Cancel', style: 'ghost' },
        {
          text: 'Remove', style: 'danger',
          onClick: async () => {
            try {
              if (window.apiDeleteSafe) {
                await window.apiDeleteSafe(`/api/preferred-artists/${preferredId}`);
              } else {
                const r = await fetch(`/api/preferred-artists/${preferredId}`,
                                      { method: 'DELETE', credentials: 'include' });
                if (!r.ok) throw new Error(await r.text());
              }
              window.closeAllModals();
              await this.loadArtists();
              this.render();
            } catch (error) {
              console.error('Error removing preferred record:', error);
              window.showErrorModal('Remove Failed',
                (error && error.message)
                  ? `Could not remove this artist: ${error.message}`
                  : 'Could not remove this artist. Please try again.');
            }
            return false;
          }
        },
      ],
      { tone: 'warning' }
    );
  }

  async revokePreferred(artistId, preferredId, artistName) {
    const safeName = (artistName || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[c]);
    window.showStyledModal(
      'Revoke Preferred Status',
      `<div class="gf-notice gf-notice--error" style="margin-bottom:14px;"><strong>Are you sure?</strong> Revoke the preferred status for <strong>${safeName}</strong>?</div>` +
      `<p>This artist will no longer be able to book future gigs at your venue. Existing booked gigs will remain unchanged.</p>`,
      [
        { text: 'Cancel', style: 'ghost' },
        {
          text: 'Confirm Revoke', style: 'danger',
          onClick: async () => {
            try {
              // `apiPutSafe`, not raw fetch (2026-11-20). The owner: *"the
              // button doesn't do anything, then 10 seconds later get the
              // popup 'Could not revoke preferred status. Please try
              // again.'"* The real reason was in the response body --
              // `database is locked`, because the route held its
              // transaction open across the whole email send -- and
              // `if (response.ok) ... else <generic string>` threw it away.
              // These helpers read FastAPI's `detail`, which is why
              // CLAUDE.md names them.
              if (window.apiPutSafe) {
                await window.apiPutSafe(
                  `/api/preferred-artists/${preferredId}/revoke`);
              } else {
                const r = await fetch(
                  `/api/preferred-artists/${preferredId}/revoke`,
                  { method: 'PUT', credentials: 'include' });
                if (!r.ok) throw new Error(await r.text());
              }
              window.closeAllModals();
              await this.loadArtists();
              this.render();
              if (window.activityCenterVenue) await window.activityCenterVenue.loadNotifications();
            } catch (error) {
              console.error('Error revoking preferred status:', error);
              window.showErrorModal('Revoke Failed',
                (error && error.message)
                  ? `Could not revoke preferred status: ${error.message}`
                  : 'Could not revoke preferred status. Please try again.');
            }
            return false; // keep modal open until handler decides
          }
        },
      ],
      { tone: 'error' }
    );
  }

  async banArtist(artistId, artistName) {
    const safeName = (artistName || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[c]);
    window.showStyledModal(
      '🚫 Ban Artist',
      `<div class="gf-notice gf-notice--error" style="margin-bottom:14px;">Ban <strong>${safeName}</strong> from your venue?</div>` +
      `<p>They will be permanently blocked from booking any gig at your venue — even during blast windows. This cannot be undone without manually removing the ban.</p>` +
      `<label style="font-size:0.85rem;color:var(--text-gray);display:block;margin:14px 0 6px;">Reason <span style="color:#6b7280;">(optional)</span></label>` +
      `<input id="_banReasonInput" type="text" placeholder="e.g. No-show, misconduct...">`,
      [
        { text: 'Cancel', style: 'ghost' },
        {
          text: 'Confirm Ban', style: 'danger',
          onClick: async () => {
            const reason = (document.getElementById('_banReasonInput')?.value || '').trim();
            try {
              const r = await fetch(`/api/venues/${this.venueId}/ban-artist/${artistId}`, {
                method: 'POST', credentials: 'include',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({reason})
              });
              if (r.ok) {
                window.closeAllModals();
                await this.loadArtists();
                this.render();
                if (typeof window.refreshSearchArtistsBanned === 'function') window.refreshSearchArtistsBanned();
              } else {
                window.showErrorModal('Ban Failed', 'Could not ban artist. Please try again.');
              }
            } catch (e) {
              window.showErrorModal('Ban Failed', 'Network error — please try again.' + (e && e.message ? ' (' + e.message + ')' : ''));
            }
            return false;
          }
        },
      ],
      { tone: 'error' }
    );
  }

  async unbanArtist(artistId, artistName) {
    const safeName = (artistName || '').replace(/[<>&"']/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[c]);
    window.showStyledModal(
      'Remove Ban',
      `<div class="gf-notice gf-notice--success" style="margin-bottom:14px;">Remove ban for <strong>${safeName}</strong>?</div>` +
      `<p>They will be able to request preferred artist status again and may appear in future blast emails.</p>`,
      [
        { text: 'Cancel', style: 'ghost' },
        {
          text: 'Remove Ban', style: 'primary',
          onClick: async () => {
            try {
              const r = await fetch(`/api/venues/${this.venueId}/ban-artist/${artistId}`, { method: 'DELETE', credentials: 'include' });
              if (r.ok) {
                window.closeAllModals();
                await this.loadArtists();
                this.render();
                if (typeof window.refreshSearchArtistsBanned === 'function') window.refreshSearchArtistsBanned();
              } else {
                window.showErrorModal('Unban Failed', 'Could not remove ban. Please try again.');
              }
            } catch (e) {
              window.showErrorModal('Unban Failed', 'Network error — please try again.' + (e && e.message ? ' (' + e.message + ')' : ''));
            }
            return false;
          }
        },
      ],
      { tone: 'success' }
    );
  }

  async togglePastGigs() {
    await this.toggleFilter('pastGigs');
  }

  render() {
    const container = document.getElementById('myArtists');
    if (!container) return;

    const stats = this.calculateStats();
    const filteredArtists = this.filterArtists();
    const isActive = (filter) => this.activeFilters.has(filter);

    /* Ten rows by default (2026-11-24). Not an inner scroller: the owner
       asked to *"show 10 artists, then have the page scrolling"*, and a
       fixed-height box inside a scrolling page is the thing that hid this
       roster's own length. */
    const _shown = this.showAll ? filteredArtists
                                : filteredArtists.slice(0, this.PAGE);
    const _more = this.showAll ? 0 : Math.max(0, filteredArtists.length - _shown.length);

    container.innerHTML = `
      <div style="display: flex; align-items: center; gap: 12px; margin-bottom: 0.75rem; flex-wrap: wrap;">
        <h2 style="margin: 0; font-size: 1rem; white-space: nowrap;">My Artists</h2>
        
        <div style="display: flex; gap: 8px; flex-wrap: wrap;">
          <!-- Gated on a count like every sibling bubble
               (2026-12-02). A bubble is a FILTER, so one reading 0
               offers a control that yields an empty list -- the
               dead-button failure this repo keeps finding, and the
               owner saw it as "0 Preferred Status Denied" sitting
               beside two real counts. The majority of these were
               already gated; these were the odd ones out, in both
               mirror files. -->
          <!-- UNGATED: the primary filter, and nobody asked for this
               one. The owner's request was about the Denied chip
               specifically; gating this as well was my own
               generalisation, and hiding the default filter from an
               account with nothing yet is the least useful moment to
               hide it. -->
          <div class="stat-bubble" onclick="myArtists.toggleFilter('preferred')" style="background: ${isActive('preferred') ? 'rgba(34, 197, 94, 0.3)' : 'rgba(34, 197, 94, 0.1)'}; border: 2px solid ${isActive('preferred') ? '#22c55e' : 'rgba(34, 197, 94, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('preferred') ? '0 0 12px rgba(34, 197, 94, 0.5)' : 'none'};">
            <span style="font-size: 0.9rem; font-weight: 600; color: #22c55e;">${stats.preferred}</span>
            <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Preferred Artists</span>
          </div>


          <!-- 2026-11-17, the owner: "My Artists tab, we should add another
               option to the left of 'preferred Status Denied' button, add
               'Preferred Status Pending', and list all artists that the
               venue hasn't approved or denied yet." The count was already
               computed (stats.pending) and the filter already existed; the
               only artists with a pending row were reachable by no bubble
               at all, which is where a decision waits. On by default
               alongside Preferred, because a request waiting on this venue
               is the one thing on this screen that needs an answer. -->
          ${stats.pending > 0 ? `<div class="stat-bubble" onclick="myArtists.toggleFilter('pending')" style="background: ${isActive('pending') ? 'rgba(249, 115, 22, 0.3)' : 'rgba(249, 115, 22, 0.1)'}; border: 2px solid ${isActive('pending') ? '#f97316' : 'rgba(249, 115, 22, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('pending') ? '0 0 12px rgba(249, 115, 22, 0.5)' : 'none'};" title="Artists who asked to be preferred and are waiting on your answer">
            <span style="font-size: 0.9rem; font-weight: 600; color: #f97316;">${stats.pending}</span>
            <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Preferred Status Pending</span>
          </div>` : ''}
          ${stats.invited > 0 ? `<div class="stat-bubble" onclick="myArtists.toggleFilter('invited')" style="background: ${isActive('invited') ? 'rgba(6, 182, 212, 0.3)' : 'rgba(6, 182, 212, 0.1)'}; border: 2px solid ${isActive('invited') ? '#22d3ee' : 'rgba(6, 182, 212, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('invited') ? '0 0 12px rgba(6, 182, 212, 0.5)' : 'none'};" title="Artists YOU invited who have not answered yet. They become preferred only if they accept.">
            <span style="font-size: 1rem; font-weight: 700; color: #22d3ee;">${stats.invited}</span>
            <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Invitation Sent</span>
          </div>` : ''}

          <!-- Gated on a count like every sibling bubble
               (2026-12-02). A bubble is a FILTER, so one reading 0
               offers a control that yields an empty list -- the
               dead-button failure this repo keeps finding, and the
               owner saw it as "0 Preferred Status Denied" sitting
               beside two real counts. The majority of these were
               already gated; these were the odd ones out, in both
               mirror files. -->
          ${stats.denied > 0 ? `<div class="stat-bubble" onclick="myArtists.toggleFilter('denied')" style="background: ${isActive('denied') ? 'rgba(239, 68, 68, 0.3)' : 'rgba(239, 68, 68, 0.1)'}; border: 2px solid ${isActive('denied') ? '#ef4444' : 'rgba(239, 68, 68, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('denied') ? '0 0 12px rgba(239, 68, 68, 0.5)' : 'none'};">
            <span style="font-size: 0.9rem; font-weight: 600; color: #ef4444;">${stats.denied}</span>
            <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Preferred Status Denied</span>
          </div>` : ''}

          <!-- 2026-11-20, the owner: "venue side, My Artists, we should add
               'Preferred Status Revoked/Banned' and put these artists in
               this button. that way venue user can always easily see who
               they've revoked or banned."

               ONE bubble for both, and rendered UNCONDITIONALLY (like
               Denied), because the two things it replaced each hid the
               artists they were about to be asked about: the Revoked
               bubble appeared only for revoked artists who also had gigs
               here, and the Banned one only when the count was non-zero,
               so a venue that had just revoked somebody it had never
               booked saw no bubble at all. A bubble reading 0 answers the
               question; a missing bubble does not. -->
          <!-- Gated on a count like every sibling bubble
               (2026-12-02). A bubble is a FILTER, so one reading 0
               offers a control that yields an empty list -- the
               dead-button failure this repo keeps finding, and the
               owner saw it as "0 Preferred Status Denied" sitting
               beside two real counts. The majority of these were
               already gated; these were the odd ones out, in both
               mirror files. -->
          <!-- UNGATED ON PURPOSE, and a prior decision I overrode.
               tests/test_my_artists_revoked_banned.py pins this:
               "A bubble hidden at zero cannot answer the question it is
               named after -- and a venue only goes looking for this
               list *because* it is not sure who is on it." That is
               right, and it is why the blanket rule I applied on
               2026-12-02 ("a bubble reading 0 is a dead filter") is too
               broad: a bubble that answers a QUESTION is useful at
               zero, while one that merely offers a FILTER is not.
               Zero banned artists is an answer; zero denied requests is
               noise. -->
          <div class="stat-bubble" onclick="myArtists.toggleFilter('revoked')" style="background: ${isActive('revoked') ? 'rgba(245, 158, 11, 0.3)' : 'rgba(245, 158, 11, 0.1)'}; border: 2px solid ${isActive('revoked') ? '#f59e0b' : 'rgba(245, 158, 11, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('revoked') ? '0 0 12px rgba(245, 158, 11, 0.5)' : 'none'};" title="Artists you revoked preferred status from (${stats.revoked}) or banned (${stats.banned})">
            <span style="font-size: 0.9rem; font-weight: 600; color: #f59e0b;">${stats.revokedOrBanned}</span>
            <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Preferred Status Revoked/Banned</span>
          </div>

          ${stats.nonPreferred > 0 ? `<div class="stat-bubble" onclick="myArtists.toggleFilter('nonPreferred')" style="background: ${isActive('nonPreferred') ? 'rgba(56, 189, 248, 0.3)' : 'rgba(56, 189, 248, 0.1)'}; border: 2px solid ${isActive('nonPreferred') ? '#38bdf8' : 'rgba(56, 189, 248, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('nonPreferred') ? '0 0 12px rgba(56, 189, 248, 0.5)' : 'none'};" title="Artists who played a gig without being preferred (e.g. last-minute / open-window bookings)">
            <span style="font-size: 0.9rem; font-weight: 600; color: #38bdf8;">${stats.nonPreferred}</span>
            <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Non-Preferred Artists</span>
          </div>` : ''}

        </div>

        <!-- NO Invite Artists button here (2026-11-24).
             It was added to this row on request, and removed the same day
             once both sections landed on one page: *"lose the Invite
             Artist button in the top section, no need to have it twice."*
             The one that stays is in the Invited Artists section below --
             beside the list it affects, which is where it belongs. The
             user dropdown still carries one as well. -->
      </div>

      <div style="display: flex; flex-direction: column; gap: 6px;">
        ${this.activeFilters.size === 0 ? '<p style="text-align: left; color: var(--text-muted); padding: 1rem;">No artist filters selected</p>' : filteredArtists.length === 0 ? '<p style="text-align: left; color: var(--text-muted); padding: 1rem;">No artists match your filters</p>' : ''}
        ${this.activeFilters.size > 0 ? _shown.map(a => this.renderArtist(a)).join('') : ''}
      </div>
      ${_more > 0 ? `
        <!-- Ten rows, then the rest behind one click. The owner asked for
             this so the Invited Artists section below is reachable without
             scrolling past a whole roster. The cap is on the FILTERED
             list, so a filter narrows what is counted here too. -->
        <button type="button" onclick="myArtists.toggleShowAll()"
          style="margin-top: 10px; background: rgba(255,255,255,0.04);
                 border: 1px solid var(--border); color: var(--text-gray);
                 border-radius: 8px; padding: 8px 14px; font: inherit;
                 font-size: 0.8rem; cursor: pointer; width: 100%;">
          Show ${_more} more ${_more === 1 ? 'artist' : 'artists'}
        </button>` : ''}
      ${this.showAll && filteredArtists.length > this.PAGE ? `
        <button type="button" onclick="myArtists.toggleShowAll()"
          style="margin-top: 10px; background: rgba(255,255,255,0.04);
                 border: 1px solid var(--border); color: var(--text-gray);
                 border-radius: 8px; padding: 8px 14px; font: inherit;
                 font-size: 0.8rem; cursor: pointer; width: 100%;">
          Show fewer
        </button>` : ''}
    `;

    /* The pay-override box gets the same constraint as every other money
     * field on the platform: at most two decimals, digits and one dot
     * only, commas on blur and off on focus, and EMPTY STAYS EMPTY --
     * blank is how a venue clears the override. One definition, in
     * `api-globals.js`, rather than a fourth hand-rolled copy. Binding is
     * idempotent, so a re-render cannot double-bind. */
    if (typeof window.gfBindMoneyInput === 'function') {
      container.querySelectorAll('._payOverrideBox')
        .forEach(el => window.gfBindMoneyInput(el));
    }

    // After render: check each Rate Artist button and update label if already reviewed
    if (typeof _checkAndMarkArtistReviewed === 'function') {
      container.querySelectorAll('._rateArtistBtn').forEach(btn => {
        const aid = btn.dataset.artistId || btn.getAttribute('data-artist-id');
        if (aid) _checkAndMarkArtistReviewed(btn, parseInt(aid));
      });
    }
  }

  renderArtist(artist) {
    const artistId = artist.artist_id;
    const artistName = artist.artist_name;
    const status = artist.preferred_status;
    
    // Filter gigs based on showPastGigs
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    
    let filteredGigs = [];
    if (artist.gigs) {
      filteredGigs = artist.gigs.filter(gig => {
        const [year, month, day] = gig.date.split('-');
        const gigDate = new Date(parseInt(year), parseInt(month) - 1, parseInt(day));
        gigDate.setHours(0, 0, 0, 0);

        if (this.showPastGigs) {
          return gigDate < today; // Show only past gigs
        } else {
          return gigDate >= today; // Show only today and future gigs
        }
      });
      // Sort closest-to-today first (Jul 2026 — user request).
      // Future view: ascending date (today, then further out).
      // Past view: descending date (most recent past first).
      // Tiebreaker on same date: earliest start_time wins.
      filteredGigs.sort((a, b) => {
        const dCmp = (a.date || '').localeCompare(b.date || '');
        if (dCmp !== 0) return this.showPastGigs ? -dCmp : dCmp;
        return (a.start_time || '').localeCompare(b.start_time || '');
      });
    }
    
    const gigsCount = filteredGigs.length;
    const hasGigs = gigsCount > 0;
    
    // If in pastGigs mode and no past gigs, don't render this artist
    if (this.showPastGigs && gigsCount === 0) {
      return '';
    }
    
    // v73: Helper function to format time
    const formatTime = (time24) => {
      if (!time24) return '';
      const parts = time24.split(':');
      let hours = parseInt(parts[0]);
      const minutes = parts[1];
      const ampm = hours >= 12 ? 'PM' : 'AM';
      hours = hours % 12 || 12;
      return `${hours}:${minutes} ${ampm}`;
    };
    
    let statusBadge = '';
    // A ban is tested first here for the same reason as in
    // `calculateStats`: whatever status the row carries, a banned artist
    // must not read as Preferred. The merged Revoked/Banned bubble lists
    // both side by side, so a banned row needs a badge of its own -- it
    // had none, the only "Banned" text being the chip in the action row.
    if (status === 'banned' || artist.is_banned) {
      statusBadge = '<span style="background: rgba(239, 68, 68, 0.2); border: 1px solid rgba(239, 68, 68, 0.5); color: #fca5a5; padding: 4px 8px; border-radius: 4px; font-size: 0.8rem; font-weight: 500;">&#128683; Banned</span>';
    } else if (status === 'approved') {
      statusBadge = '<span style="background: rgba(34, 197, 94, 0.2); border: 1px solid rgba(34, 197, 94, 0.5); color: #22c55e; padding: 4px 8px; border-radius: 4px; font-size: 0.8rem; font-weight: 500;">Preferred</span>';
    } else if (status === 'pending') {
      statusBadge = '<span style="background: rgba(249, 115, 22, 0.2); border: 1px solid rgba(249, 115, 22, 0.5); color: #f97316; padding: 4px 8px; border-radius: 4px; font-size: 0.8rem; font-weight: 500;">Pending</span>';
    } else if (status === 'invited') {
      /* CYAN, not the amber `pending` wears, because the two are
         opposite directions of the same wait: amber means the VENUE owes
         an answer, cyan means an ARTIST does -- the same pairing the
         calendar banners use. And the words say which: "Pending" is
         about them, "Invitation Sent" is about us. */
      statusBadge = '<span style="background: rgba(6, 182, 212, 0.2); border: 1px solid rgba(6, 182, 212, 0.5); color: #22d3ee; padding: 4px 8px; border-radius: 4px; font-size: 0.8rem; font-weight: 500;" title="You invited this artist. They become preferred only if they accept.">Invitation Sent</span>';
    } else if (status === 'denied') {
      statusBadge = '<span style="background: rgba(239, 68, 68, 0.2); border: 1px solid rgba(239, 68, 68, 0.5); color: #ef4444; padding: 4px 8px; border-radius: 4px; font-size: 0.8rem; font-weight: 500;">Denied</span>';
    } else if (status === 'revoked') {
      statusBadge = '<span style="background: rgba(245, 158, 11, 0.2); border: 1px solid rgba(245, 158, 11, 0.5); color: #f59e0b; padding: 4px 8px; border-radius: 4px; font-size: 0.8rem; font-weight: 500;">Preferred Status Revoked</span>';
    } else if (status === 'non_preferred') {
      statusBadge = '<span style="background: rgba(56, 189, 248, 0.2); border: 1px solid rgba(56, 189, 248, 0.5); color: #38bdf8; padding: 4px 8px; border-radius: 4px; font-size: 0.8rem; font-weight: 500;">Non-Preferred</span>';
    }
    
    // Pay override defaults to 0/00 when no override is set — backend
    // treats 0 and NULL identically for pay (max() with gig pay wins),
    // so 0 is the clearest "no override" UI marker per user intent.
    //
    // Frequency override defaults to BLANK when no override is set
    // (Jul 21 2026 bug fix). Previously showed as "0", but the backend
    // treats freq=0 differently from NULL — freq=0 means "no gap
    // required, artist can book anytime" (bypasses venue default) while
    // NULL means "inherit venue default." Rendering "0" as the default
    // meant a venue user tabbing through the frequency input silently
    // converted "use venue default" into "no gap required." Blank input
    // stays blank on save (saveOverride below converts '' → null).
    /* ONE money box, like Default Pay and the Pay-by-Lineup cells.
     *
     * 2026-11-21, the owner: *"same page, Override Settings, we have
     * dollar field and cents field. we changed this earlier today, should
     * we change this to one text field, limit 2 digits after the decimal,
     * etc...so it's the same as everywhere else?"*
     *
     * Yes -- and the two boxes were worse than inconsistent. They saved
     * SEPARATELY, one PUT per field on blur, so tabbing from dollars to
     * cents wrote a half-figure: $150.00 typed as "150" then "50" was
     * stored as $150.00 and then $150.50, and a venue who typed the cents
     * first briefly had $0.50 as this artist's floor.
     *
     * Blank is the only "no override" state worth showing. NULL and 0 are
     * the same thing to the backend -- the override is a FLOOR, applied
     * with max() against the gig's pay -- so a 0 in the box was never a
     * third state, just a confusing way to write nothing. (Contrast the
     * gig's own pay, where 0 IS a figure: a charity night.) */
    const _payOvr = (artist.pay_dollars_override != null
                     || artist.pay_cents_override != null)
      ? (Number(artist.pay_dollars_override || 0)
         + Number(artist.pay_cents_override || 0) / 100)
      : null;
    const payValue = (_payOvr === null || _payOvr === 0)
      ? '' : _payOvr.toLocaleString('en-US', { minimumFractionDigits: 2,
                                               maximumFractionDigits: 2 });
    const freqDays = (artist.frequency_days_override != null) ? artist.frequency_days_override : '';
    const showOverrideChip = (status === 'approved');
    
    // Audit fix (May 2026 part 7): escape every user-controlled field.
    const _aid_safe = parseInt(artistId, 10) || 0;
    // 2026-10-08: the note the artist wrote when requesting preferred status.
    // Shown only while pending — once decided it is history, and leaving it
    // on an approved card just adds noise to a list people scan.
    const _noteRaw = (artist.request_note || '').trim();
    const _noteHtml = (status === 'pending' && _noteRaw)
      ? `<div style="grid-column: 1 / -1; margin-top: 6px; padding: 8px 10px; background: rgba(99,91,255,0.07); border-left: 2px solid rgba(124,107,255,0.6); border-radius: 0 4px 4px 0;">
           <div style="font-size: 0.63rem; text-transform: uppercase; letter-spacing: 0.06em; color: rgba(124,107,255,0.85); font-weight: 700; margin-bottom: 3px;">Their note</div>
           <div style="font-size: 0.78rem; color: var(--text); line-height: 1.5; white-space: pre-wrap;">${_ma_esc(_noteRaw)}</div>
         </div>`
      : '';
    const _aname_h = _ma_esc(artistName);
    const _aname_a = _ma_attr(artistName);
    // Rate Artist, only for an artist who has actually played here.
    //
    // 2026-11-17, the owner: "Only artists that have completed a gig should
    // be shown the Rate Venue button, and vice versa... Put a gate on it,
    // everywhere this button is shown." It used to render on every status
    // except pending and banned -- including an artist the venue had just
    // denied, who had never set foot in the room.
    //
    // `has_completed_gig` is stamped on every roster row by the same rule
    // `reviews.has_completed_gig` enforces on the POST, so the button and
    // the endpoint cannot disagree. Absent (an older cached payload) reads
    // as ineligible: the endpoint would refuse anyway, and a button that
    // opens a modal to be told no is worse than no button.
    // Message Artist, on every row whatever the status.
    //
    // 2026-11-17, the owner: "All of these rows of artists should have the
    // 'Message Artist' button, so they can start a dialog before making a
    // decision if they want to. Maybe venue user wants to ask them how many
    // people can they bring in, etc. or they can tell them to use the
    // Showcase feature."
    //
    // Not the per-gig thread: there may be no gig, which is the whole point
    // of asking before deciding. `openArtistChatModal` talks to the
    // venue+artist thread instead (messages.js). Banned rows are the one
    // exception -- the ban exists so that conversation is over.
    const _msgBtn = (artist && artist.preferred_status !== 'banned')
      ? `<button onclick="event.stopPropagation(); if (window.openArtistChatModal) window.openArtistChatModal(${parseInt(this.venueId, 10) || 0}, ${_aid_safe}, '${_aname_a}')" class="btn ghost" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500; color:#06b6d4; border-color:rgba(6,182,212,0.3);" title="Message this artist — not tied to a gig">Message Artist</button>`
      : '';
    /* Rate Artist, or a dead copy of it holding the same space.
     *
     * 2026-11-21, the owner: *"the first two artists have the 'Rate
     * Artist' button, since they've played a gig. but the new artist Test
     * Artist New, has not, so doesn't have Rate Artist button, so the
     * other fields are moved to the right...Keep the place holder for the
     * Rate Artist button, and either blacken it out or have the space just
     * empty. blackened out would look better. with hover text, 'You can't
     * rate this artist until they've played at your venue.'"*
     *
     * Rendering nothing let every button to its right slide along, so no
     * two rows lined up. A disabled twin keeps the row rigid AND answers
     * the question the gap raised -- the eligibility rule is real
     * (`reviews.has_completed_gig`, which the POST enforces), so saying
     * why beats leaving a hole. It is a <span> rather than a disabled
     * <button> because a disabled button swallows hover in some
     * browsers and the explanation has to survive.
     *
     * DO NOT "FIX" THE TOOLTIP FOR TOUCH -- it already works, and on
     * 2026-12-15 it was wired a second time before that was checked.
     * `gf-tooltip.js` (loaded on this page) promotes every `[title]`
     * element and carries its own `touchstart` arm precisely so a
     * phone can tap to read; verified in jsdom -- the tap builds a
     * `.gf-tooltip` carrying this sentence and strips the `title`
     * while it shows. Adding an onclick that opens a dialog gives the
     * tap TWO explanations at once.
     *
     * This differs from the Hold Gig pill of the same day, which was
     * genuinely unreachable: `pointer-events: none` stops an element
     * receiving ANY event, the tooltip's touchstart included.
     *
     * `tabindex="0"` is the one thing that was missing: a bare <span>
     * is not focusable, so gf-tooltip's `focusin` arm -- its keyboard
     * route to the same sentence -- could never reach this element.
     *
     * The greyed look, the hover text and the WIDTH are owner
     * decisions and none of them changes. The width matters: a longer,
     * self-explaining label (this tree's usual answer, cf. "Confirm -
     * 0 slots") would bring back the misalignment this placeholder
     * exists to prevent. */
    const _canRate = (artist && artist.has_completed_gig === true)
      ? `<button onclick="event.stopPropagation(); openReviewModal({ artistId: ${_aid_safe}, artistName: '${_aname_a}' })" class="btn ghost _rateArtistBtn" data-artist-id="${_aid_safe}" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500; color:#f59e0b; border-color:rgba(245,158,11,0.3);" title="Leave a review for this artist">Rate Artist</button>`
      : `<span class="_rateArtistPlaceholder" tabindex="0" title="You can&#39;t rate this artist until they&#39;ve played at your venue." style="display:inline-flex; align-items:center; padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500; border-radius: 6px; background: rgba(0,0,0,0.35); border: 1px solid rgba(255,255,255,0.07); color: rgba(255,255,255,0.22); cursor: not-allowed; white-space: nowrap; user-select: none;">Rate Artist</span>`;
    // Absent reads as zero: an older cached payload then shows the link
    // with no number rather than the word "undefined", and the record
    // behind it is unaffected.
    const _noteCount = Number(artist.note_count || 0) || 0;
    const _city_h  = _ma_esc(artist.artist_city || '');
    const _state_h = _ma_esc(artist.artist_state || '');
    return `
      <div style="background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); border-radius: 6px; padding: 8px;">
        <div class="ma-pref-row" style="display: grid; grid-template-columns: minmax(160px, 1.5fr) auto auto; align-items: center; gap: 10px;">
          <div class="ma-pref-name" style="display: flex; flex-direction: column; gap: 2px; min-width: 0;">
            <div style="display: flex; align-items: center; gap: 8px; min-width: 0;">
              <a href="/app/artist-profile.html?artist_id=${_aid_safe}" target="_blank" style="font-weight: 600; font-size: 0.9rem; color: #7c6bff; text-decoration: none; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">${_aname_h}</a>
              <span style="font-size: 0.75rem; color: var(--text-muted); white-space: nowrap;">${_city_h}, ${_state_h}</span>
              <!-- THE STATUS BADGE, WHICH WAS DEAD CODE (2026-12-02).
                   statusBadge has been built a few lines above since the
                   file was written and interpolated NOWHERE, so no row
                   has ever shown one -- not Preferred, not Pending, not
                   Banned. Adding an 'invited' arm to that chain
                   therefore changed nothing on screen, which is how the
                   owner came to report "shows artist name, but no
                   button saying Invitation Sent" about a branch that
                   was demonstrably being taken. A dead assignment reads
                   exactly like a live one, and the eight arms above are
                   the most convincing dead code in this file.
                   (No backticks in here: this comment sits inside a
                   template literal, where one opens a nested one.) -->
              ${statusBadge}
            </div>
            <div style="display:flex; align-items:center; gap:12px; flex-wrap:wrap;">
              <span onclick="myArtists.openPastGigsModal(${_aid_safe}, '${_aname_a}')" style="font-size: 0.68rem; color: #3b82f6; white-space: nowrap; cursor: pointer; width: fit-content;" onmouseover="this.style.textDecoration='underline'" onmouseout="this.style.textDecoration='none'" title="View past gigs with this artist">📅 Past Gigs ›</span>
              <!-- The running record of this ACT, as against Past Gigs'
                   note per NIGHT. The count is of the venue's OWN notes
                   only: the derived half of the record is every act's gig
                   history, so a number on every row would say nothing. -->
              <span onclick="event.stopPropagation(); myArtists.openArtistLog(${_aid_safe}, '${_aname_a}')" style="font-size: 0.68rem; color: #a78bfa; white-space: nowrap; cursor: pointer; width: fit-content;" onmouseover="this.style.textDecoration='underline'" onmouseout="this.style.textDecoration='none'" title="Your private running notes on this artist, plus everything the site has recorded between you">📝 Notes${_noteCount > 0 ? ` (${_noteCount})` : ''} ›</span>
            </div>
          </div>
          ${showOverrideChip ? `<div class="ma-pref-ovr" onclick="event.stopPropagation()" style="display: flex; align-items: center; gap: 12px; background: rgba(99,91,255,0.08); border: 1px solid rgba(99,91,255,0.2); border-radius: 6px; padding: 5px 12px; white-space: nowrap;">
            <span style="font-size: 0.7rem; color: rgba(124,107,255,0.7); font-weight: 600; letter-spacing: 0.02em;">Override Settings:</span>
            <div style="display: flex; align-items: center; gap: 4px;">
              <span style="font-size: 0.75rem; color: var(--text-muted);">Pay:</span>
              <span style="color: var(--text-muted); font-size: 0.8rem;">$</span>
              <input type="text" inputmode="decimal" value="${payValue}" placeholder="—"
                class="_payOverrideBox" data-pref-id="${artist.preferred_id}" data-field="pay_override"
                title="Blank = no override (this artist earns the gig's pay). Set a figure to guarantee this artist more than the gig's typical pay — the override is a FLOOR, not a fixed rate, so if the gig pays more the artist still gets the higher amount."
                onblur="myArtists.savePayOverride(${artist.preferred_id}, this.value)"
                onkeypress="if(event.key==='Enter'){this.blur()}"
                style="width: 76px; padding: 3px 6px; background: rgba(21,27,40,0.8); border: 1px solid rgba(99,91,255,0.3); border-radius: 4px; color: white; font-size: 0.8rem; text-align: right;">
            </div>
            <div style="width: 1px; height: 16px; background: rgba(99,91,255,0.25);"></div>
            <div style="display: flex; align-items: center; gap: 4px;">
              <span style="font-size: 0.75rem; color: var(--text-muted);">Frequency:</span>
              <span style="font-size: 0.75rem; color: var(--text-muted);">1 per</span>
              <input type="number" value="${freqDays}" min="0" max="365" data-pref-id="${artist.preferred_id}" data-field="freq"
                placeholder="—"
                title="Leave blank to inherit your venue's default frequency rule. 0 = no gap required (artist can book anytime). N = override with N days between bookings."
                onblur="myArtists.saveOverride(${artist.preferred_id}, 'frequency_days_override', this.value)"
                onkeypress="if(event.key==='Enter'){this.blur()}"
                style="width: 44px; padding: 3px 4px; background: rgba(21,27,40,0.8); border: 1px solid rgba(99,91,255,0.3); border-radius: 4px; color: white; font-size: 0.8rem; text-align: center;">
              <span style="font-size: 0.75rem; color: var(--text-muted);">days</span>
            </div>
          </div>` : '<div class="ma-pref-ovr"></div>'}
          <!-- Rate Artist is gated on a gig this artist actually played
               here. 2026-11-17: "only allow artists that have completed a
               gig successfully should be shown this button." The flag comes
               from the same rule the POST enforces
               (reviews.has_completed_gig); absent reads as ineligible. -->
          <div class="ma-pref-actions" onclick="event.stopPropagation()" style="display: flex; align-items: center; gap: 8px; justify-content: flex-end;">
            ${status === 'pending' ? `
              <button onclick="event.stopPropagation(); myArtists.approveArtist(${artist.preferred_id})" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #22c55e; border: 1px solid #22c55e; line-height: 1.4; font-weight: 500;" title="Approve as Preferred Artist — they can book your gigs directly">Approve</button>
              ${_msgBtn}
              <button onclick="event.stopPropagation(); myArtists.denyArtist(${artist.preferred_id})" class="btn ghost" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500;" title="Deny this preferred status request">Deny</button>
              <button onclick="event.stopPropagation(); myArtists.banArtist(${_aid_safe}, '${_aname_a}')" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #7f1d1d; border: 1px solid #ef4444; color: #fca5a5; line-height: 1.4; font-weight: 500;" title="Ban artist from ever booking a gig at this venue">🚫 Ban</button>
            ` : (status === 'denied' || status === 'revoked') ? `
              ${_msgBtn}
              ${_canRate}
              <button onclick="event.stopPropagation(); myArtists.approveArtist(${artist.preferred_id})" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #22c55e; border: 1px solid #22c55e; line-height: 1.4; font-weight: 500;" title="Approve as Preferred Artist — they can book your gigs directly">Approve</button>
              <button onclick="event.stopPropagation(); myArtists.banArtist(${_aid_safe}, '${_aname_a}')" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #7f1d1d; border: 1px solid #ef4444; color: #fca5a5; line-height: 1.4; font-weight: 500;" title="Ban artist from ever booking a gig at this venue">🚫 Ban</button>
              <button onclick="event.stopPropagation(); myArtists.forgetPreferred(${artist.preferred_id}, '${_aname_a}')" class="btn ghost" style="padding: 3px 8px; font-size: 0.8rem; line-height: 1.4;" title="Remove from this list — clears the request and your decision. Past gigs are unaffected and they can ask again.">🗑️</button>
            ` : status === 'invited' ? `
              ${_msgBtn}
              ${_canRate}
              <!-- "Withdraw Invitation", not "Revoke". Revoke is the
                   approved-row action and carries its own confirmation
                   ("Revoke the preferred status for X"), which would be
                   false here: the act never had preferred status, so
                   there is nothing of theirs to take back. What there
                   IS, is an email they have already received -- which
                   is why this sends a second one. -->
              <button onclick="event.stopPropagation(); myArtists.withdrawInvitation(${artist.preferred_id}, '${_aname_a}')" class="btn ghost" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500;" title="Take back this invitation. They are emailed to say so, and nothing else about their account changes.">Withdraw Invitation</button>
              <button onclick="event.stopPropagation(); myArtists.banArtist(${_aid_safe}, '${_aname_a}')" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #7f1d1d; border: 1px solid #ef4444; color: #fca5a5; line-height: 1.4; font-weight: 500;" title="Ban artist from ever booking a gig at this venue">🚫 Ban</button>
            ` : status === 'approved' ? `
              ${_msgBtn}
              ${_canRate}
              <button onclick="event.stopPropagation(); myArtists.revokePreferred(${_aid_safe}, ${artist.preferred_id}, '${_aname_a}')" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #ef4444; border: 1px solid #ef4444; color: white; line-height: 1.4; font-weight: 500;" title="Revoke preferred status — artist can no longer book gigs normally">Revoke</button>
              <button onclick="event.stopPropagation(); myArtists.banArtist(${_aid_safe}, '${_aname_a}')" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #7f1d1d; border: 1px solid #ef4444; color: #fca5a5; line-height: 1.4; font-weight: 500;" title="Ban artist from ever booking a gig at this venue">🚫 Ban</button>
            ` : status === 'non_preferred' ? `
              ${_msgBtn}
              ${_canRate}
              <button onclick="event.stopPropagation(); myArtists.makePreferred(${_aid_safe}, '${_aname_a}')" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #22c55e; border: 1px solid #22c55e; line-height: 1.4; font-weight: 500;" title="Make this artist a Preferred Artist — they can book your gigs directly">Make Preferred</button>
              <button onclick="event.stopPropagation(); myArtists.banArtist(${_aid_safe}, '${_aname_a}')" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #7f1d1d; border: 1px solid #ef4444; color: #fca5a5; line-height: 1.4; font-weight: 500;" title="Ban artist from ever booking a gig at this venue">🚫 Ban</button>
            ` : status === 'banned' ? `
              <span style="font-size:0.7rem;color:#ef4444;font-weight:600;padding:3px 8px;background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.3);border-radius:4px;" title="This artist is permanently banned from your venue">🚫 Banned</span>
              <button onclick="event.stopPropagation(); myArtists.unbanArtist(${_aid_safe}, '${_aname_a}')" class="btn ghost" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500;" title="Remove ban — artist can request preferred status again">Remove Ban</button>
            ` : ''}
          </div>
          ${_noteHtml}
        </div>
        
        ${artist.waitlist_gig_id ? (() => {
          const [wy, wm, wd] = (artist.waitlist_gig_date || '').split('-');
          const wDateStr = wy ? new Date(parseInt(wy), parseInt(wm)-1, parseInt(wd)).toLocaleDateString() : '';
          const wStart = artist.waitlist_gig_start ? (typeof formatTime === 'function' ? formatTime(artist.waitlist_gig_start) : artist.waitlist_gig_start) : '';
          const wEnd = artist.waitlist_gig_end ? (typeof formatTime === 'function' ? formatTime(artist.waitlist_gig_end) : artist.waitlist_gig_end) : '';
          const wTimeStr = wStart ? (wEnd ? `${wStart} – ${wEnd}` : wStart) : '';
          return `
            <div style="margin-top:6px; margin-left:20px; padding-top:6px; border-top:1px solid rgba(255,255,255,0.08);">
              <div onclick="event.stopPropagation(); if(typeof window.openWaitlistModal==='function') window.openWaitlistModal(${artist.waitlist_gig_id},${this.venueId},'${wDateStr}${wTimeStr ? ' · ' + wTimeStr : ''}');" style="display:flex; align-items:center; justify-content:space-between; gap:10px; padding:5px 8px; background:rgba(139,92,246,0.08); border:1px solid rgba(139,92,246,0.2); border-radius:5px; cursor:pointer;" title="Click to view full waitlist">
                <div style="font-size:0.82rem; color:#e2e8f0; display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
                  ${wDateStr ? `<strong style="white-space:nowrap;">${wDateStr}</strong><span style="color:rgba(255,255,255,0.3);">|</span>` : ''}
                  ${wTimeStr ? `<span style="white-space:nowrap; color:#e2e8f0;">${wTimeStr}</span><span style="color:rgba(255,255,255,0.3);">|</span>` : ''}
                  <span style="color:#a78bfa; font-weight:600; white-space:nowrap;">⏳ Waitlisted — ${artist.waitlist_position} of ${artist.waitlist_total}</span>
                </div>
                <span style="color:#a78bfa; font-size:0.72rem; white-space:nowrap; opacity:0.7;">View all ›</span>
              </div>
            </div>
          `;
        })() : ''}

        ${hasGigs && filteredGigs.length > 0 ? `
          <div onclick="event.stopPropagation()" style="margin-top: 8px; margin-left: 20px; padding-top: 8px; border-top: 1px solid rgba(255,255,255,0.08);">
            <div onclick="myArtists.toggleGigsCollapse(${artistId})" style="display: flex; align-items: center; gap: 6px; cursor: pointer; margin-bottom: 6px; user-select: none;" title="${this.collapsedGigs.has(artistId) ? 'Show' : 'Hide'} gigs">
              <span style="color: var(--text-muted); font-size: 0.7rem; transition: transform 0.2s; display: inline-block; transform: rotate(${this.collapsedGigs.has(artistId) ? '0' : '90'}deg);">▶</span>
              <span style="font-size: 0.75rem; color: var(--text-muted);">${gigsCount} gig${gigsCount !== 1 ? 's' : ''}</span>
            </div>
            ${!this.collapsedGigs.has(artistId) ? (() => {
              const page = this.gigPages[artistId] || 1;
              const totalPages = Math.ceil(filteredGigs.length / this.GIGS_PER_PAGE);
              const start = (page - 1) * this.GIGS_PER_PAGE;
              const pageGigs = filteredGigs.slice(start, start + this.GIGS_PER_PAGE);
              return `
                ${pageGigs.map(gig => {
                  const [year, month, day] = gig.date.split('-');
                  const dateStr = new Date(parseInt(year), parseInt(month) - 1, parseInt(day)).toLocaleDateString();
                  return `
                    <div style="display:flex; align-items:center; justify-content:space-between; gap:10px; padding:5px 8px; background:rgba(239,68,68,0.08); border:1px solid rgba(239,68,68,0.25); border-radius:5px; margin-bottom:4px;">
                      <div style="font-size:0.82rem; color:#e2e8f0; display:flex; align-items:center; gap:10px; flex-wrap:wrap; cursor:pointer;" onclick="myArtists.showGigDetails(${gig.id})" onmouseover="this.parentElement.style.background='rgba(239,68,68,0.14)'" onmouseout="this.parentElement.style.background='rgba(239,68,68,0.08)'">
                        <strong style="white-space:nowrap;">${dateStr}</strong><span style="color:rgba(255,255,255,0.3);">|</span>
                        <span style="white-space:nowrap;">${formatTime(gig.start_time)} – ${formatTime(gig.end_time)}</span><span style="color:rgba(255,255,255,0.3);">|</span>
                        <span style="color:#f87171; font-weight:600; white-space:nowrap;">${({'Live Band':'🎸','DJ':'🎧','Comedian':'🎤','Trivia Host':'🧠', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶'}[gig.artist_type] || '🎵')} Booked • ${(() => {
                          // Door-deal aware. The /preferred-artists-with-gigs
                          // endpoint now stamps deal_type/guarantee_cents/
                          // door_pct and pay_summary onto each gig row, so
                          // call formatPaySummary on the gig itself. Falls
                          // back to effective_pay / pay when there are no
                          // door terms. The prior version looked at
                          // gig.slots[] which the endpoint doesn't populate
                          // — that branch never fired and door deals showed
                          // as the bare guarantee dollar amount.
                          if (window.formatPaySummary && (gig.pay_summary || (window.hasDoorDeal && window.hasDoorDeal(gig)))) {
                            return window.formatPaySummary(gig);
                          }
                          const _eff = (gig.effective_pay != null ? gig.effective_pay : gig.pay);
                          return _eff != null ? `$${Number(_eff).toFixed(2)}` : 'N/A';
                        })()}</span>
                      </div>
                      <span style="display:flex;gap:4px;flex-shrink:0;align-items:center;">
                        <span onclick="event.stopPropagation(); typeof openMessageModal === 'function' && openMessageModal(${parseInt(gig.id,10)||0}, '${_ma_attr(artist.artist_name || 'Artist')}')" style="font-size:0.7rem; color:#06b6d4; cursor:pointer; white-space:nowrap; padding:2px 7px; border-radius:4px; border:1px solid rgba(6,182,212,0.25); transition:background 0.15s;" onmouseover="this.style.background='rgba(6,182,212,0.12)'" onmouseout="this.style.background='none'" title="Message Artist">Message Artist</span>
                        <span onclick="event.stopPropagation(); window.flyerEditor && window.flyerEditor.open(window.venueId || '${this.venueId}', ${gig.id})" style="font-size:0.7rem; color:#c4b5fd; cursor:pointer; white-space:nowrap; padding:2px 6px; border-radius:4px; transition:background 0.15s;" onmouseover="this.style.background='rgba(139,92,246,0.2)'" onmouseout="this.style.background='none'" title="Create/Edit Flyer">🎨 Flyer</span>
                      </span>
                    </div>
                  `;
                }).join('')}
                ${totalPages > 1 ? `
                  <div style="display: flex; justify-content: flex-end; align-items: center; gap: 4px; margin-top: 6px; padding-top: 4px;">
                    <button onclick="event.stopPropagation(); myArtists.setGigPage(${artistId}, ${page - 1})" ${page <= 1 ? 'disabled' : ''} style="padding: 2px 8px; font-size: 0.7rem; background: ${page <= 1 ? 'transparent' : 'rgba(99,91,255,0.15)'}; border: 1px solid ${page <= 1 ? 'rgba(255,255,255,0.1)' : 'rgba(99,91,255,0.3)'}; border-radius: 4px; color: ${page <= 1 ? 'var(--text-muted)' : '#a78bfa'}; cursor: ${page <= 1 ? 'default' : 'pointer'};">‹</button>
                    <span style="font-size: 0.7rem; color: var(--text-muted); min-width: 60px; text-align: center;">${page} / ${totalPages}</span>
                    <button onclick="event.stopPropagation(); myArtists.setGigPage(${artistId}, ${page + 1})" ${page >= totalPages ? 'disabled' : ''} style="padding: 2px 8px; font-size: 0.7rem; background: ${page >= totalPages ? 'transparent' : 'rgba(99,91,255,0.15)'}; border: 1px solid ${page >= totalPages ? 'rgba(255,255,255,0.1)' : 'rgba(99,91,255,0.3)'}; border-radius: 4px; color: ${page >= totalPages ? 'var(--text-muted)' : '#a78bfa'}; cursor: ${page >= totalPages ? 'default' : 'pointer'};">›</button>
                  </div>
                ` : ''}
              `;
            })() : ''}
          </div>
        ` : ''}
      </div>
    `;
  }

  async savePayOverride(preferredId, raw) {
    /* Both columns in ONE request. The two-box version sent one PUT per
     * field on blur, so tabbing between them stored a half-figure for as
     * long as it took to fill the second box.
     *
     * The split is the same arithmetic as `venues.split_default_pay`:
     * round, never truncate, or "150.999" lands as 150.99 in one place and
     * 151.00 in another. Blank clears BOTH columns, which is what "no
     * override" is. */
    const clean = String(raw == null ? '' : raw).replace(/,/g, '').trim();
    let dollars = null, cents = null;
    if (clean !== '' && clean !== '.') {
      const n = Number(clean);
      if (!isNaN(n) && n > 0) {
        const total = Math.round(n * 100);
        dollars = Math.floor(total / 100);
        cents = total % 100;
      } else {
        // 0 and nonsense both mean "no override": the backend applies the
        // override with max(), so zero can never win against a gig's pay.
        dollars = null; cents = null;
      }
    }
    try {
      const payload = { pay_dollars_override: dollars,
                        pay_cents_override: cents };
      if (window.apiPutSafe) {
        await window.apiPutSafe(
          `/api/preferred-artists/${preferredId}/override`, payload);
      } else {
        const r = await fetch(`/api/preferred-artists/${preferredId}/override`, {
          method: 'PUT', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload) });
        if (!r.ok) throw new Error(await r.text());
      }
      const artist = this.artists.find(a => a.preferred_id === preferredId);
      if (artist) {
        artist.pay_dollars_override = dollars;
        artist.pay_cents_override = cents;
      }
    } catch (e) {
      console.error('Failed to save pay override:', e);
      if (window.showErrorModal) {
        window.showErrorModal('Save Failed',
          (e && e.message) ? `Could not save that pay override: ${e.message}`
                           : 'Could not save that pay override.');
      }
    }
  }

  async saveOverride(preferredId, field, value) {
    try {
      const data = {};
      data[field] = value === '' ? null : parseInt(value, 10);
      await fetch(`/api/preferred-artists/${preferredId}/override`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(data)
      });
      // Update local cache so re-render shows correct values
      const artist = this.artists.find(a => a.preferred_id === preferredId);
      if (artist) {
        if (field === 'pay_dollars_override') artist.pay_dollars_override = data[field];
        else if (field === 'pay_cents_override') artist.pay_cents_override = data[field];
        else if (field === 'frequency_days_override') artist.frequency_days_override = data[field];
      }
    } catch (e) {
      console.error('Failed to save override:', e);
    }
  }

  toggleGigsCollapse(artistId) {
    if (this.collapsedGigs.has(artistId)) {
      this.collapsedGigs.delete(artistId);
    } else {
      this.collapsedGigs.add(artistId);
    }
    this.render();
  }

  setGigPage(artistId, page) {
    this.gigPages[artistId] = page;
    this.render();
  }

  // ── Past Gigs modal ─────────────────────────────────────────────────────
  async openPastGigsModal(artistId, artistName) {
    const PER_PAGE = 10;
    this._pg = { artistId, artistName, gigs: [], sortCol: 'date', sortDir: -1, page: 1 };
    // Build overlay
    let overlay = document.getElementById('pastGigsOverlay');
    if (overlay) overlay.remove();
    overlay = document.createElement('div');
    overlay.id = 'pastGigsOverlay';
    overlay.style.cssText = 'position:fixed;inset:0;z-index:9000;background:rgba(0,0,0,0.7);display:flex;align-items:center;justify-content:center;padding:20px;';
    overlay.addEventListener('click', (e) => { if (e.target === overlay) e.stopPropagation(); });
    overlay.innerHTML = `
      <div style="background:#1a1f2e;border:1px solid #2a3040;border-radius:14px;width:100%;max-width:820px;max-height:88vh;display:flex;flex-direction:column;box-shadow:0 20px 60px rgba(0,0,0,0.5);">
        <div style="display:flex;align-items:center;justify-content:space-between;padding:18px 24px;border-bottom:1px solid #2a3040;">
          <div style="font-size:1.05rem;font-weight:700;color:#e2e8f0;">Past Gigs — ${_ma_esc(artistName)}</div>
          <button onclick="document.getElementById('pastGigsOverlay').remove()" style="background:transparent;border:none;color:#94a3b8;font-size:1.3rem;cursor:pointer;line-height:1;">✕</button>
        </div>
        <div id="pastGigsBody" style="overflow:auto;padding:16px 24px 24px;">
          <div style="text-align:center;color:#94a3b8;padding:30px;font-size:0.85rem;">Loading…</div>
        </div>
      </div>`;
    document.body.appendChild(overlay);

    try {
      const r = await fetch(`/api/venues/${this.venueId}/artists/${artistId}/past-gigs`, { credentials: 'include' });
      const d = r.ok ? await r.json() : { gigs: [] };
      this._pg.gigs = d.gigs || [];
    } catch (e) {
      this._pg.gigs = [];
    }
    this._renderPastGigs();
  }

  _sortPastGigs() {
    const { sortCol, sortDir } = this._pg;
    const val = (g) => {
      if (sortCol === 'date') return (g.date || '') + (g.start_time || '');
      if (sortCol === 'time') return g.start_time || '';
      if (sortCol === 'pay') return Number(g.pay || 0);
      if (sortCol === 'status') return (g.status || '').toLowerCase();
      return '';
    };
    this._pg.gigs.sort((a, b) => {
      const va = val(a), vb = val(b);
      if (va < vb) return -1 * this._pg.sortDir;
      if (va > vb) return 1 * this._pg.sortDir;
      return 0;
    });
  }

  setPastGigsSort(col) {
    if (this._pg.sortCol === col) this._pg.sortDir *= -1;
    else { this._pg.sortCol = col; this._pg.sortDir = (col === 'date' ? -1 : 1); }
    this._pg.page = 1;
    this._renderPastGigs();
  }

  setPastGigsPage(p) {
    const totalPages = Math.max(1, Math.ceil(this._pg.gigs.length / 10));
    this._pg.page = Math.min(Math.max(1, p), totalPages);
    this._renderPastGigs();
  }

  async savePastGigNote(gigId, el) {
    const notes = el.value;
    // reflect in local state
    const g = this._pg.gigs.find(x => x.gig_id === gigId);
    if (g) g.notes = notes;
    try {
      await fetch(`/api/venues/${this.venueId}/gigs/${gigId}/artist-note/${this._pg.artistId}`, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ notes })
      });
      el.style.borderColor = 'rgba(34,197,94,0.5)';
      setTimeout(() => { el.style.borderColor = 'rgba(255,255,255,0.12)'; }, 1200);
    } catch (e) { console.error('save note failed', e); }
  }

  _renderPastGigs() {
    const body = document.getElementById('pastGigsBody');
    if (!body || !this._pg) return;
    const PER_PAGE = 10;
    const fmtTime = (t) => {
      if (!t) return '';
      const p = String(t).split(':'); let h = parseInt(p[0]); const m = p[1] || '00';
      const ap = h >= 12 ? 'PM' : 'AM'; h = h % 12 || 12; return `${h}:${m} ${ap}`;
    };
    const fmtDate = (d) => {
      if (!d) return '';
      const [y, mo, da] = String(d).split('-');
      return new Date(parseInt(y), parseInt(mo) - 1, parseInt(da)).toLocaleDateString();
    };
    const statusPill = (s) => {
      const map = {
        'Booked':   ['#22c55e', 'rgba(34,197,94,0.15)'],
        'Cancelled':['#ef4444', 'rgba(239,68,68,0.15)'],
        'Contract Pending': ['#f59e0b', 'rgba(245,158,11,0.15)'],
      };
      const [c, bg] = map[s] || ['#94a3b8', 'rgba(148,163,184,0.15)'];
      return `<span style="color:${c};background:${bg};padding:2px 8px;border-radius:4px;font-size:0.72rem;font-weight:600;white-space:nowrap;">${_ma_esc(s)}</span>`;
    };

    if (!this._pg.gigs.length) {
      body.innerHTML = '<div style="text-align:center;color:#94a3b8;padding:30px;font-size:0.85rem;">No past gigs with this artist yet.</div>';
      return;
    }

    this._sortPastGigs();
    const total = this._pg.gigs.length;
    const totalPages = Math.ceil(total / PER_PAGE);
    const page = Math.min(this._pg.page, totalPages);
    const start = (page - 1) * PER_PAGE;
    const pageGigs = this._pg.gigs.slice(start, start + PER_PAGE);

    const arrow = (col) => this._pg.sortCol === col ? (this._pg.sortDir === 1 ? ' ▲' : ' ▼') : '';
    const th = (col, label, align) => `<th onclick="myArtists.setPastGigsSort('${col}')" style="text-align:${align||'left'};padding:8px 10px;font-size:0.7rem;font-weight:700;color:#94a3b8;text-transform:uppercase;letter-spacing:0.03em;cursor:pointer;user-select:none;white-space:nowrap;border-bottom:1px solid #2a3040;">${label}${arrow(col)}</th>`;

    const aName = _ma_attr(this._pg.artistName);
    const rows = pageGigs.map(g => `
      <tr style="border-bottom:1px solid rgba(255,255,255,0.05);">
        <td style="padding:8px 10px;font-size:0.82rem;color:#e2e8f0;white-space:nowrap;vertical-align:top;font-weight:600;">${fmtDate(g.date)}</td>
        <td style="padding:8px 10px;font-size:0.8rem;color:#cbd5e1;white-space:nowrap;vertical-align:top;">${fmtTime(g.start_time)} – ${fmtTime(g.end_time)}</td>
        <td style="padding:8px 10px;font-size:0.8rem;color:#22c55e;font-weight:600;white-space:nowrap;text-align:right;vertical-align:top;">${g.pay_summary || (window.hasDoorDeal && window.hasDoorDeal(g) && window.formatPaySummary ? window.formatPaySummary(g) : (window.gfPayText ? window.gfPayText(g.pay) : '$'+(Number(g.pay)||0).toFixed(2)))}</td>
        <td style="padding:8px 10px;vertical-align:top;">${statusPill(g.status)}</td>
        <td style="padding:8px 10px;vertical-align:top;min-width:160px;">
          <textarea oninput="this.style.height='auto';this.style.height=(this.scrollHeight)+'px';" onblur="myArtists.savePastGigNote(${g.gig_id}, this)" placeholder="Add a note…" style="width:100%;min-height:30px;resize:none;overflow:hidden;background:rgba(21,27,40,0.8);border:1px solid rgba(255,255,255,0.12);border-radius:5px;color:#e2e8f0;font-size:0.78rem;padding:5px 7px;font-family:inherit;line-height:1.4;">${_ma_esc(g.notes || '')}</textarea>
        </td>
        <td style="padding:8px 10px;vertical-align:top;white-space:nowrap;">
          <div style="display:flex;flex-direction:column;gap:4px;">
            <span onclick="typeof openMessageModal==='function' && openMessageModal(${parseInt(g.gig_id,10)||0}, '${aName}')" style="font-size:0.7rem;color:#06b6d4;cursor:pointer;padding:3px 8px;border:1px solid rgba(6,182,212,0.3);border-radius:4px;text-align:center;" title="Message Artist">Message</span>
            <span onclick="window.flyerEditor && window.flyerEditor.open(window.venueId || '${this.venueId}', ${parseInt(g.gig_id,10)||0})" style="font-size:0.7rem;color:#c4b5fd;cursor:pointer;padding:3px 8px;border:1px solid rgba(139,92,246,0.3);border-radius:4px;text-align:center;" title="Create/Edit Flyer">🎨 Flyer</span>
          </div>
        </td>
      </tr>`).join('');

    body.innerHTML = `
      <table style="width:100%;border-collapse:collapse;">
        <thead><tr>
          ${th('date', 'Date')}
          ${th('time', 'Time')}
          ${th('pay', 'Pay', 'right')}
          ${th('status', 'Status')}
          <th style="text-align:left;padding:8px 10px;font-size:0.7rem;font-weight:700;color:#94a3b8;text-transform:uppercase;letter-spacing:0.03em;border-bottom:1px solid #2a3040;">Notes</th>
          <th style="text-align:left;padding:8px 10px;font-size:0.7rem;font-weight:700;color:#94a3b8;text-transform:uppercase;letter-spacing:0.03em;border-bottom:1px solid #2a3040;">Actions</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
      ${totalPages > 1 ? `
        <div style="display:flex;justify-content:flex-end;align-items:center;gap:8px;margin-top:14px;">
          <button onclick="myArtists.setPastGigsPage(${page - 1})" ${page <= 1 ? 'disabled' : ''} style="padding:4px 12px;font-size:0.78rem;background:${page <= 1 ? 'transparent' : 'rgba(99,91,255,0.15)'};border:1px solid ${page <= 1 ? 'rgba(255,255,255,0.1)' : 'rgba(99,91,255,0.3)'};border-radius:5px;color:${page <= 1 ? '#64748b' : '#a78bfa'};cursor:${page <= 1 ? 'default' : 'pointer'};">‹ Prev</button>
          <span style="font-size:0.78rem;color:#94a3b8;">Page ${page} of ${totalPages} · ${total} gigs</span>
          <button onclick="myArtists.setPastGigsPage(${page + 1})" ${page >= totalPages ? 'disabled' : ''} style="padding:4px 12px;font-size:0.78rem;background:${page >= totalPages ? 'transparent' : 'rgba(99,91,255,0.15)'};border:1px solid ${page >= totalPages ? 'rgba(255,255,255,0.1)' : 'rgba(99,91,255,0.3)'};border-radius:5px;color:${page >= totalPages ? '#64748b' : '#a78bfa'};cursor:${page >= totalPages ? 'default' : 'pointer'};">Next ›</button>
        </div>` : `<div style="margin-top:12px;font-size:0.75rem;color:#64748b;text-align:right;">${total} gig${total !== 1 ? 's' : ''}</div>`}
    `;
    // Auto-size existing textareas to fit content
    body.querySelectorAll('textarea').forEach(t => { t.style.height = 'auto'; t.style.height = t.scrollHeight + 'px'; });
  }

  showGigDetails(gigId) {
    // Find gig in existing data
    let gig = null;
    let artistName = null;
    const searchId = parseInt(gigId, 10);
    
    for (const artist of this.artists) {
      if (artist.gigs) {
        gig = artist.gigs.find(g => parseInt(g.id, 10) === searchId);
        if (gig) {
          // Add artist info to gig
          artistName = artist.artist_name;
          gig.artist_id = artist.artist_id;
          gig.artist_name = artistName;
          break;
        }
      }
    }
    
    if (!gig) {
      console.warn('Gig not found:', gigId);
      return;
    }
    
    // Use the existing openGigModal from venue.create-gigs.js
    if (window.openGigModal) {
      window.openGigModal(gig);
    } else {
      console.error('openGigModal not available');
    }
  }

  /* ── The venue's running record of one artist (2026-12-22) ─────────────
   *
   * The owner: *"a specific text box area where the user can just keep a
   * running notepad going with notes about artist. if they cancel a gig,
   * pain to deal with etc? ... auto fill info in here that we track in the
   * site, like messages, etc, if they cancel a gig we should auto add a
   * line so user see it, date and note"*.
   *
   * ONE list, two kinds of line, and the difference is printed in WORDS:
   * a line the venue typed is headed with who typed it and carries Edit and
   * Delete; a line the site worked out says so. The owner is colour-blind,
   * so the violet edge on a typed note is the second cue and never the
   * first -- a reader who cannot see it must still never mistake the site's
   * record of a cancellation for somebody's opinion of the act.
   *
   * The automatic half is DERIVED from the tables that already hold it (see
   * services/venue_artist_log), so it reaches back past this deploy and
   * cannot drift from the gigs it describes. Nothing here writes it.
   *
   * Hand-rolled overlay rather than gf-modals, matching openPastGigsModal
   * directly above: same page, same furniture, and the composer has to stay
   * on screen while the list below it re-renders.
   */
  async openArtistLog(artistId, artistName) {
    this._log = { artistId, artistName, entries: [], hidden: [], today: '',
                  failed: [], editingKey: null, showHidden: false };
    let overlay = document.getElementById('artistLogOverlay');
    if (overlay) overlay.remove();
    overlay = document.createElement('div');
    overlay.id = 'artistLogOverlay';
    overlay.style.cssText = 'position:fixed;inset:0;z-index:9000;background:rgba(0,0,0,0.7);display:flex;align-items:center;justify-content:center;padding:20px;';
    // Clicking the backdrop must not fall through to the roster row behind
    // it, which would toggle a gig section nobody asked to toggle.
    overlay.addEventListener('click', (e) => { if (e.target === overlay) e.stopPropagation(); });
    overlay.innerHTML = `
      <div style="background:#1a1f2e;border:1px solid #2a3040;border-radius:14px;width:100%;max-width:760px;max-height:88vh;display:flex;flex-direction:column;box-shadow:0 20px 60px rgba(0,0,0,0.5);">
        <div style="display:flex;align-items:center;justify-content:space-between;padding:18px 24px;border-bottom:1px solid #2a3040;">
          <div>
            <div style="font-size:1.05rem;font-weight:700;color:#e2e8f0;">Notes — ${_ma_esc(artistName)}</div>
            <div style="font-size:0.72rem;color:#94a3b8;margin-top:2px;">Private to your venue. The artist never sees this.</div>
          </div>
          <button onclick="document.getElementById('artistLogOverlay').remove()" style="background:transparent;border:none;color:#94a3b8;font-size:1.3rem;cursor:pointer;line-height:1;">✕</button>
        </div>
        <div id="artistLogBody" style="overflow:auto;padding:16px 24px 24px;">
          <div style="text-align:center;color:#94a3b8;padding:30px;font-size:0.85rem;">Loading…</div>
        </div>
      </div>`;
    document.body.appendChild(overlay);

    try {
      const r = await fetch(`/api/venues/${this.venueId}/artists/${artistId}/log`, { credentials: 'include' });
      if (!r.ok) {
        const msg = await (window.gfErrText?.(r, 'Could not load these notes.') || 'Could not load these notes.');
        const body = document.getElementById('artistLogBody');
        if (body) body.innerHTML = `<div style="color:#fca5a5;font-size:0.85rem;padding:20px;text-align:center;">${_ma_esc(msg)}</div>`;
        return;
      }
      const d = await r.json();
      this._log.entries = d.entries || [];
      this._log.hidden = d.hidden || [];
      this._log.today = d.today || '';
      this._log.failed = d.failed || [];
    } catch (e) {
      const body = document.getElementById('artistLogBody');
      if (body) body.innerHTML = '<div style="color:#fca5a5;font-size:0.85rem;padding:20px;text-align:center;">'
        + _ma_esc('Network error — could not load these notes.'
          + (e && e.message ? ' (' + e.message + ')' : '')) + '</div>';
      return;
    }
    this._renderArtistLog();
  }

  _renderArtistLog() {
    const body = document.getElementById('artistLogBody');
    if (!body || !this._log) return;
    const L = this._log;

    const fmtDate = (d) => {
      if (!d) return '';
      const [y, mo, da] = String(d).split('-');
      if (!da) return String(d);
      return new Date(parseInt(y), parseInt(mo) - 1, parseInt(da))
        .toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' });
    };

    /* A part of the record that could not be read is SAID, not hidden.
       Quietly serving nine tenths of a reliability record reads as
       "nothing happened", which is the one wrong answer this screen
       must not give. */
    const failedNote = (L.failed && L.failed.length)
      ? `<div style="margin-bottom:12px;padding:8px 12px;background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.3);border-radius:6px;font-size:0.76rem;color:#fcd34d;">
           Some of this record could not be read just now (${_ma_esc(L.failed.join(', '))}), so lines of that kind may be missing. Your own notes are unaffected.
         </div>`
      : '';

    const composer = `
      <div style="background:rgba(124,107,255,0.06);border:1px solid rgba(124,107,255,0.25);border-radius:8px;padding:12px;margin-bottom:16px;">
        <div style="font-size:0.72rem;text-transform:uppercase;letter-spacing:0.06em;color:rgba(167,139,250,0.9);font-weight:700;margin-bottom:8px;">Add a note</div>
        <textarea id="_valBody" rows="3" placeholder="Cancelled on us two days out. Sound guy said they were fine to work with."
          style="width:100%;box-sizing:border-box;background:rgba(21,27,40,0.8);border:1px solid rgba(255,255,255,0.12);border-radius:6px;color:#e2e8f0;font-size:0.85rem;padding:8px 10px;resize:vertical;font-family:inherit;"></textarea>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:8px;">
          <label style="font-size:0.74rem;color:#94a3b8;">Date this is about</label>
          <input id="_valDate" type="date" value="${_ma_attr(L.today)}"
            title="The day the note is ABOUT, not the day you typed it — so writing up Saturday's show on Monday files it under Saturday."
            style="background:rgba(21,27,40,0.8);border:1px solid rgba(255,255,255,0.12);border-radius:6px;color:#e2e8f0;font-size:0.8rem;padding:5px 8px;">
          <button onclick="myArtists.saveArtistNote()" class="btn" style="padding:5px 14px;font-size:0.78rem;background:#7c6bff;border:1px solid #7c6bff;margin-left:auto;">Save Note</button>
        </div>
        <div id="_valMsg" style="font-size:0.76rem;margin-top:8px;"></div>
      </div>`;

    /* Lines the venue has removed. Offered BACK rather than gone for
       good: Delete on an automatic line hides it, because there is no
       source row it would be safe to remove, and a hide with no way back
       lets a reliability record become whatever the venue felt like
       keeping. The count is stated even while the section is closed, so a
       venue reading a short record knows it is a short record. */
    const nHidden = (L.hidden || []).length;
    let hiddenBlock = '';
    if (nHidden) {
      const label = nHidden === 1 ? '1 removed line' : `${nHidden} removed lines`;
      hiddenBlock = `
        <div style="margin-top:16px;border-top:1px solid #2a3040;padding-top:12px;">
          <span onclick="myArtists.toggleHiddenLog()" style="font-size:0.74rem;color:#94a3b8;cursor:pointer;" onmouseover="this.style.color='#e2e8f0'" onmouseout="this.style.color='#94a3b8'"
            title="Lines you removed from this record. The gigs, offers and messages themselves are untouched — only this list.">
            ${L.showHidden ? '▾' : '▸'} ${label}
          </span>
          ${L.showHidden
            ? `<div style="display:flex;flex-direction:column;gap:8px;margin-top:10px;opacity:0.72;">
                 ${(L.hidden || []).map(e => this._artistLogRow(e, fmtDate)).join('')}
               </div>`
            : ''}
        </div>`;
    }

    if (!L.entries.length) {
      body.innerHTML = failedNote + composer +
        `<div style="text-align:center;color:#94a3b8;padding:24px 12px;font-size:0.85rem;">
           Nothing recorded yet. Anything you write here stays private to your venue, and bookings, cancellations, offers and messages with this artist appear on this list on their own.
         </div>` + hiddenBlock;
      return;
    }

    const rows = L.entries.map(e => this._artistLogRow(e, fmtDate)).join('');
    body.innerHTML = failedNote + composer +
      `<div style="display:flex;flex-direction:column;gap:8px;">${rows}</div>` + hiddenBlock;
  }

  toggleHiddenLog() {
    if (!this._log) return;
    this._log.showHidden = !this._log.showHidden;
    this._renderArtistLog();
  }

  /* One line of the record, with Edit and Delete on EVERY one of them.

     2026-12-22, the owner: *"just always have an Edit and Delete button
     even on the auto derived entries"*. What those two words mean differs
     by what the line IS, and the difference is the whole of this method:

       * A note the venue typed is edited and deleted in place. It is
         theirs.
       * A note about one NIGHT belongs to the per-night row that Past Gigs
         also shows, so Edit writes that same row rather than a second copy
         that could disagree with it.
       * An automatic line has no row of its own to rewrite, so **Edit
         attaches the venue's own words underneath it** and the site's
         sentence stays. Overwriting it would let the record contradict the
         gigs it is read from, and on the lines carrying the ACT's own words
         -- a message, "Hey accept!!" on a preferred request -- it would be
         rewriting something the venue never said. **Delete hides the
         line**, reversibly, because the night really was cancelled and
         there is no source row it would be safe to remove.

     Which half a line came from is still said in WORDS, never by colour
     alone: the owner is colour-blind. */
  _artistLogRow(e, fmtDate) {
    const L = this._log;
    const isNote = e.kind === 'note';
    const key = _ma_key(e.key);
    const isHidden = !!e.hidden;
    const edge = isNote ? '#7c6bff' : '#475569';
    const dateStr = fmtDate(e.date) || '';
    /* Only where the link really works. `showGigDetails` searches
       `this.artists[].gigs`, which the roster feed fills with UPCOMING
       BOOKED gigs only -- so on a past or cancelled night it finds nothing,
       console.warns and returns, which on screen is a link that does
       nothing when pressed. This record is mostly past nights, so that
       would have been the common case: the dead-button failure this tree
       has shipped before, where the work lands nowhere, nothing visibly
       changes, and the user presses again. The night's own date is already
       printed on every line, so there is no information lost by leaving the
       link off. */
    const gigLink = (e.gig_id && this._gigIsOnTheRoster(e.gig_id))
      ? `<span onclick="myArtists.showGigDetails(${parseInt(e.gig_id, 10)})" style="color:#3b82f6;cursor:pointer;font-size:0.72rem;white-space:nowrap;" onmouseover="this.style.textDecoration='underline'" onmouseout="this.style.textDecoration='none'">View gig &rsaquo;</span>`
      : '';

    // Editing in place, so the venue can see the rest of the record while
    // correcting one line of it.
    if (!isHidden && key && L.editingKey === key) {
      const isGigNote = e.source === 'gig_note';
      const isOwnNote = e.source === 'note';
      // An automatic line is annotated, never rewritten, so the editor
      // opens on the venue's OWN words -- empty the first time -- and says
      // so above the box.
      const editorBody = isOwnNote ? (e.body || '') : (e.note_body || '');
      const lead = isOwnNote
        ? ''
        : (isGigNote
            ? `<div style="font-size:0.72rem;color:#94a3b8;margin-bottom:6px;">Your note on the night of ${_ma_esc(dateStr)}. It also shows in Past Gigs.</div>`
            : `<div style="font-size:0.72rem;color:#94a3b8;margin-bottom:6px;">Your note on &ldquo;${_ma_esc(e.title || 'this')}&rdquo;. What GigsFill recorded stays as it is &mdash; your words go underneath it.</div>`);
      const saveCall = isOwnNote
        ? `myArtists.saveArtistNoteEdit(${parseInt(e.note_id, 10)})`
        : (isGigNote
            ? `myArtists.saveArtistGigNote(${parseInt(e.gig_id, 10)})`
            : `myArtists.saveArtistEntryNote('${key}')`);
      // Only a free-standing note owns its date. A night's note is dated by
      // the night and an annotation by the event, so offering a date picker
      // there would be a control that changes nothing.
      const dateField = isOwnNote
        ? `<input id="_valEditDate" type="date" value="${_ma_attr(e.date || '')}" style="background:rgba(21,27,40,0.8);border:1px solid rgba(255,255,255,0.12);border-radius:6px;color:#e2e8f0;font-size:0.8rem;padding:5px 8px;">`
        : '';
      return `
        <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(124,107,255,0.4);border-left:3px solid ${edge};border-radius:6px;padding:10px 12px;">
          ${lead}
          <textarea id="_valEditBody" rows="3" placeholder="${isOwnNote ? '' : 'Gave us three weeks notice, no hard feelings.'}" style="width:100%;box-sizing:border-box;background:rgba(21,27,40,0.8);border:1px solid rgba(255,255,255,0.12);border-radius:6px;color:#e2e8f0;font-size:0.85rem;padding:8px 10px;resize:vertical;font-family:inherit;">${_ma_esc(editorBody)}</textarea>
          <div style="display:flex;align-items:center;gap:8px;margin-top:8px;">
            ${dateField}
            <button onclick="${saveCall}" class="btn" style="padding:4px 12px;font-size:0.75rem;background:#22c55e;border:1px solid #22c55e;margin-left:auto;">Save</button>
            <button onclick="myArtists.cancelArtistNoteEdit()" class="btn ghost" style="padding:4px 12px;font-size:0.75rem;">Cancel</button>
          </div>
          <div id="_valEditMsg" style="font-size:0.76rem;margin-top:6px;"></div>
        </div>`;
    }

    /* The heading. A typed note names its author, because a venue is a
       team and "showed up late" is worth more when the reader knows which
       of them wrote it. An automatic line says the site recorded it --
       the one distinction on this screen that has to survive without
       colour. */
    const who = isNote
      ? `<span style="font-size:0.72rem;color:#a78bfa;font-weight:700;">${e.source === 'gig_note' ? 'Your note on this night' : 'Your note'}${e.author ? ' &middot; ' + _ma_esc(e.author) : ''}${e.edited ? ' &middot; edited' : ''}</span>`
      : `<span style="font-size:0.72rem;color:#94a3b8;font-weight:700;">${_ma_esc(e.title || '')}</span>`;
    const tag = isNote
      ? ''
      : `<span style="font-size:0.64rem;color:#64748b;border:1px solid rgba(100,116,139,0.4);border-radius:4px;padding:1px 6px;white-space:nowrap;" title="GigsFill recorded this from your gigs, offers and messages. Edit adds your own note under it; the recorded line itself stays as it is.">Recorded by GigsFill</span>`;

    /* Both controls, on every line. A hidden line swaps them for the one
       gesture that applies to it -- offering Edit on a line that is not on
       the record would write a note nobody can see. */
    let actions = '';
    if (isHidden) {
      actions = `<span onclick="myArtists.unhideArtistLogEntry('${key}')" style="font-size:0.7rem;color:#34d399;cursor:pointer;" onmouseover="this.style.textDecoration='underline'" onmouseout="this.style.textDecoration='none'" title="Put this line back on the record.">Restore</span>`;
    } else if (key) {
      const delCall = (e.source === 'note')
        ? `myArtists.deleteArtistNote(${parseInt(e.note_id, 10)})`
        : (e.source === 'gig_note'
            ? `myArtists.deleteArtistGigNote(${parseInt(e.gig_id, 10)})`
            : `myArtists.hideArtistLogEntry('${key}')`);
      const editTitle = isNote
        ? 'Edit what you wrote.'
        : 'Add your own note under this. What GigsFill recorded stays as it is.';
      actions = `<span onclick="myArtists.startArtistNoteEdit('${key}')" style="font-size:0.7rem;color:#94a3b8;cursor:pointer;" onmouseover="this.style.color='#e2e8f0'" onmouseout="this.style.color='#94a3b8'" title="${_ma_attr(editTitle)}">Edit</span>
         <span onclick="${delCall}" style="font-size:0.7rem;color:#f87171;cursor:pointer;" onmouseover="this.style.textDecoration='underline'" onmouseout="this.style.textDecoration='none'">Delete</span>`;
    }

    const bodyHtml = (e.body || '').trim()
      ? `<div style="font-size:0.84rem;color:#e2e8f0;line-height:1.5;white-space:pre-wrap;margin-top:4px;">${_ma_esc(e.body)}</div>`
      : '';
    const sender = (!isNote && e.sender)
      ? `<div style="font-size:0.7rem;color:#64748b;margin-top:2px;">${_ma_esc(e.sender)}</div>`
      : '';
    /* The venue's own words on an automatic line, under the site's. Marked
       in words as well as indentation, because this is the one place on the
       screen where two voices share a card. */
    const annotation = (!isNote && (e.note_body || '').trim())
      ? `<div style="margin-top:8px;padding:6px 10px;border-left:2px solid #7c6bff;background:rgba(124,107,255,0.06);border-radius:0 4px 4px 0;">
           <div style="font-size:0.68rem;color:#a78bfa;font-weight:700;">Your note${e.note_author ? ' &middot; ' + _ma_esc(e.note_author) : ''}${e.note_edited ? ' &middot; edited' : ''}</div>
           <div style="font-size:0.82rem;color:#e2e8f0;line-height:1.5;white-space:pre-wrap;margin-top:2px;">${_ma_esc(e.note_body)}</div>
         </div>`
      : '';

    return `
      <div style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-left:3px solid ${edge};border-radius:6px;padding:10px 12px;">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <strong style="font-size:0.78rem;color:#e2e8f0;white-space:nowrap;">${_ma_esc(dateStr)}</strong>
          ${who}
          ${tag}
          <span style="margin-left:auto;display:flex;align-items:center;gap:10px;">${gigLink}${actions}</span>
        </div>
        ${sender}
        ${bodyHtml}
        ${annotation}
      </div>`;
  }

  async saveArtistNote() {
    const ta = document.getElementById('_valBody');
    const dt = document.getElementById('_valDate');
    const msg = document.getElementById('_valMsg');
    const body = (ta?.value || '').trim();
    if (!body) {
      if (msg) { msg.style.color = '#fcd34d'; msg.textContent = 'Write something first — an empty note saves nothing.'; }
      ta?.focus();
      return;
    }
    if (msg) { msg.style.color = '#94a3b8'; msg.textContent = 'Saving…'; }
    try {
      const r = await fetch(`/api/venues/${this.venueId}/artists/${this._log.artistId}/notes`, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ body, note_date: (dt?.value || '') })
      });
      if (!r.ok) {
        const t = await (window.gfErrText?.(r, 'Could not save that note.') || 'Could not save that note.');
        if (msg) { msg.style.color = '#fca5a5'; msg.textContent = t; }
        return;
      }
    } catch (e) {
      if (msg) { msg.style.color = '#fca5a5'; msg.textContent = 'Network error — that note was not saved.' + (e && e.message ? ' (' + e.message + ')' : ''); }
      return;
    }
    // The note is in. Reload the record, and the roster behind it so the
    // count beside the link moves.
    await this._reloadArtistLog();
    try { await this.loadArtists(); this.render(); } catch (_e) { /* the record is saved either way */ }
  }

  /* Keyed on the ENTRY, not on a note id, because an automatic line has no
     note until the venue writes one -- so the thing being edited has to be
     identifiable before it exists. */
  startArtistNoteEdit(key) {
    if (!this._log) return;
    this._log.editingKey = _ma_key(key) || null;
    this._renderArtistLog();
    const ta = document.getElementById('_valEditBody');
    if (ta) { ta.focus(); ta.selectionStart = ta.selectionEnd = ta.value.length; }
  }

  cancelArtistNoteEdit() {
    if (!this._log) return;
    this._log.editingKey = null;
    this._renderArtistLog();
  }

  /* Edit on a DERIVED line: the venue's own words go under the site's. The
     same POST the composer uses, carrying the entry's key, so a second Edit
     re-opens the one note rather than stacking another under the event. */
  async saveArtistEntryNote(key) {
    const sk = _ma_key(key);
    const ta = document.getElementById('_valEditBody');
    const msg = document.getElementById('_valEditMsg');
    const body = (ta?.value || '').trim();
    if (!sk) {
      if (msg) { msg.style.color = '#fca5a5'; msg.textContent = 'Could not tell which line that was — close and re-open these notes.'; }
      return;
    }
    if (!body) {
      if (msg) { msg.style.color = '#fcd34d'; msg.textContent = 'Write something first — use Delete to remove the line instead.'; }
      return;
    }
    if (msg) { msg.style.color = '#94a3b8'; msg.textContent = 'Saving…'; }
    try {
      const r = await fetch(`/api/venues/${this.venueId}/artists/${this._log.artistId}/notes`, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ body, source_key: sk })
      });
      if (!r.ok) {
        const t = await (window.gfErrText?.(r, 'Could not save that note.') || 'Could not save that note.');
        if (msg) { msg.style.color = '#fca5a5'; msg.textContent = t; }
        return;
      }
    } catch (e) {
      if (msg) { msg.style.color = '#fca5a5'; msg.textContent = 'Network error — that note was not saved.' + (e && e.message ? ' (' + e.message + ')' : ''); }
      return;
    }
    this._log.editingKey = null;
    await this._reloadArtistLog();
    try { await this.loadArtists(); this.render(); } catch (_e) { /* the note is saved either way */ }
  }

  /* Edit on a per-NIGHT note writes the row Past Gigs already owns, rather
     than a second copy here that could disagree with it. */
  async saveArtistGigNote(gigId) {
    const gid = parseInt(gigId, 10);
    const ta = document.getElementById('_valEditBody');
    const msg = document.getElementById('_valEditMsg');
    const body = (ta?.value || '').trim();
    if (!gid) {
      if (msg) { msg.style.color = '#fca5a5'; msg.textContent = 'Could not tell which night that was — close and re-open these notes.'; }
      return;
    }
    if (!body) {
      if (msg) { msg.style.color = '#fcd34d'; msg.textContent = 'Write something first — use Delete to remove the note.'; }
      return;
    }
    if (msg) { msg.style.color = '#94a3b8'; msg.textContent = 'Saving…'; }
    try {
      const r = await fetch(`/api/venues/${this.venueId}/gigs/${gid}/artist-note/${this._log.artistId}`, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ notes: body })
      });
      if (!r.ok) {
        const t = await (window.gfErrText?.(r, 'Could not save that note.') || 'Could not save that note.');
        if (msg) { msg.style.color = '#fca5a5'; msg.textContent = t; }
        return;
      }
    } catch (e) {
      if (msg) { msg.style.color = '#fca5a5'; msg.textContent = 'Network error — that note was not saved.' + (e && e.message ? ' (' + e.message + ')' : ''); }
      return;
    }
    this._log.editingKey = null;
    await this._reloadArtistLog();
    try { await this.loadArtists(); this.render(); } catch (_e) { /* the note is saved either way */ }
  }

  deleteArtistGigNote(gigId) {
    const gid = parseInt(gigId, 10);
    if (!gid) return;
    const self = this;
    window.showStyledModal(
      'Delete this note?',
      '<p>This is your private note on that one night. It also shows under Past Gigs, and it goes from there too. The gig itself is untouched.</p>',
      [
        { text: 'Keep it', style: 'ghost' },
        {
          text: 'Delete Note', style: 'danger',
          onClick: async () => {
            if (typeof window.closeAllModals === 'function') {
              try { window.closeAllModals(); } catch (_e) { /* none open */ }
            }
            try {
              const r = await fetch(`/api/venues/${self.venueId}/gigs/${gid}/artist-note/${self._log.artistId}`, {
                method: 'DELETE', credentials: 'include'
              });
              if (!r.ok) {
                const t = await (window.gfErrText?.(r, 'Could not delete that note.') || 'Could not delete that note.');
                window.showErrorModal('Delete Failed', t);
                return false;
              }
            } catch (e) {
              window.showErrorModal('Delete Failed', 'Network error — that note was not deleted.' + (e && e.message ? ' (' + e.message + ')' : ''));
              return false;
            }
            await self._reloadArtistLog();
            try { await self.loadArtists(); self.render(); } catch (_e) { /* the note is gone either way */ }
            return false;
          }
        },
      ],
      { tone: 'error' }
    );
  }

  /* Delete on a DERIVED line. It cannot mean "delete the thing it
     describes" -- the night really was cancelled and the review really was
     left, and removing those rows would take the gig, its contract and its
     money with them -- so it takes the LINE off this record and the dialog
     says exactly that. Reversible, and the screen says where from. */
  hideArtistLogEntry(key) {
    const sk = _ma_key(key);
    if (!sk) return;
    const self = this;
    const entry = (this._log?.entries || []).find(e => e.key === sk);
    const what = (entry && entry.title) ? `&ldquo;${_ma_esc(entry.title)}&rdquo;` : 'this line';
    const hasNote = !!(entry && (entry.note_body || '').trim());
    window.showStyledModal(
      'Remove this from the record?',
      `<p>${what} comes off this list. GigsFill read it from your own gigs, offers and messages, so the booking, the offer or the message itself is <strong>not</strong> touched &mdash; only what this screen shows.</p>
       ${hasNote ? '<p>Your own note on it is kept and comes back with the line.</p>' : ''}
       <p style="opacity:0.85;">You can put it back any time: it moves to <em>removed lines</em> at the bottom of this screen.</p>`,
      [
        { text: 'Keep it', style: 'ghost' },
        {
          text: 'Remove From Record', style: 'danger',
          onClick: async () => {
            /* Closed BEFORE the first await, per gf-modals' contract: a
               handler returning a Promise keeps its dialog open, and the
               failure path below opens its own. */
            if (typeof window.closeAllModals === 'function') {
              try { window.closeAllModals(); } catch (_e) { /* none open */ }
            }
            try {
              const r = await fetch(`/api/venues/${self.venueId}/artists/${self._log.artistId}/log/hide`, {
                method: 'POST', credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ source_key: sk })
              });
              if (!r.ok) {
                const t = await (window.gfErrText?.(r, 'Could not remove that line.') || 'Could not remove that line.');
                window.showErrorModal('Remove Failed', t);
                return false;
              }
            } catch (e) {
              window.showErrorModal('Remove Failed', 'Network error — that line is still on the record.' + (e && e.message ? ' (' + e.message + ')' : ''));
              return false;
            }
            await self._reloadArtistLog();
            return false;
          }
        },
      ],
      { tone: 'error' }
    );
  }

  /* Putting a true line back is always safe, so it asks nothing -- the same
     reasoning as clearing an availability answer. */
  async unhideArtistLogEntry(key) {
    const sk = _ma_key(key);
    if (!sk || !this._log) return;
    try {
      const r = await fetch(`/api/venues/${this.venueId}/artists/${this._log.artistId}/log/unhide`, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source_key: sk })
      });
      if (!r.ok) {
        const t = await (window.gfErrText?.(r, 'Could not restore that line.') || 'Could not restore that line.');
        window.showErrorModal('Restore Failed', t);
        return;
      }
    } catch (e) {
      window.showErrorModal('Restore Failed', 'Network error — that line was not restored.' + (e && e.message ? ' (' + e.message + ')' : ''));
      return;
    }
    await this._reloadArtistLog();
  }

  async saveArtistNoteEdit(noteId) {
    const ta = document.getElementById('_valEditBody');
    const dt = document.getElementById('_valEditDate');
    const msg = document.getElementById('_valEditMsg');
    const body = (ta?.value || '').trim();
    if (!body) {
      if (msg) { msg.style.color = '#fcd34d'; msg.textContent = 'Write something first — use Delete to remove the note.'; }
      return;
    }
    if (msg) { msg.style.color = '#94a3b8'; msg.textContent = 'Saving…'; }
    try {
      const r = await fetch(`/api/venues/${this.venueId}/artist-notes/${noteId}`, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ body, note_date: (dt?.value || '') })
      });
      if (!r.ok) {
        const t = await (window.gfErrText?.(r, 'Could not save that change.') || 'Could not save that change.');
        if (msg) { msg.style.color = '#fca5a5'; msg.textContent = t; }
        return;
      }
    } catch (e) {
      if (msg) { msg.style.color = '#fca5a5'; msg.textContent = 'Network error — that change was not saved.' + (e && e.message ? ' (' + e.message + ')' : ''); }
      return;
    }
    this._log.editingKey = null;
    await this._reloadArtistLog();
  }

  deleteArtistNote(noteId) {
    const self = this;
    window.showStyledModal(
      'Delete this note?',
      '<p>Only this one note goes. Everything GigsFill recorded by itself — bookings, cancellations, offers, messages — stays, because it is read from your gigs rather than stored here.</p>',
      [
        { text: 'Keep it', style: 'ghost' },
        {
          text: 'Delete Note', style: 'danger',
          onClick: async () => {
            /* Closed BEFORE the first await, per gf-modals' contract: a
               handler returning a Promise keeps its dialog open, and the
               failure path below opens its own — stacking an error under a
               live confirmation is the same bug twice. */
            if (typeof window.closeAllModals === 'function') {
              try { window.closeAllModals(); } catch (_e) { /* none open */ }
            }
            try {
              const r = await fetch(`/api/venues/${self.venueId}/artist-notes/${noteId}`, {
                method: 'DELETE', credentials: 'include'
              });
              if (!r.ok) {
                const t = await (window.gfErrText?.(r, 'Could not delete that note.') || 'Could not delete that note.');
                window.showErrorModal('Delete Failed', t);
                return false;
              }
            } catch (e) {
              window.showErrorModal('Delete Failed', 'Network error — that note was not deleted.' + (e && e.message ? ' (' + e.message + ')' : ''));
              return false;
            }
            await self._reloadArtistLog();
            try { await self.loadArtists(); self.render(); } catch (_e) { /* the note is gone either way */ }
            return false;
          }
        },
      ],
      { tone: 'error' }
    );
  }

  /* Can `showGigDetails` actually open this one? It reads the same roster
     array this asks, so the two cannot disagree -- a second predicate here
     would eventually draw a link for a gig the opener cannot find, which is
     precisely the state this check exists to avoid. */
  _gigIsOnTheRoster(gigId) {
    const want = parseInt(gigId, 10);
    if (!want) return false;
    for (const a of (this.artists || [])) {
      if ((a.gigs || []).some(g => parseInt(g.id, 10) === want)) return true;
    }
    return false;
  }

  /* Re-read the record. The modal is rebuilt from the response rather than
     patched in place, so a line the server worded differently from what the
     browser guessed cannot persist on screen. */
  async _reloadArtistLog() {
    if (!this._log) return;
    try {
      const r = await fetch(`/api/venues/${this.venueId}/artists/${this._log.artistId}/log`, { credentials: 'include' });
      if (r.ok) {
        const d = await r.json();
        this._log.entries = d.entries || [];
        this._log.hidden = d.hidden || [];
        this._log.today = d.today || this._log.today;
        this._log.failed = d.failed || [];
      }
    } catch (e) { /* leave what is on screen alone */ }
    this._renderArtistLog();
  }

}

// Global instance
let myArtists;

// Initialize on DOM ready
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => {
    const params = new URLSearchParams(window.location.search);
    const venueId = params.get('venue_id');
    if (venueId && document.getElementById('myArtists')) {
      myArtists = new MyArtists(venueId);
      window.myArtists = myArtists; // v93: Expose on window for other scripts
    }
  });
} else {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get('venue_id');
  if (venueId && document.getElementById('myArtists')) {
    myArtists = new MyArtists(venueId);
    window.myArtists = myArtists; // v93: Expose on window for other scripts
  }
}
