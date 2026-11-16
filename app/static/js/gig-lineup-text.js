/* What to NAME as the lineup, on every surface that mentions a gig.
 *
 * 2026-11-15, the venue: "after booked, everywhere this gig is mentioned
 * should not show all 4 lineups, it should only show what the artist
 * booked."
 *
 * Its own file, loaded before the renderers, because five surfaces have to
 * agree -- the gig modal, the artist's cards, the venue calendar, the hover
 * card and (server side, via `gig_pay.display_lineup`) the emails. It
 * touches no DOM and no network on purpose, so it can be tested directly.
 */
(function () {
  "use strict";

/* Do lineups apply here at all?
 *
 * Only Live Band splits into Solo/Duo/Trio/Full Band. 2026-11-16: on a
 * mixed multi-slot night -- a band at 7, a DJ at 10 -- the DJ slot is sent
 * with `band_formats = ''`, so everything below fell back to the GIG's list
 * and the DJ slot showed the band's four lineups. The slot's own act type
 * decides, falling back to the gig's; the server rule is the same, in
 * gig_pay.lineups_apply, and these two must agree.
 */
function lineupsApply(slot, gig) {
  var t = String(((slot && slot.artist_type) ||
                  (gig && gig.artist_type) || '')).trim();
  // Silence means yes: a partial row (a card that selected only pay and
  // formats) must keep behaving as it did, so only a row that NAMES a
  // different act type loses its lineups.
  if (!t) return true;
  return t.toLowerCase() === 'live band';
}
window.gfLineupsApply = lineupsApply;

/* One slot: the booked lineup if there is one, else what it accepts.
 *
 * Once a slot is booked the lineup is settled. It set the fee and it is a
 * term of the agreement, so a surface still reading "Solo, Duo, Trio, Full
 * Band" describes the advert, not the booking -- and on a contract gig it
 * contradicts the contract. Before booking the full list is correct and
 * stays, because that is genuinely what is on offer.
 */
window.gfLineupText = function (slot, gig) {
  var booked = String((slot && slot.booked_lineup) || '').trim();
  // A lineup belongs to a BOOKING. An open slot that still carries one is
  // stale (cancelling used to leave it behind), and naming it would
  // advertise a single lineup on a slot open to every lineup.
  var held = slot && (slot.artist_id
    || ['open', 'cancelled', ''].indexOf(
         String(slot.status || '').toLowerCase()) === -1);
  if (booked && held) return booked;
  if (!lineupsApply(slot, gig)) return '';
  var raw = (slot && slot.band_formats) || (gig && gig.band_formats) || '';
  return String(raw).split(',').map(function (x) { return x.trim(); })
    .filter(Boolean).join(', ');
};

/* Any stored comma list, rendered for reading: "Country,Pop,Rock" ->
 * "Country, Pop, Rock". The venue: "when listing genres, add a space after
 * the commas." The values are stored as the multi-select joined them, with
 * no spaces, and most surfaces already split-and-rejoin them -- this is for
 * the ones that were printing the raw string.
 */
window.gfCsvText = function (raw) {
  return String(raw || '').split(',').map(function (x) { return x.trim(); })
    .filter(Boolean).join(', ');
};

/* The lineups to show for a GIG, which can hold several slots.
 * Booked slots contribute what they booked; while any slot is still open
 * the gig is still offering the full list, so that wins. `mine` narrows
 * it to one artist's own slot, which is what that artist's own surfaces
 * (My Gigs, their calendar) should say. */
window.gfGigLineups = function (gig, opts) {
  opts = opts || {};
  var slots = (gig && gig.slots) || [];
  var norm = function (v) {
    return String(v || '').split(',').map(function (x) { return x.trim(); })
      .filter(Boolean);
  };
  if (opts.mine) {
    var mine = slots.filter(function (s) { return s.is_my_slot || s.artist_id === opts.mine; });
    var bookedMine = mine.map(function (s) { return String(s.booked_lineup || '').trim(); })
                         .filter(Boolean);
    if (bookedMine.length) return bookedMine.slice(0, 1);
  }
  var booked = [], anyOpen = false;
  slots.forEach(function (s) {
    var b = String(s.booked_lineup || '').trim();
    if (b) booked.push(b);
    if (!s.artist_id) anyOpen = true;
  });
  if (booked.length && !anyOpen) {
    return booked.filter(function (v, i) { return booked.indexOf(v) === i; });
  }
  if (!lineupsApply(null, gig)) return [];
  return norm((gig && gig.band_formats) || '');
};
})();
