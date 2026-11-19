/**
 * gf-taxonomy.js — the artist taxonomy lists, each defined ONCE.
 *
 * Two axes live here: Styles (genre) and Repertoire (whose songs).
 *
 * 2026-11-19, the owner: *"i need to add for Artist categories of Type of
 * Music like 'Original', 'Cover', 'Tribute'... Thinking it should be a
 * separate category."*
 *
 * It is a separate category, and not a value in Styles, because Styles
 * drives a real overlap filter in the gig blast. Mixing a repertoire value
 * into a genre list breaks that overlap both ways: a cover band tagged
 * only "Covers" stops matching a "Rock" gig it should get, and a gig
 * tagged "Covers,Rock" starts matching any act with either, so a
 * cover-only polka act gets blasted about a rock night.
 *
 * WHY THIS FILE EXISTS AT ALL: the Styles list is hand-copied into five
 * JS files (artist.edit.js, artist.book-gigs.js, venue.create-gigs.js
 * twice, artist-external-gigs.js) and a Python set. That is the drift
 * CLAUDE.md warns about — a local copy of a list is correct exactly until
 * the real one changes. Repertoire gets one definition, here, and
 * `tests/js/repertoire_one_list.js` fails if it ever stops matching
 * `backend/services/gig_pay.REPERTOIRE_OPTIONS`.
 *
 * Load this BEFORE any script that renders the pills.
 */
(function () {
  'use strict';

  // ── Styles ──────────────────────────────────────────────────────────
  //
  // 2026-11-19, the owner: *"Styles section, let's change 'Indie' to
  // 'Rap'. Move 'Rock' to the far left, listed first, than, Pop,
  // Country."*
  //
  // That one-line request had to be made in SIX places: four JS files
  // (this list was pasted into artist.edit.js, artist.book-gigs.js,
  // venue.create-gigs.js twice, artist-external-gigs.js), the signup
  // page's hand-written checkboxes, and a validation set in
  // backend/routes/artist_external_gigs.py. Miss one and the gig modal
  // offers a style the artist editor cannot store. So the list moved
  // here, and `tests/js/taxonomy_one_list.js` fails if any copy returns.
  //
  // Order is display order: the three most-picked genres first, as asked,
  // then the rest alphabetically.
  var STYLES = ['Rock', 'Pop', 'Country', 'Hip-Hop', 'Jazz', 'Latin',
                'Rap', 'Reggae'];

  // ── Repertoire ──────────────────────────────────────────────────────
  // Must stay identical to gig_pay.REPERTOIRE_OPTIONS, in the same order.
  var OPTIONS = ['Covers', 'Originals', 'Tribute'];
  var TRIBUTE = 'Tribute';

  /** A stored "Originals,Covers" string as a clean, canonically-ordered
   *  array. Unknown values are dropped, matching the server: this is a
   *  closed set of three, and a stray value would be stored and then
   *  silently never match anything on the other side of the filter. */
  function list(value) {
    if (!value) return [];
    var picked = String(value).split(',')
      .map(function (v) { return v.trim().toLowerCase(); })
      .filter(Boolean);
    return OPTIONS.filter(function (o) {
      return picked.indexOf(o.toLowerCase()) !== -1;
    });
  }

  /** For display: "Originals, Covers". */
  function text(value) {
    return list(value).join(', ');
  }

  function has(value, option) {
    return list(value).indexOf(option) !== -1;
  }

  /** True when this artist_type gets a repertoire at all.
   *
   *  Live Band only, which is where Styles and Lineup already live. A DJ
   *  plays recordings, and "originals vs covers" is not a question anyone
   *  asks a trivia host or a karaoke MC. Keeping the same gate means one
   *  rule for the whole Live-Band block rather than a fourth special case.
   */
  function appliesTo(artistType) {
    return (artistType || '').trim() === 'Live Band';
  }

  // Styles are a plain list: no canonicalisation, because unlike
  // repertoire the stored values include legacy ones ("Indie") that must
  // keep rendering on profiles that still carry them.
  window.GF_STYLES = STYLES;

  window.GF_REPERTOIRE = {
    OPTIONS: OPTIONS,
    TRIBUTE: TRIBUTE,
    list: list,
    text: text,
    has: has,
    appliesTo: appliesTo,
    // What the companion box asks for. A venue cannot book "a tribute
    // act", only a tribute to somebody.
    TRIBUTE_LABEL: 'Tribute to',
    TRIBUTE_PLACEHOLDER: 'e.g. Tom Petty, Fleetwood Mac',
    TRIBUTE_MAXLEN: 120
  };
})();
