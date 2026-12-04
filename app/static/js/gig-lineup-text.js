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

/* THE THREE AXES a surface names beside a slot: act type, lineup and
 * styles. 2026-12-04, the owner, on the venue's Show All Gigs list:
 * *"after Pay add column Artist Type, then add Lineup, then add
 * Styles, then Status"*.
 *
 * Four axes describe an act (CLAUDE.md): `artist_type`, `band_formats`
 * = Lineup, `repertoire`, and `styles` = genre. Only three are asked
 * for here; Repertoire is deliberately NOT one of them, because it was
 * not asked for and an eighth column on an already crowded row costs
 * more than it tells.
 *
 * All three live on `artists`, `gigs` AND `gig_slots`, and on every one
 * of them the SLOT's answer wins over the gig's -- the same rule pay
 * follows, and for the same reason: on a multi-slot night the slot is
 * the thing being booked, so a band at 7 and a DJ at 10 must not both
 * read as whatever the gig's umbrella says. The server rule is
 * `gig_pay.governing_artist_type`.
 *
 * Lineup goes through `gfLineupText`, which already owns the one thing
 * that is not a simple fallback: once a slot is BOOKED the lineup has
 * settled and is a term of the agreement, so a cell still reading
 * "Solo, Duo, Trio, Full Band" would describe the advert rather than
 * the booking -- and on a contract gig it would contradict the
 * contract. Styles go through `gfCsvText`, which is why they read
 * "Country, Pop, Rock" and not the stored "Country,Pop,Rock".
 */
window.gfSlotAxes = function (slot, gig) {
  slot = slot || null;
  gig = gig || null;
  var type = String(((slot && slot.artist_type)
                     || (gig && gig.artist_type) || '')).trim();
  var lineup = (typeof window.gfLineupText === 'function')
    ? window.gfLineupText(slot, gig) : '';
  var rawStyles = (slot && slot.styles) || (gig && gig.styles) || '';
  var styles = (typeof window.gfCsvText === 'function')
    ? window.gfCsvText(rawStyles) : String(rawStyles || '');
  return { artist_type: type, lineup: lineup || '', styles: styles || '' };
};

/* WHAT THIS SLOT PAYS, as a reader sees it, from a RAW CALENDAR ROW.
 *
 * Added 2026-12-04 for the venue's Show All Gigs list, which wanted a Pay
 * column and had no formatter that could answer from the shape its feed
 * returns. The three other JS pay surfaces each start from a different
 * shape: `formatPaySummary` (api-globals) takes one row and knows door
 * deals but nothing about rungs; `gig-modal.js`'s `_ladderPayStr` takes
 * the `pay_ladder` ARRAY that `/api/gigs/{id}/modal-data` composes; and
 * `gig-pay-ladder.js`'s `syncRangePill` reads the EDITOR's inputs. This
 * one reads `pay_solo..pay_full_band` in cents off a gig or slot row,
 * which is what `/api/venues/{id}/gigs` actually sends.
 *
 * It mirrors the server, function for function, and must not drift:
 *   `gig_pay.is_door_slot`    -> a door slot is never priced by a rung
 *   `gig_pay.lineups_apply`   -> only Live Band splits into lineups
 *   `gig_pay.ladder_for`      -> the slot's own rungs, ELSE the gig's,
 *                                all-or-nothing and never per-rung
 *   `gig_pay.accepted_lineups`-> `band_formats`, slot's over gig's
 *   `gig_pay.row_says_booked` -> a booked slot HAS settled
 *   `gig_pay.range_text`      -> one unpriced accepted lineup makes the
 *                                whole range untrue, so it reads TBD
 *   `gig_pay.ladder_from_row` -> NULL is no price, ZERO is a price
 *
 * The three states on a bare figure are the ones this repo keeps
 * re-learning: NULL is "not stated yet", 0 is a night both sides agreed
 * is free, and anything else is a figure -- so the flat case goes
 * through `formatPaySummary`, never `Number(x) || 0`, and the slot-then-
 * gig fallback uses `gfFirstStated`, never `a || b || 0`, which turns an
 * unanswered slot into a free one and lets a charity slot on a $200 gig
 * read $200.
 *
 * NO LOCAL FALLBACK for the flat and door cases: with `api-globals.js`
 * absent this returns '' and the caller shows nothing, rather than a
 * second wording that appears only when a script is missing.
 */
