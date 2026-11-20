/* Per-lineup pay in the venue's gig editor (2026-11-15).
 *
 * The problem the venue hit: picking "DJ" on a slot left the pay pill showing
 * the same number as before, because `getDefaultSlotPay()` read one figure off
 * the venue — `default_pay_dollars` — whatever the act type was. And a Live
 * Band slot with all four lineups ticked still had a single pay input, so
 * "7-10pm, $200, any lineup" was still the only thing a venue could express.
 * That is the whole bug this feature exists to fix, still present on the
 * screen where the gig is actually created.
 *
 * Two jobs, deliberately kept separate:
 *
 *   1. PREFILL. Pick an act type and the pay box fills from the venue's rate
 *      card; tick a lineup and that lineup's own fee box fills from it.
 *      Never overwrites a figure the venue typed — `_payTouched` for the pay
 *      box, and the "never overwrite a figure already there" guard in
 *      `syncLadder` for the rungs. A venue with no rate card gets no
 *      prefill: this job, and only this job, needs the card.
 *   2. THE LADDER. Every ticked lineup on a Live Band slot grows a fee box
 *      DIRECTLY UNDER its own pill -- the venue's words: "under the actual
 *      solo button, then under duo button etc, not an entire new section",
 *      and "if i click only one choice we should still show the price under
 *      the button same as when 2 are selected, consistent". Those are the
 *      rungs, and they go up as `pay_ladder` on the gig. The slot's own pay
 *      box then shows what they come to -- one figure or a range -- rather
 *      than a number nobody set. This job runs for EVERY venue, card or no
 *      card (2026-11-20); a rung with no card figure behind it prefills
 *      from the slot's own pay instead.
 *
 * Why the ladder is gig-level while the inputs live in a slot row: a trio
 * costs what a trio costs on that night. `gigs.pay_solo/duo/trio/full_band`
 * is one ladder per gig, shared by its slots, and each slot still decides
 * which lineups IT accepts via its own `band_formats`. So the inputs are
 * collected from the first slot that shows them.
 *
 * Mirrors `gig-spec-overrides.js`: a global with mount/payload, so the save
 * path spreads `...window.gfGigPay.payload()` next to the spec's.
 */
