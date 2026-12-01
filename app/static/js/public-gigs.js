// PUBLIC GIGS PAGE - COPIED FROM artist_book-gigs.js
// Simplified for public view-only access

/* ---------------- ANALYTICS TRACKING ---------------- */

// Generate or retrieve session ID for tracking
function getSessionId() {
  let sessionId = sessionStorage.getItem('gf_session_id');
  if (!sessionId) {
    sessionId = 'sess_' + Math.random().toString(36).substring(2, 15) + Date.now().toString(36);
    sessionStorage.setItem('gf_session_id', sessionId);
  }
  return sessionId;
}

// Track analytics event (fire and forget)
function trackEvent(eventType, data = {}) {
  try {
    fetch('/api/analytics/track', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        event_type: eventType,
        session_id: getSessionId(),
        ...data
      })
    }).catch(() => {}); // Silently ignore errors
  } catch (e) {
    // Never let tracking break the app
  }
}

/* ---------------- END ANALYTICS ---------------- */

// Global closeModal function - EXACT COPY
window.closeModal = function() {
  const overlay = document.getElementById('modalOverlay');
  if (overlay) {
    overlay.classList.add("hidden");
    overlay.style.display = "";
  }
};

document.addEventListener("DOMContentLoaded", async () => {
  const calendarEl = document.getElementById("calendar");
  const monthLabel = document.getElementById("monthLabel");
  const prevBtn = document.getElementById("prevMonth");
  const nextBtn = document.getElementById("nextMonth");

  if (!calendarEl) {
    console.error("❌ calendar element not found");
    return;
  }

  let currentDate = new Date();
  let gigs = [];
  let allGigs = [];
  // Expose the currently-filtered `gigs` array so the "Show All Gigs"
  // launcher in public-gigs.html can read it without duplicating the
  // filter logic. Kept as a getter so callers always see the latest.
  window._pgFilteredGigs = () => gigs;
  let allCities = [];
  let allVenues = []; // For venue autocomplete
  let allArtists = []; // For artist autocomplete

  // Get city from URL params (or from the vanity resolver's injected
  // window._VANITY when the page was loaded via gigsfill.com/{cityslug}).
  const params = new URLSearchParams(window.location.search);
  const cityParam = params.get("city")
    || (window._VANITY && window._VANITY.type === "city" ? window._VANITY.city : null);

  /* ---------------- UTIL - EXACT COPY ---------------- */

  function formatTime12Hour(timeStr) {
    if (!timeStr) return "";
    const [h, m] = timeStr.split(":").map(Number);
    const period = h >= 12 ? "PM" : "AM";
    const hour = ((h + 11) % 12) + 1;
    return `${hour}:${m.toString().padStart(2, "0")} ${period}`;
  }

  // EXACT COPY from artist_book-gigs.js
  function getMonthDays(year, month) {
    const days = [];
    
    const firstDay = new Date(year, month, 1);
    const firstDayOfWeek = firstDay.getDay();
    
    for (let i = firstDayOfWeek - 1; i >= 0; i--) {
      const d = new Date(year, month, 0 - i);
      days.push(d);
    }
    
    const d = new Date(year, month, 1);
    while (d.getMonth() === month) {
      days.push(new Date(d));
      d.setDate(d.getDate() + 1);
    }
    
    const lastDay = days[days.length - 1];
    const lastDayOfWeek = lastDay.getDay();
    if (lastDayOfWeek < 6) {
      for (let i = 1; i <= 6 - lastDayOfWeek; i++) {
        const d = new Date(year, month + 1, i);
        days.push(d);
      }
    }
    
    return days;
  }

  // Haversine distance calculation - COPIED from artist_book-gigs.js
  function haversineDistance(lat1, lon1, lat2, lon2) {
    const R = 3959; // Earth's radius in miles
    const dLat = (lat2 - lat1) * Math.PI / 180;
    const dLon = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dLat/2) * Math.sin(dLat/2) +
              Math.cos(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) *
              Math.sin(dLon/2) * Math.sin(dLon/2);
    const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1-a));
    return R * c;
  }

  /* A showcase that has not found a room yet, which this page does not
     show at all (2026-11-11, owner): strangers browsing a town either pad
     the headcount the artist carries to a venue or read an advert for a
     gig that may never happen. `/api/public/external-gigs` leaves those
     rows out; this is the second line, so a change at the endpoint cannot
     quietly put a fake booking back on the grid. A CONFIRMED showcase has
     a real room and address written back onto the row, so it is an
     ordinary gig and does appear. */
  function isUnconfirmedShowcase(g) {
    return !!g && !!g.showcase_status && g.showcase_status !== 'confirmed';
  }

  function getGigClass(gig) {
    if (gig.status === "booked") {
      return "booked";
    }
    // Audit fix (May 2026 part 9): a multi-slot gig with SOME booked and SOME
    // open slots was previously painted "booked" (red) — making it look fully
    // sold to artists who could still book the open slots. Show "partial"
    // when at least one slot remains open and at least one is booked.
    const isMultiSlot = (gig.total_slots_count || 0) > 1;
    if (isMultiSlot && gig.booked_slots_count > 0) {
      if (gig.booked_slots_count >= gig.total_slots_count) return "booked";
      return "partial";
    }
    if (gig.booked_slots_count > 0) {
      return "booked";
    }
    return "open";
  }

  /* ---------------- RENDER CALENDAR - EXACT COPY ---------------- */

  function renderCalendar() {
    calendarEl.innerHTML = "";

    const year = currentDate.getFullYear();
    const month = currentDate.getMonth();

    monthLabel.textContent = currentDate.toLocaleString("default", {
      month: "long",
      year: "numeric"
    });
    
    const today = new Date();
    today.setHours(0, 0, 0, 0);

    getMonthDays(year, month).forEach((day, _dayIdx) => {
      const iso = `${day.getFullYear()}-${String(day.getMonth()+1).padStart(2,'0')}-${String(day.getDate()).padStart(2,'0')}`;
      const cell = document.createElement("div");
      cell.className = "day";
      
      const isCurrentMonth = day.getMonth() === month;
      if (!isCurrentMonth) {
        cell.classList.add("other-month");
      }
      
      const dayDate = new Date(day);
      dayDate.setHours(0, 0, 0, 0);
      const isPast = dayDate < today;
      
      if (isPast) {
        cell.classList.add("past-date");
      }
      
      if (dayDate.getTime() === today.getTime()) {
        cell.classList.add("today");
      }
      
      // Outlook-style month boundary label — prefix "Aug" (etc.) on:
      //   • the 1st of every visible month (target + spillover), AND
      //   • the very first cell in the grid so the top-left spillover
      //     reads its month (e.g. "Jul 26" when viewing August).
      // Same pattern as venue.create-gigs.js + artist.book-gigs.js so
      // every calendar on the site reads identically.
      const dayNumber = document.createElement("div");
      dayNumber.className = "day-number";
      const _isFirstCell = _dayIdx === 0;
      if (day.getDate() === 1 || _isFirstCell) {
        const monAbbr = day.toLocaleString("default", { month: "short" });
        dayNumber.textContent = monAbbr + " " + day.getDate();
        dayNumber.classList.add("month-boundary");
      } else {
        dayNumber.textContent = day.getDate();
      }
      cell.appendChild(dayNumber);

      const dayGigs = gigs.filter(g => g.date === iso).sort((a, b) => {
        return (a.start_time || '').localeCompare(b.start_time || '');
      });

      if (dayGigs.length > 0) {
        const gigsContainer = document.createElement("div");
        gigsContainer.className = "gigs-container";
        
        dayGigs.forEach(g => {
          const div = document.createElement("div");
          const icons = { 'Live Band': '🎸', 'DJ': '🎧', 'Comedian': '🎤', 'Trivia Host': '🧠', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶' };
          const icon = (icons[g.artist_type] || '🎵') + ' ';
          /* A PARTIAL night is red now (the owner, 2026-12-01), and red was
             amber for a reason: the May 2026 audit found a half-booked
             night painted red "making it look fully sold to artists who
             could still book the open slots". Colour was this bubble's
             only availability signal, so the open slot is named instead --
             and the title says it in words, because a count alone could
             read as "1 booked". */
          const _cls = getGigClass(g);
          div.className = `gig ${_cls}`;
          let _label = `${icon}${formatTime12Hour(g.start_time)} · ${g.venue_name}`;
          if (_cls === 'partial') {
            const _open = Math.max(0, (g.total_slots_count || 0)
                                      - (g.booked_slots_count || 0));
            if (_open > 0) {
              _label += ` · ${_open} open`;
              div.title = `${_open} of ${g.total_slots_count} slot`
                + `${g.total_slots_count === 1 ? '' : 's'} still open — you `
                + `can book one.`;
            }
          }
          div.textContent = _label;
          div.onclick = e => {
            e.stopPropagation();
            openGigModal(g);
          };
          if (typeof window.attachGigHoverCard === 'function') {
            window.attachGigHoverCard(div, g);
          }
          gigsContainer.appendChild(div);
        });
        
        cell.appendChild(gigsContainer);
        
        cell.onclick = (e) => {
          if (e.target === cell || e.target === dayNumber) {
            openDayGigsModal(day, dayGigs);
          }
        };
      }

      calendarEl.appendChild(cell);
    });
  }

  /* ---------------- DAY GIGS MODAL ---------------- */
  
  async function openDayGigsModal(day, dayGigs) {
    const overlay = document.getElementById("modalOverlay");
    const modal = overlay.querySelector(".modal");

    modal.classList.add("day-modal");

    const title = document.getElementById("modalTitle");
    const body = document.getElementById("modalBody");
    
    const dateStr = day.toLocaleDateString('en-US', { 
      weekday: 'long', 
      year: 'numeric', 
      month: 'long', 
      day: 'numeric' 
    });
    
    title.textContent = dateStr;
    
    // Add separator
    setTimeout(() => {
      if (!title.nextElementSibling || !title.nextElementSibling.classList.contains('modal-separator')) {
        const sep = document.createElement('div');
        sep.className = 'modal-separator';
        title.after(sep);
      }
    }, 10);
    
    // 2026-09-16: 4-line gig row spec (per user):
    //   Line 1: emoji Time · Venue Name (link -> venue profile, new tab)
    //   Line 2 (indent): Full Address (link -> Google Maps, new tab)
    //   Line 3 (indent): Live Band · Format
    //   Line 4 (indent): Artist Name (link, new tab) / Open
    // Row is no longer clickable — venue / address / artist links are
    // the only affordances. Modal caps at ~5 rows then scrolls.
    let content = `
      <div class="day-modal-content" style="
        display: flex;
        flex-direction: column;
        row-gap: 10px;
        width: 100%;
        max-width: 720px;
        min-width: min(660px, 92vw);
        max-height: 460px;
        overflow-y: auto;
        padding-right: 4px;
        font-size: 0.82rem;
      ">
    `;

    dayGigs.forEach(g => {
      const gigClass = getGigClass(g);

      // Subtle accent theme — green for open, red for booked.
      const _accentRGB = gigClass === 'open' ? '16,185,129' : '239,68,68';
      const gigBg = `linear-gradient(180deg, rgba(${_accentRGB},0.08), rgba(${_accentRGB},0.03))`;
      const gigBorder = `rgba(${_accentRGB},0.35)`;

      // Full venue address, hyperlinked to Google Maps. /api/gigs/public
      // returns address_line_1/2 + city + state; postal isn't exposed
      // but Maps resolves fine without it. Prefix venue name so the pin
      // lands on the exact venue when name/address collide.
      const _street = [g.address_line_1, g.address_line_2].filter(Boolean).join(' ');
      const _cityState = [g.venue_city || g.city, g.venue_state || g.state].filter(Boolean).join(', ');
      const _fullAddr = [_street, _cityState].filter(Boolean).join(', ');
      const _mapsQ = encodeURIComponent(g.venue_name ? `${g.venue_name}, ${_fullAddr}` : _fullAddr);
      const _mapsUrl = _fullAddr ? `https://www.google.com/maps/search/?api=1&query=${_mapsQ}` : '';

      let _typeLine = esc(g.artist_type || 'Any');
      if (g.artist_type === 'Live Band' && g.band_formats) {
        _typeLine += ' \u00b7 ' + esc(g.band_formats.split(',').map(f => f.trim()).filter(Boolean).join(', '));
      }
      if (g.artist_type === 'Live Band' && g.styles) {
        _typeLine += ' \u00b7 ' + esc(g.styles.split(',').map(s => s.trim()).filter(Boolean).join(', '));
      }

      let artistDisplay = '';
      if (gigClass === 'open') {
        artistDisplay = `<span style="color:var(--text-muted, #94a3b8);font-weight:600;">OPEN - No Artist Booked</span>`;
      } else if (g._slots) {
        const booked = g._slots.filter(s => s.status === 'booked' && s.artist_name);
        artistDisplay = booked.length === 0
          ? '<span style="color:var(--text-muted, #94a3b8);">Booked</span>'
          : booked.map(s => `<a href="/app/artist-profile.html?artist_id=${s.artist_id}" target="_blank" rel="noopener" style="color:#67e8f9;text-decoration:underline;font-weight:600;">${esc(s.artist_name)}</a>`).join(', ');
      } else if (g.artist_name) {
        artistDisplay = `<a href="/app/artist-profile.html?artist_id=${g.artist_id}" target="_blank" rel="noopener" style="color:#67e8f9;text-decoration:underline;font-weight:600;">${esc(g.artist_name)}</a>`;
      } else {
        artistDisplay = `<span style="color:var(--text-muted, #94a3b8);">Booked</span>`;
      }

      const icons = {'Live Band':'\ud83c\udfb8','DJ':'\ud83c\udfa7','Comedian':'\ud83c\udfa4','Trivia Host':'\ud83e\udde0', 'Open Mic MC':'🎙️', 'Karaoke MC':'🎶'};
      const icon = icons[g.artist_type] || '\ud83c\udfb5';
      const _timeLabel = `${formatTime12Hour(g.start_time)}${g.end_time ? ' \u2013 ' + formatTime12Hour(g.end_time) : ''}`;

      const _venueLabel = esc(g.venue_name || '');
      const _venueLink = g.venue_id
        ? `<a href="/app/venue-profile.html?venue_id=${g.venue_id}" target="_blank" rel="noopener" style="color:#67e8f9;text-decoration:underline;font-weight:700;">${_venueLabel}</a>`
        : _venueLabel;
      const _addrLine = _mapsUrl
        ? `<a href="${_mapsUrl}" target="_blank" rel="noopener" style="color:#67e8f9;text-decoration:underline;">${esc(_fullAddr)}</a>`
        : (_fullAddr ? esc(_fullAddr) : '<span style="color:var(--text-muted, #94a3b8);">Address not listed</span>');

      content += `
        <div
          class="gig ${gigClass} gig-row"
          style="
            display: block;
            width: 100%;
            box-sizing: border-box;
            white-space: normal;
            padding: 10px 12px;
            line-height: 1.4;
            background: ${gigBg};
            border: 1px solid ${gigBorder};
            border-radius: 8px;
            color: var(--text, #e4e7eb);
          "
        >
          <div style="font-weight:700;font-size:0.92rem;color:var(--text, #e4e7eb);">
            <span style="font-size:1.02rem;">${icon}</span> ${_timeLabel} &nbsp;&middot;&nbsp; ${_venueLink} &nbsp;&middot;&nbsp; ${_addrLine}
          </div>
          <div style="padding-left:10ch;font-size:0.8rem;color:var(--text-muted, #94a3b8);margin-top:4px;font-weight:500;">${_typeLine}</div>
          <div style="padding-left:10ch;font-size:0.8rem;margin-top:3px;font-weight:600;">${artistDisplay}</div>
        </div>
      `;
    });

    content += '</div>';
    body.innerHTML = content;

    // Close button in #modalActions — lower right, with border-top separator
    const _ma = document.getElementById("modalActions");
    if (_ma) {
      _ma.innerHTML = `<button onclick="closeModal()" class="btn ghost">Close</button>`;
      _ma.style.display = '';
    }

    overlay.classList.remove("hidden");
  }

  window.openGigFromDayModal = function(gigId) {
    // String comparison so external gigs (id="ext_4") match alongside
    // real numeric ids without coercion accidents.
    const gig = gigs.find(g => String(g.id) === String(gigId));
    if (gig) {
      const overlay = document.getElementById("modalOverlay");
      const modal = overlay.querySelector(".modal");
      modal.classList.remove("day-modal");
      overlay.classList.add("hidden");
      
      setTimeout(() => {
        openGigModal(gig);
      }, 50);
    }
  };

  /* ---------------- GIG MODAL ---------------- */

  async function openGigModal(gig) {
    // External (non-GigsFill) gig: route to a dedicated renderer.
    // These rows have no venue_id / no real gig_id, so the standard
    // modal's venue link + slots fetch + flyer-by-gig-id fetch would
    // all mis-fire.
    if (gig._is_external) {
      openExternalGigModal(gig);
      return;
    }

    // Track gig click. Prefer the shared gf-analytics.js helper when
    // it's loaded on the page (Aug 2026) — same POST payload but the
    // helper tags each row with `source` so backend can attribute
    // clicks to the specific public surface (city vs artist vs venue
    // profile). Falls back to the page-local `trackEvent` so the call
    // still works if the shared file failed to load.
    if (typeof window.gfTrackGigClick === 'function') {
      window.gfTrackGigClick(gig, { source: 'city_public' });
    } else {
      trackEvent('gig_click', {
        gig_id: gig.id,
        venue_id: gig.venue_id,
        artist_id: gig.artist_id || null,
        city: gig.venue_city || gig.city || null,
        state: gig.venue_state || gig.state || null,
        event_data: {
          gig_status: gig.status,
          artist_type: gig.artist_type,
          venue_name: gig.venue_name,
          gig_date: gig.date,
          source: 'city_public',
        }
      });
    }

    const overlay = document.getElementById("modalOverlay");
    const modal = overlay.querySelector(".modal");
    const title = document.getElementById("modalTitle");
    const body = document.getElementById("modalBody");

    modal.classList.remove("day-modal");
    title.textContent = "Gig Details";
    
    setTimeout(() => {
      if (!title.nextElementSibling || !title.nextElementSibling.classList.contains('modal-separator')) {
        const sep = document.createElement('div');
        sep.className = 'modal-separator';
        title.after(sep);
      }
    }, 10);

    const cityState = `${gig.venue_city || gig.city || ''}${(gig.venue_city || gig.city) && (gig.venue_state || gig.state) ? ', ' : ''}${gig.venue_state || gig.state || ''}`;
    const addr1 = gig.address_line_1 || '';
    const addr2 = gig.address_line_2 || '';
    let locationHtml = '';
    if (addr1) locationHtml += `${esc(addr1)}<br>`;
    if (addr2) locationHtml += `${esc(addr2)}<br>`;
    if (cityState) locationHtml += esc(cityState);

    // Use fixed label width for alignment
    const labelStyle = 'font-weight: 600; color: var(--text-muted); min-width: 100px; display: inline-block; vertical-align: top;';
    
    const isMultiSlot = gig.total_slots_count > 0;
    
    const _titleStr = (gig.title && String(gig.title).trim()) || '';
    let content = `
      <div style="font-size: 0.95rem; line-height: 2;">
        ${_titleStr ? `<div><span style="${labelStyle}">Event:</span> ${esc(_titleStr)}</div>` : ''}
        <div><span style="${labelStyle}">Date:</span> ${esc(gig.date)}</div>
        ${!isMultiSlot ? `<div><span style="${labelStyle}">Time:</span> ${formatTime12Hour(gig.start_time)} – ${formatTime12Hour(gig.end_time)}</div>` : ''}
        <div><span style="${labelStyle}">Venue:</span> <a href="/app/venue-profile.html?venue_id=${gig.venue_id}" target="_blank" rel="noopener" style="color: var(--cyan); text-decoration: none;" onmouseover="this.style.textDecoration='underline'" onmouseout="this.style.textDecoration='none'">${esc(gig.venue_name)}</a><span class="vgd-link-slot" data-vgd-vid="${parseInt(gig.venue_id,10)||0}" data-vgd-name="${esc(gig.venue_name||'').replace(/"/g,'&quot;')}" data-vgd-gid="${parseInt(gig.id,10)||0}"></span></div>
        <div><span style="${labelStyle}">Location:</span> <span style="display:inline-block; line-height:1.5;">${locationHtml || 'N/A'}</span></div>
      </div>
    `;

    // If BOOKED (single-artist gig), show artist info
    if (!isMultiSlot && gig.status === "booked" && gig.artist_id && gig.artist_name) {
      content += `
        <div style="
          margin-top: 16px;
          padding: 16px;
          background: rgba(239, 68, 68, 0.15);
          border: 1px solid rgba(239, 68, 68, 0.3);
          border-radius: 8px;
        ">
          <div style="font-size: 0.875rem; color: #ffffff; margin-bottom: 4px; font-weight: 600;">Booked by:</div>
          <a href="/app/artist-profile.html?artist_id=${gig.artist_id}" target="_blank" rel="noopener" style="color: #ffffff; font-weight: 700; font-size: 1.1rem; text-decoration: none;">
            ${esc(gig.artist_name)}
          </a>
        </div>
      `;
    } 
    // If OPEN, show "Looking For" info
    else if (!isMultiSlot && gig.status === "open") {
      let lookingFor = esc(gig.artist_type || 'Any Artist');
      if (gig.artist_type === 'Live Band' && gig.band_formats) {
        lookingFor += ` (${gig.band_formats.split(',').map(f => esc(f.trim())).join(', ')})`;
      }
      
      content += `
        <div style="
          margin-top: 16px;
          padding: 16px;
          background: rgba(16, 185, 129, 0.15);
          border: 1px solid rgba(16, 185, 129, 0.3);
          border-radius: 8px;
        ">
          <div style="font-size: 1.1rem; color: #ffffff; margin-bottom: 8px; font-weight: 700;">No Artist Booked For This Gig...</div>
          <div style="color: #ffffff; font-weight: 600; font-size: 0.9rem;">
            Looking For: ${lookingFor}
          </div>
        </div>
      `;
    }

    // Artist type info (after status box)
    if (gig.artist_type) {
      content += `
        <div style="font-size: 0.95rem; line-height: 2; margin-top: 16px;">
          <div><span style="${labelStyle}">Artist Type:</span> ${esc(gig.artist_type)}</div>
      `;
      
      if (gig.artist_type === 'Live Band' && gig.band_formats) {
        content += `
          <div><span style="${labelStyle}">Band Formats:</span> ${gig.band_formats.split(',').map(f => esc(f.trim())).join(', ')}</div>
        `;
      }
      
      content += `</div>`;
    }

    // For multi-slot gigs, fetch and display slots (after Artist Type / Band Formats)
    if (isMultiSlot) {
      try {
        const slotsRes = await fetch(`/api/gigs/${gig.id}/slots/public`);
        if (slotsRes.ok) {
          const slots = (await slotsRes.json()).sort((a,b) => (a.start_time||'').localeCompare(b.start_time||''));
          content += '<div style="margin-top:14px;">';
          slots.forEach(s => {
            const isBooked = s.status === 'booked';
            const color = isBooked ? '#ef4444' : '#22c55e';
            const bg = isBooked ? 'rgba(239,68,68,0.15)' : 'rgba(34,197,94,0.15)';
            const slotLabel = isBooked 
              ? `<a href="/app/artist-profile.html?artist_id=${s.artist_id}" target="_blank" style="color:${color}; text-decoration:none; font-weight:600;">${esc(s.artist_name || 'Booked')}</a>`
              : '<span style="color:#22c55e; font-weight:600;">Open</span>';
            content += `<div style="display:flex; align-items:center; padding:9px 14px; margin-bottom:6px; background:${bg}; border:1px solid ${color}33; border-radius:6px; font-size:0.9rem;">
              <span style="font-weight:700; min-width:56px;">Slot ${s.slot_number}</span>
              <span style="min-width:175px;">${formatTime12Hour(s.start_time)} – ${formatTime12Hour(s.end_time)}</span>
              <span style="margin-left:auto; text-align:right;">${slotLabel}</span>
            </div>`;
          });
          content += '</div>';
        }
      } catch(e) { console.error('Error loading slots:', e); }
    }

    body.innerHTML = content;
    if (window.venueGigDetails && window.venueGigDetails.mountLinks) {
      window.venueGigDetails.mountLinks(body);
    }

    // Only show flyer button for booked gigs (open gigs don't have flyers yet)
    const gigIsBooked = gig.status === 'booked' || gig.booked_slots_count > 0;
    if (gigIsBooked) {
      fetch(`/api/gigs/${gig.id}/flyer/public`).then(r=>r.json()).then(data=>{
        if (!data.exists) return;
        const fd = document.createElement('div');
        fd.style.cssText = 'margin-top:16px;text-align:center;';
        fd.innerHTML = `<button onclick="showPublicFlyer(${gig.id})" style="padding:8px 20px;border:1px solid rgba(139,92,246,0.4);border-radius:8px;background:rgba(139,92,246,0.15);color:#c4b5fd;cursor:pointer;font-size:0.85rem;font-weight:600;">🎨 View Event Flyer</button>`;
        body.appendChild(fd);
        // Cache flyer data for modal
        window._publicFlyerData = window._publicFlyerData || {};
        window._publicFlyerData[gig.id] = data;
      }).catch(()=>{});
    }
    
    document.getElementById("modalActions").innerHTML = `
      <button onclick="closeModal()" class="btn ghost">Close</button>
    `;
    
    overlay.classList.remove("hidden");
  }

  // ---------- EXTERNAL (non-GigsFill) GIG MODAL ----------
  // Rendered in the same #modalOverlay shell as openGigModal but with
  // fields shaped for artist_external_gigs rows: no venue link, no
  // slot fetch, flyer served from the artist-scoped public URL the
  // backend already returned on the row.
  function _escHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function openExternalGigModal(gig) {
    const overlay = document.getElementById("modalOverlay");
    const modal   = overlay.querySelector(".modal");
    const title   = document.getElementById("modalTitle");
    const body    = document.getElementById("modalBody");
    modal.classList.remove("day-modal");
    title.textContent = "Gig Details";
    setTimeout(() => {
      if (!title.nextElementSibling || !title.nextElementSibling.classList.contains('modal-separator')) {
        const sep = document.createElement('div');
        sep.className = 'modal-separator';
        title.after(sep);
      }
    }, 10);

    const cityState = [gig.city, gig.state].filter(Boolean).join(', ');
    const addr1 = gig.address_line_1 || '';
    let locationHtml = '';
    if (addr1) locationHtml += _escHtml(addr1) + '<br>';
    if (cityState) locationHtml += _escHtml(cityState);

    const labelStyle = 'font-weight:600;color:var(--text-muted);min-width:100px;display:inline-block;vertical-align:top;';
    const timeStr = (gig.start_time ? formatTime12Hour(gig.start_time) : '')
      + (gig.end_time ? ' – ' + formatTime12Hour(gig.end_time) : '');

    let content = `
      <div style="font-size:0.95rem;line-height:2;">
        <div><span style="${labelStyle}">Date:</span> ${_escHtml(gig.date)}</div>
        ${timeStr ? `<div><span style="${labelStyle}">Time:</span> ${_escHtml(timeStr)}</div>` : ''}
        <div><span style="${labelStyle}">Venue:</span> ${_escHtml(gig.venue_name || '')}</div>
        <div><span style="${labelStyle}">Location:</span> <span style="display:inline-block;line-height:1.5;">${locationHtml || 'N/A'}</span></div>
      </div>
    `;

    // Booked-by panel — links to the artist's public profile.
    if (gig.artist_id && gig.artist_name) {
      content += `
        <div style="margin-top:16px;padding:16px;background:rgba(239,68,68,0.15);border:1px solid rgba(239,68,68,0.3);border-radius:8px;">
          <div style="font-size:0.875rem;color:#ffffff;margin-bottom:4px;font-weight:600;">Booked by:</div>
          <a href="/app/artist-profile.html?artist_id=${gig.artist_id}" target="_blank" rel="noopener"
             style="color:#ffffff;font-weight:700;font-size:1.1rem;text-decoration:none;">
            ${_escHtml(gig.artist_name)}
          </a>
        </div>
      `;
    }

    if (gig.artist_type) {
      content += `
        <div style="font-size:0.95rem;line-height:2;margin-top:16px;">
          <div><span style="${labelStyle}">Artist Type:</span> ${_escHtml(gig.artist_type)}</div>
      `;
      if (gig.artist_type === 'Live Band' && gig.band_formats) {
        content += `<div><span style="${labelStyle}">Band Formats:</span> ${_escHtml(gig.band_formats.split(',').map(f => f.trim()).join(', '))}</div>`;
      }
      content += `</div>`;
    }

    if (gig.notes) {
      content += `<div style="margin-top:12px;font-size:0.9rem;color:var(--text-muted);line-height:1.55;">${_escHtml(gig.notes)}</div>`;
    }

    body.innerHTML = content;

    // Flyer button — the row already carries flyer_public_url when the
    // artist enabled public visibility. No id-based fetch needed.
    if (gig.flyer_public_url) {
      const bust = gig.flyer_uploaded_at ? `?t=${encodeURIComponent(gig.flyer_uploaded_at)}` : '';
      const src = gig.flyer_public_url + bust;
      const fd = document.createElement('div');
      fd.style.cssText = 'margin-top:16px;text-align:center;';
      fd.innerHTML = `<button type="button" onclick="window._pgShowExtFlyer('${_escHtml(src)}')" style="padding:8px 20px;border:1px solid rgba(139,92,246,0.4);border-radius:8px;background:rgba(139,92,246,0.15);color:#c4b5fd;cursor:pointer;font-size:0.85rem;font-weight:600;">🎨 View Event Flyer</button>`;
      body.appendChild(fd);
    }

    overlay.classList.remove("hidden");
  }

  // Full-screen dark lightbox for the external gig flyer image.
  window._pgShowExtFlyer = function (src) {
    let ov = document.getElementById('_pgExtFlyerLightbox');
    if (!ov) {
      ov = document.createElement('div');
      ov.id = '_pgExtFlyerLightbox';
      ov.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.9);z-index:100010;display:flex;align-items:center;justify-content:center;padding:24px;cursor:zoom-out;';
      ov.innerHTML = `<img id="_pgExtFlyerImg" style="max-width:100%;max-height:calc(100vh - 48px);border-radius:8px;box-shadow:0 20px 60px rgba(0,0,0,0.5);object-fit:contain;">`;
      ov.addEventListener('click', () => { ov.style.display = 'none'; });
      document.body.appendChild(ov);
    }
    document.getElementById('_pgExtFlyerImg').src = src;
    ov.style.display = 'flex';
  };

  /* ---------------- LOAD DATA ---------------- */

  async function loadGigs() {
    try {
      const response = await fetch('/api/gigs/public');
      if (response.ok) {
        allGigs = await response.json();
        // /api/gigs/public now returns `slots` for multi-slot gigs in a
        // single batched query (Jun 30 2026 fix) — no per-gig fan-out
        // needed. Mirror to `_slots` for code paths that still read it.
        allGigs.forEach(g => {
          if (g.slots && g.slots.length) {
            g.slots.sort((a, b) => (a.start_time || '').localeCompare(b.start_time || ''));
            g._slots = g.slots;
          }
        });
      }
    } catch (error) {
      console.error('Error loading gigs:', error);
    }
    // 2026-08-05: fetch artist external (non-GigsFill) gigs too. Shape
    // them so the existing filter + render pipeline treats them the same
    // as booked GigsFill gigs — `_is_external: true` lets renderers
    // branch on the fields they need to (no venue_id link, no flyer
    // fetch by g.id, etc.). Lat/lon comes from the endpoint via
    // us_cities.find_city(city, state) so the radius filter works.
    try {
      const extResp = await fetch('/api/public/external-gigs');
      if (extResp.ok) {
        const ext = await extResp.json();
        (ext || []).forEach(e => {
          // The endpoint already drops these; see isUnconfirmedShowcase.
          if (isUnconfirmedShowcase(e)) return;
          allGigs.push({
            _is_external: true,
            // 'confirmed' | null, and only ever read by the guard above.
            showcase_status: e.showcase_status || null,
            // Sentinel gig-id so key-lookups don't collide with real ids.
            // Prefixed so any accidental /api/gigs/{id}/... call throws
            // instead of hitting a random real gig.
            id: `ext_${e.id}`,
            ext_id:    e.id,
            artist_id: e.artist_id,
            artist_name: e.artist_name || '',
            artist_type: e.artist_type || '',
            date:       e.date,
            start_time: e.start_time,
            end_time:   e.end_time,
            status:     'booked',       // externals are always booked
            venue_id:   null,           // not on GigsFill — no profile link
            venue_name: e.venue_name || '',
            address_line_1: e.venue_address || '',
            address_line_2: '',
            city:  e.venue_city  || '',
            state: e.venue_state || '',
            venue_lat: e.venue_lat, venue_lon: e.venue_lon,
            title: '',
            notes: e.notes || '',
            band_formats: (e.lineup || []).join(','),
            styles:       (e.styles || []).join(','),
            artist_band_formats: e.artist_band_formats || '',
            artist_styles:       e.artist_styles       || '',
            flyer_url:           e.flyer_url           || null,
            flyer_public_url:    e.flyer_public_url    || null,
            flyer_uploaded_at:   e.flyer_uploaded_at   || null,
            is_multi_slot: 0,
            total_slots_count: 1,
            booked_slots_count: 1,
          });
        });
      }
    } catch (e) {
      console.warn('external-gigs fetch failed:', e);
    }
    gigs = [...allGigs];
    updateVenueList();
    updateArtistList();
  }

  async function loadCities() {
    try {
      const response = await fetch('/api/cities/all');
      if (response.ok) {
        allCities = await response.json();
      }
    } catch (error) {
      console.error('Error loading cities:', error);
    }
  }

  // Extract unique venues from gigs - COPIED from artist_book-gigs.js
  function updateVenueList() {
    const venueSet = new Set();
    allGigs.forEach(gig => {
      if (gig.venue_name) {
        venueSet.add(gig.venue_name);
      }
    });
    allVenues = Array.from(venueSet).sort();
  }

  // Extract unique artists from booked gigs
  function updateArtistList() {
    const artistSet = new Set();
    allGigs.forEach(gig => {
      if (gig.artist_name) {
        artistSet.add(gig.artist_name);
      }
    });
    allArtists = Array.from(artistSet).sort();
  }

  /* ---------------- FILTERS - COPIED FROM ARTIST_BOOK-GIGS.JS ---------------- */

  function applyFilters() {
    // Don't apply if city is blocked by invalid city overlay
    if (typeof isCityBlocked === 'function' && isCityBlocked()) return;
    
    const venueFilter = document.getElementById('searchVenue').value.toLowerCase().trim();
    const cityFilter = document.getElementById('searchCity').value.toLowerCase().trim();
    const artistFilter = document.getElementById('searchArtist').value.toLowerCase().trim();
    const mileRadius = parseInt(document.getElementById('mileRadius').value) || 0;

    // Get city coordinates for radius search
    let cityCoords = null;
    if (cityFilter && mileRadius > 0) {
      const matchedCity = allCities.find(c => 
        c.city.toLowerCase() === cityFilter.toLowerCase()
      );
      if (matchedCity) {
        cityCoords = { lat: matchedCity.lat, lon: matchedCity.lon };
      }
    }

    // Get active artist types
    const activeArtistTypes = [];
    document.querySelectorAll('.artist-type-filter-toggle[data-active="true"]').forEach(btn => {
      activeArtistTypes.push(btn.dataset.type);
    });

    // Get active band formats
    const activeBandFormats = [];
    document.querySelectorAll('.band-format-filter-toggle[data-active="true"]').forEach(btn => {
      activeBandFormats.push(btn.dataset.format);
    });

    gigs = allGigs.filter(gig => {
      // Venue filter
      if (venueFilter && gig.venue_name && !gig.venue_name.toLowerCase().includes(venueFilter)) {
        return false;
      }

      // Artist filter (search by booked artist name)
      if (artistFilter && gig.artist_name && !gig.artist_name.toLowerCase().includes(artistFilter)) {
        return false;
      }
      // If filtering by artist but gig has no artist, exclude it
      if (artistFilter && !gig.artist_name) {
        return false;
      }

      // City/radius filter
      if (cityFilter) {
        if (cityCoords && mileRadius > 0 && gig.venue_lat && gig.venue_lon) {
          // Use radius search
          const distance = haversineDistance(cityCoords.lat, cityCoords.lon, gig.venue_lat, gig.venue_lon);
          if (distance > mileRadius) {
            return false;
          }
        } else {
          // Fallback to text match
          const gigCity = (gig.venue_city || gig.city || '').toLowerCase();
          if (!gigCity.includes(cityFilter)) {
            return false;
          }
        }
      }

      // Artist type filter. 2026-07-26: always applied — the empty-list
      // short-circuit ("no types selected = show all") was removed so
      // unchecking every pill really means "show nothing." All pills
      // default to ACTIVE on page load (see initArtistTypeDefaults below),
      // so first render behaves the same as before this change.
      if (!gig.artist_type || !activeArtistTypes.includes(gig.artist_type)) {
        return false;
      }

      // Band format filter — applies ONLY to Live Band gigs. 2026-07-26:
      // dropped the "no formats selected = show all" short-circuit, same
      // fix as the artist-type filter above. Now for a Live Band gig:
      //   - matches if ANY of its comma-separated formats is active
      //   - if no formats are selected, Live Band gigs are hidden
      //   - a Live Band gig with no `band_formats` set at all never matches
      //     (nothing to compare against)
      // Non-Live-Band gigs are unaffected by this block.
      if (gig.artist_type === 'Live Band') {
        if (!gig.band_formats) return false;
        const gigFormats = gig.band_formats.split(',').map(f => f.trim());
        const hasMatch = activeBandFormats.some(f => gigFormats.includes(f));
        if (!hasMatch) return false;
      }

      return true;
    });

    document.getElementById('searchResults').textContent = `Found ${gigs.length} gig${gigs.length !== 1 ? 's' : ''} matching your criteria`;
    renderCalendar();
    renderEmptyState(gigs.length, cityFilter, mileRadius);
    
    // Track filter usage (only if any filter is active)
    if (venueFilter || cityFilter || artistFilter || activeArtistTypes.length > 0) {
      const matchedCity = allCities.find(c => c.city.toLowerCase() === cityFilter.toLowerCase());
      trackEvent('filter_apply', {
        city: cityFilter || null,
        state: matchedCity ? matchedCity.state : null,
        event_data: {
          venue_search: venueFilter || null,
          artist_search: artistFilter || null,
          artist_types: activeArtistTypes,
          band_formats: activeBandFormats,
          mile_radius: mileRadius,
          results_count: gigs.length
        }
      });
    }
  }

  // Turn "0 results" into the one ask that matters.
  //
  // While the catalog is thin, an empty search is the most common thing a
  // first-time visitor sees, and an empty calendar reads as "this site is
  // dead" — which is a conclusion about GigsFill, not about their town.
  // Naming the city makes it a fact about one place, and puts the only
  // useful next step in front of the one person who can fix it.
  //
  // Deliberately NOT a modal: a dialog interrupting every empty search
  // would be punishing, and the message belongs exactly where the results
  // should have been.
  function renderEmptyState(count, cityFilter, mileRadius) {
    const panel = document.getElementById('emptyCityPanel');
    if (!panel) return;

    if (count > 0) { panel.style.display = 'none'; return; }

    const title = document.getElementById('emptyCityTitle');
    const body = document.getElementById('emptyCityBody');
    const city = (cityFilter || '').trim();
    // Title-case what they typed: the search is case-insensitive, so
    // "thousand oaks" is a normal thing to arrive with.
    const pretty = city.replace(/\b\w/g, c => c.toUpperCase());

    // The fact on its own line, then the ask. Short on purpose: this badge
    // sits between the filters and the calendar, so every extra word pushes
    // the calendar further below the fold.
    if (pretty) {
      title.textContent = `No gigs in ${pretty} yet.`;
      // Two asks, because two different people hit this screen: the venue
      // who can post a gig, and the artist who already has the relationship
      // with the room that we don't. Same size and color — neither ask is
      // a footnote to the other. Static strings, so innerHTML is safe here;
      // `pretty` is the one piece of user input and it stays in textContent.
      body.innerHTML =
        'Run a venue nearby? Create an account and post your gigs!' +
        '<div style="margin-top:5px;">' +
        "Artist? Tell the venues you play at about us — it'll make both your lives easier!" +
        '</div>';
    } else {
      title.textContent = 'Nothing matches those filters.';
      body.textContent = 'Try a wider radius, or clear the filters.';
    }

    // Remember what they searched, so the notify button knows which town
    // it's signing them up for even after they change the filters.
    const matched = pretty && allCities
      ? allCities.find(c => c.city.toLowerCase() === city.toLowerCase())
      : null;
    emptyCityContext = pretty ? { city: pretty, state: matched ? matched.state : null,
                                  mile_radius: mileRadius } : null;
    const notify = document.getElementById('emptyCityNotify');
    if (notify) notify.style.display = emptyCityContext ? '' : 'none';
    resetNotifyForm();

    panel.style.display = '';
    trackEvent('empty_results', {
      city: city || null,
      event_data: { mile_radius: mileRadius, had_city: !!city }
    });
  }

  // The town the current empty state is about. Held separately from the
  // filter inputs because someone can keep fiddling with filters after the
  // badge appears, and the notify button must sign them up for the place
  // they searched, not whatever is in the box when they finally click.
  let emptyCityContext = null;

  function resetNotifyForm() {
    const form = document.getElementById('emptyCityNotifyForm');
    const msg = document.getElementById('emptyCityNotifyMsg');
    if (!form || !msg) return;
    form.style.display = 'flex';
    msg.style.display = 'none';
    const btn = document.getElementById('emptyCityNotifyBtn');
    if (btn) { btn.disabled = false; btn.textContent = "Notify Me When Gigs Are Posted"; }
  }

  async function submitCoverageRequest() {
    const input = document.getElementById('emptyCityEmail');
    const btn = document.getElementById('emptyCityNotifyBtn');
    const msg = document.getElementById('emptyCityNotifyMsg');
    if (!input || !btn || !msg || !emptyCityContext) return;

    const email = (input.value || '').trim();
    // Deliberately loose — the server validates properly. This only catches
    // the obvious typo without lecturing anyone about address formats.
    if (!email || email.indexOf('@') < 1 || email.indexOf('.') < 0) {
      msg.textContent = 'That email doesn’t look right — mind checking it?';
      msg.style.display = '';
      input.focus();
      return;
    }

    btn.disabled = true;
    btn.textContent = 'Sending…';
    try {
      const r = await fetch('/api/coverage/notify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          email: email,
          city: emptyCityContext.city,
          state: emptyCityContext.state,
          role: 'artist',
          mile_radius: emptyCityContext.mile_radius,
          session_id: getSessionId()
        })
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        // FastAPI returns a *list of objects* for 422 validation errors, so
        // passing `detail` straight into Error() renders "[object Object]"
        // at the visitor. Only trust it when it's actually a string.
        const detail = typeof data.detail === 'string' ? data.detail : null;
        throw new Error(detail || 'That email didn’t go through — mind checking it?');
      }

      document.getElementById('emptyCityNotifyForm').style.display = 'none';
      msg.textContent = data.already
        ? `You're already on the list for ${emptyCityContext.city}. We'll be in touch.`
        : `Thanks — we'll email you when GigsFill reaches ${emptyCityContext.city}.`;
      msg.style.display = '';
      trackEvent('coverage_request', {
        city: emptyCityContext.city,
        state: emptyCityContext.state,
        event_data: { already: !!data.already, mile_radius: emptyCityContext.mile_radius }
      });
    } catch (e) {
      msg.textContent = (e && e.message) || 'Couldn’t save that — try again in a moment.';
      msg.style.display = '';
      btn.disabled = false;
      btn.textContent = "Notify Me When Gigs Are Posted";
    }
  }

  document.addEventListener('click', function (e) {
    if (e.target && e.target.id === 'emptyCityNotifyBtn') submitCoverageRequest();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && e.target && e.target.id === 'emptyCityEmail') {
      e.preventDefault();
      submitCoverageRequest();
    }
  });

  // Which way an empty search sends someone is the whole point of showing
  // it, so the click is recorded separately from the view.
  document.addEventListener('click', function (e) {
    const link = e.target.closest && e.target.closest('#emptyCityVenueCta, #emptyCityArtistCta');
    if (!link) return;
    trackEvent('empty_results_click', {
      event_data: { target: link.id === 'emptyCityVenueCta' ? 'venue' : 'artist' }
    });
  });

  function clearFilters() {
    document.getElementById('searchVenue').value = '';
    document.getElementById('searchCity').value = '';
    document.getElementById('searchArtist').value = '';
    document.getElementById('mileRadius').value = '20';

    document.querySelectorAll('.artist-type-filter-toggle').forEach(btn => {
      btn.dataset.active = 'false';
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.border = '1px solid rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });

    document.querySelectorAll('.band-format-filter-toggle').forEach(btn => {
      btn.dataset.active = 'false';
      btn.style.background = 'rgba(255,255,255,0.05)';
      btn.style.border = '1px solid rgba(255,255,255,0.2)';
      btn.style.color = 'var(--text-muted)';
    });

    const bandFormatDiv = document.getElementById('bandFormatBubblesArtist');
    if (bandFormatDiv) bandFormatDiv.style.display = 'none';

    gigs = [...allGigs];
    document.getElementById('searchResults').textContent = '';
    renderCalendar();
  }

  /* ---------------- EVENT LISTENERS ---------------- */

  // Calendar navigation
  prevBtn.addEventListener("click", () => {
    currentDate.setMonth(currentDate.getMonth() - 1);
    renderCalendar();
  });

  nextBtn.addEventListener("click", () => {
    currentDate.setMonth(currentDate.getMonth() + 1);
    renderCalendar();
  });

  // Search toggle
  document.getElementById('toggleSearchGigs').addEventListener('click', function(e) {
    e.preventDefault();
    const section = document.getElementById('searchGigsSection');
    const icon = document.getElementById('searchToggleIcon');
    
    if (section.style.display === 'none') {
      section.style.display = 'block';
      icon.textContent = '▼';
    } else {
      section.style.display = 'none';
      icon.textContent = '▶';
    }
  });

  // Filter buttons
  document.getElementById('applyFilters').addEventListener('click', applyFilters);
  document.getElementById('clearFilters').addEventListener('click', clearFilters);

  // ENTER KEY support for all filter inputs - COPIED from artist_book-gigs.js
  const filterInputs = ['searchVenue', 'searchCity', 'searchArtist', 'mileRadius'];
  filterInputs.forEach(id => {
    const input = document.getElementById(id);
    if (input) {
      input.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          // Hide any autocomplete dropdowns
          document.getElementById('venueAutocomplete').style.display = 'none';
          var _cad = document.getElementById('cityAutocomplete'); if (_cad) _cad.style.display = 'none';
          document.getElementById('artistAutocomplete').style.display = 'none';
          // Blur the input so user knows it worked
          input.blur();
          applyFilters();
        }
      });
    }
  });

  // Artist type toggles - AUTO-APPLY on click
  document.querySelectorAll('.artist-type-filter-toggle').forEach(btn => {
    btn.addEventListener('click', () => {
      const isActive = btn.dataset.active === 'true';
      btn.dataset.active = !isActive;
      
      if (!isActive) {
        btn.style.background = 'rgba(34, 197, 94, 0.2)';
        btn.style.border = '1px solid rgba(34, 197, 94, 0.5)';
        btn.style.color = '#22c55e';
      } else {
        btn.style.background = 'rgba(255,255,255,0.05)';
        btn.style.border = '1px solid rgba(255,255,255,0.2)';
        btn.style.color = 'var(--text-muted)';
      }

      const liveBandBtn = document.querySelector('.artist-type-filter-toggle[data-type="Live Band"]');
      const bandFormatDiv = document.getElementById('bandFormatBubblesArtist');
      if (liveBandBtn && bandFormatDiv) {
        bandFormatDiv.style.display = liveBandBtn.dataset.active === 'true' ? 'block' : 'none';
      }
      
      // Auto-apply filters
      applyFilters();
    });
  });

  // 2026-07-26: default every Artist Type pill to active on page load.
  // Was previously all-inactive with an "empty = show all" short-circuit
  // in applyFilters — confusing because unchecking every pill (which felt
  // like "narrow to nothing") actually widened back to everything. Now the
  // default is all-selected; unchecking a pill really excludes that type;
  // unchecking every pill leaves the calendar blank.
  //
  // Set state directly (mirrors the active branch inside the click handler)
  // instead of calling .click() so we don't fire applyFilters N times
  // during init. loadGigs() below calls applyFilters once after data arrives.
  document.querySelectorAll('.artist-type-filter-toggle').forEach(btn => {
    btn.dataset.active = 'true';
    btn.style.background = 'rgba(34, 197, 94, 0.2)';
    btn.style.border = '1px solid rgba(34, 197, 94, 0.5)';
    btn.style.color = '#22c55e';
  });
  // Live Band being active means the band-format sub-bubbles should be visible.
  const _liveBandBtn = document.querySelector('.artist-type-filter-toggle[data-type="Live Band"]');
  const _bandFmtDiv  = document.getElementById('bandFormatBubblesArtist');
  if (_liveBandBtn && _bandFmtDiv && _liveBandBtn.dataset.active === 'true') {
    _bandFmtDiv.style.display = 'block';
  }

  // Band format toggles - AUTO-APPLY on click
  document.querySelectorAll('.band-format-filter-toggle').forEach(btn => {
    btn.addEventListener('click', () => {
      const isActive = btn.dataset.active === 'true';
      btn.dataset.active = !isActive;

      if (!isActive) {
        btn.style.background = 'rgba(34, 197, 94, 0.2)';
        btn.style.border = '1px solid rgba(34, 197, 94, 0.5)';
        btn.style.color = '#22c55e';
      } else {
        btn.style.background = 'rgba(255,255,255,0.05)';
        btn.style.border = '1px solid rgba(255,255,255,0.2)';
        btn.style.color = 'var(--text-muted)';
      }

      // Auto-apply filters
      applyFilters();
    });
  });

  // 2026-07-26: paint each band-format pill to its declared active state.
  // The HTML markup already has data-active="true" on every format pill,
  // but the initial inline style shows the inactive (grey) look. Walk
  // them once at load and apply the green active styling to any that
  // are declared active — matches what artist-type pills got above and
  // fixes the "band format filter does nothing" bug (the filter always
  // ran, but with 0 pills visually marked green the sensed active set
  // WAS full-set anyway — this makes the visual state match the
  // filter behavior on first render).
  document.querySelectorAll('.band-format-filter-toggle').forEach(btn => {
    if (btn.dataset.active === 'true') {
      btn.style.background = 'rgba(34, 197, 94, 0.2)';
      btn.style.border = '1px solid rgba(34, 197, 94, 0.5)';
      btn.style.color = '#22c55e';
    }
  });

  // VENUE AUTOCOMPLETE - COPIED from artist_book-gigs.js
  const venueInput = document.getElementById('searchVenue');
  const venueAutocompleteDiv = document.getElementById('venueAutocomplete');

  venueInput.addEventListener('input', (e) => {
    const value = e.target.value.toLowerCase().trim();
    
    if (!value) {
      venueAutocompleteDiv.style.display = 'none';
      return;
    }

    const matches = allVenues.filter(venue => 
      venue.toLowerCase().includes(value)
    );

    if (matches.length === 0) {
      venueAutocompleteDiv.style.display = 'none';
      return;
    }

    // Audit fix (May 2026 part 7): build options as DOM nodes with addEventListener
    // rather than inline onclick. The previous `replace(/'/g, "\\'")` only escaped
    // single quotes — a name containing a backslash-followed-by-quote (e.g. `Foo\'`)
    // reassembled into the attribute as `\\\'`, JS parsed it as `\` then `'`,
    // breaking out of the string and executing injected JS.
    venueAutocompleteDiv.innerHTML = '';
    matches.forEach(venue => {
      const opt = document.createElement('div');
      opt.style.cssText = 'padding: 10px 12px; cursor: pointer; border-bottom: 1px solid rgba(255,255,255,0.05); transition: background 0.2s;';
      opt.textContent = venue;
      opt.addEventListener('mouseover', () => { opt.style.background = 'rgba(255,255,255,0.08)'; });
      opt.addEventListener('mouseout',  () => { opt.style.background = 'transparent'; });
      opt.addEventListener('click', () => { window.selectVenue(venue); });
      venueAutocompleteDiv.appendChild(opt);
    });

    venueAutocompleteDiv.style.display = 'block';
  });

  // Global function to select venue from autocomplete
  window.selectVenue = function(venueName) {
    venueInput.value = venueName;
    venueAutocompleteDiv.style.display = 'none';
    applyFilters();
  };

  // Close venue autocomplete when clicking outside
  document.addEventListener('click', (e) => {
    if (!venueInput.contains(e.target) && !venueAutocompleteDiv.contains(e.target)) {
      venueAutocompleteDiv.style.display = 'none';
    }
  });

  // ARTIST AUTOCOMPLETE
  const artistInput = document.getElementById('searchArtist');
  const artistAutocompleteDiv = document.getElementById('artistAutocomplete');

  artistInput.addEventListener('input', (e) => {
    const value = e.target.value.toLowerCase().trim();
    
    if (!value) {
      artistAutocompleteDiv.style.display = 'none';
      return;
    }

    const matches = allArtists.filter(artist => 
      artist.toLowerCase().includes(value)
    );

    if (matches.length === 0) {
      artistAutocompleteDiv.style.display = 'none';
      return;
    }

    // Audit fix (May 2026 part 7): see venue autocomplete above — DOM nodes
    // with addEventListener instead of inline onclick to avoid escape bypasses.
    artistAutocompleteDiv.innerHTML = '';
    matches.forEach(artist => {
      const opt = document.createElement('div');
      opt.style.cssText = 'padding: 10px 12px; cursor: pointer; border-bottom: 1px solid rgba(255,255,255,0.05); transition: background 0.2s;';
      opt.textContent = artist;
      opt.addEventListener('mouseover', () => { opt.style.background = 'rgba(255,255,255,0.08)'; });
      opt.addEventListener('mouseout',  () => { opt.style.background = 'transparent'; });
      opt.addEventListener('click', () => { window.selectArtist(artist); });
      artistAutocompleteDiv.appendChild(opt);
    });

    artistAutocompleteDiv.style.display = 'block';
  });

  // Global function to select artist from autocomplete
  window.selectArtist = function(artistName) {
    artistInput.value = artistName;
    artistAutocompleteDiv.style.display = 'none';
    applyFilters();
  };

  // Close artist autocomplete when clicking outside
  document.addEventListener('click', (e) => {
    if (!artistInput.contains(e.target) && !artistAutocompleteDiv.contains(e.target)) {
      artistAutocompleteDiv.style.display = 'none';
    }
  });

  // CITY AUTOCOMPLETE - COPIED from artist_book-gigs.js
  // City autocomplete — use shared module with validation + blocking overlay
  const cityInput = document.getElementById('searchCity');
  if (typeof initCityAutocomplete === 'function') {
    initCityAutocomplete({
      inputId: 'searchCity',
      onSelect: function(city, state, cityObj) {
        // Auto-apply filters after selecting a city from dropdown
        setTimeout(function() { applyFilters(); }, 50);
      }
    });
  }

  // Close city autocomplete on outside click (shared module handles this too)

  /* ---------------- INIT ---------------- */

  // Track page view
  // document.referrer is the only record of how the visitor got here — the
  // server's `referrer` column comes from this POST's own Referer header,
  // which is just this page. See backend/services/traffic_trails.py.
  trackEvent('page_view', {
    event_data: {
      page: 'public_gigs',
      has_city_param: !!cityParam,
      referrer: (typeof document !== 'undefined' && document.referrer) || null,
      tz: (function () {
        try { return Intl.DateTimeFormat().resolvedOptions().timeZone || null; }
        catch (e) { return null; }
      })(),
      lang: (typeof navigator !== 'undefined' && navigator.language) || null
    }
  });

  await loadCities();
  await loadGigs();
  
  if (cityParam) {
    cityInput.value = cityParam;
    
    // Track city search from URL parameter (came from index page)
    const matchedCity = allCities.find(c => c.city.toLowerCase() === cityParam.toLowerCase());
    trackEvent('city_search', {
      city: cityParam,
      state: matchedCity ? matchedCity.state : null,
      event_data: { source: 'url_param' }
    });
    
    applyFilters();
  }
  
  renderCalendar();
});

