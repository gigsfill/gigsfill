/* The per-lineup fee inputs in the venue's gig editor, against a real DOM.
 *
 * This exists because the change is DOM surgery on markup rendered by a
 * 252KB file: each lineup pill gets wrapped in a column so its fee can sit
 * underneath it. Get the wrapping wrong and the venue cannot pick lineups
 * at all -- the hidden checkbox inside each <label> is what toggles them,
 * and `.slot-pill:has(input:checked)` is what colors them. String
 * assertions over the source cannot see any of that.
 *
 * The slot-row markup below mirrors venue.create-gigs.js:1282 class for
 * class. Run it with:   node tests/js/gig_pay_ladder_dom.js
 * (needs jsdom: `npm install jsdom`, or NODE_PATH pointing at a copy.)
 * tests/test_per_lineup_pay.py runs it when jsdom resolves and skips when
 * it does not.
 */
const fs = require('fs');
const { JSDOM } = require('jsdom');
const SRC = require('path').resolve(__dirname, '../../app/static/js/gig-pay-ladder.js');
const LINEUPS = ['Solo', 'Duo', 'Trio', 'Full Band'];

// The slot row markup, class for class as venue.create-gigs.js renders it.
function rowHtml(type, checked, pay) {
  return `<div class="slot-row">
    <span class="slot-pay-pill"><span class="slot-pay-symbol">$</span>
      <input type="text" class="slot-pay-amount" value="${pay}"></span>
    <div class="slot-meta-row">
      <select class="slot-artist-type">
        ${['', 'Live Band', 'DJ', 'Trivia Host'].map(t =>
          `<option value="${t}" ${t === type ? 'selected' : ''}>${t || 'Type…'}</option>`).join('')}
      </select>
      <span class="slot-door-pill">
        <span class="slot-door-toggle-btn" role="button">
          <input type="checkbox" class="slot-door-checkbox">
          <span class="slot-door-toggle-text">Door Split</span>
        </span>
      </span>
      <div class="slot-pills-wrap">
        <div class="slot-lineup-row" style="display:${type === 'Live Band' ? 'flex' : 'none'};">
          ${LINEUPS.map(f => `<label class="slot-pill"><input type="checkbox" class="slot-lineup-cb" value="${f}" ${checked.includes(f) ? 'checked' : ''} hidden><span>${f}</span></label>`).join('')}
        </div>
        <div class="slot-styles-row"><label class="slot-pill"><input type="checkbox" class="slot-style-cb" value="Rock" hidden><span>Rock</span></label></div>
      </div>
    </div></div>`;
}

async function boot(type, checked, pay, card) {
  const dom = new JSDOM(`<div id="slotList">${rowHtml(type, checked, pay)}</div>`,
                        { url: 'http://x/app/venue-create-gigs.html?venue_id=1',
                          runScripts: 'dangerously' });
  const win = dom.window;
  win.apiGetSafe = async () => card;
  // A real <script> tag, which is how the page loads it. Neither
  // `new win.Function(src)` nor `win.eval(src)` runs in the window's own
  // scope under jsdom -- the first cannot see `MutationObserver` and the
  // second cannot see `window` -- so either would have quietly skipped code
  // and reported a pass for a feature that never ran.
  const tag = win.document.createElement('script');
  tag.textContent = fs.readFileSync(SRC, 'utf8');
  win.document.body.appendChild(tag);
  await win.gfGigPay.mount({ venueId: 1 });
  return win;
}
const CARD = {
  configured: true, default_pay_cents: 15000,
  live_band: { Solo: 20000, Duo: 20000, Trio: 30000, 'Full Band': 40000 },
  single: { DJ: 25000, 'Trivia Host': 15000 },
};
const rungs = w => Array.from(w.document.querySelectorAll('.slot-pay-rung'))
  .map(i => i.getAttribute('data-rung') + '=' + i.value);
// What the slot's own pay box shows, and what it carries for the save.
const payBox = (w, n = 0) => {
  const pill = w.document.querySelectorAll('.slot-pay-pill:not(.slot-rung-pill)')[n];
  const range = pill.querySelector('.slot-pay-range');
  const amt = pill.querySelector('.slot-pay-amount');
  return {
    shown: range ? range.textContent : amt.value,
    editable: !range && amt.style.display !== 'none',
    saves: amt.value,
  };
};
let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