(function () {
  "use strict";

  var LINEUPS = ["Solo", "Duo", "Trio", "Full Band"];
  var MULTI_TYPE = "Live Band";
  /* What an empty pay field says. 2026-11-20, the owner: *"for blank pay
     fields show TBD."* A placeholder rather than a value, so it never
     reaches the save and never has to be parsed back out -- and so the box
     still reads as something to fill in rather than something answered. */
  var TBD = "TBD";

  var _card = null;        // { live_band: {lineup: cents}, single: {type: cents} }
  var _defaultCents = null;
  var _venueId = null;
  //: True when the venue HAS a rate card and has switched it off, as opposed
  //: to never having set one up or the lookup having failed. Only the first
  //: of those three can be explained to the venue, which is why the tooltip
  //: needs to tell them apart. See `_rungTitle`.
  var _cardOff = false;

  function _money(cents) {
    if (cents === null || cents === undefined || cents === "") return "";
    return _feeText((Number(cents) / 100).toFixed(2).replace(/\.00$/, ""));
  }

  /* What a fee box shows: the figure, or "" when there is no figure.
     2026-11-20, the owner: *"for blank pay fields show TBD."*

     ZERO IS A FIGURE and shows as "0". Corrected the same day, by the
     owner: *"i think 0 should be a legitimate value. maybe charity gig so
     both agree on 0 gig fee... TBD means artist knows no price set yet, or
     venue uses ticket system so nobody lnows until show is over and they
     count the door."*

     So the two states this function separates are a value and the absence
     of one, and they are NOT the same question as "is it more than zero".
     Blanking a zero here folded a charity night in with a night nobody has
     priced -- and those are the two things the venue most needs told apart,
     because one is an agreement and the other is an open question.

     `_commas` already answers it: it returns "" for null, undefined and
     empty, and a formatted figure for everything else, zero included. This
     wrapper exists only so the intent has a name at the call sites, and so
     a NaN (a half-typed value reaching a prefill path) reads as absent
     rather than as the string the venue was in the middle of typing. */
  function _feeText(v) {
    var s = _commas(v);
    if (s === "") return "";
    return isNaN(parseFloat(s.replace(/,/g, ""))) ? "" : s;
  }

  /* Is this stored value a figure at all? The same question `_feeText`
     answers for display, asked of a value BEFORE it is formatted -- and the
     same answer `gig_pay.ladder_from_row` gives server-side, where NULL is
     the absence and 0 is free.

     Every reader of a stored rung has to agree on it. The damage a
     disagreement does is not in what gets saved (an empty box writes
     nothing either way) but in `_fillRows`, which clears `data-derived` on
     anything it writes: a rung this says yes to stops mirroring the flat
     pay. So it has to say yes to a stored zero -- a charity rung is a rung
     the venue set, and the flat pay must not overwrite it. */
  function _isFigure(v) {
    if (v === null || v === undefined || String(v).trim() === "") return false;
    return !isNaN(parseFloat(String(v).replace(/[$,\s]/g, "")));
  }

  /* A dollars string as a fee box shows it: thousands separated, and no
     trailing ".00". Both halves are the owner's, 2026-11-20: "force the
     spacing to absorb five digits with comma, so it look nice always".

     The comma is not decoration. A four-figure fee read "10000" here while
     the slot's own pay field right above it read "10,000.00", because that
     field has an ATM-style live formatter and these boxes had no formatter
     at all -- so the same money was printed two ways on one row. The
     ".00" goes because the box is sized for six glyphs and two of them
     cannot be a pair of zeros that say nothing.

     Every reader strips commas before parsing (`_rungAmounts`, `rowLadder`,
     and `getSlotData` in venue.create-gigs.js), which is what makes this
     safe to do to a value that is also a form field. */
  function _commas(v) {
    var s = String(v === null || v === undefined ? "" : v)
      .replace(/[$,\s]/g, "");
    if (s === "") return "";
    var n = parseFloat(s);
    if (isNaN(n)) return s;
    // Keep cents only when they say something: "10,000.50" but "10,000".
    var dec = /\.\d*[1-9]/.test(s) ? 2 : 0;
    return n.toLocaleString("en-US", {
      minimumFractionDigits: dec, maximumFractionDigits: 2
    });
  }

  function _esc(v) {
    return String(v === null || v === undefined ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  /* The rate-card figure for one act type (and lineup, for Live Band), in
     cents, or null when the venue has not set one. Null means "leave the pay
     pill alone" — a venue with no rate card must behave exactly as before. */
  function rateFor(artistType, lineup) {
    if (!_card) return null;
    var at = String(artistType || "").trim();
    if (!at) return null;
    if (at === MULTI_TYPE) {
      if (!lineup) return null;
      var v = (_card.live_band || {})[lineup];
      /* A BLANK CELL RETURNS null, so the box becomes a MIRROR of the flat
         pay rather than a real rung filled from Default Pay.

         2026-11-20, the owner: *"creating a gig on Aztec calendar, set
         everything to TBD, added slot 2, pay is 500 for slot 1 for default
         and solo and duo. wtf? should just be TBD, that's what i set."*

         This line used to return `_defaultCents`, and that was harmless
         only because `_card` was null for a venue with no rate card --
         `mount` nulled it when `configured` was false. Removing the
         rate-card switch made `configured` always true, so `_card` is now
         set for EVERY venue and this fallback started manufacturing real
         rungs out of Default Pay. Three consequences, all of which the
         owner hit at once:

           * the rungs were not `data-derived`, so clearing the flat pay no
             longer cleared them;
           * `syncRangePill` writes the LOWEST RUNG back into the hidden
             flat pay field, so the 500 the venue had just erased
             reappeared in the box they erased it from;
           * `rowLadder` saw real rungs and would have stored a $500 ladder
             on a gig the venue had set to TBD.

         Mirroring is the right expression of "this lineup has no fee of
         its own": the flat pay field already holds Default Pay, so the box
         shows the same figure, but as a mirror -- it follows the field, it
         clears with it, and it stores no ladder. The server agrees:
         `gig_pay.complete_ladder` fills a blank rung from the base at save
         time, so nothing is lost by not writing it here. */
      return (v === null || v === undefined) ? null : v;
    }
    var s = (_card.single || {})[at];
    return (s === null || s === undefined) ? null : s;
  }

  function _checkedLineups(row) {
    return Array.prototype.slice
      .call(row.querySelectorAll(".slot-lineup-cb:checked"))
      .map(function (cb) { return cb.value; })
      .filter(function (v) { return LINEUPS.indexOf(v) !== -1; });
  }

  function _typeOf(row) {
    var sel = row.querySelector(".slot-artist-type");
    return sel ? sel.value : "";
  }

  /* ── 1. prefill the single pay pill ──────────────────────────────────── */

  function syncPayPill(row) {
    var amt = row.querySelector(".slot-pay-amount");
    if (!amt) return;
    // A figure the venue typed is theirs. Silently replacing it because they
    // then adjusted a lineup checkbox would be the worst kind of helpful.
    if (amt.dataset._payTouched === "1") return;

    var type = _typeOf(row);
    // A Live Band slot is priced under its lineup buttons -- every ticked
    // lineup, including a lone one -- and the pay box then shows what that
    // comes to. Writing a figure in here as well would give one price two
    // editable homes that could disagree.
    if (type === MULTI_TYPE) return;
    var cents = rateFor(type, null);
    if (cents === null || cents === undefined) return;
    amt.value = _money(cents);
  }

  /* ── 2. the fee under each lineup pill ───────────────────────────────── */

  /* The venue: "under the actual solo button, then under duo button etc,
     not an entire new section". So the fee for a lineup lives directly
     under that lineup's own pill, and there is no separate labelled strip
     to read against the pills by eye.

     Each lineup pill gets wrapped once in a two-row column: the pill, then
     its fee. Wrapping leaves the pill itself untouched -- same <label>,
     same hidden checkbox, same native label->input toggling -- so slot
     validation, the save path and the selected-state CSS
     (`.slot-pill:has(input:checked)`) all keep working on the same nodes. */
  function _lineupCols(row) {
    var out = [];
    var cbs = row.querySelectorAll(".slot-lineup-row .slot-lineup-cb");
    Array.prototype.forEach.call(cbs, function (cb) {
      var pill = cb.closest ? cb.closest(".slot-pill") : null;
      if (!pill) return;
      var col = pill.parentNode;
      if (!col || !col.classList || !col.classList.contains("slot-lineup-col")) {
        col = document.createElement("div");
        col.className = "slot-lineup-col";
        pill.parentNode.insertBefore(col, pill);
        col.appendChild(pill);
      }
      out.push({ cb: cb, col: col, lineup: cb.value });
    });
    return out;
  }

  function syncLadder(row) {
    var type = _typeOf(row);
    var lineups = _checkedLineups(row);
    var cols = _lineupCols(row);

    // ONE ticked lineup shows its price too. The venue: "if i click only one
    // choice we should still show the price under the button same as when 2
    // are selected, consistent." It also removes a duplicate the earlier
    // rule created: with one lineup the price sat in the pay box, with two
    // it moved under the buttons, so where to type depended on how many
    // pills were lit.
    //
    // Zero lineups is an unfinished slot the existing validation catches,
    // and Door Split drives what the artist gets, so the rungs are moot
    // there -- the same reason the read-only modal skips a door slot.
    var door = row.querySelector(".slot-door-checkbox");
    var show = (type === MULTI_TYPE && lineups.length >= 1 &&
                !(door && door.checked));

    var payPill = row.querySelector(".slot-pay-amount");
    // Through `_feeText`, not just de-comma'd: the pay field holds the ATM
    // formatter's "10,000.00" and a fee box mirroring it has to read
    // "10,000", not "10000.00" -- and its "0.00" has to read as nothing at
    // all, so the `TBD` placeholder shows through.
    var fallback = payPill ? _feeText(payPill.value) : "";

    cols.forEach(function (c) {
      var box = c.col.querySelector(".slot-rung-pill");
      // Only a lineup the gig actually accepts gets a price. Pricing a
      // lineup the venue has not ticked is the confusion it objected to:
      // `band_formats` decides what is offered, the ladder only prices it.
      if (!show || !c.cb.checked) {
        if (box) box.parentNode.removeChild(box);
        return;
      }
      if (box) return;              // never overwrite a figure already there
      var cents = rateFor(MULTI_TYPE, c.lineup);
      /* DERIVED: this box has no figure of its own behind it, so it is
         showing the slot's flat pay. That distinction is the whole reason
         ungating the ladder (2026-11-20) does not change what a cardless
         venue's gig PAYS -- see `_allDerived`. */
      var derived = (cents === null || cents === undefined);
      var v = derived ? fallback : _money(cents);
      // The same green box as the slot's own pay field, per the venue:
      // "wrap the prices the same as the default pay, green box etc". It
      // reuses `.slot-pay-pill` itself rather than copying its colors, so
      // the two cannot drift apart; `.slot-rung-pill` only narrows it.
      box = document.createElement("span");
      box.className = "slot-pay-pill slot-rung-pill";
      box.innerHTML =
        '<span class="slot-pay-symbol">$</span>' +
        '<input type="text" class="slot-pay-rung" data-rung="' + _esc(c.lineup) +
        '"' + (derived ? ' data-derived="1"' : '') +
        ' inputmode="decimal" maxlength="12" placeholder="' + TBD +
        '" title="' + _esc(_rungTitle(c.lineup, derived)) +
        '" value="' + _esc(v) + '">';
      c.col.appendChild(box);
    });
    mirrorDerived(row);
    syncRungTitles(row);
  }

  /* What hovering a fee box says.
     2026-11-20, the owner: *"what about adding hover text over these pay
     fields that alerts user why all of them are always the same. because
     their setting in venue edit is turned off, meaning they just use
     default pay for everything."*

     Right, and it is the only screen where that question comes up: four
     boxes reading the same figure look like a bug, and the reason for it
     lives on a different page. So the box says it, and names the control --
     "Pay by Lineup" on Venue Edit, label "Set different pay per lineup and
     act type" -- rather than just reporting the symptom.

     Three states, and the tooltip must not claim more than it knows:
       * the card is OFF -> a venue DECISION, which can be named and undone.
       * the card is absent or unreadable -> no decision was made, so
         "switched off" would be wrong; say what the figure IS instead.
       * this box carries its own figure -> nothing to explain. */
  function _rungTitle(lineup, derived) {
    var what = "What this gig pays a " + lineup;
    if (!derived) return what;
    if (_cardOff) {
      return what + ". Every lineup shows this gig's Default Pay because "
        + '"Pay by Lineup" is switched off for this venue (Venue Edit -> '
        + 'Pay by Lineup -> "Set different pay per lineup and act type"). '
        + "Turn it on for standing fees, or type here to price just this "
        + "gig.";
    }
    return what + ". Every lineup shows this gig's Default Pay until you "
      + "give one its own figure -- type here to price just this gig, or "
      + 'set standing fees under "Pay by Lineup" on Venue Edit.';
  }

  /* Titles are set when a box is built, and `syncLadder` deliberately never
     rebuilds a box that exists ("never overwrite a figure already there").
     But the thing the title EXPLAINS changes under the venue's hands: type
     into one box and the row stops being all-mirrors, so the sentence about
     every lineup showing the same figure stops being true. Re-read rather
     than re-created, so the figure in the box survives. */
  function syncRungTitles(row) {
    if (!row) return;
    Array.prototype.forEach.call(
      row.querySelectorAll(".slot-pay-rung[data-rung]"), function (inp) {
        inp.title = _rungTitle(inp.getAttribute("data-rung"),
                               inp.getAttribute("data-derived") === "1");
      });
  }

  /* Every fee box on this row is still a MIRROR of the slot's flat pay --
     nothing typed into one, and no rate-card cell behind any of them.
     (False when the row shows no fees at all: "no ladder" is a different
     answer and `syncRangePill` already has a branch for it.)

     This is what keeps 2026-11-20's change honest. Showing the fee under
     every ticked lineup is a DISPLAY fix the owner asked for -- "consistency
     says show the dollar amt always" -- and it now runs for venues with no
     rate card, which is nearly every new one. If a mirrored box also
     COUNTED as a price, those venues would silently change model: the flat
     pay field would lock itself behind a range the moment a lineup was
     ticked, their gigs would start storing a four-identical-rung ladder,
     and `gig_pay.has_ladder` would then make every artist who accepts more
     than one lineup answer LINEUP_REQUIRED before booking. None of that is
     a display fix, and nobody asked for it.

     So while every box is mirrored: the flat pay field stays the one place
     to type, editing it moves the boxes with it, and the gig stores no
     ladder. Type into any one box and that box is a real price -- from
     there the behavior is exactly what a rate-card venue has had since
     2026-11-15. */
  function _allDerived(row) {
    var inputs = row.querySelectorAll(".slot-pay-rung[data-rung]");
    if (!inputs.length) return false;
    for (var i = 0; i < inputs.length; i++) {
      if (inputs[i].getAttribute("data-derived") !== "1") return false;
    }
    return true;
  }

  /* Keep the mirrored boxes showing the flat pay as the venue types it.
     Without this they would sit at whatever the pay field held when the
     lineup was ticked, and the screen would show two different prices for
     the same gig with no way to tell which one it meant. */
  /* A box with nothing in it is a mirror; a box with a figure is a price.
     Called on every keystroke in a fee box, so the two states cannot drift
     apart -- which is what left a row "priced" by four empty boxes. */
  function _reMirrorIfEmpty(inp) {
    if (!inp) return;
    var v = String(inp.value == null ? "" : inp.value).trim();
    if (v === "") inp.setAttribute("data-derived", "1");
    else inp.removeAttribute("data-derived");
  }

  function mirrorDerived(row) {
    if (!row || !_allDerived(row)) return;
    var payPill = row.querySelector(".slot-pay-amount");
    var v = payPill ? _feeText(payPill.value) : "";
    Array.prototype.forEach.call(
      row.querySelectorAll('.slot-pay-rung[data-derived="1"]'),
      function (inp) { inp.value = v; });
  }

  /* ── 3. the slot's own pay field shows the range ─────────────────────── */

  /* The venue: "the default pay should show range of gigs not just a random
     number, confusing". Right -- on a gig open to four lineups at four
     prices, one figure in the pay box is not the pay. Nobody knows what the
     gig pays until an artist picks a lineup, so the box shows the span the
     gig can settle in.

     The `.slot-pay-amount` input stays in the DOM, hidden, carrying the
     LOWEST rung. Four other places read it -- slot validation, the live
     formatter, the type-change prefill and the save itself -- and the
     lowest rung is also the honest value for it to hold: a lineup the venue
     leaves unpriced falls back to this figure, and falling back to the
     cheapest rung cannot over-promise. */
  /* Every figure DISPLAYED on this row, mirrors included. The owner's
     model: *"default should follow solo-full band, and show the range if
     multiple pays are displayed."* So four boxes reading 350/350/500/350
     are four pays on screen and the field reads "$350 - $500".

     What makes that safe is `_reMirrorIfEmpty` below: an emptied box goes
     back to being a mirror, so erasing the last typed figure returns the
     whole row to mirroring and hands the field back. Without that, the
     mirrors kept a figure the venue had just erased and the field could
     never be reached again. */
  function _rungAmounts(row) {
    var out = [];
    Array.prototype.forEach.call(
      row.querySelectorAll(".slot-pay-rung[data-rung]"), function (i) {
        var n = parseFloat(String(i.value || "").replace(/,/g, ""));
        if (!isNaN(n)) out.push(n);
      });
    return out;
  }

  function _dollars(n) {
    return "$" + _commas(n.toFixed(2).replace(/\.00$/, ""));
  }

  function syncRangePill(row) {
    var pill = row.querySelector(".slot-pay-pill:not(.slot-rung-pill)");
    if (!pill) return;
    var amt = pill.querySelector(".slot-pay-amount");
    var sym = pill.querySelector(".slot-pay-symbol");
    var range = pill.querySelector(".slot-pay-range");
    var vals = _rungAmounts(row);

    // Boxes that only MIRROR this field are not a ladder, so the field
    // stays the one editable price. Taking it over on their behalf would
    // lock a cardless venue out of the only pay input it has ever used,
    // over four figures it never typed. See `_allDerived`.
    if (!vals.length || _allDerived(row)) {
      // No priced rungs: restore the editable field exactly as it was --
      // VALUE included (2026-11-20). It restored the field's visibility
      // and title but not its figure, so the lowest rung this function had
      // written stayed behind: type 500 into Full Band, erase it, and the
      // venue's Default Pay read 500 in the box they had just cleared,
      // with nothing on screen to say where it came from.
      if (range) range.parentNode.removeChild(range);
      if (amt) {
        amt.style.display = "";
        if (amt.getAttribute("data-flat-value") !== null) {
          amt.value = amt.getAttribute("data-flat-value");
          amt.removeAttribute("data-flat-value");
        }
      }
      if (sym) sym.style.display = "";
      if (pill.getAttribute("data-flat-title") !== null) {
        pill.title = pill.getAttribute("data-flat-title");
      }
      return;
    }

    var lo = Math.min.apply(null, vals);
    var hi = Math.max.apply(null, vals);
    var txt = (lo === hi) ? _dollars(lo) : _dollars(lo) + " – " + _dollars(hi);
    if (!range) {
      if (pill.getAttribute("data-flat-title") === null) {
        pill.setAttribute("data-flat-title", pill.title || "");
      }
      // Stash the venue's OWN figure before this function takes the field
      // over, so clearing the rungs can give it back. Once only: a second
      // stash would save the lowest rung as though the venue had typed it.
      if (amt && amt.getAttribute("data-flat-value") === null) {
        amt.setAttribute("data-flat-value", amt.value || "");
      }
      range = document.createElement("span");
      range.className = "slot-pay-range";
      pill.appendChild(range);
    }
    range.textContent = txt;
    if (sym) sym.style.display = "none";
    if (amt) {
      amt.style.display = "none";
      amt.value = lo.toFixed(2).replace(/\.00$/, "");
    }
    pill.title = "This gig pays by lineup (" + txt + "). Set each fee under " +
      "its lineup below; untick lineups to go back to one price.";
  }

  function syncRow(row) {
    if (!row) return;
    syncPayPill(row);
    syncLadder(row);
    syncRangePill(row);
  }

  function syncAll() {
    Array.prototype.forEach.call(
      document.querySelectorAll("#slotList .slot-row"), syncRow);
  }

  /* ── the payload ─────────────────────────────────────────────────────── */

  /* ONE row's rungs as {lineup: dollars}, or null when it shows none.
     `getSlotData` attaches this to each slot it collects, so a slot can
     carry its own prices.

     2026-11-16. Until now only the FIRST slot's rungs were read, on the
     reasoning that a trio costs what a trio costs. A two-band night is the
     ordinary multi-slot shape -- an opener at 7 and a headliner at 10 --
     and the headliner's boxes were editable, prefilled and then silently
     thrown away: the venue typed $400, the gig stored the opener's $150,
     and the headliner was published, quoted, booked and paid at $150. */
  function rowLadder(row) {
    if (!row) return null;
    // Mirrored boxes say nothing the flat `pay` does not already say, so
    // this row prices no lineup. Returning them would write a ladder the
    // venue never typed -- see `_allDerived` for what that costs.
    if (_allDerived(row)) return null;
    var inputs = row.querySelectorAll(".slot-pay-rung[data-rung]");
    if (!inputs.length) return null;
    var ladder = {};
    Array.prototype.forEach.call(inputs, function (inp) {
      var v = (inp.value || "").replace(/,/g, "").trim();
      if (v !== "") ladder[inp.getAttribute("data-rung")] = v;
    });
    return Object.keys(ladder).length ? ladder : null;
  }

  /* { pay_ladder: {lineup: dollars} } or {} when no slot shows a ladder.
     {} matters: it means "say nothing", and the backend then leaves a flat
     gig flat rather than writing a ladder nobody asked for.

     Still read from the first slot showing rungs, because this is the GIG's
     ladder: the figure a slot falls back to, what a single-slot gig is
     priced by, and what the venue's rate card pushes onto its open gigs.
     A slot whose own rungs match it stores nothing (see
     gig_pay.save_slot_ladder), which is what keeps that push working. */
  function payload() {
    var rows = document.querySelectorAll("#slotList .slot-row");
    var sawBoxes = false;
    for (var i = 0; i < rows.length; i++) {
      if (!rows[i].querySelector(".slot-pay-rung[data-rung]")) continue;
      /* THE FIRST ROW THAT SHOWS BOXES DECIDES, even when it prices
         nothing. This used to be "the first row that HAS a ladder", and
         once a row could abstain (2026-11-20: an all-mirror row returns
         null), the gig's ladder started coming from whichever LATER row
         answered -- the headliner's.

         What that cost, on a cardless two-slot night both priced at $150
         where the venue types $400 into slot 2's Full Band box: the gig
         ladder became Solo/Duo/Trio $150 + Full Band $400, slot 1 stored
         no rungs of its own, and `gig_pay.ladder_for` fell back to the
         gig's -- so a full band booking the OPENER was paid $400. It is
         the 2026-11-16 two-band bug inverted: `save_slot_ladder` protects
         the headliner from the opener, and nothing protected the opener
         from the headliner.

         Slot 2 keeps its figures regardless: `getSlotData` attaches each
         row's own `rowLadder` and `save_slot_ladder` stores whatever
         differs from the gig's. */
      sawBoxes = true;
      var ladder = rowLadder(rows[i]);
      return ladder ? { pay_ladder: ladder } : { pay_ladder: {} };
    }
    /* Fee boxes on screen that price NOTHING is a statement: the venue has
       cleared the ladder, or every box is only mirroring the flat pay. Send
       the empty dict so `gig_pay.save_ladder` writes NULLs.

       2026-11-20, the owner: *"Draft gig on Dec 1, can't change pay to TBD,
       doesn't save values when reopening..."* Returning a bare {} here --
       which is what this did -- meant "say nothing", so the backend left
       the old rungs in place and the gig went on quoting them. There was no
       way to un-price a gig from this form at all.

       A form showing NO boxes still says nothing, and that distinction is
       the reason this is not simply always `{pay_ladder: ...}`: a DJ slot,
       a Door Split slot, or a slot with no lineup ticked has no opinion
       about the ladder, and must not wipe one the venue set on a day when
       the slot looked different. */
    return sawBoxes ? { pay_ladder: {} } : {};
  }

  /* Fill the rungs from a gig being edited, so opening an existing tiered
     gig shows what it actually pays rather than the rate card's current
     idea of it — the gig carries its own snapshot for exactly that reason. */
  /* A slot's rungs as {lineup: dollars-string}, from either shape:
     `pay_solo...pay_full_band` in CENTS (a gig or slot row from the API) or
     `pay_ladder` in DOLLARS (what the form posts, and what a saved template
     stores verbatim in slots_json). Returns null when it carries neither. */
  function _rungsOf(src) {
    if (!src) return null;
    var cols = {"Solo": "pay_solo", "Duo": "pay_duo",
                "Trio": "pay_trio", "Full Band": "pay_full_band"};
    /* A ZERO rung is skipped outright, not written as "" -- the same rule
       `gig_pay.ladder_from_row` applies server-side, and the editor has to
       agree with it or the two disagree about whether a gig has a ladder at
       all. Writing "" instead would be worse than writing "0": `_fillRows`
       clears `data-derived` on every box it writes, so an absent rung would
       come back marked as a price somebody set, and the row would claim to
       price a lineup at nothing. */
    var out = null;
    Object.keys(cols).forEach(function (lineup) {
      var c = src[cols[lineup]];
      if (_isFigure(c)) {
        out = out || {};
        out[lineup] = _money(c);
      }
    });
    if (out) return out;
    if (src.pay_ladder && typeof src.pay_ladder === "object") {
      Object.keys(src.pay_ladder).forEach(function (lineup) {
        var v = src.pay_ladder[lineup];
        if (_isFigure(v)) {
          out = out || {};
          out[lineup] = String(v).replace(/[$,]/g, "").trim();
        }
      });
    }
    return out;
  }

  /* Write each slot's own rungs into its row, falling back to `fallback`
     (the gig's) for a slot that prices nothing itself. Deferred by a tick
     because the rung inputs are built by syncLadder, which the
     MutationObserver below schedules the same way. */
  function _fillRows(slots, fallback) {
    slots = Array.isArray(slots) ? slots : [];
    setTimeout(function () {
      syncAll();
      Array.prototype.forEach.call(
        document.querySelectorAll("#slotList .slot-row"), function (row, i) {
          var map = _rungsOf(slots[i]) || fallback;
          if (!map) return;
          Array.prototype.forEach.call(
            row.querySelectorAll("[data-rung]"), function (inp) {
              var v = map[inp.getAttribute("data-rung")];
              if (v === null || v === undefined) return;
              inp.value = v;
              // A figure that came off the gig (or a saved template) is a
              // price someone set, not a mirror of the flat pay -- so this
              // box stops being derived and the row prices its lineups
              // again. Without this, reopening a tiered gig would read as
              // "nothing typed here" and drop its ladder on the next save.
              inp.removeAttribute("data-derived");
            });
          // These boxes just stopped being mirrors, so drop the sentence
          // that said they were.
          syncRungTitles(row);
          syncRangePill(row);
        });
    }, 0);
  }

  /* A saved template's slots, applied to the rows just built from it. The
     template stores what the form posted, so its figures are already
     dollars; no gig fallback, because applying a template to a blank
     create form has no gig to fall back to and the rate card has already
     prefilled every rung. */
  function fillRows(slots) {
    _fillRows(slots, null);
  }

  function load(gig, slots) {
    if (!gig) return;
    var mapOf = function (src) {
      return {
        "Solo": src.pay_solo, "Duo": src.pay_duo,
        "Trio": src.pay_trio, "Full Band": src.pay_full_band
      };
    };
    var gigMap = mapOf(gig);
    // Per-slot rungs (2026-11-16). A slot that prices itself must reopen
    // showing ITS figures; one that does not shows the gig's. Filling every
    // row from the gig is what used to make the headliner's $400 vanish on
    // the next edit -- it was never stored, so reopening quietly agreed
    // with the gig and the venue had no way to see what had happened.
    var fallback = {};
    Object.keys(gigMap).forEach(function (l) {
      // `_isFigure`, not a null check: a stored ZERO is an absent rung, and
      // letting one in here put an empty string in the map, which
      // `_fillRows` then "wrote" -- un-deriving a box that had nothing in
      // it. Same hole as `_rungsOf` had, one function along.
      if (_isFigure(gigMap[l])) {
        fallback[l] = _money(gigMap[l]);
      }
    });
    _fillRows(slots, Object.keys(fallback).length ? fallback : null);
  }

  async function mount(opts) {
    opts = opts || {};
    _venueId = opts.venueId || window.venueId ||
      new URLSearchParams(location.search).get("venue_id");

    var list = document.getElementById("slotList");
    if (!list) return;

    /* The rate card is PREFILL (job 1) and nothing else. The fee under each
       ticked lineup and the range the pay box then shows are job 2, and they
       belong to the editor whether or not this venue keeps standing fees --
       a venue can want a trio priced differently on ONE night without ever
       filling in a rate card.

       Gating job 2 behind the card is what the owner hit on 2026-11-20 at
       Aztec, whose card is switched off: "choosing lineup turns button on
       but pay doesnt show up immediately underneath. save draft, reopen now
       shows the pay of $0 underneath." Both halves of that are this gate.
       `mount` returned before binding a single listener, so ticking a
       lineup did nothing -- but `load()` on reopen calls `syncAll` directly
       and never consulted the gate, so the fee appeared then. Same gig,
       same tick, two answers, which is the inconsistency to delete rather
       than to pick a side of: "consistency says show the dollar amt
       always, but that means when they are selected too." */
    if (_venueId) {
      try {
        var card = await window.apiGetSafe(
          "/api/venues/" + _venueId + "/rate-card");
        /* `configured` is the SWITCH, not "are there cells". That GET
           deliberately returns a switched-off card's figures, because the
           rate-card FORM has to show a venue what it stored -- "the values
           can be stored but we don't use them". The editor is one of the
           consumers that must not use them, so it drops them here. Leaving
           `_card` set and merely returning (what this did before) meant
           `load()` went on pricing every reopened gig from the figures the
           venue had just switched off. */
        _card = (card && card.configured) ? card : null;
        _defaultCents = _card ? _card.default_pay_cents : null;
        // A card that answered and said "off" is the one case the tooltip
        // can explain, because it is a setting this venue chose and can
        // undo. `has_values` is not the test: a venue that ticked the box
        // and typed nothing has still switched it ON.
        _cardOff = !!(card && !card.configured);
      } catch (err) {
        // No prefill, but still a ladder: a rung with no card figure behind
        // it falls back to the slot's own pay, which is what the venue
        // would have typed there anyway.
        _card = null;
        _defaultCents = null;
        // Unreadable is not "switched off"; see `_rungTitle`.
        _cardOff = false;
      }
    }

    // Delegated, so slot rows added later are covered without touching
    // addSlotRow in a 250KB file.
    list.addEventListener("change", function (e) {
      if (!e.target.closest) return;
      if (e.target.classList.contains("slot-artist-type") ||
          e.target.classList.contains("slot-lineup-cb")) {
        syncRow(e.target.closest(".slot-row"));
      }
    });
    list.addEventListener("input", function (e) {
      if (!e.target.classList) return;
      if (e.target.classList.contains("slot-pay-amount")) {
        e.target.dataset._payTouched = "1";
        // The flat pay is still the one price while every box below only
        // mirrors it, so the boxes follow what is typed here.
        mirrorDerived(e.target.closest(".slot-row"));
      } else if (e.target.classList.contains("slot-pay-rung")) {
        // Typing here makes this box a price of its own, which is what ends
        // the mirroring for the whole row (see `_allDerived`) -- and with
        // it the explanation every box on the row was carrying.
        //
        // ERASING it puts the box BACK to being a mirror (2026-11-20). The
        // owner: *"i put 500 in for full band, then erased it back to TBD.
        // Default stayed at 500."* An empty box states no price, so it has
        // no business being treated as one -- and until it went back to
        // mirroring, erasing the last typed figure left the row
        // permanently "priced" with every box empty, which is why
        // `syncRangePill` never gave the Default Pay field back.
        _reMirrorIfEmpty(e.target);
        syncRungTitles(e.target.closest(".slot-row"));
        // Retype a rung and the range follows it immediately, or the box
        // above would sit there contradicting the figures below it.
        syncRangePill(e.target.closest(".slot-row"));
      }
    });
    list.addEventListener("change", function (e) {
      if (e.target.classList &&
          e.target.classList.contains("slot-door-checkbox")) {
        syncRow(e.target.closest(".slot-row"));
      }
    });

    // Slot rows arrive after this runs -- when the editor opens an existing
    // gig, when the venue adds a slot, when a recurring series or a saved
    // template populates the list. `childList` on #slotList ITSELF (no
    // subtree) sees a row appear without seeing the pill columns this
    // module then builds inside it, so it cannot observe its own writes.
    if (typeof MutationObserver === "function") {
      var pending = null;
      new MutationObserver(function () {
        clearTimeout(pending);
        pending = setTimeout(syncAll, 0);
      }).observe(list, { childList: true });
    }
    syncAll();
  }

  window.gfGigPay = {
    mount: mount,
    load: load,
    payload: payload,
    rowLadder: rowLadder,
    fillRows: fillRows,
    sync: syncAll,
    rateFor: rateFor,
    _state: function () { return { card: _card, defaultCents: _defaultCents }; }
  };
})();
