// -----------------------------
// HELPERS
// -----------------------------

/** Wire up drag-and-drop reorder on the venue Social Media #socialGrid.
 *  On dragend, collect `data-brand` in current DOM order and PUT
 *  `/api/venues/{id}` with `{ social_order: "..." }`. Public profile reads
 *  the column and renders tiles in that order. */
function setupVenueSocialReorder(venueId) {
  const grid = document.getElementById('socialGrid');
  if (!grid || grid.dataset.dndWired) return;
  grid.dataset.dndWired = '1';
  let dragged = null;
  let didMove = false;

  grid.addEventListener('dragstart', e => {
    if (!(e.target instanceof HTMLElement)) return;
    const handle = e.target.closest('.drag-handle');
    if (!handle) return;
    const row = handle.closest('.social-row');
    if (!row) return;
    dragged = row;
    row.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
  });

  grid.addEventListener('dragover', e => {
    e.preventDefault();
    if (!dragged) return;
    if (!(e.target instanceof HTMLElement)) return;
    const row = e.target.closest('.social-row');
    if (!row || row === dragged) return;
    const rect = row.getBoundingClientRect();
    const after = e.clientY > rect.top + rect.height / 2;
    grid.insertBefore(dragged, after ? row.nextSibling : row);
    didMove = true;
  });

  grid.addEventListener('dragend', async () => {
    if (!dragged) return;
    dragged.classList.remove('dragging');
    if (didMove) {
      const order = [...grid.querySelectorAll('.social-row')]
        .map(r => r.dataset.brand).filter(Boolean).join(',');
      try {
        await fetch(`/api/venues/${venueId}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'include',
          body: JSON.stringify({ social_order: order }),
        });
      } catch (e) { console.warn('social_order save failed', e); }
    }
    dragged = null;
    didMove = false;
  });
}


/** HTML-escape any string that will be interpolated into innerHTML / template
 *  literals. Mirrors the helper of the same name in artist.edit.js. */
function escapeHtml(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}


/**
 * Does this file's format carry an alpha channel?
 *
 * 2026-12-04. THE BLACK RECTANGLE BUG, fixed identically on the artist
 * side -- see the long note in `artist.edit.js`. In short: this resizer
 * exported `image/jpeg`, JPEG has no alpha, so every transparent pixel
 * came out BLACK and the caller then forced the name to `.jpg`. The
 * server stored a genuine JPEG with the box baked in, which is why no
 * CSS change helped and re-uploading reproduced it.
 *
 * The two files each carry their own copy of this resizer and always
 * have; the bug was in both, so the fix is in both. A shared module
 * would be better and is a bigger change than this one should be.
 */
function gfFileKeepsAlpha(file) {
  const t = String((file && file.type) || '').toLowerCase();
  const n = String((file && file.name) || '').toLowerCase();
  return /^image\/(png|webp|gif|avif)$/.test(t)
      || /\.(png|webp|gif|avif)$/.test(n);
}

/**
 * Resize an image File to fit within maxW×maxH while preserving aspect
 * ratio. Never upscales. Returns a Blob whose `.type` says which format
 * it chose -- PNG for anything that can carry transparency, JPEG for
 * photographs, where PNG would multiply the size for no visible gain.
 */
function resizeImageForProfile(file, maxW, maxH) {
  /* AN IMAGE THAT CAN CARRY TRANSPARENCY IS NOT TOUCHED AT ALL
     (2026-12-04, second pass).
  
     The first fix made the canvas export PNG instead of JPEG, which was
     correct and still left a canvas in the path. The owner re-uploaded
     and got the black box again -- and the file that landed was
     byte-for-byte the same size as the previous one, which says the page
     was still running the cached old script. A `?v=` bump only helps the
     browsers that fetch the HTML again.
  
     So the canvas is now skipped entirely for PNG/WebP/GIF/AVIF: the
     original File is uploaded as-is. That is both more robust -- there
     is no longer any code that COULD flatten an alpha channel, cached or
     not -- and what the owner actually asked for: *"just show the images
     as they are uploaded, don't do other stuff to them, the users want
     their images as is."*
  
     The server is already safe for this: `resize_if_needed` saves PNG as
     PNG and passes anything under 2400px through untouched, so a logo
     arrives exactly as it left.
  
     Photographs still go through the canvas. A 4000px JPEG from a phone
     has no transparency to lose and every profile view pays for its
     size. */
  if (gfFileKeepsAlpha(file)) return Promise.resolve(file);
  return new Promise((resolve) => {
    const img = new Image();
    const url = URL.createObjectURL(file);
    const mime = gfFileKeepsAlpha(file) ? 'image/png' : 'image/jpeg';
    img.onload = () => {
      URL.revokeObjectURL(url);
      let { width: w, height: h } = img;
      // Scale down to fit maxW × maxH (never scale up)
      const scale = Math.min(1, maxW / w, maxH / h);
      w = Math.round(w * scale);
      h = Math.round(h * scale);
      const canvas = document.createElement('canvas');
      canvas.width = w;
      canvas.height = h;
      /* The canvas starts fully transparent and nothing fills it, so a
         PNG export keeps whatever the source had. Do NOT add a
         `fillRect` here "to be safe" -- that is the same black box by
         another route. */
      canvas.getContext('2d').drawImage(img, 0, 0, w, h);
      canvas.toBlob(blob => resolve(blob || file), mime, 0.92);
    };
    img.onerror = () => { URL.revokeObjectURL(url); resolve(file); }; // fallback: use original
    img.src = url;
  });
}

/** The extension that matches what the resizer produced. One place,
 *  because a filename that disagrees with the bytes is how this bug
 *  reached the server in the first place. */
function gfUploadExt(blob, originalName) {
  const t = String((blob && blob.type) || '').toLowerCase();
  if (t === 'image/png') return '.png';
  if (t === 'image/webp') return '.webp';
  if (t === 'image/gif') return '.gif';
  if (t === 'image/jpeg') return '.jpg';
  const m = /\.([a-z0-9]+)$/i.exec(String(originalName || ''));
  return m ? '.' + m[1].toLowerCase() : '.jpg';
}

let autosaveHideTimer = null;
let lastActiveField = null;

let headerSaveTimers = new Map();

function showHeaderSaving() {
  // disabled — causes layout artifacts
}

function qs(id) {
  return document.getElementById(id);
}

function getVenueId() {
  return new URLSearchParams(window.location.search).get("venue_id");
}

document.addEventListener("DOMContentLoaded", () => {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get("venue_id");

  if (!venueId) return;

  const link = document.getElementById("createGigsLink");
  if (!link) return;

  link.href = `/app/venue-create-gigs.html?venue_id=${venueId}`;
});

// Function to handle autosave for form fields
function bindAutosave(el, field, venueId, transform = v => v, headerEl = null, headerLabel = "") {
  if (!el) return;

  let debounceTimer = null;

  // Function to handle the save logic
  const save = async () => {
    try {
      // City validation - block save if city is invalid, auto-fill state if valid
      if (field === 'city') {
        const val = el.value.trim();
        if (val) {
          const stateEl = document.getElementById('state');
          const stateVal = stateEl ? stateEl.value : '';
          try {
            let vr = await fetch('/api/validate-city?city=' + encodeURIComponent(val) + (stateVal ? '&state=' + encodeURIComponent(stateVal) : '') + '&_t=' + Date.now());
            let vd = await vr.json();
            if (!vd.valid && stateVal) {
              vr = await fetch('/api/validate-city?city=' + encodeURIComponent(val) + '&_t=' + Date.now());
              vd = await vr.json();
            }
            if (vd.valid) {
              if (typeof showCityError === 'function') showCityError(el, false);
              if (vd.state && stateEl && stateEl.value !== vd.state) {
                stateEl.value = vd.state;
                stateEl.dispatchEvent(new Event('change', { bubbles: true }));
              }
            } else {
              if (typeof showCityError === 'function') showCityError(el, true);
              return; // Don't save invalid city
            }
          } catch(e) {
            return;
          }
        }
      }
      
      // Strip commas from numeric fields before saving
      let valueToSave = el.value;
      if (field === 'default_pay' || field === 'default_pay_dollars'
          || field === 'venue_size') {
        valueToSave = valueToSave.replace(/,/g, '');
      }
      
      // Normalize URL fields — add https:// scheme if missing. ONLY
      // prepend `www.` when the host is a bare apex domain
      // (`spotify.com` → `www.spotify.com`); leave subdomains alone
      // (`open.spotify.com`, `maps.google.com`, `music.apple.com` etc.).
      // Prepending `www.` in front of an existing subdomain breaks the
      // URL. Jul 25 2026 bug fix — mirrors artist.edit.js.
      const urlFields = ['website_url','facebook_url','instagram_url','twitter_url','youtube_url','tiktok_url','yelp_url','google_maps_url'];
      if (urlFields.includes(field) && valueToSave.trim()) {
        let url = valueToSave.trim();
        if (!/^https?:\/\//i.test(url)) {
          url = 'https://' + url;
        }
        try {
          const u = new URL(url);
          const dotCount = (u.hostname.match(/\./g) || []).length;
          if (dotCount === 1 && !u.hostname.startsWith('www.')) {
            u.hostname = 'www.' + u.hostname;
            url = u.toString();
          }
        } catch (_) { /* malformed — leave user's value alone */ }
        valueToSave = url;
        el.value = url;
      }
      
      const response = await fetch(`/api/venues/${venueId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ [field]: transform(valueToSave) })
      });

      if (!response.ok) {
        throw new Error(`Failed to save: ${response.statusText}`);
      }

      // Jul 2026: after a venue_name save, the backend may have auto-
      // migrated the vanity slug (see maybe_update_slug_on_rename in
      // vanity.py). Re-fetch the URL section so "gigsfill.com/<slug>"
      // updates in place without a page reload.
      if (field === 'venue_name' && typeof window.reloadVanityUrl === 'function') {
        window.reloadVanityUrl('venue', parseInt(venueId, 10));
      }
    } catch (error) {
      console.error("Error saving field:", field, error);
    }
  };

  // Handle Enter keypress for input fields (blur on Enter)
  el.addEventListener("keydown", e => {
    if (
      e.key === "Enter" &&
      el.tagName !== "TEXTAREA" &&
      el.id !== "videoUrl"
    ) {
    
      e.preventDefault();
      el.blur();
    }
  });
  

  // Handle input event for autosave (debounced for better performance)
  el.addEventListener("input", () => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(save, 500);
  });

  // Trigger save on blur or when content is changed
  el.addEventListener("blur", () => {
    clearTimeout(debounceTimer);
    save();
  });
  
  el.addEventListener("change", () => {
    clearTimeout(debounceTimer);
    save();
  });
  
}