(async () => {
  // 1. Live Band, all four ticked
  let w = await boot('Live Band', LINEUPS, '200', CARD);
  const d = w.document;
  ok('a fee under each ticked lineup', rungs(w).length === 4, rungs(w).join(' '));
  ok('fees come from the rate card',
     rungs(w).join(' ') === 'Solo=200 Duo=200 Trio=300 Full Band=400', rungs(w).join(' '));
  // the structural question: is the fee really UNDER its own pill?
  const cols = d.querySelectorAll('.slot-lineup-col');
  ok('one column per lineup pill', cols.length === 4);
  let placed = 0, labelled = 0, toggles = 0;
  cols.forEach(c => {
    const pill = c.querySelector('.slot-pill');
    const box  = c.querySelector('.slot-rung-pill');
    if (pill && box && Array.from(c.children).indexOf(pill) <
                       Array.from(c.children).indexOf(box)) placed++;
    const cb = pill && pill.querySelector('input.slot-lineup-cb');
    if (cb) toggles++;
    if (cb && box && box.querySelector('[data-rung]').getAttribute('data-rung') === cb.value) labelled++;
  });
  ok('pill first, fee second in each column', placed === 4);
  ok('each fee is its OWN pill\'s lineup', labelled === 4);
  ok('checkbox still inside its label (toggle intact)', toggles === 4);
  ok('styles pills untouched',
     d.querySelectorAll('.slot-styles-row .slot-lineup-col').length === 0 &&
     d.querySelectorAll('.slot-styles-row .slot-pill').length === 1);
  ok('no separate ladder strip', d.querySelectorAll('.slot-pay-ladder-row').length === 0);
  ok('each fee is the pay pill\'s own green box',
     d.querySelectorAll('.slot-rung-pill.slot-pay-pill').length === 4 &&
     d.querySelectorAll('.slot-rung-pill .slot-pay-symbol').length === 4);
  ok('the pay box shows the range, not one figure',
     payBox(w).shown === '$200 – $400', JSON.stringify(payBox(w)));
  ok('the pay box is not editable while the fees are',
     payBox(w).editable === false);
  ok('the save still gets a parseable number (the lowest rung)',
     payBox(w).saves === '200', payBox(w).saves);
  ok('payload carries the rungs',
     JSON.stringify(w.gfGigPay.payload()) ===
     '{"pay_ladder":{"Solo":"200","Duo":"200","Trio":"300","Full Band":"400"}}',
     JSON.stringify(w.gfGigPay.payload()));

  // 2. idempotent: syncing again must not double-wrap or reset a typed figure
  d.querySelector('[data-rung="Trio"]').value = '325';
  w.gfGigPay.sync(); w.gfGigPay.sync();
  ok('re-sync does not re-wrap', d.querySelectorAll('.slot-lineup-col').length === 4);
  ok('re-sync keeps a typed figure',
     d.querySelector('[data-rung="Trio"]').value === '325');

  ok('retyping a rung moves the range',
     (d.querySelector('[data-rung="Trio"]')
       .dispatchEvent(new w.Event('input', { bubbles: true })),
      payBox(w).shown === '$200 – $400'), payBox(w).shown);
  d.querySelector('[data-rung="Solo"]').value = '150';
  d.querySelector('[data-rung="Solo"]')
   .dispatchEvent(new w.Event('input', { bubbles: true }));
  ok('a cheaper rung lowers the range', payBox(w).shown === '$150 – $400',
     payBox(w).shown);

  // 3. untick a lineup -> its fee goes, the others stay
  const duo = Array.from(d.querySelectorAll('.slot-lineup-cb')).find(c => c.value === 'Duo');
  duo.checked = false;
  duo.dispatchEvent(new w.Event('change', { bubbles: true }));
  ok('unticking removes only that fee',
     rungs(w).join(' ') === 'Solo=150 Trio=325 Full Band=400', rungs(w).join(' '));

  // 4. ONE lineup ticked shows its price under the button too. The venue:
  //    "if i click only one choice we should still show the price under the
  //    button same as when 2 are selected, consistent."
  let w2 = await boot('Live Band', ['Full Band'], '200', CARD);
  ok('one lineup still shows its price under the button',
     rungs(w2).join(' ') === 'Full Band=400', rungs(w2).join(' '));
  ok('one lineup: the pay box shows that figure, not a range',
     payBox(w2).shown === '$400', payBox(w2).shown);
  ok('one lineup: one editable price, under the button',
     payBox(w2).editable === false &&
     w2.document.querySelectorAll('.slot-pay-rung').length === 1);
  ok('one lineup still saves a ladder',
     JSON.stringify(w2.gfGigPay.payload()) === '{"pay_ladder":{"Full Band":"400"}}',
     JSON.stringify(w2.gfGigPay.payload()));

  // 4b. no lineup ticked -> unfinished slot, editable pay box as before
  let w2b = await boot('Live Band', [], '200', CARD);
  ok('no lineup ticked: no fees, pay box editable',
     rungs(w2b).length === 0 && payBox(w2b).editable === true &&
     payBox(w2b).shown === '200', JSON.stringify(payBox(w2b)));
  ok('no lineup ticked: payload silent',
     JSON.stringify(w2b.gfGigPay.payload()) === '{}',
     JSON.stringify(w2b.gfGigPay.payload()));

  // 4c. unticking the last lineup gives the editable box back
  const only = Array.from(w2.document.querySelectorAll('.slot-lineup-cb'))
    .find(c => c.value === 'Full Band');
  only.checked = false;
  only.dispatchEvent(new w2.Event('change', { bubbles: true }));
  ok('unticking the last lineup restores the editable pay box',
     payBox(w2).editable === true && rungs(w2).length === 0,
     JSON.stringify(payBox(w2)));

  // 4d. Door Split owns the pay, so the rungs step aside
  let w2d = await boot('Live Band', LINEUPS, '200', CARD);
  const door = w2d.document.querySelector('.slot-door-checkbox');
  door.checked = true;
  door.dispatchEvent(new w2d.Event('change', { bubbles: true }));
  ok('door split hides the rungs and restores the pay box',
     rungs(w2d).length === 0 && payBox(w2d).editable === true,
     JSON.stringify(payBox(w2d)));

  // 5. DJ -> no lineup fees, pay pill from the single-fee card cell
  let w3 = await boot('DJ', [], '200', CARD);
  ok('DJ gets no lineup fees', rungs(w3).length === 0);
  ok('DJ prefills from the card and stays editable',
     payBox(w3).shown === '250' && payBox(w3).editable === true,
     JSON.stringify(payBox(w3)));

  // 6. a venue whose rate card is switched OFF still gets the ladder, and
  //    gets NONE of the switched-off figures.
  //
  //    Both halves matter. The owner's report, 2026-11-20 at Aztec (card
  //    off): "choosing lineup turns button on but pay doesnt show up
  //    immediately underneath. save draft, reopen now shows the pay of $0
  //    underneath." `mount` used to return before binding a listener, so
  //    the live tick did nothing, while `load()` called `syncAll` anyway --
  //    and priced the rungs off the card the venue had switched off.
  //
  //    The card below is the real GET's shape for a switched-off venue: it
  //    returns the stored cells on purpose, so the rate-card FORM can show
  //    them. A rung reading 200 is the slot's own pay; 150 would be
  //    `default_pay_cents` leaking, 200/300/400 the disabled cells.
  const OFF_CARD = {
    configured: false, default_pay_cents: 15000,
    live_band: { Solo: 20000, Duo: 20000, Trio: 30000, 'Full Band': 40000 },
    single: { DJ: 25000 },
  };
  let w4 = await boot('Live Band', LINEUPS, '200', OFF_CARD);
  ok('card off: the lineup fees still appear',
     rungs(w4).length === 4 &&
     w4.document.querySelectorAll('.slot-lineup-col').length === 4,
     rungs(w4).join(' '));
  ok('card off: every fee comes from the slot, not the retired cells',
     rungs(w4).join(' ') === 'Solo=200 Duo=200 Trio=200 Full Band=200',
     rungs(w4).join(' '));
  // Boxes that only MIRROR the flat pay are not a ladder. So the flat pay
  // field keeps being the one editable price, and the gig stores nothing --
  // otherwise this display fix would quietly move every cardless venue onto
  // per-lineup pricing, lock the only pay input it has, and start asking
  // its artists LINEUP_REQUIRED before they could book.
  ok('card off: the flat pay field is still the one editable price',
     payBox(w4).shown === '200' && payBox(w4).editable === true,
     JSON.stringify(payBox(w4)));
  // `{pay_ladder:{}}`, not a bare `{}`: both mean the gig stores no rungs,
  // but the empty dict CLEARS any it already had, which is what lets a
  // venue get back to one flat price. A bare {} means "say nothing" and was
  // the reason a ladder could not be un-priced at all.
  ok('card off: mirrored fees are not a ladder',
     JSON.stringify(w4.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(w4.gfGigPay.payload()));

  // 6a. editing the flat pay moves the mirrored boxes with it -- or the
  //     screen would show two prices for the same gig.
  const amt4 = w4.document.querySelector('.slot-pay-amount');
  amt4.value = '350';
  amt4.dispatchEvent(new w4.Event('input', { bubbles: true }));
  ok('card off: the fees follow the flat pay as it is typed',
     rungs(w4).join(' ') === 'Solo=350 Duo=350 Trio=350 Full Band=350',
     rungs(w4).join(' '));
  ok('card off: still no ladder after editing the flat pay',
     JSON.stringify(w4.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(w4.gfGigPay.payload()));

  // 6a2. typing into ONE box ends the mirroring for the row: from there it
  //      behaves exactly as a rate-card venue's has since 2026-11-15.
  const trioBox = w4.document.querySelector('.slot-pay-rung[data-rung="Trio"]');
  trioBox.value = '500';
  trioBox.dispatchEvent(new w4.Event('input', { bubbles: true }));
  ok('card off: pricing one lineup makes it a real ladder',
     JSON.stringify(w4.gfGigPay.payload()) ===
       '{"pay_ladder":{"Solo":"350","Duo":"350","Trio":"500","Full Band":"350"}}',
     JSON.stringify(w4.gfGigPay.payload()));
  // ONE priced rung, so one figure -- not a range. The mirrors are not
  // prices (2026-11-20), and counting them was what made the pay field and
  // the mirrors chase each other: the field takes the lowest rung, the
  // mirrors copy the field, so four boxes "held" a figure and erasing the
  // one real one left three mirrors still holding it. 500 is also what the
  // server will store for the blank rungs -- `complete_ladder` fills them
  // from the lowest TYPED rung -- so the screen and the save agree.
  // The field spans what is DISPLAYED: three mirrors at 350 and one
  // typed 500. The owner: *"show the range if multiple pays are
  // displayed."* The mirrors FREEZE at 350 rather than following the
  // field, because `mirrorDerived` only runs while the whole row mirrors
  // -- so the screen and the stored ladder say the same four figures.
  ok('card off: the field spans every figure on screen',
     payBox(w4).shown === '$350 – $500' && payBox(w4).editable === false,
     JSON.stringify(payBox(w4)));
  ok('card off: the mirrors hold their figure once one rung is real',
     rungs(w4).join(' ') === 'Solo=350 Duo=350 Trio=500 Full Band=350',
     rungs(w4).join(' '));

  // TWO priced rungs IS a range. The owner: *"show the range if multiple
  // pays are displayed."*
  const soloBox4 = w4.document.querySelector('.slot-pay-rung[data-rung="Solo"]');
  soloBox4.value = '200';
  soloBox4.dispatchEvent(new w4.Event('input', { bubbles: true }));
  ok('card off: two priced rungs still show the range',
     payBox(w4).shown === '$200 – $500', JSON.stringify(payBox(w4)));
  amt4.value = '999';
  amt4.dispatchEvent(new w4.Event('input', { bubbles: true }));
  ok('card off: the flat pay no longer overwrites a priced row',
     rungs(w4).join(' ') === 'Solo=200 Duo=350 Trio=500 Full Band=350',
     rungs(w4).join(' '));

  // 6b. a DJ slot at a switched-off venue keeps its typed pay: the single
  //     cell is retired too, so there is nothing to prefill from.
  let w4b = await boot('DJ', [], '200', OFF_CARD);
  ok('card off: no single-type prefill either',
     payBox(w4b).shown === '200' && payBox(w4b).editable === true,
     JSON.stringify(payBox(w4b)));

  // 6c. the asymmetry itself. Ticking a lineup live and reopening the gig
  //     have to agree -- that disagreement WAS the bug, and either side
  //     alone can regress without the other noticing.
  let w4c = await boot('Live Band', [], '200', OFF_CARD);
  ok('card off: nothing priced until a lineup is ticked',
     rungs(w4c).length === 0, rungs(w4c).join(' '));
  const trio = w4c.document.querySelector('.slot-lineup-cb[value="Trio"]');
  trio.checked = true;
  trio.dispatchEvent(new w4c.Event('change', { bubbles: true }));
  const live = rungs(w4c).join(' ');
  ok('card off: ticking a lineup prices it immediately',
     live === 'Trio=200', live);
  w4c.gfGigPay.load({});
  await new Promise(r => setTimeout(r, 5));
  ok('card off: reopening the gig says the same thing',
     rungs(w4c).join(' ') === live, rungs(w4c).join(' ') + ' vs ' + live);

  // 6d. no card at all (the GET failed) behaves the same way.
  let w4d = await boot('Live Band', ['Full Band'], '200', null);
  ok('no card at all: the fee still appears, from the slot',
     rungs(w4d).join(' ') === 'Full Band=200', rungs(w4d).join(' '));

  // 7b. a slot row that arrives AFTER mount (editor opening an existing
  //     gig, "Add Slot", a recurring series populating the list) must get
  //     its fees without the venue touching anything.
  let w6 = await boot('Live Band', LINEUPS, '200', CARD);
  const list6 = w6.document.getElementById('slotList');
  const extra = w6.document.createElement('div');
  extra.innerHTML = rowHtml('Live Band', ['Solo', 'Full Band'], '200');
  list6.appendChild(extra.firstChild);
  await new Promise(r => setTimeout(r, 10));
  ok('a row added after mount gets its fees',
     w6.document.querySelectorAll('.slot-row')[1]
       .querySelectorAll('.slot-pay-rung').length === 2,
     rungs(w6).join(' '));

  // 7c. that observer must not react to its own writes.
  let w7 = await boot('Live Band', LINEUPS, '200', CARD);
  await new Promise(r => setTimeout(r, 20));
  ok('no runaway re-wrapping from the observer',
     w7.document.querySelectorAll('.slot-lineup-col').length === 4,
     w7.document.querySelectorAll('.slot-lineup-col').length);

  // 6e. four-figure fees read as money, not as a digit run. 2026-11-20, the
  //     owner: "force the spacing to absorb five digits with comma, so it
  //     look nice always." The slot's own pay field has had an ATM-style
  //     live formatter from the start, so "10000" in a fee box sat directly
  //     under "10,000.00" in the pay pill -- the same money, printed two
  //     ways on one row. The width that holds this shape is pinned in
  //     venue-create-gigs.html, which jsdom cannot measure; what it CAN
  //     check is that nothing wider than that shape is ever written here.
  const BIG = {
    configured: true, default_pay_cents: 1000000,
    live_band: { Solo: 1000000, Duo: 1000000, Trio: 1500000,
                 'Full Band': 2000000 },
    single: {},
  };
  let w8 = await boot('Live Band', LINEUPS, '10,000.00', BIG);
  ok('a four-figure fee carries its comma',
     rungs(w8).join(' ') ===
       'Solo=10,000 Duo=10,000 Trio=15,000 Full Band=20,000',
     rungs(w8).join(' '));
  ok('and the range does too',
     payBox(w8).shown === '$10,000 – $20,000', payBox(w8).shown);
  ok('a comma never reaches the save as part of the number',
     JSON.stringify(w8.gfGigPay.payload()) ===
       '{"pay_ladder":{"Solo":"10000","Duo":"10000","Trio":"15000",' +
       '"Full Band":"20000"}}',
     JSON.stringify(w8.gfGigPay.payload()));
  ok('the hidden flat figure stays parseable',
     !isNaN(parseFloat(payBox(w8).saves.replace(/,/g, ''))),
     payBox(w8).saves);

  // 6f. the same for a MIRRORED box, which copies the pay field verbatim --
  //     the one path that could carry the ATM formatter's ".00" through.
  let w9 = await boot('Live Band', ['Full Band'], '10,000.00', OFF_CARD);
  ok('a mirrored fee is reformatted, not copied',
     rungs(w9).join(' ') === 'Full Band=10,000', rungs(w9).join(' '));
  const amt9 = w9.document.querySelector('.slot-pay-amount');
  amt9.value = '7,500.50';
  amt9.dispatchEvent(new w9.Event('input', { bubbles: true }));
  ok('real cents survive the reformat',
     rungs(w9).join(' ') === 'Full Band=7,500.50', rungs(w9).join(' '));

  // ── TBD is the ABSENCE of a price. $0 is a price. ────────────────────
  //
  // 2026-11-20, the owner: "for blank pay fields show TBD" -- then, the
  // same day, the correction that defines the whole feature: "i think 0
  // should be a legitimate value. maybe charity gig so both agree on 0 gig
  // fee... TBD means artist knows no price set yet, or venue uses ticket
  // system so nobody lnows until show is over and they count the door."
  //
  // So these are three states, not two, and the first version of this block
  // tested the wrong rule -- it folded a charity night in with a night
  // nobody has priced, which are the two things a venue most needs told
  // apart. Every check below is about keeping them separate.
  const ph = w => Array.from(w.document.querySelectorAll('.slot-pay-rung'))
    .map(i => i.getAttribute('data-rung') + '=' + (i.getAttribute('placeholder') || ''));

  // 6g. NOTHING SET. Aztec's shape: card off, and no Default Pay, so the
  //     flat field itself arrives empty (that is `getDefaultSlotPay`).
  let wz = await boot('Live Band', LINEUPS, '',
                      {configured: false, default_pay_cents: 0,
                       live_band: {}, single: {}});
  ok('nothing set: the boxes are empty',
     rungs(wz).join(' ') === 'Solo= Duo= Trio= Full Band=',
     rungs(wz).join(' '));
  ok('nothing set: and they say TBD',
     ph(wz).join(' ') === 'Solo=TBD Duo=TBD Trio=TBD Full Band=TBD',
     ph(wz).join(' '));
  ok('nothing set: nothing is saved as a price',
     JSON.stringify(wz.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(wz.gfGigPay.payload()));
  ok('nothing set: the flat field stays editable, not a $0 range',
     wz.document.querySelector('.slot-pay-range') === null &&
     payBox(wz).editable === true, JSON.stringify(payBox(wz)));
  // And it fills in the moment there IS a figure.
  const amtz = wz.document.querySelector('.slot-pay-amount');
  amtz.value = '250';
  amtz.dispatchEvent(new wz.Event('input', { bubbles: true }));
  ok('nothing set: a figure typed into the flat field fills every box',
     rungs(wz).join(' ') === 'Solo=250 Duo=250 Trio=250 Full Band=250',
     rungs(wz).join(' '));

  // 6g2. A CHARITY NIGHT. The flat field says zero, and zero is an answer,
  //      so the boxes say zero too -- not TBD. This is the case the first
  //      version of this suite got backwards.
  let wc = await boot('Live Band', LINEUPS, '0.00',
                      {configured: false, default_pay_cents: 0,
                       live_band: {}, single: {}});
  ok('a charity night shows $0, not TBD',
     rungs(wc).join(' ') === 'Solo=0 Duo=0 Trio=0 Full Band=0',
     rungs(wc).join(' '));
  ok('a charity night is still one flat price, not a ladder',
     JSON.stringify(wc.gfGigPay.payload()) === '{"pay_ladder":{}}' &&
     payBox(wc).editable === true,
     JSON.stringify(wc.gfGigPay.payload()) + ' ' + JSON.stringify(payBox(wc)));

  // 6h. A rate-card cell of zero is a fee the venue SET -- "I pay solos
  //     nothing" is a policy, however unusual -- so it shows, and it is not
  //     a mirror of anything. A cell left blank falls back to Default Pay.
  let wz2 = await boot('Live Band', ['Solo', 'Trio'], '0.00', {
    configured: true, default_pay_cents: 0,
    live_band: {Solo: 0, Duo: 0, Trio: 30000, 'Full Band': 0}, single: {}});
  ok('a zero rate-card cell shows its figure, like any other',
     rungs(wz2).join(' ') === 'Solo=0 Trio=300', rungs(wz2).join(' '));
  ok('and it is a real rung, so the gig prices by lineup',
     JSON.stringify(wz2.gfGigPay.payload()) ===
       '{"pay_ladder":{"Solo":"0","Trio":"300"}}',
     JSON.stringify(wz2.gfGigPay.payload()));

  // 6i. A gig that STORED zero rungs reopens showing them, and the flat pay
  //     must not overwrite them. This is the editor agreeing with
  //     `gig_pay.ladder_from_row`, where NULL is the absence and 0 is free;
  //     disagreeing in this direction silently re-prices a charity night at
  //     the venue's standing rate.
  let wz3 = await boot('Live Band', ['Solo', 'Full Band'], '0.00', OFF_CARD);
  wz3.gfGigPay.load({pay_solo: 0, pay_duo: 0, pay_trio: 0, pay_full_band: 0});
  await new Promise(r => setTimeout(r, 5));
  ok('a stored zero rung reopens as $0',
     rungs(wz3).join(' ') === 'Solo=0 Full Band=0', rungs(wz3).join(' '));
  ok('and re-saving keeps it',
     JSON.stringify(wz3.gfGigPay.payload()) ===
       '{"pay_ladder":{"Solo":"0","Full Band":"0"}}',
     JSON.stringify(wz3.gfGigPay.payload()));
  const amtz3 = wz3.document.querySelector('.slot-pay-amount');
  amtz3.value = '300';
  amtz3.dispatchEvent(new wz3.Event('input', { bubbles: true }));
  ok('the flat pay does not overwrite a rung the venue set to zero',
     rungs(wz3).join(' ') === 'Solo=0 Full Band=0', rungs(wz3).join(' '));

  // 6j. An ABSENT rung (NULL, which is what every gig in the database
  //     actually carries) with nothing in the flat field: TBD, and no
  //     ladder. The one case that must not be confused with 6i.
  let wz4 = await boot('Live Band', ['Solo', 'Full Band'], '', OFF_CARD);
  wz4.gfGigPay.load({pay_solo: null, pay_duo: null,
                     pay_trio: null, pay_full_band: null});
  await new Promise(r => setTimeout(r, 5));
  ok('an absent rung with no flat pay stays TBD',
     rungs(wz4).join(' ') === 'Solo= Full Band=' &&
     ph(wz4).join(' ') === 'Solo=TBD Full Band=TBD', rungs(wz4).join(' '));
  ok('and it is still following the flat pay, so a figure reaches it',
     (function () {
       const a = wz4.document.querySelector('.slot-pay-amount');
       a.value = '300';
       a.dispatchEvent(new wz4.Event('input', { bubbles: true }));
       return rungs(wz4).join(' ') === 'Solo=300 Full Band=300';
     })(), rungs(wz4).join(' '));

  // ── clearing the ladder ──────────────────────────────────────────────
  //
  // 2026-11-20, the owner: "Draft gig on Dec 1, can't change pay to TBD,
  // doesn't save values when reopening..." `payload()` returned a bare {}
  // when no row priced anything, and {} means "say nothing" to
  // `gig_pay.save_ladder` -- which then left the old rungs in place. There
  // was no way to un-price a gig from this form.
  //
  // So: boxes on screen that price nothing -> {pay_ladder: {}} (clear).
  // No boxes at all -> {} (say nothing).
  let wc1 = await boot('Live Band', ['Solo', 'Full Band'], '200', CARD);
  ok('a priced row still sends its rungs',
     JSON.stringify(wc1.gfGigPay.payload()) ===
       '{"pay_ladder":{"Solo":"200","Full Band":"400"}}',
     JSON.stringify(wc1.gfGigPay.payload()));

  // Clear both boxes by hand, the way a venue would.
  Array.from(wc1.document.querySelectorAll('.slot-pay-rung')).forEach(i => {
    i.value = '';
    i.dispatchEvent(new wc1.Event('input', { bubbles: true }));
  });
  ok('emptying every box clears the ladder',
     JSON.stringify(wc1.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(wc1.gfGigPay.payload()));

  // A row whose boxes only MIRROR the flat pay is not a ladder either, and
  // saying so is how a venue gets back to one flat price.
  let wc2 = await boot('Live Band', LINEUPS, '200', OFF_CARD);
  ok('a row of mirrors clears the ladder',
     JSON.stringify(wc2.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(wc2.gfGigPay.payload()));

  // No boxes on screen: the form has no opinion. This is the case that
  // must NOT send an empty ladder, or a DJ slot would wipe the rungs a
  // venue set while the slot was a band.
  let wc3 = await boot('DJ', [], '200', CARD);
  ok('a slot with no fee boxes says nothing',
     JSON.stringify(wc3.gfGigPay.payload()) === '{}',
     JSON.stringify(wc3.gfGigPay.payload()));
  let wc4 = await boot('Live Band', [], '200', CARD);
  ok('a band slot with no lineup ticked says nothing',
     JSON.stringify(wc4.gfGigPay.payload()) === '{}',
     JSON.stringify(wc4.gfGigPay.payload()));

  // ── erase a rung and the Default Pay comes back ───────────────────────
  //
  // 2026-11-20, the owner, twice in a row:
  //   *"creating a gig on Aztec calendar, set everything to TBD, added slot
  //   2, pay is 500 for slot 1 for default and solo and duo. wtf? should
  //   just be TBD, that's what i set."*
  //   *"i put 500 in for full band, then erased it back to TBD. Default
  //   stayed at 500. default should follow solo-full band, and show the
  //   range if multiple pays are displayed."*
  //
  // Two defects, both mine, both from the same afternoon. `rateFor` filled
  // a blank cell from Default Pay, which was harmless only while `_card`
  // was null for a cardless venue -- removing the rate-card switch made
  // `configured` always true, so every venue started getting REAL rungs it
  // had never priced. And `syncRangePill` restored the flat field's
  // visibility but not its VALUE, so the lowest rung it had written stayed
  // in the box the venue had just cleared.
  //
  // AZTEC'S EXACT SHAPE: no rate card, and no Default Pay at all.
  const AZTEC = {configured: true, default_pay_cents: null,
                 live_band: {Solo: null, Duo: null, Trio: null,
                             'Full Band': null},
                 single: {DJ: null}};
  let wa = await boot('Live Band', LINEUPS, '', AZTEC);
  ok('Aztec: a fresh slot is TBD on every box',
     rungs(wa).join(' ') === 'Solo= Duo= Trio= Full Band=' &&
     payBox(wa).editable === true, rungs(wa).join(' '));
  ok('Aztec: and nothing is stored',
     JSON.stringify(wa.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(wa.gfGigPay.payload()));

  // Type 500 into Full Band...
  const fb = wa.document.querySelector('.slot-pay-rung[data-rung="Full Band"]');
  fb.value = '500';
  fb.dispatchEvent(new wa.Event('input', { bubbles: true }));
  ok('Aztec: the typed figure takes over the Default Pay box',
     payBox(wa).shown === '$500', JSON.stringify(payBox(wa)));

  // ...then erase it back to TBD. THIS is the reported bug.
  fb.value = '';
  fb.dispatchEvent(new wa.Event('input', { bubbles: true }));
  ok('Aztec: erasing it gives the Default Pay box back, empty',
     payBox(wa).shown === '' && payBox(wa).editable === true,
     JSON.stringify(payBox(wa)));
  ok('Aztec: and every box is TBD again',
     rungs(wa).join(' ') === 'Solo= Duo= Trio= Full Band=',
     rungs(wa).join(' '));
  ok('Aztec: with no ladder left behind',
     JSON.stringify(wa.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(wa.gfGigPay.payload()));

  // A venue WITH a Default Pay gets its own figure back, not a blank.
  let wb = await boot('Live Band', LINEUPS, '350', AZTEC);
  const fb2 = wb.document.querySelector('.slot-pay-rung[data-rung="Full Band"]');
  fb2.value = '500';
  fb2.dispatchEvent(new wb.Event('input', { bubbles: true }));
  // A range, because the three mirrors still display 350 -- the field
  // spans what is on screen, which is the owner's own rule.
  ok('a priced rung takes the field over as a range',
     payBox(wb).shown === '$350 – $500' && payBox(wb).editable === false,
     JSON.stringify(payBox(wb)));
  fb2.value = '';
  fb2.dispatchEvent(new wb.Event('input', { bubbles: true }));
  ok("erasing it restores the venue's OWN figure, not the rung's",
     payBox(wb).shown === '350' && payBox(wb).editable === true,
     JSON.stringify(payBox(wb)));

  // And adding a second slot must not re-price the first.
  let wc0 = await boot('Live Band', LINEUPS, '', AZTEC);
  const listA = wc0.document.getElementById('slotList');
  const extraA = wc0.document.createElement('div');
  extraA.innerHTML = rowHtml('Live Band', LINEUPS, '');
  listA.appendChild(extraA.firstChild);
  await new Promise(r => setTimeout(r, 10));
  ok('Aztec: adding slot 2 leaves slot 1 at TBD',
     Array.from(wc0.document.querySelectorAll('.slot-pay-rung'))
       .every(i => i.value === ''),
     Array.from(wc0.document.querySelectorAll('.slot-pay-rung'))
       .map(i => i.value).join('|'));
  ok('Aztec: and both pay boxes stay editable and empty',
     payBox(wc0, 0).shown === '' && payBox(wc0, 1).shown === '',
     JSON.stringify([payBox(wc0, 0), payBox(wc0, 1)]));

  // 6k. A VENUE WITH A DEFAULT PAY AND NO PRICED LINEUPS. This is the
  //     shape that produced the report, and the one the first fix did not
  //     cover: `default_pay_cents` is a FIGURE, so `rateFor`'s old
  //     `_defaultCents` fallback handed every blank cell a real rung of
  //     $500 -- not a mirror. Three things followed: clearing the flat pay
  //     no longer cleared them, `syncRangePill` wrote 500 back into the box
  //     the venue had just erased, and the gig would have stored a $500
  //     ladder it was never given.
  const HAS_DEFAULT = {configured: true, default_pay_cents: 50000,
                       live_band: {Solo: null, Duo: null, Trio: null,
                                   'Full Band': null},
                       single: {DJ: null}};
  let wd = await boot('Live Band', LINEUPS, '500', HAS_DEFAULT);
  ok('a $500 default with no priced lineups: the boxes are MIRRORS',
     Array.from(wd.document.querySelectorAll('.slot-pay-rung'))
       .every(i => i.getAttribute('data-derived') === '1'),
     Array.from(wd.document.querySelectorAll('.slot-pay-rung'))
       .map(i => i.getAttribute('data-derived')).join('|'));
  ok('...so nothing is stored as a ladder',
     JSON.stringify(wd.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(wd.gfGigPay.payload()));
  ok('...and the flat pay stays the one editable figure',
     payBox(wd).shown === '500' && payBox(wd).editable === true,
     JSON.stringify(payBox(wd)));

  // Clearing the Default Pay must clear all four, which is only possible
  // because they are mirrors.
  const amtd = wd.document.querySelector('.slot-pay-amount');
  amtd.value = '';
  amtd.dispatchEvent(new wd.Event('input', { bubbles: true }));
  ok('clearing a $500 default takes every box to TBD',
     rungs(wd).join(' ') === 'Solo= Duo= Trio= Full Band=' &&
     payBox(wd).editable === true, rungs(wd).join(' '));
  ok('...with no ladder left behind',
     JSON.stringify(wd.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(wd.gfGigPay.payload()));

  // ── the opener must not inherit the headliner's fee ──────────────────
  //
  // The money bug this suite exists to stop, in its newest form. `payload()`
  // used to return the first row that HAD a ladder; once an all-mirror row
  // could abstain (the 2026-11-20 mirroring rule), the GIG's ladder started
  // coming from whichever later row answered -- the headliner's -- and the
  // opener, storing no rungs of its own, fell back to it. A full band
  // booking a $150 opener was paid the headliner's $400.
  let wo = await boot('Live Band', LINEUPS, '150', OFF_CARD);
  const listO = wo.document.getElementById('slotList');
  const extraO = wo.document.createElement('div');
  extraO.innerHTML = rowHtml('Live Band', LINEUPS, '150');
  listO.appendChild(extraO.firstChild);
  await new Promise(r => setTimeout(r, 10));
  const rowsO = wo.document.querySelectorAll('.slot-row');
  ok('two cardless rows: both start as mirrors',
     rowsO.length === 2 &&
     wo.document.querySelectorAll('.slot-pay-rung').length === 8,
     rowsO.length + ' rows');

  // The venue prices ONLY the headliner's full band.
  const hdr = rowsO[1].querySelector('.slot-pay-rung[data-rung="Full Band"]');
  hdr.value = '400';
  hdr.dispatchEvent(new wo.Event('input', { bubbles: true }));

  ok('the gig ladder comes from slot 1, which prices nothing',
     JSON.stringify(wo.gfGigPay.payload()) === '{"pay_ladder":{}}',
     JSON.stringify(wo.gfGigPay.payload()));
  ok('and the headliner keeps its own figures',
     JSON.stringify(wo.gfGigPay.rowLadder(rowsO[1])) ===
       '{"Solo":"150","Duo":"150","Trio":"150","Full Band":"400"}',
     JSON.stringify(wo.gfGigPay.rowLadder(rowsO[1])));
  ok('the opener still prices nothing of its own',
     wo.gfGigPay.rowLadder(rowsO[0]) === null,
     JSON.stringify(wo.gfGigPay.rowLadder(rowsO[0])));

  // And when slot 1 IS the priced one, the gig takes its ladder as before.
  let wo2 = await boot('Live Band', LINEUPS, '150', OFF_CARD);
  const op = wo2.document.querySelector('.slot-pay-rung[data-rung="Trio"]');
  op.value = '275';
  op.dispatchEvent(new wo2.Event('input', { bubbles: true }));
  ok('slot 1 pricing something still sets the gig ladder',
     JSON.stringify(wo2.gfGigPay.payload()) ===
       '{"pay_ladder":{"Solo":"150","Duo":"150","Trio":"275","Full Band":"150"}}',
     JSON.stringify(wo2.gfGigPay.payload()));

  // ── the hover text ───────────────────────────────────────────────────
  //
  // The owner: "what about adding hover text over these pay fields that
  // alerts user why all of them are always the same. because their setting
  // in venue edit is turned off, meaning they just use default pay for
  // everything." Four boxes reading one figure look like a bug, and the
  // reason lives on another page -- so the box names the control.
  const tips = w => Array.from(w.document.querySelectorAll('.slot-pay-rung'))
    .map(i => i.getAttribute('title') || '');

  let wt = await boot('Live Band', LINEUPS, '200', OFF_CARD);
  ok('card off: every box explains why they match',
     tips(wt).every(t => /switched off/.test(t) && /Pay by Lineup/.test(t)),
     JSON.stringify(tips(wt)[0]));
  ok('card off: and still says which lineup it is',
     tips(wt).map(t => t.split('.')[0]).join(' | ') ===
       'What this gig pays a Solo | What this gig pays a Duo | ' +
       'What this gig pays a Trio | What this gig pays a Full Band',
     JSON.stringify(tips(wt).map(t => t.split('.')[0])));

  // A card that answered "on" needs no explanation: the figures differ
  // because the venue set them.
  let wt2 = await boot('Live Band', LINEUPS, '200', CARD);
  ok('card on: no explanation, because there is nothing to explain',
     tips(wt2).every(t => !/switched off/.test(t)), JSON.stringify(tips(wt2)));

  // A card that is ON can still leave a box mirroring: a blank cell falls
  // back to Default Pay, and a venue with no Default Pay either has nothing
  // behind that rung at all. The box is derived, so it gets the sentence --
  // but it must not be the "switched off" one, because the box IS ticked.
  // This is the one case that tells `_cardOff` apart from "any card".
  let wt4 = await boot('Live Band', ['Solo', 'Trio'], '200', {
    configured: true, default_pay_cents: null,
    live_band: {Trio: 30000}, single: {}});
  ok('card on with a blank cell: explained, but not as switched off',
     /Default Pay/.test(tips(wt4)[0]) && !/switched off/.test(tips(wt4)[0]),
     JSON.stringify(tips(wt4)[0]));
  ok('card on with a blank cell: the priced one is left alone',
     tips(wt4)[1] === 'What this gig pays a Trio', tips(wt4)[1]);

  // An unreadable card is NOT a venue decision, so the tooltip must not
  // claim one was made -- it says what the figure is instead.
  let wt3 = await boot('Live Band', LINEUPS, '200', null);
  ok('no card at all: says what the figure is, not that a box was unticked',
     tips(wt3).every(t => !/switched off/.test(t) && /Default Pay/.test(t)),
     JSON.stringify(tips(wt3)[0]));

  // And the sentence has to GO when it stops being true.
  const trioT = wt.document.querySelector('.slot-pay-rung[data-rung="Trio"]');
  trioT.value = '500';
  trioT.dispatchEvent(new wt.Event('input', { bubbles: true }));
  ok('a box with its own figure drops the explanation',
     !/switched off/.test(tips(wt)[2]), tips(wt)[2]);
  ok('but its unpriced neighbors keep it',
     /switched off/.test(tips(wt)[0]), tips(wt)[0]);

  // 7. editing an existing gig: rungs show the GIG's ladder, not the card's
  let w5 = await boot('Live Band', LINEUPS, '200', CARD);
  w5.gfGigPay.load({ pay_solo: 25000, pay_duo: 25000, pay_trio: 35000, pay_full_band: 50000 });
  await new Promise(r => setTimeout(r, 5));
  ok('load() shows the gig\'s own figures',
     rungs(w5).join(' ') === 'Solo=250 Duo=250 Trio=350 Full Band=500', rungs(w5).join(' '));
  ok('load() moves the range to the gig\'s own figures',
     payBox(w5).shown === '$250 – $500', payBox(w5).shown);
  // A figure that came off the gig is a price someone set, so reopening and
  // re-saving must keep it. If `load` left the boxes marked as mirrors, the
  // next save would drop the whole ladder as "nothing typed".
  ok('load()\'s figures survive the next save',
     JSON.stringify(w5.gfGigPay.payload()) ===
       '{"pay_ladder":{"Solo":"250","Duo":"250","Trio":"350","Full Band":"500"}}',
     JSON.stringify(w5.gfGigPay.payload()));

  // 7d. the same gig at a venue with NO card. This is the reopen half of
  //     the owner's report, and the half that must not lose money: the gig
  //     prices its lineups, so those figures are real however the venue
  //     keeps its standing fees.
  let w5b = await boot('Live Band', LINEUPS, '200', OFF_CARD);
  w5b.gfGigPay.load({ pay_solo: 25000, pay_duo: 25000,
                      pay_trio: 35000, pay_full_band: 50000 });
  await new Promise(r => setTimeout(r, 5));
  ok('card off: a gig that prices its lineups reopens priced',
     rungs(w5b).join(' ') === 'Solo=250 Duo=250 Trio=350 Full Band=500' &&
     payBox(w5b).shown === '$250 – $500', rungs(w5b).join(' '));
  ok('card off: and re-saving keeps that ladder',
     JSON.stringify(w5b.gfGigPay.payload()) ===
       '{"pay_ladder":{"Solo":"250","Duo":"250","Trio":"350","Full Band":"500"}}',
     JSON.stringify(w5b.gfGigPay.payload()));
})();