// Builds a Fabric canvas_data JSON string representing the built-in default flyer template,
// pre-hydrated with gig info so the existing canvas renderer can display it.
function _buildBuiltinFlyerJSON(gi) {
  var cW = 415, cH = 520;
  var s = cH / 1350;
  var W = cW * 0.94, L = cW * 0.03;
  var FONT = 'Trebuchet MS', GREY = 'rgba(200,200,210,0.9)';
  function ft(t) { if (!t) return ''; var pp = t.split(':').map(Number); return ((pp[0]%12)||12)+':'+String(pp[1]).padStart(2,'0')+(pp[0]>=12?'PM':'AM'); }
  var dStr = gi.date ? new Date(gi.date+'T00:00:00').toLocaleDateString('en-US',{month:'long',day:'numeric',year:'numeric'}) : '';
  var tStr = gi.start_time ? ft(gi.start_time)+(gi.end_time?' - '+ft(gi.end_time):'') : '';
  var loc  = [gi.address_line_1, gi.city&&gi.state?gi.city+', '+gi.state:(gi.city||gi.state)].filter(Boolean).join('\n');
  var R = Math.round;
  var objs = [
    // Dark overlay
    {type:'rect', left:0, top:0, width:cW, height:cH, fill:'rgba(0,0,0,0.45)', selectable:false, evented:false},
    // Venue name
    {type:'textbox', left:L, top:R(cH*0.03), width:W, text:(gi.venue_name||'VENUE NAME').toUpperCase(),
      fontSize:R(120*s), fontFamily:FONT, fontWeight:'bold', fill:'#ffffff', textAlign:'center',
      stroke:'#000000', strokeWidth:R(2*s), _tplVar:'venue_name'}
  ];
  if (loc) objs.push({type:'textbox', left:L, top:R(cH*0.225), width:W, text:loc,
    fontSize:R(45*s), fontFamily:FONT, fontWeight:'bold', fill:GREY, textAlign:'center', lineHeight:1.15, _tplVar:'location'});
  objs.push({type:'textbox', left:L, top:R(cH*0.355), width:W, text:'\u2605  L I V E   M U S I C  \u2605',
    fontSize:R(72*s), fontFamily:FONT, fontWeight:'bold', fill:GREY, textAlign:'center', charSpacing:100});
  if (dStr) objs.push({type:'textbox', left:L, top:R(cH*0.44), width:W, text:dStr,
    fontSize:R(80*s), fontFamily:FONT, fontWeight:'bold', fill:'#ffffff', textAlign:'center',
    stroke:'#000000', strokeWidth:R(3*s), _tplVar:'date'});
  if (tStr) objs.push({type:'textbox', left:L, top:R(cH*0.53), width:W, text:tStr,
    fontSize:R(65*s), fontFamily:FONT, fontWeight:'bold', fill:GREY, textAlign:'center', _tplVar:'time'});
  // Artist area — tagged artist_logo so the canvas renderer swaps in the real photo
  objs.push({type:'textbox', left:L, top:R(cH*0.50), width:W,
    text: gi.artist_picture_url ? '' : (gi.artist_name||'').toUpperCase(),
    fontSize:R(100*s), fontFamily:FONT, fontWeight:'bold', fill:'#ffffff', textAlign:'center',
    stroke:'#000000', strokeWidth:R(3*s), _tplVar:'artist_logo'});
  return JSON.stringify({version:'5.3.1', objects:objs, background:'#0a0a14', width:cW, height:cH});
}