// -----------------------------
// TOGGLES
// -----------------------------
function applyToggles() {
  const venueId = getVenueId();

  const hasStage = qs("has_stage")?.value === "true";
  const hasSound = qs("has_sound_equipment")?.value === "true";
  const hasSoundEngineer = qs("has_sound_engineer")?.value === "true";
  const hasLighting = qs("has_lighting")?.value === "true";

  const arrivalTimeType = qs("arrival_time_type")?.value;
  const isArrivalLimited = arrivalTimeType === "no_earlier_than";

  // STAGE - show/hide stage details section
  qs("stage-details")?.classList.toggle("hidden", !hasStage);

  // SOUND EQUIPMENT - show/hide textarea
  qs("sound_equipment_description")?.classList.toggle("hidden", !hasSound);

  // SOUND ENGINEER GROUP - show/hide entire section when sound equipment is Yes
  qs("sound-engineer-group")?.classList.toggle("hidden", !hasSound);

  // SOUND ENGINEER DETAILS - show/hide textarea when sound engineer is Yes
  qs("sound_engineer_details")?.classList.toggle("hidden", !hasSoundEngineer);

  // LIGHTING - show/hide textarea
  qs("lighting_description")?.classList.toggle("hidden", !hasLighting);

  // ARRIVAL - show/hide time dropdowns AND wrapper div
  document.getElementById("arrivalInline")?.classList.toggle("hidden", !isArrivalLimited);
  qs("arrival_no_earlier_than_hour")?.classList.toggle("hidden", !isArrivalLimited);
  qs("arrival_no_earlier_than_period")?.classList.toggle("hidden", !isArrivalLimited);
  qs("load_in_out_details")?.classList.toggle("hidden", !isArrivalLimited);
}

// -----------------------------
// CLEAR FIELDS WHEN NO IS SELECTED
// -----------------------------
async function clearStageFields(venueId) {
  const setupDesc = qs("setup_location_description");
  const stageWidth = qs("stage_width_ft");
  const stageDepth = qs("stage_depth_ft");
  if (setupDesc) setupDesc.value = "";
  if (stageWidth) stageWidth.value = "";
  if (stageDepth) stageDepth.value = "";
  
  await fetch(`/api/venues/${venueId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({
      has_stage: false,
      setup_location_description: null,
      stage_width_ft: null,
      stage_depth_ft: null
    })
  });
}

async function clearSoundEquipmentFields(venueId) {
  const soundDesc = qs("sound_equipment_description");
  const seToggle = qs("has_sound_engineer");
  const seDesc = qs("sound_engineer_details");
  
  if (soundDesc) soundDesc.value = "";
  if (seToggle) seToggle.value = "false";
  if (seDesc) seDesc.value = "";
  
  await fetch(`/api/venues/${venueId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({
      has_sound_equipment: false,
      sound_equipment_description: null,
      has_sound_engineer: false,
      sound_engineer_details: null
    })
  });
}

async function clearSoundEngineerFields(venueId) {
  const seDesc = qs("sound_engineer_details");
  if (seDesc) seDesc.value = "";
  
  await fetch(`/api/venues/${venueId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({
      has_sound_engineer: false,
      sound_engineer_details: null
    })
  });
}

async function clearLightingFields(venueId) {
  const lightDesc = qs("lighting_description");
  if (lightDesc) lightDesc.value = "";
  
  await fetch(`/api/venues/${venueId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({
      has_lighting: false,
      lighting_description: null
    })
  });
}

