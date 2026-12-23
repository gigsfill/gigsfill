// Auto-extracted from venue-edit.html inline scripts
// Generated for CSP compliance (Phase 5)

// === Block 1 of 4 ===
(function () {
  const params = new URLSearchParams(window.location.search);
  const venueId = params.get("venue_id");
  
  if (!venueId) {
    console.error("❌ venue_id missing on venue-edit.html");
    return;
  }
  
  window.venueId = venueId;
  
  const url = new URL(window.location.href);
  if (!url.searchParams.get("venue_id")) {
    url.searchParams.set("venue_id", venueId);
    window.history.replaceState({}, "", url);
  }
})();
  

// === Block 2 of 4 ===
// City autocomplete handled by shared city-autocomplete.js module
document.addEventListener('DOMContentLoaded', function(){
  initCityAutocomplete({ inputId: 'city', stateId: 'state' });
});


// === Block 3 of 4 ===
function logout() {
  fetch('/api/logout', { method: 'POST' })
    .then(() => window.location.href = '/app/index.html')
    .catch(() => window.location.href = '/app/index.html');
}

// Comma formatting for dollar input
function formatWithCommas(input) {
  let value = input.value.replace(/[^\d]/g, '');
  if (value) {
    value = parseInt(value, 10).toLocaleString('en-US');
  }
  input.value = value;
}

document.addEventListener('DOMContentLoaded', function() {
  const dollarsInput = document.getElementById('default_pay_dollars');
  if (dollarsInput) {
    dollarsInput.addEventListener('input', function() {
      formatWithCommas(this);
    });
  }
  
  const capacityInput = document.getElementById('venue_size');
  if (capacityInput) {
    capacityInput.addEventListener('input', function() {
      formatWithCommas(this);
    });
  }
});
  

// === Block 4 of 4 ===
(function () {
  const venueId = window.venueId;
  if (!venueId) return;

  const create = document.getElementById("createGigsBtn");
  const email = document.getElementById("emailCenterBtn");

  if (create) create.href = `/app/venue-create-gigs.html?venue_id=${venueId}`;
  if (email) email.href = `/app/venue-email-center.html?venue_id=${venueId}`;

  if (typeof window.applyVanityToLinks === "function") {
    window.applyVanityToLinks("venue", venueId, ["#venueProfileBtn"]);
  }
})();

/* PRO license management MOVED 2026-12-23 to
 * `app/static/js/venue-pro-licensing.js`, behind Settings -> PRO Licensing on
 * the venue calendar page. The ~130 lines that lived here are DELETED
 * rather than left guarded: every element they addressed
 * (`pro_ascap_number`, `proLicenseFileInput`, `proSaveStatus`, ...) is gone
 * from this page, so they were dead -- and dead code that still looks like
 * the thing running a feature is what makes the next reader call it again.
 * This page keeps only the pointer to the new home.
 *
 * The pointer needs `venue_id`: `venue-create-gigs.html` bounces to the
 * profile without one, so the stamp is not cosmetic -- the same reason
 * `_stampGoLiveLink` exists on that page. `sub=licensing` opens the right
 * sub-tab rather than the leftmost one, or a link that promises Licensing
 * lands on Preferences.
 */
(function _stampLicensingLink() {
  function stamp() {
    const a = document.getElementById('proLicensingLink');
    if (!a) return;
    const vid = window.venueId
      || new URLSearchParams(window.location.search).get('venue_id');
    if (!vid) return;
    a.href = '/app/venue-create-gigs.html?venue_id='
      + encodeURIComponent(vid) + '&tab=emailcenter&sub=licensing';
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', stamp);
  } else {
    stamp();
  }
  /* `window.venueId` is set asynchronously on this page, so re-stamp once
     it lands -- the same short poll the removed loader used. */
  const wait = setInterval(() => {
    if (window.venueId) { clearInterval(wait); stamp(); }
  }, 200);
  setTimeout(() => clearInterval(wait), 5000);
})();

// === Auto-Flyers Setting — auto-save on toggle ===
document.addEventListener('DOMContentLoaded', function() {
  const cb = document.getElementById('auto_flyers');
  if (!cb) return;
  cb.addEventListener('change', async function() {
    const venueId = window.venueId;
    if (!venueId) return;
    try {
      const res = await fetch(`/api/venues/${venueId}`, {
        method: 'PUT', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ auto_flyers: cb.checked ? 1 : 0 })
      });
      if (!res.ok) throw new Error(res.status);
    } catch (e) {
      console.error('auto_flyers save:', e);
    }
  });
});
