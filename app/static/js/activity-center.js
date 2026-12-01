// v88: Activity Center - Clickable Bubbles + Filtering by Artist/Venue

// Audit fix (May 2026 part 6): HTML-escape helper for user-controlled fields.
// Notification fields (title, message, venue_name, artist_name, gig_title,
// cancellation_reason) are venue-/artist-supplied. A venue named `<img src=x
// onerror=...>` would otherwise execute JS in every artist's session that
// viewed a notification involving them. Wide blast radius.
function _ac_esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// A name is not a pattern. `new RegExp(name)` on a venue called
// "Mickey's (Downtown)" builds a capture group, and on one holding an
// unclosed `[` it THROWS -- which blanks the whole Activity Center, every
// row, for anybody with a notification naming that room. Six sites spelled
// this escape out inline; the four in `formatNotificationMessage`'s
// `default:` branch -- the catch-all that renders every type with no case
// of its own -- spelled it nowhere (2026-12-01).
function _ac_re(s) {
  return String(s == null ? '' : s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

class ActivityCenter {
  constructor(containerId, entityId = null, entityType = null) {
    this.container = document.getElementById(containerId);
    if (!this.container) return;

    // 🔥 v89 FIX: bind instance immediately for inline onclick handlers
    if (containerId === 'activityCenter') {
      window.activityCenter = this;
    }
    if (containerId === 'venueActivityCenter') {
      window.activityCenterVenue = this;
    }
    
    this.notifications = [];
    this.currentPage = 1;
    this.perPage = 10;
    // 🔥 DEFAULT FILTER: Unread for artist + venue pages
    this.activeFilters = new Set(['unread']);

    this.isVenue = containerId === 'venueActivityCenter';
    this.entityId = entityId;
    this.entityType = entityType;

    this.render();
    this.loadNotifications();

  }

  toggleFilter(filter) {
    if (this.activeFilters.has(filter)) {
      this.activeFilters.delete(filter);
    } else {
      this.activeFilters.add(filter); // v73: Allow multiple filters
    }
    this.render(); // Re-render to update bubble styles
    this.currentPage = 1; // Reset to first page on filter change
    this.displayFiltered();
  }

  calculateStats() {
    return {
      all: this.notifications.length,
      unread: this.notifications.filter(n => !n.is_read).length,
      booked: this.notifications.filter(n => n.notification_type === 'gig_booked').length,
      cancelled: this.notifications.filter(n => n.notification_type === 'gig_cancelled').length,
      preferred: this.notifications.filter(n => n.notification_type === 'preferred_approved').length,
      requests: this.notifications.filter(n => n.notification_type === 'preferred_request').length,
      denied: this.notifications.filter(n => n.notification_type === 'preferred_denied').length
    };
  }

  render() {
    const stats = this.calculateStats();
    const isActive = (filter) => this.activeFilters.has(filter);
    
    // v73: Different bubbles for venue vs artist
    const bubbles = this.isVenue ? `
      <div class="stat-bubble" onclick="window.activityCenterVenue.toggleFilter('all')" style="background: ${isActive('all') ? 'rgba(124, 107, 255, 0.3)' : 'rgba(124, 107, 255, 0.1)'}; border: 2px solid ${isActive('all') ? '#7c6bff' : 'rgba(124, 107, 255, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('all') ? '0 0 12px rgba(124, 107, 255, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #7c6bff;">${stats.all}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">All</span>
      </div>
      
      <div class="stat-bubble" onclick="window.activityCenterVenue.toggleFilter('unread')" style="background: ${isActive('unread') ? 'rgba(91, 140, 255, 0.3)' : 'rgba(91, 140, 255, 0.1)'}; border: 2px solid ${isActive('unread') ? '#5b8cff' : 'rgba(91, 140, 255, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('unread') ? '0 0 12px rgba(91, 140, 255, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #5b8cff;">${stats.unread}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Unread</span>
      </div>
      
      <div class="stat-bubble" onclick="window.activityCenterVenue.toggleFilter('booked')" style="background: ${isActive('booked') ? 'rgba(34, 197, 94, 0.3)' : 'rgba(34, 197, 94, 0.1)'}; border: 2px solid ${isActive('booked') ? '#22c55e' : 'rgba(34, 197, 94, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('booked') ? '0 0 12px rgba(34, 197, 94, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #22c55e;">${stats.booked}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Gigs Booked</span>
      </div>
      
      <div class="stat-bubble" onclick="window.activityCenterVenue.toggleFilter('cancelled')" style="background: ${isActive('cancelled') ? 'rgba(239, 68, 68, 0.3)' : 'rgba(239, 68, 68, 0.1)'}; border: 2px solid ${isActive('cancelled') ? '#ef4444' : 'rgba(239, 68, 68, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('cancelled') ? '0 0 12px rgba(239, 68, 68, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #ef4444;">${stats.cancelled}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Gigs Cancelled</span>
      </div>
      
      <div class="stat-bubble" onclick="window.activityCenterVenue.toggleFilter('requests')" style="background: ${isActive('requests') ? 'rgba(249, 115, 22, 0.3)' : 'rgba(249, 115, 22, 0.1)'}; border: 2px solid ${isActive('requests') ? '#f97316' : 'rgba(249, 115, 22, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('requests') ? '0 0 12px rgba(249, 115, 22, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #f97316;">${stats.requests}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Preferred Requests</span>
      </div>
    ` : `
      <div class="stat-bubble" onclick="window.activityCenter.toggleFilter('all')" style="background: ${isActive('all') ? 'rgba(124, 107, 255, 0.3)' : 'rgba(124, 107, 255, 0.1)'}; border: 2px solid ${isActive('all') ? '#7c6bff' : 'rgba(124, 107, 255, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('all') ? '0 0 12px rgba(124, 107, 255, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #7c6bff;">${stats.all}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">All</span>
      </div>
      
      <div class="stat-bubble" onclick="window.activityCenter.toggleFilter('unread')" style="background: ${isActive('unread') ? 'rgba(91, 140, 255, 0.3)' : 'rgba(91, 140, 255, 0.1)'}; border: 2px solid ${isActive('unread') ? '#5b8cff' : 'rgba(91, 140, 255, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('unread') ? '0 0 12px rgba(91, 140, 255, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #5b8cff;">${stats.unread}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Unread</span>
      </div>
      
      <div class="stat-bubble" onclick="window.activityCenter.toggleFilter('booked')" style="background: ${isActive('booked') ? 'rgba(34, 197, 94, 0.3)' : 'rgba(34, 197, 94, 0.1)'}; border: 2px solid ${isActive('booked') ? '#22c55e' : 'rgba(34, 197, 94, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('booked') ? '0 0 12px rgba(34, 197, 94, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #22c55e;">${stats.booked}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Gigs Booked</span>
      </div>
      
      <div class="stat-bubble" onclick="window.activityCenter.toggleFilter('cancelled')" style="background: ${isActive('cancelled') ? 'rgba(239, 68, 68, 0.3)' : 'rgba(239, 68, 68, 0.1)'}; border: 2px solid ${isActive('cancelled') ? '#ef4444' : 'rgba(239, 68, 68, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('cancelled') ? '0 0 12px rgba(239, 68, 68, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #ef4444;">${stats.cancelled}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Gigs Cancelled</span>
      </div>
      
      <div class="stat-bubble" onclick="window.activityCenter.toggleFilter('requests')" style="background: ${isActive('requests') ? 'rgba(249, 115, 22, 0.3)' : 'rgba(249, 115, 22, 0.1)'}; border: 2px solid ${isActive('requests') ? '#f97316' : 'rgba(249, 115, 22, 0.3)'}; padding: 4px 8px; border-radius: 4px; cursor: pointer; transition: all 0.2s; box-shadow: ${isActive('requests') ? '0 0 12px rgba(249, 115, 22, 0.5)' : 'none'};">
        <span style="font-size: 0.9rem; font-weight: 600; color: #f97316;">${stats.requests}</span>
        <span style="font-size: 0.75rem; color: var(--text-muted); margin-left: 4px;">Preferred Requests</span>
      </div>
    `;
    
    this.container.innerHTML = `
      <div style="display: flex; align-items: center; gap: 12px; margin-bottom: 0.75rem; flex-wrap: wrap;">
        <h2 style="margin: 0; font-size: 1rem;">Activity Center</h2>
        
        <div style="display: flex; gap: 8px; flex-wrap: wrap;">
          ${bubbles}
        </div>
      </div>
      
      <div id="notificationsList${this.isVenue ? 'Venue' : ''}" style="display: flex; flex-direction: column; gap: 4px;"></div>
    `;
  }

  displayFiltered() {
    const listEl = document.getElementById('notificationsList' + (this.isVenue ? 'Venue' : ''));
    if (!listEl) return;
    const instanceName = this.isVenue ? 'activityCenterVenue' : 'activityCenter';
    
    let filtered = this.notifications;
    
    // v73: If no filters selected, show nothing
    if (this.activeFilters.size === 0) {
      listEl.innerHTML = '<p style="color: var(--text-muted); text-align: left; padding: 1rem; font-size: 0.9rem;">No notification filters selected</p>';
      return;
    }
    
    // If 'all' is selected, show all
    if (this.activeFilters.has('all')) {
      filtered = this.notifications;
    } else {
      // Apply multiple filters (OR logic)
      filtered = this.notifications.filter(n => {
        if (this.activeFilters.has('unread') && !n.is_read) return true;
        if (this.activeFilters.has('booked') && (n.notification_type === 'gig_booked' || n.notification_type === 'gig_edited')) return true;
        if (this.activeFilters.has('cancelled') && n.notification_type === 'gig_cancelled') return true;
        if (this.activeFilters.has('preferred') && n.notification_type === 'preferred_approved') return true;
        if (this.activeFilters.has('requests') && n.notification_type === 'preferred_request') return true;
        if (this.activeFilters.has('denied') && n.notification_type === 'preferred_denied') return true;
        return false;
      });
    }
    
    if (filtered.length === 0) {
      listEl.innerHTML = '<p style="color: var(--text-muted); text-align: left; padding: 1rem; font-size: 0.9rem;">No notifications in this category</p>';
      return;
    }

    // Group payment_cancelled / payment_reinstated notifications that
    // share a gig + happened within 2 minutes of each other into a
    // single row. A venue cancelling 3 slots fires 3 notifications in
    // ~5s; without grouping the feed is a wall of near-duplicates.
    // Each surviving "group row" carries the latest notification's
    // id (read state) + a list of all members for the detail render.
    filtered = (() => {
      const out = [];
      const GROUP_TYPES = new Set(['payment_cancelled', 'payment_reinstated']);
      const GROUP_WINDOW_MS = 120_000;
      let bucket = null;
      const flush = () => {
        if (!bucket) return;
        if (bucket.members.length > 1) {
          // Keep the FIRST notification as the canonical entry but
          // attach the full members array so formatNotificationMessage
          // can render a grouped summary.
          const head = { ...bucket.members[0], _groupMembers: bucket.members };
          out.push(head);
        } else {
          out.push(bucket.members[0]);
        }
        bucket = null;
      };
      for (const n of filtered) {
        if (!GROUP_TYPES.has(n.notification_type) || !n.gig_id) {
          flush();
          out.push(n);
          continue;
        }
        const ts = n.created_at ? Date.parse((n.created_at.includes('Z') || n.created_at.includes('+'))
          ? n.created_at : n.created_at.replace(' ', 'T') + 'Z') : 0;
        if (bucket && bucket.type === n.notification_type
            && bucket.gigId === n.gig_id
            && Math.abs(bucket.ts - ts) < GROUP_WINDOW_MS) {
          bucket.members.push(n);
          // Track most-recent ts so a slow trickle still groups.
          bucket.ts = Math.max(bucket.ts, ts);
        } else {
          flush();
          bucket = { type: n.notification_type, gigId: n.gig_id, ts, members: [n] };
        }
      }
      flush();
      return out;
    })();

    // Pagination
    const totalPages = Math.ceil(filtered.length / this.perPage);
    if (this.currentPage > totalPages) this.currentPage = totalPages;
    if (this.currentPage < 1) this.currentPage = 1;
    const startIdx = (this.currentPage - 1) * this.perPage;
    const pageItems = filtered.slice(startIdx, startIdx + this.perPage);
    
    const rows = pageItems.map(n => {
      const dateStr = n.created_at;
      let date = '';
      if (dateStr) {
        // created_at is stored as UTC from Python's datetime.utcnow()
        // Ensure we parse it as UTC by appending 'Z' if no timezone info
        const utcStr = dateStr.includes('Z') || dateStr.includes('+') ? dateStr : dateStr.replace(' ', 'T') + 'Z';
        const d = new Date(utcStr);
        if (!isNaN(d.getTime())) {
          date = d.toLocaleDateString();
        }
      }
      let messageWithLinks = this.formatNotificationMessage(n);
      
      // Action buttons (approve/deny, accept/decline)
      let actionButtons = '';
      if (this.isVenue && n.notification_type === 'preferred_request' && n.artist_id && n.venue_id) {
        // Message Artist sits first, deliberately. 2026-11-17, the owner:
        // "so they can start a dialog before making a decision if they want
        // to. Maybe venue user wants to ask them how many people can they
        // bring in" -- the conversation comes BEFORE Approve and Deny, so it
        // comes before them on the row too. Not the per-gig thread: there is
        // no gig yet, which is the whole point (see openArtistChatModal).
        actionButtons = `
          <div style="display: flex; gap: 4px;">
            <button onclick="event.stopPropagation(); window.openArtistChatModal && window.openArtistChatModal(${n.venue_id}, ${n.artist_id}, ${(window.jsAttr || JSON.stringify)(n.artist_name || 'Artist')})" class="btn ghost" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500; color:#06b6d4; border-color:rgba(6,182,212,0.3);" title="Message this artist — not tied to a gig">Message</button>
            <button onclick="event.stopPropagation(); window.${instanceName}.approvePreferred(${n.artist_id}, ${n.venue_id})" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #22c55e; border: 1px solid #22c55e; line-height: 1.4; font-weight: 500;">Approve</button>
            <button onclick="event.stopPropagation(); window.${instanceName}.denyPreferred(${n.artist_id}, ${n.venue_id})" class="btn ghost" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500;">Deny</button>
          </div>
        `;
      }
      // A showcase ask from an artist, to a venue that is on GigsFill.
      // 2026-12-01, the owner: *"they should have approve button etc so
      // user can make decision immediately and it follows same path as we
      // currently have to book the gig"*.
      //
      // Approve OPENS the existing decision screen rather than posting a
      // yes, and that is not a shortcut dodged: the reply endpoint takes
      // the terms with the yes, deliberately -- *"collect terms first,
      // then send the yes"* -- because the pitch names no pay and a yes
      // without one commits the venue to a figure they never saw. So the
      // button is one click from the decision, and the decision is the
      // screen that already exists.
      //
      // A decline carries no terms, so it is a real one-click action and
      // posts straight through.
      if (this.isVenue && n.notification_type === 'showcase_ask' && n.action_token) {
        actionButtons = `
          <div style="display: flex; gap: 4px;">
            <button onclick="event.stopPropagation(); window.${instanceName}.openShowcaseAsk('${n.action_token}')" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #22c55e; border: 1px solid #22c55e; line-height: 1.4; font-weight: 500;" title="See the night and set the pay">Approve</button>
            <button onclick="event.stopPropagation(); window.${instanceName}.declineShowcaseAsk('${n.action_token}')" class="btn ghost" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500;">Not this one</button>
          </div>
        `;
      }
      if (n.notification_type === 'entity_invite' && n.action_token) {
        actionButtons = `
          <div style="display: flex; gap: 4px;">
            <button onclick="event.stopPropagation(); window.${instanceName}.acceptEntityInvite('${n.action_token}', ${n.id})" class="btn" style="padding: 3px 10px; font-size: 0.7rem; background: #22c55e; border: 1px solid #22c55e; line-height: 1.4; font-weight: 500;">Accept</button>
            <button onclick="event.stopPropagation(); window.${instanceName}.declineEntityInvite('${n.action_token}', ${n.id})" class="btn ghost" style="padding: 3px 10px; font-size: 0.7rem; line-height: 1.4; font-weight: 500;">Decline</button>
          </div>
        `;
      }
      if (n.notification_type === 'entity_invite_accepted') {
        actionButtons = `<span style="font-size: 0.7rem; color: #22c55e; font-weight: 600; text-transform: uppercase;">✓ Accepted</span>`;
      }
      if (n.notification_type === 'entity_invite_declined') {
        actionButtons = `<span style="font-size: 0.7rem; color: #ef4444; font-weight: 600; text-transform: uppercase;">✕ Declined</span>`;
      }
      if (n.notification_type === 'waitlist_exhausted_venue') {
        actionButtons = `<span style="font-size: 0.7rem; color: #f59e0b; font-weight: 600;">⚠️ Artists Notified</span>`;
      }
      
      // Split message into main + detail for two-line display.
      // Audit fix (May 2026 part 6): escape the title before interpolating;
      // mainText/detail come from formatNotificationMessage which now escapes
      // its own outputs.
      const msgParts = (typeof messageWithLinks === 'object') ? messageWithLinks : this.splitMessage(messageWithLinks);
      const titleClean = _ac_esc((n.title || '').replace(/!$/, ''));
      const rowBg = n.is_read ? 'rgba(255,255,255,0.02)' : 'rgba(91, 140, 255, 0.08)';
      const borderColor = n.is_read ? 'transparent' : '#5b8cff';
      const titleColor = n.is_read ? 'var(--text)' : '#5b8cff';
      const mainText = msgParts.main || msgParts;
      const detailLine = msgParts.detail ? '<div style="padding-left: 252px; color: var(--text-muted); font-size: 0.82rem; margin-top: 1px; font-style: italic;">' + msgParts.detail + '</div>' : '';
      
      return '<div onclick="window.' + instanceName + '.markAsRead(' + n.id + ')" style="padding: 6px 8px; background: ' + rowBg + '; border-left: 3px solid ' + borderColor + '; border-radius: 4px; cursor: pointer;" onmouseover="this.style.background=\'rgba(255,255,255,0.05)\'" onmouseout="this.style.background=\'' + rowBg + '\'">' +
        '<div style="display: flex; align-items: flex-start; gap: 8px;">' +
          '<div style="flex: 1; min-width: 0;">' +
            '<div style="display: flex; align-items: flex-start; gap: 8px;">' +
              '<div style="font-size: 0.85rem; flex: 1; min-width: 0;">' +
                '<div style="display: flex; align-items: baseline;">' +
                  '<strong style="color: ' + titleColor + '; font-size: 0.85rem; white-space: nowrap; min-width: 240px; margin-right: 12px; flex-shrink: 0;">' + titleClean + '</strong>' +
                  '<span style="color: var(--text-muted); font-size: 0.85rem;">' + mainText + '</span>' +
                '</div>' +
                detailLine +
              '</div>' +
              actionButtons +
            '</div>' +
          '</div>' +
          '<span style="color: var(--text-muted); font-size: 0.75rem; white-space: nowrap; margin-top: 2px;">' + date + '</span>' +
          '<button onclick="event.stopPropagation(); window.' + instanceName + '.deleteNotification(' + n.id + ')" title="Delete" style="background: none; border: none; cursor: pointer; color: var(--text-muted); font-size: 0.85rem; padding: 2px 6px; border-radius: 4px; transition: all 0.15s; flex-shrink: 0;" onmouseover="this.style.color=\'#ef4444\';this.style.background=\'rgba(239,68,68,0.1)\'" onmouseout="this.style.color=\'var(--text-muted)\';this.style.background=\'none\'">&#10005;</button>' +
        '</div>' +
      '</div>';
    }).join('');

    // Pagination controls
    let paginationHtml = '';
    if (totalPages > 1) {
      paginationHtml = `
        <div style="display: flex; justify-content: flex-end; align-items: center; gap: 8px; margin-top: 8px; font-size: 0.75rem; color: var(--text-muted);">
          <span>Page ${this.currentPage} of ${totalPages}</span>
          <button onclick="event.stopPropagation(); window.${instanceName}.goPage(${this.currentPage - 1})" ${this.currentPage <= 1 ? 'disabled' : ''} style="background: rgba(255,255,255,0.05); border: 1px solid var(--glass-border, rgba(255,255,255,0.1)); color: ${this.currentPage <= 1 ? 'rgba(255,255,255,0.2)' : 'var(--text)'}; padding: 4px 10px; border-radius: 4px; cursor: ${this.currentPage <= 1 ? 'default' : 'pointer'}; font-size: 0.75rem;">◀ Prev</button>
          <button onclick="event.stopPropagation(); window.${instanceName}.goPage(${this.currentPage + 1})" ${this.currentPage >= totalPages ? 'disabled' : ''} style="background: rgba(255,255,255,0.05); border: 1px solid var(--glass-border, rgba(255,255,255,0.1)); color: ${this.currentPage >= totalPages ? 'rgba(255,255,255,0.2)' : 'var(--text)'}; padding: 4px 10px; border-radius: 4px; cursor: ${this.currentPage >= totalPages ? 'default' : 'pointer'}; font-size: 0.75rem;">Next ▶</button>
        </div>
      `;
    }

    listEl.innerHTML = rows + paginationHtml;
  }

  goPage(page) {
    this.currentPage = page;
    this.displayFiltered();
  }

  async deleteNotification(notificationId) {
    try {
      await fetch(`/api/notifications/${notificationId}`, {
        method: 'DELETE',
        credentials: 'include'
      });
      // Remove from local array
      this.notifications = this.notifications.filter(n => n.id !== notificationId);
      this.render();
      this.displayFiltered();
      
      // Update badge with new unread count
      const stats = this.calculateStats();
      const activityBadge = document.getElementById('activityBadge');
      if (activityBadge) {
        activityBadge.textContent = `(${stats.unread})`;
      }
    } catch (error) {
      console.error('Error deleting notification:', error);
    }
  }

  // Convert 24-hour time string (HH:MM) to 12-hour format (H:MM AM/PM)
  formatTimeTo12Hour(timeStr) {
    if (!timeStr) return '';
    
    // Handle HH:MM or HH:MM:SS format
    const parts = timeStr.split(':');
    if (parts.length < 2) return timeStr;
    
    let hours = parseInt(parts[0], 10);
    const minutes = parts[1];
    
    if (isNaN(hours)) return timeStr;
    
    const ampm = hours >= 12 ? 'PM' : 'AM';
    hours = hours % 12;
    if (hours === 0) hours = 12;
    
    return `${hours}:${minutes} ${ampm}`;
  }

  formatNotificationMessage(n) {
    // Audit fix (May 2026 part 6): escape every venue/artist-controlled string
    // before building HTML. Without this, a venue/artist named `<img onerror=...>`
    // executes JS in every viewer's notification panel. The IDs are coerced to
    // int so they can't break out of the href attribute.
    const _aid = parseInt(n.artist_id, 10) || 0;
    const _vid = parseInt(n.venue_id, 10) || 0;
    const _aname_esc = _ac_esc(n.artist_name);
    const _vname_esc = _ac_esc(n.venue_name);

    // Create hyperlinks for names
    const artistLink = n.artist_name && n.artist_id ?
      `<a href="/app/artist-profile.html?artist_id=${_aid}" target="_blank" onclick="event.stopPropagation()" style="color: #7c6bff; text-decoration: none; font-weight: 600;">${_aname_esc}</a>` :
      _aname_esc;

    const venueLink = n.venue_name && n.venue_id ?
      `<a href="/app/venue-profile.html?venue_id=${_vid}" target="_blank" onclick="event.stopPropagation()" style="color: #7c6bff; text-decoration: none; font-weight: 600;">${_vname_esc}</a>` :
      _vname_esc;

    // Format date and time if available
    let gigDate = '';
    let gigTime = '';
    if (n.gig_date) {
      const _ds = String(n.gig_date).match(/(\d{4})-(\d{2})-(\d{2})/);
      if (_ds) {
        const dateObj = new Date(parseInt(_ds[1]), parseInt(_ds[2]) - 1, parseInt(_ds[3]));
        gigDate = dateObj.toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' });
      }
    }
    // Prefer slot-specific start_time when this notification is about a
    // particular slot (multi-slot gigs). Backend sets slot_start_time when
    // the message contains "Slot N" and that slot exists; otherwise fall
    // back to the parent gig's start_time.
    const effectiveStartTime = n.slot_start_time || n.gig_start_time;
    if (effectiveStartTime) {
      gigTime = this.formatTimeTo12Hour(effectiveStartTime);
    }

    // Helper: apply name links to a raw message string.
    // Audit fix (May 2026 part 6): escape the message FIRST, then substitute
    // the (escaped) plain-text name with the link HTML. This lets the
    // already-escaped artistLink/venueLink survive while raw HTML inside the
    // message itself is neutralized.
    const linkify = (msg) => {
      msg = _ac_esc(msg);
      if (n.artist_name && n.artist_id) {
        const _aesc = _ac_esc(n.artist_name);
        msg = msg.replace(new RegExp(_ac_re(_aesc), 'g'), artistLink);
      }
      if (n.venue_name && n.venue_id) {
        const _vesc = _ac_esc(n.venue_name);
        msg = msg.replace(new RegExp(_ac_re(_vesc), 'g'), venueLink);
      }
      return msg;
    };

    // Custom formatting based on notification type
    switch (n.notification_type) {
      // RENDER THE STORED MESSAGE (2026-11-20). The owner: *"why are their
      // two noticies for aztec has approved...and 2 different revoked
      // messages?"*
      //
      // Because each of these events writes TWO rows -- one for the venue
      // and one for the artist -- and the two cases this replaces threw
      // the stored text away and rebuilt ONE sentence from the
      // notification_type. So the venue's row ("You approved Fridays Past
      // as a preferred artist.") and the artist's ("The Aztec Shawnee
      // Theater has approved you as a preferred artist!") both rendered as
      // the same third sentence, and read as a duplicate.
      //
      // The stored messages are already correct and already side-specific:
      // "You approved X" to the venue, "X has approved you" to the artist.
      // Rebuilding them here could only lose that. An owner who holds both
      // the venue and the artist sees both rows, which is right -- both
      // things happened to them.
      //
      // `linkify` still turns the names inside the stored text into
      // profile links, so nothing is lost visually.
      case 'preferred_approved':
      case 'preferred_denied':
      case 'preferred_revoked':
      case 'preferred_request':
        return n.message ? linkify(n.message)
          : `${venueLink} / ${artistLink}`;
      
      case 'gig_cancelled': {
        // Slot cancellation — split into two lines
        if (n.message && n.message.includes('Slot')) {
          let msg = linkify(n.message);
          // Split at ". Slot" or ". Your Slot"
          const slotMatch = msg.match(/^(.*?\.\s*)((?:Your\s+)?Slot\s+.*)$/i);
          if (slotMatch) {
            return { main: slotMatch[1].trim(), detail: slotMatch[2].trim() };
          }
          return { main: msg, detail: '' };
        }
        // Non-slot cancellation
        let mainMsg = '';
        if (gigDate && gigTime) {
          mainMsg = `${artistLink} Cancelled gig at ${venueLink} on ${gigDate} at ${gigTime}.`;
        } else if (gigDate) {
          mainMsg = `${artistLink} Cancelled gig at ${venueLink} on ${gigDate}.`;
        } else {
          mainMsg = `${artistLink} Cancelled gig at ${venueLink}.`;
        }
        return { main: mainMsg, detail: '' };
      }
      
      case 'gig_booked': {
        // Build the rich main message from structured fields so multi-slot
        // gigs match the single-slot phrasing ("X booked a gig at Y on Date at Time")
        // and use friendly date formatting instead of the raw ISO string from the DB.
        // The "Slot N" suffix (if present in the message) becomes the detail line.
        let mainMsg = '';
        if (gigDate && gigTime) {
          mainMsg = `${artistLink} booked a gig at ${venueLink} on ${gigDate} at ${gigTime}.`;
        } else if (gigDate) {
          mainMsg = `${artistLink} booked a gig at ${venueLink} on ${gigDate}.`;
        } else {
          mainMsg = `${artistLink} booked a gig at ${venueLink}.`;
        }
        // Detect "Slot N" suffix in the raw message and surface it as detail.
        let detail = '';
        if (n.message) {
          const slotMatch = String(n.message).match(/((?:Booked\s+)?Slot\s+[^.]+)\.?\s*$/i);
          if (slotMatch) detail = slotMatch[1].trim();
        }
        return { main: mainMsg, detail };
      }
      
      case 'gig_edited': {
        // Slot edit — split into two lines matching gig_booked format
        if (n.message && n.message.includes('Slot')) {
          let msg = linkify(n.message);
          const slotMatch = msg.match(/^(.*?\.\s*)((?:Updated\s+)?Slot\s+.*)$/i);
          if (slotMatch) {
            return { main: slotMatch[1].trim(), detail: slotMatch[2].trim() };
          }
          return { main: msg, detail: '' };
        }
        // Non-slot edit
        let mainMsg = '';
        if (gigDate && gigTime) {
          mainMsg = `${venueLink} updated your gig on ${gigDate} at ${gigTime}.`;
        } else if (gigDate) {
          mainMsg = `${venueLink} updated your gig on ${gigDate}.`;
        } else {
          mainMsg = `${venueLink} updated your gig.`;
        }
        return { main: mainMsg, detail: '' };
      }

      case 'preferred_request':
        return `${artistLink} requested preferred status at ${venueLink}.`;
      
      case 'contract_pending': {
        let msg = linkify(n.message || '');
        if (!this.isVenue && n.gig_id) {
          msg += '<div style="margin-top:8px; display:flex; flex-wrap:wrap; gap:10px;">' +
            '<a href="javascript:void(0)" onclick="event.stopPropagation(); window.openGigModalForContractUpload && window.openGigModalForContractUpload(' + n.gig_id + ')" style="color: #c4b5fd; text-decoration: none; font-weight: 600; font-size:0.82rem; padding:4px 12px; background:rgba(139,92,246,0.15); border:1px solid rgba(139,92,246,0.3); border-radius:6px; display:inline-block;">⬇ Download Contract PDF</a>' +
            '<a href="javascript:void(0)" onclick="event.stopPropagation(); window.openGigModalForContractUpload && window.openGigModalForContractUpload(' + n.gig_id + ')" style="color: #c4b5fd; text-decoration: none; font-weight: 600; font-size:0.82rem; padding:4px 12px; background:rgba(139,92,246,0.25); border:1px solid rgba(139,92,246,0.4); border-radius:6px; display:inline-block;">⬆ Upload Signed Contract PDF</a>' +
            '</div>';
        }
        return msg;
      }
            case 'contract_artist_signed': {
        // Artist: you uploaded, waiting on venue
        let msg = linkify(n.message || '');
        return msg;
      }
            case 'contract_countersign_needed': {
        let msg = `${artistLink} has signed the contract for ${_ac_esc(n.gig_title || gigDate || 'a gig')}.`;
        if (n.gig_id) {
          msg += ` <a href="javascript:void(0)" onclick="event.stopPropagation(); window.showCountersignModal && window.showCountersignModal(${n.gig_id})" style="color: #a78bfa; text-decoration: none; font-weight: 600; border-bottom: 1px dashed rgba(167,139,250,0.5);">Countersign Contract →</a>`;
        }
        return msg;
      }
      
      case 'contract_ready': {
        // Per-gig PDF: venue uploaded contract, artist needs to download/sign/upload
        let msg = linkify(n.message || '');
        if (!this.isVenue && n.gig_id) {
          msg += ` <a href="javascript:void(0)" onclick="event.stopPropagation(); window.openGigModalForContractUpload && window.openGigModalForContractUpload(${n.gig_id})" style="color: #06b6d4; text-decoration: none; font-weight: 600; border-bottom: 1px dashed rgba(6,182,212,0.5);">Download & Sign Contract →</a>`;
        }
        return msg;
      }
      
      /* A hold offer, on the ACT's side. The row carries `artist_id`
         since 2026-11-28 -- before that a user with several acts read
         "Offer from <venue>" and could not tell which of them was
         offered the night, and nothing here could draw a link without
         guessing the act. `isVenue` is the load-bearing guard: the
         venue team gets `hold_offer` rows too (venue_lineup's
         `notify_venue_team`), and a Respond button on the venue's copy
         would send the venue to the artist calendar. */
      case 'hold_offer': {
        let msg = linkify(n.message || '');
        if (!this.isVenue && _aid && n.gig_id) {
          const _gid = parseInt(n.gig_id, 10) || 0;
          msg += ` <a href="/app/artist-book-gigs.html?artist_id=${_aid}`
               + `&open_gig=${_gid}" onclick="event.stopPropagation()"`
               + ` style="color: #f59e0b; text-decoration: none;`
               + ` font-weight: 600; border-bottom: 1px dashed`
               + ` rgba(245,158,11,0.5);">Respond to this offer &rarr;</a>`;
        }
        return msg;
      }

      case 'contract_awaiting_venue': {
        return linkify(n.message || '');
      }
      
      case 'contract_upload_needed': {
        let msg = linkify(n.message || '');
        if (this.isVenue && n.gig_id) {
          msg += ` <a href="javascript:void(0)" onclick="event.stopPropagation(); window.showVenueGigModal && window.showVenueGigModal(${n.gig_id})" style="color: #a78bfa; text-decoration: none; font-weight: 600; border-bottom: 1px dashed rgba(167,139,250,0.5);">Upload Contract →</a>`;
        }
        return msg;
      }
      
      case 'contract_countersigned': {
        let msg = `${artistLink} has signed the contract for ${_ac_esc(n.gig_title || gigDate || 'a gig')}.`;
        msg += ` <span style="color: #22c55e; font-weight: 600;">Countersign Completed ✓</span>`;
        return msg;
      }
      
      case 'payment_cancelled':
      case 'payment_reinstated': {
        // Grouped rows (3 slot-cancels for the same gig within 2 min):
        // render a summary header + the per-slot messages collapsed.
        if (Array.isArray(n._groupMembers) && n._groupMembers.length > 1) {
          const verb = n.notification_type === 'payment_cancelled' ? 'cancelled' : 'reinstated';
          const count = n._groupMembers.length;
          const summary = `${count} slot payments ${verb}${this.isVenue ? '' : ' by ' + (n.venue_name || 'venue')}`;
          const detail = n._groupMembers.map(m => {
            let mm = m.message || '';
            if (m.artist_name && m.artist_id) mm = mm.replace(new RegExp(_ac_re(m.artist_name), 'g'), artistLink);
            if (m.venue_name && m.venue_id) mm = mm.replace(new RegExp(_ac_re(m.venue_name), 'g'), venueLink);
            return `<div style="font-size:0.78rem;color:var(--text-muted);padding:3px 0 3px 14px;border-left:2px solid rgba(255,255,255,0.08);margin-top:4px;">${mm}</div>`;
          }).join('');
          return `<strong>${summary}</strong>${detail}`;
        }
        let pmsg = n.message || '';
        if (n.artist_name && n.artist_id) pmsg = pmsg.replace(new RegExp(_ac_re(n.artist_name), 'g'), artistLink);
        if (n.venue_name && n.venue_id) pmsg = pmsg.replace(new RegExp(_ac_re(n.venue_name), 'g'), venueLink);
        return pmsg;
      }
      
      default:
        // Fall back to the original message with name replacements.
        //
        // ESCAPE FIRST (2026-12-01). The row builder's own comment says
        // *"mainText/detail come from formatNotificationMessage which now
        // escapes its own outputs"* -- and this branch, which renders every
        // notification_type with no case of its own, escaped nothing. The
        // stored message is composed from venue and artist names, both
        // user-supplied, so a venue named `<img src=x onerror=...>` ran in
        // the session of every artist holding a notification that named
        // that room: exactly the blast radius the May 2026 audit describes,
        // left open in the one branch that handles the majority of rows.
        //
        // Same order as `linkify` above: escape the message, then swap the
        // ESCAPED plain-text name for the link HTML, so the link survives
        // and anything in the message does not. Every name reaching a
        // RegExp goes through `_ac_re` as well -- an unclosed `[` in a
        // venue name threw and blanked the whole list.
        let messageWithLinks = _ac_esc(n.message || '');
        const _dAesc = _ac_esc(n.artist_name || '');
        const _dVesc = _ac_esc(n.venue_name || '');

        // Replace artist name with hyperlink if available
        if (n.artist_name && n.artist_id) {
          messageWithLinks = messageWithLinks.replace(new RegExp(_ac_re(_dAesc), 'g'), artistLink);
        }

        // Replace venue name with hyperlink if available
        if (n.venue_name && n.venue_id) {
          messageWithLinks = messageWithLinks.replace(new RegExp(_ac_re(_dVesc), 'g'), venueLink);
        }

        // Replace "You" and "Your" with actual names
        if (this.isVenue && n.venue_name) {
          messageWithLinks = messageWithLinks.replace(/\bYou\b/g, _dVesc);
          messageWithLinks = messageWithLinks.replace(/\bYour\b/g, venueLink + "'s");
          messageWithLinks = messageWithLinks.replace(new RegExp('\\b' + _ac_re(_dVesc) + '\\b', 'g'), venueLink);
        } else if (!this.isVenue && n.artist_name) {
          // For notifications where the viewer IS the subject (e.g. waitlist_offer sent to the artist),
          // keep "You/Your" as-is. Only replace for cross-entity notifications.
          const _firstPersonTypes = ['waitlist_offer', 'waitlist_gig_available', 'gig_cancelled'];
          if (!_firstPersonTypes.includes(n.notification_type)) {
            messageWithLinks = messageWithLinks.replace(/\bYou\b/g, _dAesc);
            messageWithLinks = messageWithLinks.replace(/\bYour\b/g, artistLink + "'s");
          }
          messageWithLinks = messageWithLinks.replace(new RegExp('\\b' + _ac_re(_dAesc) + '\\b', 'g'), artistLink);
        }

        return messageWithLinks;
    }
  }

  // Split a message string at ". Slot" boundary for two-line display
  splitMessage(msg) {
    if (typeof msg === 'object') return msg;
    const str = String(msg || '');
    const slotMatch = str.match(/^(.*?\.\s*)((?:Booked\s+)?Slot\s+.*)$/i);
    if (slotMatch) {
      return { main: slotMatch[1].trim(), detail: slotMatch[2].trim() };
    }
    return { main: str, detail: '' };
  }

  async markAsRead(notificationId) {
    try {
      await fetch(`/api/notifications/${notificationId}/read`, {
        method: 'POST',
        credentials: 'include'
      });
      
      // Update local state
      const notification = this.notifications.find(n => n.id === notificationId);
      if (notification) {
        notification.is_read = true;
      }
      
      this.render();
      this.displayFiltered();
      
      // Update badge with new unread count
      const stats = this.calculateStats();
      const activityBadge = document.getElementById('activityBadge');
      if (activityBadge) {
        activityBadge.textContent = `(${stats.unread})`;
      }
    } catch (error) {
      console.error('Error marking notification as read:', error);
    }
  }
  
  /* Approve / Deny a preferred-status request from the Activity Center.
     2026-11-20, the owner: *"not sure Approve/Deny buttons work on artist
     asking for preferred status."*

     They did nothing visible, and there were FOUR silent exits in each of
     the two near-identical handlers this replaces:

       1. `if (response.ok)` with no else -- a 403 or 500 on the lookup
          ended the click with no sign.
       2. `artists.find(...)` not found, with no else. This is the one that
          actually fired: notification 1613 is a `preferred_request` for an
          artist whose `preferred_artists` row no longer exists, so the
          lookup came back empty and the button was inert forever.
       3. **The approve/deny PUT's own response was never read.** Worse
          than silence: the code went on to DELETE the notification and
          reload, so a failed approval made the request disappear as though
          it had been handled.
       4. A `catch` that only reached the console.

     Now: one path, the house `apiGetSafe`/`apiPutSafe` helpers (which
     surface FastAPI's `detail` instead of a generic message), the PUT
     checked before anything is deleted, and a stale request cleared with
     an explanation rather than left as a button that cannot work. */
  async _resolvePreferred(artistId, venueId, action) {
    const label = action === 'approve' ? 'Approve' : 'Deny';
    const get = window.apiGetSafe
      || (async (u) => (await fetch(u, { credentials: 'include' })).json());
    const put = window.apiPutSafe
      || (async (u, b) => (await fetch(u, { method: 'PUT',
                                         credentials: 'include',
                                         headers: { 'Content-Type': 'application/json' },
                                         body: JSON.stringify(b || {}) })).json());

    /* The same note the My Artists buttons ask for.
     *
     * 2026-11-21, the owner, after approving one request from each
     * surface: *"one of them showed me a popup with a text box, type a
     * message to the artist, type thing, the Aztec approval didn't ask me
     * that. i think we have two different paths, let's clean this up...i
     * like that they give them the message option."*
     *
     * Two buttons for one decision, and only one of them offered the
     * note. `window.askForOptionalNote` has existed since 2026-10-08 and
     * this surface simply never called it, so the endpoint received no
     * `decision_note` and the artist got the approval without a word.
     *
     * Asked BEFORE anything is written, so a cancel leaves the request
     * open -- same order as the My Artists path, for the same reason. */
    let decisionNote = '';
    if (typeof window.askForOptionalNote === 'function') {
      const answer = await window.askForOptionalNote(
        action === 'approve'
          ? { title: 'Approve preferred status',
              blurb: "Want to send a note with the approval? The artist sees it with the good news.",
              placeholder: 'Optional \u2014 e.g. Welcome aboard. We book Thursdays about a month out.',
              confirmLabel: 'Approve' }
          : { title: 'Deny preferred status',
              blurb: "Want to tell them why? \u201cNot right now, try us in spring\u201d is a different message from a flat no.",
              placeholder: 'Optional \u2014 e.g. We are booked through March, please ask again after that.',
              confirmLabel: 'Deny' });
      if (answer === null) return;      // cancelled: nothing happens
      decisionNote = answer;
    }

    try {
      const artists = await get(
        `/api/venues/${venueId}/preferred-artists-with-gigs`);
      const artist = (artists || []).find(
        (a) => String(a.artist_id) === String(artistId));

      if (!artist || !artist.preferred_id) {
        // The request is gone -- withdrawn, or already resolved elsewhere,
        // or the row was removed with the artist. The notification is the
        // only thing left, and it carries buttons that can never work, so
        // say what happened and clear it.
        await this._dropPreferredRequestNotification(artistId, venueId);
        await this.loadNotifications();
        this.showResultModal('other',
          'That request is no longer open — it may have been withdrawn or '
          + 'already answered. The notification has been cleared.');
        return;
      }

      // Read the result BEFORE touching the notification.
      await put(`/api/preferred-artists/${artist.preferred_id}/${action}`,
                { decision_note: decisionNote });

      await this._dropPreferredRequestNotification(artistId, venueId);
      await this.loadNotifications();
      if (window.myArtists) {
        await myArtists.loadArtists();
        myArtists.render();
      }
      this.showResultModal('success',
        action === 'approve'
          ? `${artist.artist_name || 'That artist'} is now a preferred artist.`
          : `${artist.artist_name || 'That artist'}'s request was denied.`);
    } catch (error) {
      console.error(`${label} preferred failed:`, error);
      // The backend's own reason, not "something went wrong". The
      // notification is deliberately NOT deleted: the request is still
      // open, so the buttons must stay.
      this.showResultModal('error',
        (error && error.message)
          ? `Couldn't ${label.toLowerCase()} that request: ${error.message}`
          : `Couldn't ${label.toLowerCase()} that request. Please try again.`);
    }
  }

  async _dropPreferredRequestNotification(artistId, venueId) {
    const notif = this.notifications.find(
      (n) => n.notification_type === 'preferred_request'
        && String(n.artist_id) === String(artistId)
        && String(n.venue_id) === String(venueId));
    if (!notif) return;
    try {
      await fetch(`/api/notifications/${notif.id}`,
                  { method: 'DELETE', credentials: 'include' });
    } catch (e) {
      // A notification that outlives its request is cosmetic; the decision
      // itself has already been saved by the caller.
      console.error('could not clear the request notification:', e);
    }
  }

  async approvePreferred(artistId, venueId) {
    return this._resolvePreferred(artistId, venueId, 'approve');
  }

  async denyPreferred(artistId, venueId) {
    return this._resolvePreferred(artistId, venueId, 'deny');
  }

  /* The showcase ask: an artist with a headcount asking this venue for a
     night. 2026-12-01.

     Approve navigates rather than posting. The reply endpoint takes the
     terms WITH the yes by design -- the owner's *"collect terms first,
     then send the yes"* -- because the pitch names no pay, and a yes
     recorded without one would commit the venue to a figure they have
     never seen. Everything after that screen is the path that already
     exists: the night is claimed, the Confirm step sets the pay, the gig
     is created with `skip_blast` and `invite_to_slot` offers it to the
     act with Accept and Decline. */
  openShowcaseAsk(token) {
    if (!token) return;
    window.location.href = '/app/showcase-reply.html?t=' + encodeURIComponent(token);
  }

  /* A decline carries no terms, so this is a genuine one-click answer.

     The row is NOT deleted from here. `notify_venue_team` writes one per
     venue person, so deleting "the row I am looking at" left every
     colleague a live Approve / Not-this-one pair on a settled ask -- and
     the ask has a second door anyway, the reply link in the email, which
     this handler never sees. The server clears them by TOKEN, the thing
     decided, in `venue_pitch.clear_ask_notifications`; the reload below
     is what makes them go. */
  async declineShowcaseAsk(token) {
    if (!token) return;
    const go = await new Promise(resolve => {
      if (typeof window.showConfirm !== 'function') { resolve(true); return; }
      window.showConfirm(
        'Pass on this one?',
        "We'll tell the act you can't take this date. They can ask you "
        + 'about other nights, and you can still book them any time.',
        () => resolve(true), () => resolve(false));
    });
    if (!go) return;
    try {
      const r = await fetch('/api/public/showcase-pitch/' + encodeURIComponent(token), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ reply: 'no' })
      });
      if (!r.ok) {
        let d = {};
        try { d = await r.json(); } catch (_) {}
        this.showResultModal('error', (d && d.detail) || 'Could not send that.');
        return;
      }
      await this.loadNotifications();
    } catch (e) {
      this.showResultModal('error', 'Could not send that.');
    }
  }

  async acceptEntityInvite(token, notificationId) {
    try {
      const response = await fetch(`/api/invitations/${token}/accept-existing`, {
        method: 'POST',
        credentials: 'include'
      });
      
      if (response.ok) {
        const result = await response.json();
        
        // Delete the notification
        await fetch(`/api/notifications/${notificationId}`, {
          method: 'DELETE',
          credentials: 'include'
        });
        
        // Show branded success modal
        this.showResultModal('success', `You now have access to ${result.entity_name}!`, () => {
          window.location.href = '/app/user-profile.html';
        });
        
        // Reload notifications
        await this.loadNotifications();
      } else {
        const error = await response.json();
        this.showResultModal('error', error.detail || 'Failed to accept invitation');
      }
    } catch (error) {
      console.error('Error accepting entity invite:', error);
      this.showResultModal('error', 'Failed to accept invitation');
    }
  }
  
  async declineEntityInvite(token, notificationId) {
    try {
      const response = await fetch(`/api/invitations/${token}/decline`, {
        method: 'POST',
        credentials: 'include'
      });
      
      if (response.ok) {
        // Delete the notification
        await fetch(`/api/notifications/${notificationId}`, {
          method: 'DELETE',
          credentials: 'include'
        });
        
        // Show branded modal
        this.showResultModal('info', 'Invitation declined');
        
        // Reload notifications
        await this.loadNotifications();
      } else {
        const error = await response.json();
        this.showResultModal('error', error.detail || 'Failed to decline invitation');
      }
    } catch (error) {
      console.error('Error declining entity invite:', error);
      this.showResultModal('error', 'Failed to decline invitation');
    }
  }
  
  showResultModal(type, message, onClose = null) {
    // Phase 2 migration (May 2026): replaced an inline-styled DOM-builder
    // with a delegation to the unified gf-modals helpers in gf-modals.js,
    // so activity-center result popups inherit the site-wide modal look
    // (stripe + tone variants + button styling). Keeps the same external
    // signature: (type, message, onClose) where type ∈ success/error/other.
    if (type === 'success') {
      window.showSuccessModal('Success!', message, onClose);
    } else if (type === 'error') {
      window.showErrorModal('Error', message, onClose);
    } else {
      window.showAlert(message, 'Notice', { onClose });
    }
  }
  
  async openNotificationModal(notificationId) {
    const notification = this.notifications.find(
      n => String(n.id) === String(notificationId)
    );
  
    if (!notification) {
      console.error(
        '❌ ActivityCenter: Notification not found for modal:',
        notificationId,
        this.notifications
      );
      return;
    }
  
    
    // Build modal content.
    // Audit fix (May 2026 part 6): every interpolated field is HTML-escaped.
    // The query params (venue_id, artist_id) are coerced to int before going
    // into the href so they can't break out of the attribute.
    const _vid = parseInt(notification.venue_id, 10) || 0;
    const _aid = parseInt(notification.artist_id, 10) || 0;
    let content = `
      <div style="margin-bottom: 1rem;">
        <h3 style="color: #5b8cff; margin: 0 0 0.5rem 0;">${_ac_esc(notification.title)}</h3>
        <p style="margin: 0 0 1rem 0;">${_ac_esc(notification.message)}</p>
      </div>
    `;

    // Add gig details if available
    if (notification.gig_id) {
      content += `
        <div style="background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.1); border-radius: 6px; padding: 1rem; margin-bottom: 1rem;">
          <h4 style="margin: 0 0 0.5rem 0;">Gig Details:</h4>
          ${notification.gig_title ? `<p><strong>Title:</strong> ${_ac_esc(notification.gig_title)}</p>` : ''}
          ${notification.gig_date ? `<p><strong>Date:</strong> ${_ac_esc(notification.gig_date)}</p>` : ''}
          ${notification.venue_name ? `<p><strong>Venue:</strong> <a href="/app/venue-profile.html?venue_id=${_vid}" target="_blank" style="color: #7c6bff;">${_ac_esc(notification.venue_name)}</a></p>` : ''}
          ${notification.artist_name ? `<p><strong>Artist:</strong> <a href="/app/artist-profile.html?artist_id=${_aid}" target="_blank" style="color: #7c6bff;">${_ac_esc(notification.artist_name)}</a></p>` : ''}
          ${notification.cancellation_reason ? `<p><strong>Cancellation Reason:</strong> ${_ac_esc(notification.cancellation_reason)}</p>` : ''}
        </div>
      `;
    }
    
    // Show modal
    this.showModal('Notification Details', content, async () => {
      // Mark as read when modal closes
      await this.markAsRead(notificationId);
    });
  }
  
  showModal(title, content, onClose) {
    // Create modal overlay
    const overlay = document.createElement('div');
    overlay.style.cssText = 'position: fixed; top: 0; left: 0; right: 0; bottom: 0; background: rgba(0,0,0,0.8); z-index: 10000; display: flex; align-items: center; justify-content: center;';
    
    overlay.innerHTML = `
      <div style="background: var(--bg); border: 1px solid var(--glass-border); border-radius: 12px; padding: 2rem; max-width: 600px; max-height: 80vh; overflow-y: auto;">
        <h2 style="margin: 0 0 1rem 0;">${title}</h2>
        ${content}
        <button class="btn primary" style="margin-top: 1rem;">Close</button>
      </div>
    `;
    
    document.body.appendChild(overlay);
    
    // Close button handler
    const closeBtn = overlay.querySelector('button');
    closeBtn.onclick = () => {
      document.body.removeChild(overlay);
      if (onClose) onClose();
    };
    
    // No backdrop dismiss (2026-10-08). A stray click outside threw the modal
    // away with no warning and no undo; closing is deliberate now. The
    // listener stays so the click cannot fall through to whatever is beneath.
    overlay.onclick = (e) => {
      if (e.target === overlay) e.stopPropagation();
    };
  }

  async loadNotifications() {
    
    try {
      const response = await fetch('/api/notifications', {credentials: 'include'});
      
      if (response.ok) {
        let notifications = await response.json();
        
        // Which SIDE a notification belongs to, when the row says so.
        //
        // 2026-11-17: a preferred-status request writes two rows -- one for
        // the venue, one for the artist -- with the same notification_type
        // AND the same venue_id. The venue filter below excluded artist-side
        // rows by type, so the artist's own "Preferred Status Requested"
        // passed it and was rendered with Approve/Deny. Someone who owns
        // both sides (the demo venue and a test artist) saw one action as
        // two events, both offering to approve it.
        //
        // The backend now stamps entity_type/entity_id on both, so the
        // question has a real answer instead of a title match. Rows written
        // before that carry neither and fall through to the heuristics,
        // which is why those stay.
        // 2026-11-28: every row now declares its side, not just the
        // preferred-status pair -- `create_notification` takes
        // entity_type/entity_id and the two team helpers stamp them. Two
        // values are deliberately NEVER dropped:
        //
        //   'admin' -- an operator alert, carrying no entity_id at all.
        //              It must not vanish because the admin happens to be
        //              looking at a venue page.
        //   'both'   -- written by NOTHING since 2026-11-30, and passed
        //              here only for rows already in a database. It was
        //              `notify_gig_booked`'s merged row for one human who
        //              owns the venue and the act. A merged row can carry
        //              only ONE side's second person, so on the other page
        //              it says the opposite of the truth -- the fault this
        //              filter exists to end. Both senders that merged
        //              (`notify_gig_booked`, `notify_gig_cancelled`) now
        //              write one framed row per side, and each page's
        //              unread count comes from its own filtered list, so
        //              nobody sees the event twice.
        //
        // An UNSTAMPED row still passes, for the rows written before any
        // of this existed.
        const _wrongSide = (n) => {
          if (!n.entity_type) return false;
          if (String(n.entity_type) === 'both'
              || String(n.entity_type) === 'admin') return false;
          if (!n.entity_id) return false;
          return String(n.entity_type) !== String(this.entityType) ||
                 parseInt(n.entity_id) !== parseInt(this.entityId);
        };

        // v88: Filter by specific artist_id or venue_id if provided
        if (this.entityId && this.entityType) {
          
          const beforeCount = notifications.length;
          
          if (this.entityType === 'artist') {
            notifications = notifications.filter(n => {
              const currentArtistId = parseInt(this.entityId);
          
              const matchesArtistId =
                n.artist_id && parseInt(n.artist_id) === currentArtistId;
          
              // Venue-only notifications (never show to artist)
              const isVenueSideNotification =
                n.notification_type === 'preferred_request' &&
                n.title === 'New Preferred Artist Request';
          
              // User-level notifications (always show)
              const isUserLevelNotification =
                n.notification_type === 'entity_invite' ||
                n.notification_type === 'entity_invite_accepted' ||
                n.notification_type === 'entity_invite_declined';

          
              const shouldShow =
                (matchesArtistId || isUserLevelNotification) &&
                !isVenueSideNotification &&
                (isUserLevelNotification || !_wrongSide(n));
          
              return shouldShow;
            });

          } else if (this.entityType === 'venue') {
            notifications = notifications.filter(n => {
              // v88: STRICT filtering - notification must have venue_id matching current venue
              const notifVenueId = parseInt(n.venue_id);
              const currentVenueId = parseInt(this.entityId);
              const matchesVenueId = notifVenueId === currentVenueId;
              
              // v88: ALSO exclude artist-side notifications even if they have our venue_id
              // Check the TITLE to determine if it's artist-side vs venue-side
              // Artist-side: "Preferred Status Requested", "Preferred Status Approved", etc.
              // Venue-side: "New Preferred Artist Request", "Preferred Artist Approved", etc.
              //
              // The comment above says TITLE and the code only looked at
              // TYPE, which is how the doubled event survived: a request
              // writes one row for each side with the SAME
              // `notification_type` ('preferred_request') and the same
              // `venue_id`, so the artist's own "Preferred Status Requested"
              // passed this and was rendered with Approve/Deny beside the
              // real one. The artist-side filter above has always done the
              // title check; this is its mirror.
              //
              // Stamping `entity_type` on new rows (2026-11-17) was not
              // enough on its own: every row written before that carries
              // NULL and lands here, which is exactly the pair that was
              // being reported. `setup_database` backfills them too, so this
              // is the belt to that braces.
              // 2026-11-20. The owner: *"Venue activity center I don't see
              // any of the approved/revoked notices."*
              //
              // Because this keyed on `notification_type`, and each of
              // these events writes TWO rows with the SAME type -- one for
              // the artist, one for the venue. So the heuristic meant to
              // hide the ARTIST's copy from the venue page hid the
              // VENUE'S OWN copy with it, and a venue never saw "You
              // approved X" or "You revoked X" at all.
              //
              // `entity_type` is stamped on these rows now, so a row that
              // SAYS which side it is settles it and `_wrongSide` below
              // does the work. The type heuristic applies only to rows
              // written before that, which carry NULL -- and for those the
              // message itself encodes the side: the venue's copy is the
              // one addressed to them in the second person ("You approved
              // ...", "You revoked ..."). Narrow and documented beats
              // leaving four real rows invisible.
              const _stamped = !!(n.entity_type && n.entity_id);

              // `preferred_request` has a reliable discriminator already --
              // the two sides carry DIFFERENT titles ("New Preferred Artist
              // Request" to the venue, "Preferred Status Requested" to the
              // artist) -- so it keeps the title test and nothing else.
              const _reqArtistSide =
                n.notification_type === 'preferred_request' &&
                n.title === 'Preferred Status Requested';

              // approved / denied / revoked share a title between the two
              // sides, so for legacy rows the MESSAGE is the only tell: the
              // venue's copy addresses them in the second person ("You
              // approved ...", "You revoked ...").
              //
              // Deliberately NOT applied to `preferred_request`: the
              // artist's own copy there reads "You requested preferred
              // status at ...", which also starts with "You" -- so reusing
              // this test for it put the artist's row back on the venue's
              // page. `tests/test_preferred_request_js.py` caught that.
              // The venue's copy names an action the VENUE took, so the
              // test is the verb and not just the pronoun.
              //
              // 2026-11-21, the owner, on Venue Demo's Activity Center
              // with ALL selected: *"i see this message ... is wrong for
              // sure...look into it: 'Booking Access Removed / You are no
              // longer able to book gigs at 14 Cannons.'"*
              //
              // That is the ARTIST's copy, written by `ban_artist`, and
              // `/^You\s/` claimed it for the venue. The three real
              // venue-side sentences are "You approved X", "You denied
              // X's request" and "You revoked preferred status for X"
              // (`preferred_artists.py`); every artist-side one that opens
              // with "You" continues differently -- "You are no longer
              // able...", "You requested...". Matching the verb cannot
              // confuse them.
              //
              // Only legacy rows reach this at all: anything written since
              // 2026-11-20 states its own side in `entity_type`.
              const _legacyVenueCopy =
                typeof n.message === 'string' &&
                /^You (approved|denied|revoked|banned)\b/i.test(n.message);
              const _otherArtistSide =
                (n.notification_type === 'preferred_approved' ||
                 n.notification_type === 'preferred_denied' ||
                 n.notification_type === 'preferred_revoked') &&
                !_legacyVenueCopy;

              const isArtistSideNotification =
                _stamped ? false : (_reqArtistSide || _otherArtistSide);

              // User-level notifications (always show)
              const isUserLevelNotification =
                n.notification_type === 'entity_invite' ||
                n.notification_type === 'entity_invite_accepted' ||
                n.notification_type === 'entity_invite_declined';
              
              const shouldShow = (matchesVenueId || isUserLevelNotification) &&
                !isArtistSideNotification &&
                (isUserLevelNotification || !_wrongSide(n));
              
              if (!shouldShow) {
              } else {
              }
              
              return shouldShow;
            });
          }
          
        } else {
        }
        
        this.notifications = notifications;
        this.render();
        this.displayFiltered();
        
        // v97: Update the activity badge with unread count
        const stats = this.calculateStats();
        const activityBadge = document.getElementById('activityBadge');
        if (activityBadge) {
          activityBadge.textContent = `(${stats.unread})`;
        }
        
        // v97: Fire callback for auto-switching to Activity tab if unread > 0
        if (typeof window.onActivityCenterLoaded === 'function') {
          window.onActivityCenterLoaded(stats.unread, this.entityType);
        }
      }
    } catch (error) {
      console.error('❌ v88 DEBUG: Error loading notifications:', error);
    }
  }
  
  // v97: Get unread count for external use
  getUnreadCount() {
    return this.notifications.filter(n => !n.is_read).length;
  }

  // ── Real-time polling ───────────────────────────────────────────────────────
  // Polls /api/notifications every POLL_INTERVAL ms.
  // Pauses automatically when the tab is hidden and resumes when visible.
  // Shows a subtle "pulse" on the badge when new unread notifications arrive.

  startPolling(intervalMs = 30000) {
    if (this._pollTimer) return; // already polling
    this._pollInterval = intervalMs;
    this._lastUnreadCount = this.getUnreadCount();

    const tick = async () => {
      if (document.visibilityState === 'hidden') return; // skip hidden tab
      const prevUnread = this._lastUnreadCount;
      await this.loadNotifications();
      const newUnread = this.getUnreadCount();
      if (newUnread > prevUnread) {
        this._pulseActivityBadge();
      }
      this._lastUnreadCount = newUnread;
    };

    this._pollTimer = setInterval(tick, this._pollInterval);

    // Pause/resume on tab visibility change
    this._visibilityHandler = () => {
      if (document.visibilityState === 'visible') {
        // Run an immediate refresh when the user returns to the tab
        tick();
      }
    };
    document.addEventListener('visibilitychange', this._visibilityHandler);

    // Clean up on page unload
    window.addEventListener('beforeunload', () => this.stopPolling(), { once: true });
  }

  stopPolling() {
    if (this._pollTimer) {
      clearInterval(this._pollTimer);
      this._pollTimer = null;
    }
    if (this._visibilityHandler) {
      document.removeEventListener('visibilitychange', this._visibilityHandler);
      this._visibilityHandler = null;
    }
  }

  _pulseActivityBadge() {
    // Brief cyan-glow pulse on the activity badge to signal new notifications
    const badge = document.getElementById('activityBadge');
    if (!badge) return;
    badge.style.transition = 'color 0.2s, text-shadow 0.2s';
    badge.style.color = '#06b6d4';
    badge.style.textShadow = '0 0 8px rgba(6,182,212,0.8)';
    setTimeout(() => {
      badge.style.color = '';
      badge.style.textShadow = '';
    }, 2000);
  }
}

// v88 FIX: explicitly bind globals for inline onclick handlers
window.activityCenter = window.activityCenter || null;
window.activityCenterVenue = window.activityCenterVenue || null;