async function clearArrivalFields(venueId) {
  const hourEl = qs("arrival_no_earlier_than_hour");
  const periodEl = qs("arrival_no_earlier_than_period");
  const detailsEl = qs("load_in_out_details");
  
  if (hourEl) hourEl.value = "";
  if (periodEl) periodEl.value = "PM";
  if (detailsEl) detailsEl.value = "";
  
  await fetch(`/api/venues/${venueId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify({
      arrival_time_type: "flexible",
      arrival_no_earlier_than_hour: null,
      arrival_no_earlier_than_period: null,
      load_in_out_details: null
    })
  });
}

// Set arrival time defaults when "No Earlier Than" is selected
function setArrivalDefaults() {
  const hourEl = qs("arrival_no_earlier_than_hour");
  const periodEl = qs("arrival_no_earlier_than_period");
  
  if (hourEl && !hourEl.value) hourEl.value = "12";
  if (periodEl && !periodEl.value) periodEl.value = "PM";
}

// -----------------------------
// LOAD VENUE
// -----------------------------
async function loadVenue() {
  const venueId = getVenueId();
  if (!venueId) return;

  const res = await fetch(`/api/venues/${venueId}`, { credentials: "include" });
  if (!res.ok) return;

  const venueData = await res.json();

  // Hand the saved background settings to the shared picker once the
  // entity has loaded. It owns all of this now — the edit pages only
  // supply the values and the endpoints.
  if (window.gfCoverPicker) window.gfCoverPicker.setState(venueData);


  const fields = [
    { id: "venue_name", field: "venue_name" },
    { id: "description", field: "description" },
    { id: "address_line_1", field: "address_line_1" },
    { id: "address_line_2", field: "address_line_2" },
    { id: "city", field: "city" },
    { id: "state", field: "state" },
    { id: "postal_code", field: "postal_code" },
    { id: "venue_size", field: "venue_size" },
    { id: "stage_width_ft", field: "stage_width_ft" },
    { id: "stage_depth_ft", field: "stage_depth_ft" },
    { id: "setup_location_description", field: "setup_location_description" },
    { id: "sound_equipment_description", field: "sound_equipment_description" },
    { id: "sound_engineer_details", field: "sound_engineer_details" },
    { id: "lighting_description", field: "lighting_description" },
    { id: "arrival_no_earlier_than_hour", field: "arrival_no_earlier_than_hour" },
    { id: "arrival_no_earlier_than_period", field: "arrival_no_earlier_than_period" },
    { id: "load_in_out_details", field: "load_in_out_details" },
    // Default Pay is ONE box now and is populated below, out of the two
    // columns it still lives in. Not in this list because the list maps
    // one input to one column, which is exactly what it stopped being.

    { id: "bar_tab_details", field: "bar_tab_details" },
    { id: "food_tab_details", field: "food_tab_details" },
    { id: "notes_to_artists", field: "notes_to_artists" },
    { id: "website_url", field: "website_url" },
    { id: "facebook_url", field: "facebook_url" },
    { id: "instagram_url", field: "instagram_url" },
    { id: "twitter_url", field: "twitter_url" },
    { id: "youtube_url", field: "youtube_url" },
    { id: "tiktok_url", field: "tiktok_url" },
    { id: "yelp_url", field: "yelp_url" },
    { id: "google_maps_url", field: "google_maps_url" },
  ];

  fields.forEach(({ id, field }) => {
    const el = document.getElementById(id);
    if (!el) return;
  
    let value = venueData[field];
  
    // Format venue_size with commas on load
    if (field === "venue_size" && value != null && value !== "") {
      value = parseInt(value, 10).toLocaleString('en-US');
    }
  
    el.value = value ?? "";
  });

  /* Default Pay: one box, and BLANK IS A REAL ANSWER (2026-11-20).

     The owner: *"can Default Pay be set to TBD? I feel like if any pay
     field is blank, it should be set to TBD. Default Pay should also."*
     and *"should we do the same with Default Pay, combine the dollar and
     cents?"*

     It was the only split pay field left -- the nine Pay by Lineup cells
     and the slot pay pill on the calendar are each a single input -- and
     the split also made "blank" un-expressible: dollars empty with cents
     "00" is not blank. The two columns stay (dropping one means rebuilding
     the table on SQLite); the server owns the split, via
     `venues.split_default_pay`, so the PUT and both creation paths cannot
     disagree about the cents again.

     NULL dollars means TBD and the box is left empty so its placeholder
     shows. A stored ZERO is a figure and renders "0.00". */
  (function initDefaultPay() {
    const el = document.getElementById("default_pay_amount");
    if (!el) return;
    const d = venueData.default_pay_dollars;
    const c = venueData.default_pay_cents;
    if (d === null || d === undefined || d === "") {
      el.value = "";
    } else {
      const cents = String(c == null ? 0 : c).padStart(2, "0").slice(0, 2);
      el.value = Number(d).toLocaleString("en-US") + "." + cents;
    }
    if (window.gfBindMoneyInput) window.gfBindMoneyInput(el);
    // `default_pay` is the single key the server splits. Sending the two
    // columns from here would put the arithmetic back in the client.
    bindAutosave(el, "default_pay", venueId);
  })();
  

  // Set the toggle values
  document.getElementById("has_stage").value = venueData.has_stage ? "true" : "false";
  document.getElementById("has_sound_equipment").value = venueData.has_sound_equipment ? "true" : "false";
  
  const hasSoundEngineerEl = document.getElementById("has_sound_engineer");
  if (hasSoundEngineerEl) {
    hasSoundEngineerEl.value = venueData.has_sound_engineer ? "true" : "false";
  }

  document.getElementById("has_lighting").value = venueData.has_lighting ? "true" : "false";
  document.getElementById("arrival_time_type").value = venueData.arrival_time_type || "flexible";
  /* ── Notes to Artists: the ready-made default, and Show/Hide ─────────
     2026-11-16. The owner wanted a venue to be able to just use the
     example rather than compose a policy from a blank box, and wanted it
     live without a second step. So a venue that has NEVER set a note gets
     the default written for them, here, and saved.

     "Never set" is `null`, and that distinction is the whole safety of
     this: a venue that cleared the box stores `''`, which is not null, so
     their deletion is not undone on the next page load. Getting that
     backwards would reinstate a policy every time they opened the page.

     Show/Hide is what makes offering a default defensible at all -- a
     venue who reads it and finds it too blunt switches it off in one
     click instead of having to clear the box and lose the wording. */
  // The wording comes from the server (utils.DEFAULT_NOTES_TO_ARTISTS, sent
  // as `notes_to_artists_default`), so signup, POST /api/venues and this
  // prefill cannot drift. The fallback is only for an older API response.
  const NOTES_DEFAULT = venueData.notes_to_artists_default || "";

  const _notesBox   = document.getElementById("notes_to_artists");
  const _notesBtn   = document.getElementById("notesVisibleBtn");
  const _notesState = document.getElementById("notesVisibleState");

  async function _saveNotes(body) {
    try {
      const res = await fetch(`/api/venues/${venueId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify(body)
      });
      if (!res.ok) {
        let detail = "";
        try { const j = await res.json(); detail = j?.detail || ""; } catch (_) {}
        console.warn("[venue.edit notes_to_artists]", detail || `HTTP ${res.status}`);
        if (window.showErrorModal) {
          window.showErrorModal("Save failed",
            detail || `Couldn't save (HTTP ${res.status}).`);
        }
        return false;
      }
      return true;
    } catch (_) {
      if (window.showErrorModal) {
        window.showErrorModal("Save failed", "Couldn't reach the server. Try again.");
      }
      return false;
    }
  }

  if (_notesBox && _notesBtn && _notesState) {
    // NULL and absent both mean "never set". Empty string means cleared on
    // purpose and is left alone.
    if (NOTES_DEFAULT &&
        (venueData.notes_to_artists === null ||
         venueData.notes_to_artists === undefined)) {
      _notesBox.value = NOTES_DEFAULT;
      _saveNotes({ notes_to_artists: NOTES_DEFAULT });
    }

    // NULL reads as visible, so a note written before this column existed
    // does not disappear the moment the column arrives.
    let _notesVisible = venueData.notes_to_artists_visible === undefined ||
                        venueData.notes_to_artists_visible === null
      ? true
      : !!Number(venueData.notes_to_artists_visible);

    function _paintNotesVisibility() {
      _notesBtn.textContent = _notesVisible ? "Show" : "Hide";
      _notesState.textContent = _notesVisible
        ? "Visible to artists" : "Hidden from artists";
      _notesBox.classList.toggle("notes-blacked-out", !_notesVisible);
      _notesBox.readOnly = !_notesVisible;
    }
    _paintNotesVisibility();

    _notesBtn.addEventListener("click", async () => {
      _notesVisible = !_notesVisible;
      _paintNotesVisibility();
      const ok = await _saveNotes(
        { notes_to_artists_visible: _notesVisible ? 1 : 0 });
      if (!ok) {
        // The switch did not reach the server, so the button must not sit
        // there claiming it did.
        _notesVisible = !_notesVisible;
        _paintNotesVisibility();
      }
    });
  }

  // 2026-09-14: opt-in flag for displaying the website link on the
  // public profile hero. Off by default.
  const _websitePublicCb = document.getElementById("website_public");
  if (_websitePublicCb) {
    _websitePublicCb.checked = !!Number(venueData.website_public);
    // Autosave on toggle — bindAutosave is text-input shaped, so a
    // small dedicated handler PUTs {website_public: 0 or 1}.
    _websitePublicCb.addEventListener("change", async () => {
      try {
        const res = await fetch(`/api/venues/${venueId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ website_public: _websitePublicCb.checked ? 1 : 0 })
        });
        if (!res.ok) {
          let detail = "";
          try { const j = await res.json(); detail = j?.detail || ""; } catch (_) {}
          console.warn("[venue.edit website_public]", detail || `HTTP ${res.status}`);
          if (window.showErrorModal) window.showErrorModal("Save failed", detail || `Couldn't save (HTTP ${res.status}).`);
        }
      } catch (_) {
        if (window.showErrorModal) window.showErrorModal("Save failed", "Couldn't reach the server. Try again.");
      }
    });
  }

  // Apply toggle visibility
  applyToggles();

  // FLYER SETTINGS
  const autoFlyersEl = document.getElementById('auto_flyers');
  const flyerTplRow = document.getElementById('flyerTemplateRow');
  const flyerTplSel = document.getElementById('default_flyer_template_id');
  if (autoFlyersEl) {
    autoFlyersEl.checked = !!venueData.auto_flyers;
    if (flyerTplRow) flyerTplRow.style.display = venueData.auto_flyers ? '' : 'none';
  }
  // Load templates into dropdown
  if (flyerTplSel) {
    try {
      const tr = await fetch(`/api/venues/${venueId}/flyer-templates`, { credentials: 'include' });
      if (tr.ok) {
        const tpls = await tr.json();
        tpls.forEach(t => {
          const opt = document.createElement('option');
          opt.value = t.id; opt.textContent = t.name;
          flyerTplSel.appendChild(opt);
        });
      }
    } catch(e) {}
    if (venueData.default_flyer_template_id) flyerTplSel.value = String(venueData.default_flyer_template_id);
  }

  // SOCIAL ORDER — reorder social rows in DOM to match the saved
  // `social_order` (comma-separated brand keys). Missing brands keep their
  // natural position relative to each other at the end. Then wire drag-to-
  // reorder so changes persist via PUT /api/venues/{id} { social_order }.
  if (venueData.social_order) {
    const grid = document.getElementById('socialGrid');
    if (grid) {
      const want = venueData.social_order.split(',').map(s => s.trim()).filter(Boolean);
      const rows = Array.from(grid.querySelectorAll('.social-row'));
      const byBrand = Object.fromEntries(rows.map(r => [r.dataset.brand, r]));
      want.forEach(b => { if (byBrand[b]) grid.appendChild(byBrand[b]); });
      rows.forEach(r => { if (!want.includes(r.dataset.brand)) grid.appendChild(r); });
    }
  }
  setupVenueSocialReorder(venueId);

  // ARTIST FREQUENCY (LOAD)
  const freqMode = document.getElementById("artistFrequencyMode");
  const freqWrap = document.getElementById("artistFrequencyLimit");
  const freqDays = document.getElementById("artistFrequencyDays");
  const freqDaysLabel = document.getElementById("artistFrequencyDaysLabel");

  if (freqMode && freqDays) {
    const days = venueData.artist_frequency_days;
    const mode = venueData.artist_frequency_mode;

    // Check mode field first, then fall back to days-based logic
    if (mode === "limit") {
      freqMode.value = "limit";
      freqDays.value = (days && days > 0) ? days : ""; // Show placeholder if 0 or null
      freqWrap?.classList.remove("hidden");
      freqDays.classList.remove("hidden");
      freqDaysLabel?.classList.remove("hidden");
    } else if (days !== null && days !== undefined && days > 0) {
      freqMode.value = "limit";
      freqDays.value = days;
      freqWrap?.classList.remove("hidden");
      freqDays.classList.remove("hidden");
      freqDaysLabel?.classList.remove("hidden");
    } else {
      freqMode.value = "none";
      freqDays.value = "";
      freqWrap?.classList.add("hidden");
      freqDays.classList.add("hidden");
      freqDaysLabel?.classList.add("hidden");
    }
  }
}