var _PAY_COLS = { 'Solo': 'pay_solo', 'Duo': 'pay_duo',
                  'Trio': 'pay_trio', 'Full Band': 'pay_full_band' };

function _payTbd() { return window.GF_PAY_TBD || 'TBD'; }

function _money2(cents) {
  return '$' + (Number(cents) / 100).toLocaleString(
    'en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function _isDoorRow(slot, gig) {
  var d = String((slot && slot.deal_type)
                 || (gig && gig.deal_type) || 'flat').toLowerCase();
  return d === 'door';
}

/* {lineup: cents} for the lineups this ROW prices, or null for none.
   ZERO is kept -- a charity rung is a price. A negative is neither a
   price nor an absence; nothing writes one and a ladder carrying one
   would quote a negative fee. */
function _rungsOfRow(row) {
  if (!row) return null;
  var out = null;
  Object.keys(_PAY_COLS).forEach(function (lineup) {
    var c = row[_PAY_COLS[lineup]];
    if (c === null || c === undefined || c === '') return;
    var n = Number(c);
    if (isNaN(n) || n < 0) return;
    out = out || {};
    out[lineup] = n;
  });
  return out;
}

function _ladderOf(slot, gig) {
  if (_isDoorRow(slot, gig)) return null;
  if (typeof window.gfLineupsApply === 'function'
      && !window.gfLineupsApply(slot, gig)) return null;
  // All-or-nothing against the gig's, the same rule `gig_pay.ladder_for`
  // keeps: half its own rungs and half the gig's would be a third set of
  // numbers neither side ever saw.
  return _rungsOfRow(slot) || _rungsOfRow(gig);
}

function _acceptedLineups(slot, gig) {
  if (typeof window.gfLineupsApply === 'function'
      && !window.gfLineupsApply(slot, gig)) return [];
  var raw = (slot && slot.band_formats) || (gig && gig.band_formats) || '';
  return String(raw).split(',').map(function (x) { return x.trim(); })
    .filter(Boolean);
}

function _rowSaysBooked(slot) {
  var s = slot || {};
  if (s.artist_id) return true;
  return !!String(s.booked_lineup || '').trim();
}

window.gfSlotPayText = function (slot, gig) {
  slot = slot || null;
  gig = gig || null;
  if (typeof window.formatPaySummary !== 'function'
      || typeof window.gfFirstStated !== 'function') return '';

  /* A booked slot HAS settled, so its own figure is the answer and a
     range would be a claim about a night that is no longer on offer.
     Door terms stay door terms whether booked or not. */
  var booked = _rowSaysBooked(slot);
  var ladder = booked ? null : _ladderOf(slot, gig);

  if (ladder) {
    var accepted = _acceptedLineups(slot, gig);
    // One unpriced accepted lineup makes the whole range untrue: a gig
    // pricing only Full Band would otherwise publish "$500.00" as though
    // that were a solo act's answer too.
    var missing = accepted.some(function (l) {
      return ladder[l] === null || ladder[l] === undefined;
    });
    if (missing) return _payTbd();
    var vals = Object.keys(ladder).map(function (l) { return ladder[l]; });
    if (!vals.length) return _payTbd();
    var lo = Math.min.apply(null, vals);
    var hi = Math.max.apply(null, vals);
    return lo === hi ? _money2(lo) : _money2(lo) + ' – ' + _money2(hi);
  }

  /* Flat or door. `formatPaySummary` owns both -- including the settled
     door split -- and the only thing it needs help with is the slot-then-
     gig fallback, because an unpriced SLOT on a priced GIG must quote the
     gig's figure rather than $0.00. */
  var row = {};
  var src = slot || gig || {};
  Object.keys(src).forEach(function (k) { row[k] = src[k]; });
  row.pay = window.gfFirstStated(slot && slot.pay, gig && gig.pay);
  if (_isDoorRow(slot, gig)) {
    // Door terms live on whichever row states them, and a slot that is
    // not a door deal must not borrow the gig's percentage.
    var dsrc = (slot && String(slot.deal_type || '').toLowerCase() === 'door')
      ? slot : (gig || {});
    row.deal_type = 'door';
    row.door_pct = dsrc.door_pct;
    row.guarantee_cents = dsrc.guarantee_cents;
    row.settled_at = dsrc.settled_at;
    row.door_receipts_cents = dsrc.door_receipts_cents;
  }
  return window.formatPaySummary(row);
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