function showPublicFlyer(gigId) {
  _showFlyerOverlay((window._publicFlyerData||{})[gigId], 'flyerFullModal');
}

function _showFlyerOverlay(data, modalId) {
  var fm = document.getElementById(modalId);
  if (!fm) {
    fm = document.createElement('div');
    fm.id = modalId;
    fm.style.cssText = 'display:none;position:fixed;inset:0;background:rgba(0,0,0,0.92);z-index:99999;align-items:center;justify-content:center;cursor:pointer;padding:20px;box-sizing:border-box;';
    fm.onclick = function(e) { if (e.target === fm) fm.style.display = 'none'; };
    document.body.appendChild(fm);
  }
  fm.style.display = 'flex';
  var mid = modalId;
  var closeBtn = '<button onclick="document.getElementById(\''+mid+'\').style.display=\'none\'" style="padding:9px 22px;background:rgba(255,255,255,0.08);color:#e2e8f0;border:1px solid rgba(255,255,255,0.2);border-radius:8px;font-size:0.85rem;font-weight:500;cursor:pointer;">&#10005; Close</button>';

  // Build descriptive filename from gig_info
  var gi0 = (data && data.gig_info) || {};
  // Hoist artist name from slots if not on root (multi-slot gigs)
  if (!gi0.artist_name && gi0.slots && gi0.slots.length) {
    var s0 = gi0.slots.find(function(s){return s.artist_name;}) || gi0.slots[0];
    if (s0) gi0.artist_name = s0.artist_name;
  }
  var _gigFileName = (function() {
    var v = (gi0.venue_name||'').replace(/[^a-zA-Z0-9]/g,'_').replace(/_+/g,'_').replace(/^_|_$/g,'');
    var d = gi0.date ? (function(){ var dt=new Date(gi0.date+'T00:00:00'); return dt.toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric'}).replace(/[\s,]+/g,'_'); })() : '';
    function _ft(t){if(!t)return'';var p=t.split(':').map(Number);return((p[0]%12)||12)+'_'+String(p[1]).padStart(2,'0')+(p[0]>=12?'PM':'AM');}
    var t = gi0.start_time ? _ft(gi0.start_time)+(gi0.end_time?'-'+_ft(gi0.end_time):'') : '';
    var a = (gi0.artist_name||'').replace(/[^a-zA-Z0-9]/g,'_').replace(/_+/g,'_').replace(/^_|_$/g,'');
    return [v,d,t,a].filter(Boolean).join('_') || (data&&data.name) || 'event-flyer';
  })();


  if (data && data.thumbnail_data) {
    fm.innerHTML = '<div style="display:flex;flex-direction:column;align-items:center;gap:12px;" onclick="event.stopPropagation()"><img src="' + data.thumbnail_data + '" style="max-height:520px;max-width:88vw;border-radius:12px;box-shadow:0 20px 60px rgba(0,0,0,0.6);object-fit:contain;"><div style="display:flex;gap:12px;"><a href="' + data.thumbnail_data + '" download="' + _gigFileName + '.jpg" style="padding:9px 22px;background:rgba(139,92,246,0.85);color:#fff;border:1px solid rgba(139,92,246,0.6);border-radius:8px;font-size:0.85rem;font-weight:600;text-decoration:none;cursor:pointer;">&#11015; Download Flyer</a>' + closeBtn + '</div></div>';
    return;
  }

  if (data && data.canvas_data) {
    // Container for spinner — Fabric will place its wrapper div inside _pfMount
    fm.innerHTML = '<div style="display:flex;flex-direction:column;align-items:center;gap:12px;" onclick="event.stopPropagation()"><div id="_pfMount" style="position:relative;border-radius:12px;overflow:hidden;box-shadow:0 20px 60px rgba(0,0,0,0.6);"><canvas id="_pfCanvas"></canvas><div id="_pfSpinner" style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;background:rgba(10,10,20,0.9);"><span style="color:#c4b5fd;font-size:1rem;">Loading flyer...</span></div></div><div id="_pfBtnRow" style="display:flex;gap:12px;"><span id="_pfDlPlaceholder"></span>' + closeBtn + '</div></div>';

    function doRender() {
      try {
        var parsed = typeof data.canvas_data === 'string' ? JSON.parse(data.canvas_data) : data.canvas_data;

        // canvas JSON width/height ARE the display dimensions (e.g. 415x520 for instagram_post)
        var canvasW = parsed.width  || 415;
        var canvasH = parsed.height || 520;

        // Display at fixed 520px height (matching editor CANVAS_DISPLAY_HEIGHT),
        // preserving aspect ratio — same size regardless of thumbnail vs canvas path
        var aspect = canvasW / canvasH;
        var displayH = Math.min(520, Math.floor(window.innerHeight * 0.80));
        var displayW = Math.round(displayH * aspect);
        // If too wide, constrain to viewport width
        var maxW = Math.floor(window.innerWidth * 0.88);
        if (displayW > maxW) { displayW = maxW; displayH = Math.round(displayW / aspect); }

        var mount = document.getElementById('_pfMount');
        if (!mount) return;
        mount.style.width  = displayW + 'px';
        mount.style.height = displayH + 'px';

        // Create Fabric canvas at exact display size — no transforms needed
        var fc = new fabric.StaticCanvas('_pfCanvas', {
          width: displayW, height: displayH, renderOnAddRemove: false
        });

        // Gig info
        var gi = data.gig_info || {};
        if (!gi.artist_picture_url && gi.slots && gi.slots.length) {
          var sl = gi.slots.find(function(s) { return s.artist_id; }) || gi.slots[0];
          if (sl) { gi.artist_id = gi.artist_id || sl.artist_id; gi.artist_name = gi.artist_name || sl.artist_name; gi.artist_picture_url = gi.artist_picture_url || sl.artist_picture_url; }
        }

        function ft(t) { if (!t) return ''; var p = t.split(':').map(Number); return ((p[0]%12)||12)+':'+String(p[1]).padStart(2,'0')+(p[0]>=12?'PM':'AM'); }
        var dateStr = gi.date ? new Date(gi.date+'T00:00:00').toLocaleDateString('en-US',{month:'long',day:'numeric',year:'numeric'}) : '';
        var timeStr = gi.start_time ? ft(gi.start_time)+(gi.end_time?' - '+ft(gi.end_time):'') : '';
        var loc = [gi.address_line_1, gi.city&&gi.state?gi.city+', '+gi.state:(gi.city||gi.state)].filter(Boolean).join('\n');

        // Use src->_tplVar map + reviver for reliable custom prop restoration
        var tplVarByIdx = {};
        var tplVarBySrc = {};
        (parsed.objects || []).forEach(function(o, i) {
          if (o._tplVar) { tplVarByIdx[i] = o._tplVar; if (o.src) tplVarBySrc[o.src] = o._tplVar; }
        });
        var reviver = function(jsonObj, fabricObj) {
          var tv = (jsonObj.src && tplVarBySrc[jsonObj.src]) || jsonObj._tplVar;
          if (tv) fabricObj._tplVar = tv;
          if (jsonObj._isZoneRect) fabricObj._isZoneRect = true;
          // 2026-09-14: restore _isBorder / _isDarkOverlay so the
          // post-logo-swap "keep border on top" pass finds them.
          // (Same bug mirrored in flyer-overlay.js — see comment there.)
          if (jsonObj._isBorder)      fabricObj._isBorder      = true;
          if (jsonObj._isDarkOverlay) fabricObj._isDarkOverlay = true;
        };

        fc.loadFromJSON(parsed, function() {
          var objs = fc.getObjects();
          objs.forEach(function(obj, i) { if (!obj._tplVar && tplVarByIdx[i]) obj._tplVar = tplVarByIdx[i]; });

          // Update text vars
          objs.forEach(function(obj) {
            var v = obj._tplVar;
            if (!v || obj.text === undefined) return;
            if      (v==='date'        && dateStr)       obj.set('text', dateStr);
            else if (v==='time'        && timeStr)       obj.set('text', timeStr);
            else if (v==='venue_name'  && gi.venue_name) obj.set('text', gi.venue_name.toUpperCase());
            else if (v==='location'    && loc)           obj.set('text', loc);
            else if (v==='artist_name' && gi.artist_name) obj.set('text', gi.artist_name.toUpperCase());
          });

          function finish() {
            fc.renderAll();
            var sp = document.getElementById('_pfSpinner'); if (sp) sp.style.display='none';
            var dlPh = document.getElementById('_pfDlPlaceholder');
            if (dlPh) {
              var dlUrl = fc.toDataURL({format:'jpeg', quality:0.92, multiplier: Math.round(Math.min(1400/canvasW, 2))});
              dlPh.outerHTML = '<a href="' + dlUrl + '" download="' + _gigFileName + '.jpg" style="padding:9px 22px;background:rgba(139,92,246,0.85);color:#fff;border:1px solid rgba(139,92,246,0.6);border-radius:8px;font-size:0.85rem;font-weight:600;text-decoration:none;cursor:pointer;">&#11015; Download Flyer</a>';
            }
          }

          // Count pending async image loads — call finish() only when all are done
          var pending = 0;
          function maybeFinish() { if (--pending <= 0) finish(); }

          // ── Venue Logo ──
          var vLogoImage = objs.find(function(o) { return o._tplVar==='venue_logo' && o.type==='image'; });
          var vLogoZone  = objs.find(function(o) { return o._tplVar==='venue_logo' && o._isZoneRect; });
          if (gi.venue_picture_url && (vLogoImage || vLogoZone)) {
            pending++;
            fabric.Image.fromURL(gi.venue_picture_url, function(img) {
              if (img) {
                var ref = vLogoImage || vLogoZone;
                if (vLogoImage) {
                  img.set({ left:vLogoImage.left, top:vLogoImage.top,
                    scaleX:vLogoImage.scaleX||1, scaleY:vLogoImage.scaleY||1, angle:vLogoImage.angle||0,
                    originX:vLogoImage.originX||'left', originY:vLogoImage.originY||'top',
                    shadow:vLogoImage.shadow, opacity:vLogoImage.opacity!=null?vLogoImage.opacity:1, _tplVar:'venue_logo' });
                } else {
                  var vzW = vLogoZone.width*(vLogoZone.scaleX||1), vzH = vLogoZone.height*(vLogoZone.scaleY||1);
                  var vsc = Math.min(vzW/img.width, vzH/img.height, 1);
                  img.set({ left:vLogoZone.left+vzW/2, top:vLogoZone.top+vzH/2,
                    scaleX:vsc, scaleY:vsc, originX:'center', originY:'center',
                    shadow:new fabric.Shadow({color:'rgba(0,0,0,0.8)',blur:20}), _tplVar:'venue_logo' });
                }
                fc.remove(ref); fc.add(img);
              }
              // Keep border on top
              fc.getObjects().filter(function(o){return o._isBorder;}).forEach(function(o){fc.bringToFront(o);});
              maybeFinish();
            });
          }

          // ── Artist Logo ──
          if (!gi.artist_picture_url) { if (!pending) finish(); return; }

          var logoImage = objs.find(function(o) { return o._tplVar==='artist_logo' && o.type==='image'; });
          var logoZone  = objs.find(function(o) { return o._tplVar==='artist_logo' && o._isZoneRect; });
          var logoText  = objs.find(function(o) { return o._tplVar==='artist_logo' && o.text!==undefined; });

          if (logoImage || logoZone || logoText) {
            pending++;
            fabric.Image.fromURL(gi.artist_picture_url, function(img) {
              if (img) {
                if (logoImage) {
                  img.set({ left:logoImage.left, top:logoImage.top,
                    scaleX:logoImage.scaleX||1, scaleY:logoImage.scaleY||1, angle:logoImage.angle||0,
                    originX:logoImage.originX||'left', originY:logoImage.originY||'top',
                    shadow:logoImage.shadow, opacity:logoImage.opacity!=null?logoImage.opacity:1, _tplVar:'artist_logo' });
                  fc.remove(logoImage); fc.add(img);
                  fc.getObjects().filter(function(o){return o._isBorder;}).forEach(function(o){fc.bringToFront(o);});
                } else if (logoZone) {
                  var zoneW = logoZone.width*(logoZone.scaleX||1), zoneH = logoZone.height*(logoZone.scaleY||1);
                  var sc = Math.min(zoneW/img.width, zoneH/img.height, 1);
                  img.set({ left:logoZone.left+zoneW/2, top:logoZone.top+zoneH/2,
                    scaleX:sc, scaleY:sc, originX:'center', originY:'center',
                    shadow:new fabric.Shadow({color:'rgba(0,0,0,0.8)',blur:20}), _tplVar:'artist_logo' });
                  fc.remove(logoZone); fc.add(img);
                  fc.getObjects().filter(function(o){return o._isBorder;}).forEach(function(o){fc.bringToFront(o);});
                } else {
                  var tw = canvasW*0.94, th = canvasH-logoText.top-canvasH*0.03;
                  var s2 = Math.min(tw/img.width, th/img.height, 1);
                  img.set({ left:canvasW/2, top:logoText.top+th/2, scaleX:s2, scaleY:s2,
                    originX:'center', originY:'center', shadow:logoText.shadow, _tplVar:'artist_logo' });
                  fc.remove(logoText); fc.add(img);
                  fc.getObjects().filter(function(o){return o._isBorder;}).forEach(function(o){fc.bringToFront(o);});
                }
                objs.forEach(function(o) { if (o._tplVar==='artist_name') o.visible = false; });
              }
              maybeFinish();
            });
          }

          if (!pending) finish();
        }, reviver);
      } catch(e) {
        console.error('Flyer render error:', e);
        var sp = document.getElementById('_pfSpinner'); if (sp) sp.style.display='none';
            var dlPh = document.getElementById('_pfDlPlaceholder');
            if (dlPh) {
              var dlUrl = fc.toDataURL({format:'jpeg', quality:0.92, multiplier: Math.round((window.devicePixelRatio||1) * Math.min(1400/canvasW, 2))});
              dlPh.outerHTML = '<a href="' + dlUrl + '" download="' + _gigFileName + '.jpg" style="padding:9px 22px;background:rgba(139,92,246,0.85);color:#fff;border:1px solid rgba(139,92,246,0.6);border-radius:8px;font-size:0.85rem;font-weight:600;text-decoration:none;cursor:pointer;">&#11015; Download Flyer</a>';
            }
      }
    }

    if (typeof fabric !== 'undefined') { doRender(); }
    else { var s=document.createElement('script'); s.src='https://cdnjs.cloudflare.com/ajax/libs/fabric.js/5.3.1/fabric.min.js'; s.onload=doRender; document.head.appendChild(s); }
    return;
  }

  // use_builtin: build the default template layout client-side from gig_info, then render via canvas path
  if (data && data.use_builtin && data.gig_info) {
    var gi = data.gig_info || {};
    // Multi-slot hoist
    if (!gi.artist_picture_url && gi.slots && gi.slots.length) {
      var sl = gi.slots.find(function(s){return s.artist_id;}) || gi.slots[0];
      if (sl) { gi.artist_name = gi.artist_name || sl.artist_name; gi.artist_picture_url = gi.artist_picture_url || sl.artist_picture_url; }
    }
    _showFlyerOverlay({ canvas_data: _buildBuiltinFlyerJSON(gi), gig_info: gi }, modalId);
    return;
  }

  fm.innerHTML = '<div style="display:flex;flex-direction:column;align-items:center;gap:16px;text-align:center;" onclick="event.stopPropagation()"><div style="font-size:3rem;">&#127912;</div><div style="color:#e2e8f0;font-size:1.1rem;font-weight:600;">Flyer Coming Soon</div><div style="color:#94a3b8;font-size:0.85rem;">The venue is preparing an event flyer for this gig.</div>' + closeBtn + '</div>';
}