// -----------------------------
// BIND AUTOSAVE FOR EACH FIELD
// -----------------------------
async function bindAllFields(venueId) {
  const normalFields = [
    "venue_name",
    "description",
    "address_line_1",
    "address_line_2",
    "city",
    "state",
    "postal_code",
    "venue_size",
    "stage_width_ft",
    "stage_depth_ft",
    "setup_location_description",
    "sound_equipment_description",
    "sound_engineer_details",
    "lighting_description",
    "arrival_no_earlier_than_hour",
    "arrival_no_earlier_than_period",
    "load_in_out_details",
    "default_pay_dollars",
    "default_pay_cents",
    "bar_tab_details",
    "food_tab_details",
    "notes_to_artists",
    "website_url",
    "facebook_url",
    "instagram_url",
    "twitter_url",
    "youtube_url",
    "tiktok_url",
    "yelp_url",
    "google_maps_url"
  ];

  normalFields.forEach(id =>
    bindAutosave(qs(id), id, venueId)
  );

  // BOOLEAN FIELDS
  bindAutosave(qs("artistFrequencyMode"), "artist_frequency_mode", venueId);
  // artistFrequencyDays has custom validation - handled separately below
  bindAutosave(qs("default_pay_cents"), "default_pay_cents", venueId, v => String(v || "0").replace(/\D/g, "").padStart(2, "0"));
  
  const cents = qs("default_pay_cents");
  if (cents) {
    cents.addEventListener("blur", () => {
      cents.value = String(cents.value || "0")
        .replace(/\D/g, "")
        .padStart(2, "0");
    });
  }

  // ARTIST FREQUENCY MODE HANDLING WITH VALIDATION
  const freqMode = document.getElementById("artistFrequencyMode");
  const freqWrap = document.getElementById("artistFrequencyLimit");
  const freqDays = document.getElementById("artistFrequencyDays");

  // Helper to show simple alert modal
  function showFrequencyAlert(message) {
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";
    overlay.innerHTML = `
      <div class="modal-content" style="max-width: 400px; text-align: center;">
        <p style="margin-bottom: 20px; line-height: 1.6;">${message}</p>
        <button class="btn primary" style="min-width: 100px;">OK</button>
      </div>
    `;
    document.body.appendChild(overlay);
    overlay.querySelector("button").addEventListener("click", () => {
      overlay.remove();
      if (freqMode.value === "limit") {
        freqDays.focus();
      }
    });
  }

  if (freqMode && freqDays) {
    // Validate and save frequency days
    async function saveFrequencyDays() {
      const venueId = getVenueId();
      if (!venueId) return false;

      const val = freqDays.value.trim();
      if (!val) return false; // Empty - will be caught by blur handler

      const num = parseInt(val, 10);
      if (isNaN(num) || num < 1 || num > 365) {
        showFrequencyAlert("Please enter a number between 1-365.");
        freqDays.value = "";
        return false;
      }

      await fetch(`/api/venues/${venueId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ artist_frequency_days: num })
      });
      return true;
    }

    // Save on input change (with validation)
    freqDays.addEventListener("change", saveFrequencyDays);

    // Enter key saves and blurs
    freqDays.addEventListener("keypress", async (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        const success = await saveFrequencyDays();
        if (success) {
          freqDays.blur();
        }
      }
    });

    // Blur handler - check if they left without valid input
    freqDays.addEventListener("blur", () => {
      if (freqMode.value !== "limit") return;
      
      const val = freqDays.value.trim();
      if (!val) {
        setTimeout(() => {
          showFrequencyAlert("You chose to limit how often an Artist can perform at your venue. Please enter how many days between performances (1-365).");
        }, 100);
        return;
      }

      const num = parseInt(val, 10);
      if (isNaN(num) || num < 1 || num > 365) {
        showFrequencyAlert("Please enter a number between 1-365.");
        freqDays.value = "";
      }
    });

    // Mode change handler
    freqMode.addEventListener("change", async () => {
      const venueId = getVenueId();
      if (!venueId) return;
      
      const freqDaysLabel = document.getElementById("artistFrequencyDaysLabel");

      if (freqMode.value === "none") {
        freqDays.value = "";
        freqWrap?.classList.add("hidden");
        freqDays.classList.add("hidden");
        freqDaysLabel?.classList.add("hidden");
        
        await fetch(`/api/venues/${venueId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({
            artist_frequency_days: 0,
            artist_frequency_mode: "none"
          })
        });
      } else {
        // Switching to Limit - clear field to show placeholder
        freqDays.value = "";
        freqWrap?.classList.remove("hidden");
        freqDays.classList.remove("hidden");
        freqDaysLabel?.classList.remove("hidden");
        
        await fetch(`/api/venues/${venueId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({
            artist_frequency_mode: "limit"
          })
        });

        setTimeout(() => freqDays.focus(), 0);
      }
    });
  }
}

// -----------------------------
// MEDIA HELPERS
// -----------------------------
// Sync return: best-effort immediate thumbnail. YouTube resolves from
// the URL directly. For Vimeo / TikTok / Instagram / Facebook, return
// the placeholder first and let _refreshMissingVideoThumbs() below
// swap it for the real thumbnail via public oEmbed once the media
// list finishes rendering. Cached to avoid re-hitting APIs per render.
const _venueThumbCache = new Map();
function getVideoThumbnail(url) {
  if (!url) return "/app/static/img/video-placeholder.svg";
  const yt = url.match(/(?:youtube\.com.*v=|youtu\.be\/|youtube\.com\/shorts\/)([^&?/]+)/);
  if (yt) return `https://img.youtube.com/vi/${yt[1]}/hqdefault.jpg`;
  if (_venueThumbCache.has(url)) return _venueThumbCache.get(url);
  return "/app/static/img/video-placeholder.svg";
}

async function _refreshMissingVideoThumbs() {
  const imgs = document.querySelectorAll('#videos .media-card img[src*="video-placeholder"]');
  const seen = new Set();
  for (const img of imgs) {
    const card = img.closest('.media-card');
    if (!card) continue;
    const editBtn = card.querySelector('.edit-url-btn');
    const url = editBtn ? editBtn.dataset.currentUrl : '';
    if (!url || seen.has(url)) continue;
    seen.add(url);
    _fetchOEmbedThumb(url).then(thumbUrl => {
      if (!thumbUrl) return;
      _venueThumbCache.set(url, thumbUrl);
      document.querySelectorAll('#videos .media-card').forEach(c => {
        const b = c.querySelector('.edit-url-btn');
        if (b && b.dataset.currentUrl === url) {
          const i = c.querySelector('img'); if (i) i.src = thumbUrl;
        }
      });
    }).catch(() => {});
  }
}
async function _fetchOEmbedThumb(url) {
  try {
    if (/vimeo\.com\/(?:video\/)?\d+/.test(url)) {
      const r = await fetch('https://vimeo.com/api/oembed.json?url=' + encodeURIComponent(url));
      if (r.ok) { const j = await r.json(); return j.thumbnail_url || null; }
    }
    if (/tiktok\.com\/@[^/]+\/video\/\d+/.test(url)) {
      const r = await fetch('https://www.tiktok.com/oembed?url=' + encodeURIComponent(url));
      if (r.ok) { const j = await r.json(); return j.thumbnail_url || null; }
    }
  } catch (_) {}
  return null;
}

async function saveVideo() {
  const venueId = getVenueId();
  if (!venueId) return;

  const input = qs("videoUrl");
  if (!input) return;

  const url = input.value.trim();
  if (!url) return;

  const fd = new FormData();
  fd.append("video_url", url);

  const res = await fetch(`/api/venues/${venueId}/media/video`, {
    method: "POST",
    credentials: "include",
    body: fd
  });

  if (!res.ok) {
    // Audit fix (May 2026 part 6): surface backend {detail}.
    let _detail = `HTTP ${res.status}`;
    try { const _j = await res.json(); if (_j && _j.detail) _detail = _j.detail; } catch(_) {}
    console.error("Failed to save video:", _detail);
    if (typeof window.showErrorModal === 'function') {
      window.showErrorModal('Could not add video', _detail);
    }
    return;
  }

  input.value = "";
  loadVenueMedia(venueId);
}

// -----------------------------
// MEDIA INIT
// -----------------------------
function initVenueMedia(venueId) {
  qs("profilePic").onclick = () => qs("profilePicInput").click();

  qs("profilePicInput").onchange = async e => {
    const raw = e.target.files[0];
    if (!raw) return;
    const resized = await resizeImageForProfile(raw, 1400, 280); // 2× for retina
    const fd = new FormData();
    fd.append("file", resized, raw.name.replace(/\.[^.]+$/, gfUploadExt(resized, raw.name)));

    await fetch(`/api/venues/${venueId}/media/profile`, {
      method: "POST",
      credentials: "include",
      body: fd
    });

    loadVenueMedia(venueId);
  };

  qs("addPicBtn").onclick = () => qs("picInput").click();
  qs("picInput").onchange = async e => {
    const raw = e.target.files[0];
    if (!raw) return;
    const resized = await resizeImageForProfile(raw, 1200, 900);
    const fd = new FormData();
    fd.append("file", resized, raw.name.replace(/\.[^.]+$/, gfUploadExt(resized, raw.name)));

    await fetch(`/api/venues/${venueId}/media/picture`, {
      method: "POST",
      credentials: "include",
      body: fd
    });

    loadVenueMedia(venueId);
  };

  qs("videoUrl").addEventListener("keydown", e => {
    if (e.key === "Enter") {
      e.preventDefault();
      saveVideo();
    }
  });  

  qs("addVideoBtn").onclick = saveVideo;
}

// -----------------------------
// LOAD MEDIA
// -----------------------------
async function loadVenueMedia(venueId) {
  const res = await fetch(`/api/venues/${venueId}/media`, { credentials: "include" });
  if (!res.ok) return;

  const items = await res.json();

  qs("pictures").innerHTML = "";
  qs("videos").innerHTML = "";

  items.forEach(m => {
    if (m.media_type === "profile") {
      qs("profilePic").src = m.file_path;
    }

    if (m.media_type === "picture") {
      const caption = m.caption || "";
      qs("pictures").innerHTML += `
        <div class="media-card" data-id="${m.id}" draggable="true" data-kind="picture">
          <img src="${m.file_path}">
          <div class="media-overlay center-overlay">
            <span class="drag-handle" draggable="true">☰</span>
            <input
              class="media-title"
              draggable="false"
              value="${m.title || ""}"
              data-id="${m.id}"
            />
            <textarea
              class="picture-caption"
              draggable="false"
              placeholder="Add a caption (e.g. backstage, Aug 14)…"
              maxlength="500"
              rows="2"
              data-id="${m.id}"
            >${escapeHtml(caption)}</textarea>
            <button class="delete-btn" data-id="${m.id}">Delete</button>
          </div>
        </div>
      `;
    }

    if (m.media_type === "video") {
      const caption = m.caption || "";
      const videoUrl = m.video_url || "";
      // ✏️ Edit URL button — same pattern as artist.edit.js. Sits next
      // to Delete so the two "manage" actions are grouped. Added 2026-07-25.
      const editUrlBtn = `<button class="edit-url-btn" data-id="${m.id}" data-current-url="${escapeHtml(videoUrl)}" title="Edit the video URL" style="background:transparent;border:1px solid rgba(148,163,184,0.3);color:#94a3b8;font-size:0.75rem;cursor:pointer;padding:3px 10px;border-radius:4px;line-height:1;margin-right:6px;" onmouseover="this.style.color='#7dd3fc';this.style.borderColor='rgba(6,182,212,0.5)';" onmouseout="this.style.color='#94a3b8';this.style.borderColor='rgba(148,163,184,0.3)';">✏️ Edit URL</button>`;
      qs("videos").innerHTML += `
        <div class="media-card" data-id="${m.id}" draggable="true" data-kind="video">
          <img src="${getVideoThumbnail(m.video_url)}">
          <div class="media-overlay center-overlay">
            <span class="drag-handle" draggable="true">☰</span>
            <input
              class="media-title"
              draggable="false"
              value="${m.title || ""}"
              data-id="${m.id}"
            />
            <textarea
              class="video-caption"
              draggable="false"
              placeholder="Add a caption (e.g. Live at the Roxy · Aug 14)…"
              maxlength="500"
              rows="2"
              data-id="${m.id}"
            >${escapeHtml(caption)}</textarea>
            <div style="display:flex;gap:6px;align-items:center;justify-content:center;flex-wrap:wrap;">
              ${editUrlBtn}
              <button class="delete-btn" data-id="${m.id}">Delete</button>
            </div>
          </div>
        </div>
      `;
    }
  });


  initMediaDragAndDrop("pictures");
  initMediaDragAndDrop("videos");
  // Fire async oEmbed lookups for videos that returned the placeholder
  // synchronously (Vimeo, TikTok). Swaps in real thumbnails when
  // resolved. Added 2026-07-25.
  _refreshMissingVideoThumbs();

  // Keep the Set Background Image picker in step. Without this the tiles in
  // that dialog are whatever was fetched at page load, so a photo uploaded a
  // moment ago is missing from it until the page is reloaded by hand —
  // reported 2026-10-14. Hooked here rather than at each upload site so a
  // delete, a caption edit and any future mutation are covered too.
  if (window.gfCoverPicker) window.gfCoverPicker.reload();
}

// -----------------------------
// DRAG & DROP
// -----------------------------
function initMediaDragAndDrop(containerId) {
  const container = qs(containerId);
  if (!container) return;
  
  // 2026-07-26: broadened to match ANY input/textarea inside a media
  // card (was: .media-title only). Card is draggable="true" so a raw
  // click on the caption textarea would start a drag instead of
  // positioning the cursor. Disabling drag on mousedown lets the
  // click focus + place caret normally; blur handler below restores
  // drag when the user tabs out.
  container.addEventListener("mousedown", e => {
    if (!(e.target instanceof HTMLElement)) return;
    const editable = e.target.closest("input, textarea");
    if (!editable) return;
    const card = editable.closest(".media-card");
    if (!card) return;
    card.setAttribute("draggable", "false");
  });
  if (!container) return;

  let dragged = null;
  let didMove = false;

  container.addEventListener("dragstart", e => {
    if (e.target.classList.contains("media-title")) {
      e.preventDefault();
      return;
    }

    dragged = e.target.closest(".media-card");
    if (!dragged) return;

    dragged.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
  });

  container.addEventListener("dragover", e => {
    e.preventDefault();
    if (!dragged) return;

    const card = e.target.closest(".media-card");
    if (!card || card === dragged) return;

    const rect = card.getBoundingClientRect();
    const after = e.clientY > rect.top + rect.height / 2;
    container.insertBefore(dragged, after ? card.nextSibling : card);
    didMove = true;
  });

  container.addEventListener("dragend", async () => {
    if (!dragged) return;
    dragged.classList.remove("dragging");

    if (didMove) {
      const cards = [...container.querySelectorAll(".media-card")];
      for (let i = 0; i < cards.length; i++) {
        await fetch(`/api/venues/media/${cards[i].dataset.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ display_order: i })
        });
      }
    }

    dragged = null;
    didMove = false;
  });
}

// -----------------------------
// GLOBAL MEDIA EVENTS
// -----------------------------
document.addEventListener("dblclick", e => {
  const input = e.target.closest(".media-title");
  if (!input) return;

  input.focus();
  input.select();
});

document.addEventListener("dragstart", e => {
  if (e.target.classList.contains("media-title")) {
    e.preventDefault();
  }
});

// Helper — does this element get caption save treatment? Picture + video
// share the .video-caption / .picture-caption classes; both PUT to the same
// /api/venues/media/{id} endpoint with `caption` in the payload.
function _isVCaption(el) {
  return el && el.classList &&
         (el.classList.contains("video-caption") || el.classList.contains("picture-caption"));
}

document.addEventListener("keydown", e => {
  // Title input + caption textareas: Enter commits (blurs → save).
  // Captions are short labels, not paragraphs — preventDefault stops newlines.
  if (!e.target.classList) return;
  const isTitle = e.target.classList.contains("media-title");
  const isCaption = _isVCaption(e.target);
  if ((isTitle || isCaption) && e.key === "Enter") {
    e.preventDefault();
    e.target.blur();
  }
});

document.addEventListener("blur", async e => {
  if (e.target && e.target.closest) {
    const card = e.target.closest(".media-card");
    if (card) {
      card.setAttribute("draggable", "true");
    }
  }

  if (!e.target || !e.target.classList) return;
  const isTitle = e.target.classList.contains("media-title");
  const isCaption = _isVCaption(e.target);
  if (!isTitle && !isCaption) return;

  const value = e.target.value.trim();
  const payload = isTitle ? { title: value } : { caption: value };

  await fetch(`/api/venues/media/${e.target.dataset.id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    credentials: "include",
    body: JSON.stringify(payload)
  });
}, true);

// Edit-URL click handler — opens a modal to fix the video URL without
// deleting + re-adding the entry. Uses the same _openUrlEditModal
// helper defined below. Added 2026-07-25 (mirrors artist.edit.js).
document.addEventListener("click", async e => {
  if (!(e.target instanceof HTMLElement)) return;
  const btn = e.target.closest ? e.target.closest(".edit-url-btn") : null;
  if (!btn) return;
  const id = btn.dataset.id;
  const currentUrl = btn.dataset.currentUrl || "";
  const venueId = new URLSearchParams(window.location.search).get("venue_id");

  _openUrlEditModal("Video URL", currentUrl, async (newUrl) => {
    const trimmed = (newUrl || "").trim();
    if (!trimmed || trimmed === currentUrl) return;
    try {
      const res = await fetch(`/api/venues/media/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ video_url: trimmed })
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        if (window.showErrorModal) window.showErrorModal("Save failed", d.detail || `HTTP ${res.status}`);
        return;
      }
      if (venueId && typeof loadMedia === "function") loadMedia(venueId);
    } catch (_) {
      if (window.showErrorModal) window.showErrorModal("Network error", "Could not reach the server.");
    }
  });
});

// Same edit-URL modal helper as artist.edit.js. Inline here (rather than
// a shared file) to keep venue-edit self-contained.
function _openUrlEditModal(labelText, initialValue, onSave) {
  const existing = document.getElementById("_urlEditOverlay");
  if (existing) existing.remove();
  const overlay = document.createElement("div");
  overlay.id = "_urlEditOverlay";
  overlay.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,0.75);z-index:10010;display:flex;align-items:center;justify-content:center;padding:16px;";
  overlay.innerHTML = `
    <div style="background:var(--card,#151b28);border:1px solid var(--border);border-radius:12px;padding:24px 28px;max-width:520px;width:100%;box-shadow:0 24px 64px rgba(0,0,0,0.6);">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;gap:12px;">
        <h3 style="margin:0;font-size:1.05rem;font-weight:700;color:var(--text);">Edit ${escapeHtml(labelText)}</h3>
        <button id="_urlEditCloseX" style="background:transparent;border:1px solid rgba(239,68,68,0.35);color:#ef4444;font-size:1.5rem;line-height:1;cursor:pointer;padding:0;width:32px;height:32px;border-radius:6px;">&times;</button>
      </div>
      <label style="display:block;font-size:0.75rem;color:var(--text-gray);text-transform:uppercase;letter-spacing:0.06em;font-weight:600;margin-bottom:6px;">${escapeHtml(labelText)}</label>
      <input id="_urlEditInput" type="text" value="${escapeHtml(initialValue || "")}" placeholder="https://…"
             style="width:100%;padding:10px 12px;background:rgba(255,255,255,0.04);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:0.9rem;box-sizing:border-box;">
      <p style="margin:8px 0 0;font-size:0.75rem;color:var(--text-muted);font-style:italic;">Press Enter to save.</p>
      <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:18px;">
        <button id="_urlEditCancel" style="padding:9px 18px;border-radius:6px;border:1px solid var(--border);background:transparent;color:var(--text-gray);font-size:0.82rem;font-weight:600;cursor:pointer;">Cancel</button>
        <button id="_urlEditSave" style="padding:9px 20px;border-radius:6px;border:none;background:linear-gradient(135deg,var(--purple,#8b5cf6),var(--cyan,#06b6d4));color:#fff;font-size:0.82rem;font-weight:600;cursor:pointer;">Save</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
  const input = document.getElementById("_urlEditInput");
  const close = () => { const el = document.getElementById("_urlEditOverlay"); if (el) el.remove(); };
  const submit = () => { const v = input ? input.value : ""; close(); onSave(v); };
  document.getElementById("_urlEditCloseX").onclick = close;
  document.getElementById("_urlEditCancel").onclick = close;
  document.getElementById("_urlEditSave").onclick   = submit;
  overlay.onclick = e => { if (e.target === overlay) e.stopPropagation(); };
  input.addEventListener("keydown", e => {
    if (e.key === "Enter") { e.preventDefault(); submit(); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
  });
  setTimeout(() => { input.focus(); input.select(); }, 30);
}

document.addEventListener("click", async e => {
  if (!e.target.classList.contains("delete-btn")) return;

  const btn = e.target;
  const card = btn.closest(".media-card");
  const id = btn.dataset.id;

  const doDelete = async () => {
    const res = await fetch(`/api/venues/media/${id}`, {
      method: "DELETE",
      credentials: "include"
    });
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      const msg = detail.detail || "Delete failed.";
      if (window.showErrorModal) window.showErrorModal("Delete failed", msg);
      else alert(msg);
      return;
    }
    if (card) card.remove();
  };

  if (window.showConfirm) {
    window.showConfirm(
      "Delete this media?",
      "This action can't be undone.",
      // Wrap async doDelete in sync fire-and-forget so gf-modals
      // auto-closes the confirm on first click — same fix as
      // artist.edit.js. Async handler otherwise returns a Promise
      // that signals "keep modal open" to gf-modals. Fixed 2026-07-25.
      function () { doDelete(); },
      null,
      { tone: 'warning', confirmLabel: 'Delete', cancelLabel: 'Cancel', confirmStyle: 'danger' }
    );
  } else if (confirm("Delete this media?")) {
    doDelete();
  }
});

// -----------------------------
// INIT
// -----------------------------
async function init() {
  const venueId = getVenueId();
  if (!venueId) return;

  await loadVenue();
  bindAllFields(venueId);
  initVenueMedia(venueId);
  loadVenueMedia(venueId);
  
  // STAGE toggle - clear fields when No
  const stageToggle = qs("has_stage");
  if (stageToggle) {
    stageToggle.addEventListener("change", async () => {
      const hasStage = stageToggle.value === "true";
      if (!hasStage) {
        await clearStageFields(venueId);
      } else {
        await fetch(`/api/venues/${venueId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ has_stage: true })
        });
      }
      applyToggles();
    });
  }
  
  // SOUND EQUIPMENT toggle - clear fields when No
  const soundEquipToggle = qs("has_sound_equipment");
  if (soundEquipToggle) {
    soundEquipToggle.addEventListener("change", async () => {
      const hasSound = soundEquipToggle.value === "true";
      if (!hasSound) {
        await clearSoundEquipmentFields(venueId);
      } else {
        await fetch(`/api/venues/${venueId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ has_sound_equipment: true })
        });
      }
      applyToggles();
    });
  }
  
  // SOUND ENGINEER toggle - clear fields when No
  const soundEngineerToggle = qs("has_sound_engineer");
  if (soundEngineerToggle) {
    soundEngineerToggle.addEventListener("change", async () => {
      const hasEngineer = soundEngineerToggle.value === "true";
      if (!hasEngineer) {
        await clearSoundEngineerFields(venueId);
      } else {
        await fetch(`/api/venues/${venueId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ has_sound_engineer: true })
        });
      }
      applyToggles();
    });
  }
  
  // LIGHTING toggle - clear fields when No
  const lightingToggle = qs("has_lighting");
  if (lightingToggle) {
    lightingToggle.addEventListener("change", async () => {
      const hasLighting = lightingToggle.value === "true";
      if (!hasLighting) {
        await clearLightingFields(venueId);
      } else {
        await fetch(`/api/venues/${venueId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({ has_lighting: true })
        });
      }
      applyToggles();
    });
  }
  
  // ARRIVAL TIME toggle - clear fields when Flexible, set defaults when No Earlier Than
  const arrivalToggle = qs("arrival_time_type");
  if (arrivalToggle) {
    arrivalToggle.addEventListener("change", async () => {
      const arrivalType = arrivalToggle.value;
      if (arrivalType === "flexible") {
        await clearArrivalFields(venueId);
      } else {
        // Set defaults to 12 PM
        setArrivalDefaults();
        await fetch(`/api/venues/${venueId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({
            arrival_time_type: "no_earlier_than",
            arrival_no_earlier_than_hour: "12",
            arrival_no_earlier_than_period: "PM"
          })
        });
      }
      applyToggles();
    });
  }

  // FLYER SETTINGS
  const autoFlyersToggle = document.getElementById('auto_flyers');
  const flyerTplRow = document.getElementById('flyerTemplateRow');
  if (autoFlyersToggle) {
    autoFlyersToggle.addEventListener('change', async () => {
      const val = autoFlyersToggle.checked;
      if (flyerTplRow) flyerTplRow.style.display = val ? '' : 'none';
      await fetch(`/api/venues/${venueId}`, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ auto_flyers: val ? 1 : 0 })
      });
    });
  }
  const flyerTplSel = document.getElementById('default_flyer_template_id');
  if (flyerTplSel) {
    flyerTplSel.addEventListener('change', async () => {
      await fetch(`/api/venues/${venueId}/settings/default-template`, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ template_id: flyerTplSel.value || null })
      });
    });
  }
}

document.addEventListener("DOMContentLoaded", init);


/* ── Per-lineup rate card (2026-11-15) ──────────────────────────────────
   A venue's standing fees, one cell per (act type, lineup). The problem it
   solves: one published figure was serving as both the offer and the
   filter, so a full band saw $200 on a gig open to every lineup and moved
   on, and the venue never learned it would have paid $400.

   These are DEFAULTS for new gigs and nothing more. A blank cell means "no
   separate default — use Default Pay"; it does not hide a lineup or an act
   type anywhere. What a gig accepts is set on the gig, and a venue that
   never books DJs simply never uses the DJ fee.

   This writes ONLY the rate card. New gigs snapshot these numbers at
   creation precisely so that raising a fee here can't silently re-price
   gigs artists are already looking at. */
(function () {
  "use strict";

  function fmt(cents) {
    if (cents === null || cents === undefined || cents === "") return "";
    return (Number(cents) / 100).toFixed(2).replace(/\.00$/, "");
  }

  function esc(v) {
    return String(v === null || v === undefined ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  // Markup mirrors .pay-fields above it ($ then input) so a fee here reads
  // the same as Default Pay; styling lives in the page's .rate-grid rules
  // rather than inline, to stay with the page if its palette changes.
  function cell(key, label, value) {
    // `placeholder="TBD"`, not an em dash (2026-11-20). The owner: *"if any
    // pay field is blank, it should be set to TBD."* A dash said "nothing
    // here" without saying what nothing MEANS; TBD is the same word every
    // other pay surface now uses for an unset figure, and a blank cell
    // still falls back to Default Pay (which may itself be TBD).
    return (
      '<label>' +
        '<span>' + esc(label) + '</span>' +
        '<span class="rate-input-row">' +
          '<span>$</span>' +
          '<input type="text" inputmode="decimal" data-rate-key="' + esc(key) + '"' +
          ' maxlength="12" value="' + esc(value) + '" placeholder="TBD" />' +
        '</span>' +
      '</label>'
    );
  }

  async function initRateCard() {
    // No checkbox (2026-11-20). It existed for twelve hours, to park
    // stored fees without using them, and then the owner asked *"why not
    // just always have this available"* -- which is right: a blank cell
    // already means "use Default Pay", so the switch was a second way to
    // say the same thing, and two ways to say one thing is what produced
    // the "$0 under Full Band" bug. The nine fields are always on screen;
    // to stop using a fee you clear it.
    const block = document.getElementById("rateCardBlock");
    if (!block) return;
    const venueId = (window.getVenueId ? window.getVenueId() : null) ||
      new URLSearchParams(location.search).get("venue_id");
    if (!venueId) return;

    const lineupWrap = document.getElementById("rateCardLineups");
    const singleWrap = document.getElementById("rateCardSingles");
    const status = document.getElementById("rateCardStatus");

    let card;
    try {
      card = await window.apiGetSafe(`/api/venues/${venueId}/rate-card`);
    } catch (err) {
      // Surface the backend's real message rather than hiding the section
      // with no explanation — a venue that can't price by lineup should be
      // told why.
      status.textContent = (err && err.message) || "Couldn't load your rate card.";
      return;
    }

    lineupWrap.innerHTML = (card.lineups || [])
      .map((l) => cell("live:" + l, l, fmt(card.live_band && card.live_band[l])))
      .join("");
    singleWrap.innerHTML = Object.keys(card.single || {})
      .map((at) => cell("single:" + at, at, fmt(card.single[at])))
      .join("");

    // Open the section when the venue already prices by lineup, so saved
    // numbers are never hidden behind a collapsed checkbox.
    // Nothing to reveal: the block is never collapsed now.

    // Offer to apply the card to gigs that are not using it yet.
    //
    // Saving the card applies it, so this is normally zero and the row
    // never appears. It is not zero for a card saved BEFORE gigs picked it
    // up automatically: Wolfe Canyon Taphouse had all nine fees stored and
    // not one of its sixteen gigs showing them, which read as the feature
    // being broken at that venue while it worked at another. A save that
    // failed leaves the same state. The count is the server's, from the
    // same function the button runs, so the number and the action cannot
    // disagree.
    const applyRow = document.getElementById("rateCardApplyRow");
    const applyText = document.getElementById("rateCardApplyText");
    const applyBtn = document.getElementById("rateCardApplyBtn");
    function showApplyOffer(n) {
      if (!applyRow) return;
      if (!n) { applyRow.classList.add("hidden"); return; }
      applyText.textContent = n === 1
        ? "1 open gig isn't using these fees yet."
        : n + " open gigs aren't using these fees yet.";
      applyRow.classList.remove("hidden");
    }
    showApplyOffer(card.unapplied_gigs);

    // Autosave, matching bindAutosave above: debounced input + blur, Enter
    // blurs. `set_rate_card` replaces a venue's rows wholesale, so every
    // save sends all nine cells — reading them off the DOM each time keeps
    // that correct no matter which one the venue just touched.
    //
    // Unticking the checkbox switches the card OFF and does not clear it.
    // Wiping nine saved fees as a side effect of hiding them would be a
    // destructive accident waiting to happen.
    //
    // 2026-11-20, twice over. It first said "a venue that wants to stop
    // pricing by lineup empties the cells"; then a stored switch was added
    // so figures could be parked unused; then the switch was removed
    // again, because a blank cell already said it. So emptying the cells
    // IS the way, and this time it is the only way -- no second state to
    // disagree with the data.
    let saveTimer = null;
    let flashTimer = null;

    async function saveCard() {
      // No `enabled` key: the server's `set_rate_card_enabled` is a stub
      // and the column is ignored. Nine cells, and a blank one deletes
      // that fee -- which is now the only way to stop using it.
      const payload = { live_band: {}, single: {} };
      block.querySelectorAll("[data-rate-key]").forEach((inp) => {
        const parts = inp.getAttribute("data-rate-key").split(":");
        const v = inp.value.trim();
        if (parts[0] === "live") payload.live_band[parts[1]] = v === "" ? null : v;
        else payload.single[parts[1]] = v === "" ? null : v;
      });
      try {
        const out = await window.apiPutSafe(
          `/api/venues/${venueId}/rate-card`, payload);
        // Say how many gigs moved. The save also applies the card to gigs
        // already on the board (open, future, nobody booked), and re-pricing
        // fifteen gigs is not something to discover later.
        const n = out && out.applied;
        status.textContent = n
          ? `Saved — applied to ${n} open gig${n === 1 ? "" : "s"}`
          : "Saved";
        // The save just applied the card, so whatever was outstanding is
        // not outstanding any more.
        showApplyOffer(0);
        clearTimeout(flashTimer);
        flashTimer = setTimeout(() => { status.textContent = ""; }, n ? 4000 : 1600);
      } catch (err) {
        // Louder than the rest of the page deliberately: these are fees that
        // land on real bookings, so a failure must not look like a save.
        status.textContent = (err && err.message) || "Couldn't save that.";
        console.error("rate card save failed", err);
      }
    }

    if (applyBtn) {
      applyBtn.addEventListener("click", async () => {
        // Deliberately the same PUT the autosave uses: one code path that
        // writes the card and applies it, so this button cannot become a
        // second, subtly different way to do the same thing.
        applyBtn.disabled = true;
        try {
          await saveCard();
        } finally {
          applyBtn.disabled = false;
        }
      });
    }

    // Two digits after the decimal, max (2026-11-20). These were
    // `inputmode="decimal"` with no limit, so "200.555" was accepted and
    // then stored rounded -- the venue typed one figure and the gig
    // carried another.
    block.querySelectorAll("[data-rate-key]").forEach((inp) => {
      if (window.gfBindMoneyInput) window.gfBindMoneyInput(inp);
    });
    block.querySelectorAll("[data-rate-key]").forEach((inp) => {
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); inp.blur(); }
      });
      inp.addEventListener("input", () => {
        clearTimeout(saveTimer);
        saveTimer = setTimeout(saveCard, 500);
      });
      inp.addEventListener("blur", () => {
        clearTimeout(saveTimer);
        saveCard();
      });
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initRateCard);
  } else {
    initRateCard();
  }
})();
