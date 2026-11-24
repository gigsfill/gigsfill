// Auto-extracted from venue-discovery.html inline scripts
// Generated for CSP compliance (Phase 5)

document.addEventListener('DOMContentLoaded',function(){
  if (typeof initCityAutocomplete === 'function') {
    initCityAutocomplete({inputId:'cityInput',stateId:'stateSelect'});
  }

  // 2026-11-19: the header actions, same as the artist calendar and the
  // artist editor. They need this page's artist_id, and the venue finder
  // always has one -- venue.discovery.js refuses to load without it.
  var artistId = new URLSearchParams(window.location.search).get('artist_id');
  if (!artistId) return;

  var cal = document.getElementById('artistCalendarBtn');
  if (cal) cal.href = '/app/artist-book-gigs.html?artist_id=' + encodeURIComponent(artistId);

  var edit = document.getElementById('artistEditBtn');
  if (edit) edit.href = '/app/artist-edit.html?artist_id=' + encodeURIComponent(artistId);

  /* Showcases. Each act has its OWN showcases and its own email list, so
     this link has to say which one -- unstamped, the destination guessed,
     and on a multi-act account the guess was the account's first act
     (2026-11-24). Both ids, because the calendar carries a second copy of
     this link down beside the month grid. */
  ["artistShowcasesHdrBtn", "artistShowcasesBtn"].forEach(function (k) {
    var el = document.getElementById(k);
    if (el) el.href = "/app/artist-showcases.html?artist_id=" +
                      encodeURIComponent(artistId);
  });

  // Vanity URL if the act has one, same helper the other pages use.
  if (typeof window.applyVanityToLinks === 'function') {
    window.applyVanityToLinks('artist', artistId, ['#artistProfileBtn']);
  } else {
    var prof = document.getElementById('artistProfileBtn');
    if (prof) prof.href = '/app/artist-profile.html?artist_id=' + encodeURIComponent(artistId);
  }

  // The act's name beside the logo, in brackets.
  //
  // 2026-11-19, the owner: *"i don't see next to logo at the very top
  // 'Fridays Past' like the other headers show."* They were right and I
  // had looked in the wrong place twice: it is not in any page's markup,
  // its `<title>` or a heading -- `artist-book-gigs-init.js` REPLACES
  // `.logo`'s innerHTML after fetching the artist, appending a cyan
  // `[Name]` span. Same shape here, deliberately identical down to the
  // inline style, because the two headers have to look like one header.
  fetch('/api/artists/' + encodeURIComponent(artistId), { credentials: 'include' })
    .then(function (res) { return res.ok ? res.json() : null; })
    .then(function (artist) {
      if (!artist || !artist.name) return;
      var logo = document.querySelector('.logo');
      if (!logo) return;
      var safe = String(artist.name).replace(/[<>&"']/g, function (c) {
        return {'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c];
      });
      logo.innerHTML = '<img src="/app/static/img/gigsfill-logo.png" alt="GigsFill" '
        + 'style="height:44px;width:auto;flex-shrink:0;">'
        + '<span style="font: 600 0.875rem \'Inter\', sans-serif; color: var(--cyan); '
        + 'margin-left: 24px; background: none; -webkit-background-clip: unset; '
        + '-webkit-text-fill-color: var(--cyan); letter-spacing: normal;">['
        + safe + ']</span>';
    })
    .catch(function () {});
});

