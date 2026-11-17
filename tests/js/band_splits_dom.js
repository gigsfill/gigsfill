/**
 * The band-splits panel and the self-pay status dropdown, driven in jsdom
 * against the REAL app/static/js/band-splits.js and the REAL earnings-table
 * renderer in artist-stripe-payment.js.
 *
 * 2026-11-17, the owner: *"Status should be user assignable so they can keep
 * track if the venue paid them or not"*, and *"give the band manager an easy
 * way to calculate and track payments to band members after payment has been
 * made. None of this is required, just a tool for them."*
 *
 * The arithmetic is what this file is mostly about: a ledger that is a cent
 * out is a ledger nobody uses twice.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const PAY_JS = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-stripe-payment.js'), 'utf8');
const SPLITS_JS = fs.readFileSync(
  path.join(ROOT, 'app/static/js/band-splits.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

const SELF_PAY_TXN = {
  gig_id: 403, gig_date: '2026-11-10', venue_name: 'The Room',
  resolved_venue_id: 402, amount_cents: 30000, artist_payout_cents: 30000,
  transaction_type: 'self_pay_fee', status: 'fee_accrued',
  self_paid: true, payer: 'self_pay', tracked_status: 'pending',
};
const GIGSFILL_TXN = {
  gig_id: 404, gig_date: '2026-11-11', venue_name: 'Other Room',
  resolved_venue_id: 402, amount_cents: 40000, artist_payout_cents: 40000,
  transaction_type: 'artist_payout', status: 'paid', self_paid: false,
};

function build(opts) {
  opts = opts || {};
  const dom = new JSDOM(
    '<!doctype html><html><body><div id="artistEarningsHistory"></div></body></html>',
    { url: 'https://gigsfill.com/app/artist-book-gigs.html?artist_id=401',
      runScripts: 'outside-only', pretendToBeVisual: true });
  const w = dom.window;
  const calls = [];
  w.getArtistId = () => 401;
  w.modals = [];
  w.showStyledModal = function (title, body, buttons) {
    w.modals.push({ title, body, buttons });
  };
  let splitRows = opts.rows !== undefined ? opts.rows : null;
  let tips = opts.tips_cents || 0;
  w.fetch = async (url, o) => {
    calls.push({ url, opts: o || {} });
    const method = (o && o.method) || 'GET';
    if (url.indexOf('/transactions') > -1) {
      return { ok: true, json: async () => (opts.txns || [SELF_PAY_TXN]) };
    }
    if (url.indexOf('/splits/start') > -1 || url.indexOf('/splits') > -1) {
      if (method === 'PUT') {
        const sent = JSON.parse(o.body).rows;
        splitRows = sent.map((r, i) => Object.assign({ id: i + 1 }, r));
        if (opts.saveFails) {
          return { ok: false, json: async () => ({ detail: 'Nope, said the server.' }) };
        }
      } else if (splitRows === null) {
        // What POST /start answers the first time: an even split of the
        // roster, laid out by the server.
        splitRows = [
          { id: 1, member_id: 11, name: 'Dana Player', payment_method: 'venmo',
            payment_handle: '', percent: 50, amount_cents: 15000, paid: 0,
            paid_date: null },
          { id: 2, member_id: 12, name: 'Sam Player', payment_method: 'venmo',
            payment_handle: '', percent: 50, amount_cents: 15000, paid: 0,
            paid_date: null },
        ];
      }
      if (opts.openFails) {
        return { ok: false, json: async () => ({ detail: 'That gig is not yours.' }) };
      }
      const rows = splitRows || [];
      const pay = opts.pay_cents !== undefined ? opts.pay_cents : 30000;
      if (method === 'PUT') {
        const sentTips = JSON.parse(o.body).tips_cents;
        if (sentTips !== undefined) tips = Number(sentTips) || 0;
      }
      return { ok: true, json: async () => ({
        gig_pay_cents: pay,
        tips_cents: tips,
        divide_cents: pay + tips,
        rows,
        total_percent: rows.reduce((a, r) => a + (Number(r.percent) || 0), 0),
        total_cents: rows.reduce((a, r) => a + (Number(r.amount_cents) || 0), 0),
        methods: [{ value: 'venmo', label: 'Venmo' },
                  { value: 'paypal', label: 'PayPal' },
                  { value: 'cashapp', label: 'Cash App' },
                  { value: 'other', label: 'Other' }],
      }) };
    }
    if (url.indexOf('/band-members') > -1) {
      if (method === 'DELETE') return { ok: true, json: async () => ({ ok: true }) };
      return { ok: true, json: async () => ({
        members: opts.roster || [],
        methods: [{ value: 'venmo', label: 'Venmo' }] }) };
    }
    if (url.indexOf('/payment-status') > -1) {
      if (opts.statusFails) {
        return { ok: false, json: async () => ({
          detail: 'GigsFill pays you for this gig.' }) };
      }
      return { ok: true, json: async () => ({ ok: true, status: JSON.parse(o.body).status }) };
    }
    return { ok: true, json: async () => ({}) };
  };
  w.eval(PAY_JS);
  w.eval(SPLITS_JS);
  return { w, calls, sent: () => splitRows };
}

const sleep = () => new Promise(r => setTimeout(r, 0));

function panelText(w, gigId) {
  const el = w.document.getElementById('splitsBody-' + gigId);
  return el ? el.textContent : '';
}
// `tbody tr` would also match the header row, so the member rows carry
// their own class -- the same reason the renderer uses it.
function memberRows(w, gigId) {
  const body = w.document.getElementById('splitsBody-' + gigId);
  return body ? body.querySelectorAll('tr.gf-split-row') : [];
}
function rowInputs(w, gigId, nth) {
  const tr = memberRows(w, gigId)[nth];
  return tr ? tr.querySelectorAll('input') : [];
}
function pctInput(w, gigId, nth) {
  const tr = memberRows(w, gigId)[nth];
  return tr ? tr.querySelector('td:nth-child(4) input') : null;
}
function amtInput(w, gigId, nth) {
  const tr = memberRows(w, gigId)[nth];
  return tr ? tr.querySelector('td:nth-child(5) input') : null;
}

(async () => {
  console.log('\n— a Venue Pays gig on Earnings History —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    const html = w.document.getElementById('artistEarningsHistory').innerHTML;
    check('the gig is listed at all', html.indexOf('The Room') > -1,
          'the bug underneath the request: these rows were filtered out');
    check('Gig Pay is the full fee', html.indexOf('$300.00') > -1);
    check('Platform Fee is zero', html.indexOf('$0.00') > -1);
    const sel = w.document.querySelector('#artistEarningsHistory select');
    check('the status is a dropdown', !!sel);
    check('defaulting to Pending', sel && sel.value === 'pending',
          'the owner: "Pending (should be default)"');
    const opts = Array.from(sel.options).map(o => o.textContent);
    check('with the two states on it',
          opts.join('|') === 'Pending|Mark as Paid', opts.join('|'));
    check('and it says who pays',
          html.indexOf('Venue pays you') > -1);
    // What the Status column sorts on and what the CSV/PDF export prints --
    // "Processing" there would claim GigsFill is doing something with money
    // it never touches.
    const row = (w._artistEarnData || [])[0];
    check('the exported status is the act\u2019s own, not "Processing"',
          row.status === 'Pending \u2014 venue pays', row.status);
    check('and the platform fee is zero', row.platform_fee === 0);
    check('with the whole fee as Total Paid', row.total_paid === 300);
  }

  console.log('\n— once the venue has paid —');
  {
    const { w } = build({ txns: [Object.assign({}, SELF_PAY_TXN,
                                               { tracked_status: 'paid' })] });
    await w.loadArtistEarningsHistory();
    check('the dropdown shows it', w.document
      .querySelector('#artistEarningsHistory select').value === 'paid');
    check('the row says so',
          w.document.getElementById('artistEarningsHistory').innerHTML
            .indexOf('Venue paid') > -1);
    check('and the export reads Paid by venue',
          (w._artistEarnData || [])[0].status === 'Paid by venue');
  }

  console.log('\n— a gig GigsFill pays —');
  {
    const { w } = build({ txns: [GIGSFILL_TXN] });
    await w.loadArtistEarningsHistory();
    const html = w.document.getElementById('artistEarningsHistory').innerHTML;
    check('no status dropdown',
          !w.document.querySelector('#artistEarningsHistory select'),
          'its status is a fact, not a preference');
    check('but the splits tool is still offered',
          html.indexOf('artistToggleSplits(404)') > -1,
          'a GigsFill-paid gig still has to be divided among the band');
  }

  console.log('\n— marking the venue paid —');
  {
    const { w, calls } = build({});
    await w.loadArtistEarningsHistory();
    const sel = w.document.querySelector('#artistEarningsHistory select');
    sel.value = 'paid';
    await w.artistEarnStatusPick(sel, 403);
    await sleep();
    const put = calls.filter(c => c.url.indexOf('/payment-status') > -1);
    check('it is saved', put.length === 1, JSON.stringify(put));
    check('as a PUT with the status', put[0].opts.method === 'PUT'
          && JSON.parse(put[0].opts.body).status === 'paid');
    check('and the row now says so',
          w.document.getElementById('artistEarningsHistory').innerHTML
            .indexOf('Venue paid') > -1);
  }

  console.log('\n— the server refusing a status —');
  {
    const { w } = build({ statusFails: true });
    await w.loadArtistEarningsHistory();
    const sel = w.document.querySelector('#artistEarningsHistory select');
    sel.value = 'paid';
    await w.artistEarnStatusPick(sel, 403);
    await sleep();
    check('the reason is shown', w.modals.length === 1
          && String(w.modals[0].body).indexOf('GigsFill pays you') > -1);
    check('and the dropdown goes back', sel.value === 'pending',
          'never left showing a state that was not saved');
    check('and is usable again', sel.disabled === false);
  }

  console.log('\n— the Band Splits column —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    const html = w.document.getElementById('artistEarningsHistory').innerHTML;
    check('it is a column of its own, right of Status',
          html.indexOf('>Status') < html.indexOf('>Band Splits'),
          'the owner: "add another column to the right of STATUS"');
    const cells = w.document.querySelectorAll('#artistEarningsHistory thead th');
    check('the table has eight columns', cells.length === 8, String(cells.length));
    const cols = w.document.querySelectorAll('#artistEarningsHistory colgroup col');
    check('and a width declared for each', cols.length === 8, String(cols.length));

    const btn = w.document.querySelector('#splitsState-403');
    check('the state sits beside the button, not under it',
          !!btn && btn.tagName === 'SPAN');
    const pair = btn.parentElement;
    check('on one line',
          (pair.getAttribute('style') || '').indexOf('display:flex') > -1
          && pair.querySelectorAll('button').length === 1,
          'the owner: "put the two buttons next to each other"');
    check('defaulting to Pending', btn.textContent.indexOf('Pending') > -1,
          btn.textContent);
    check('and the button opens the panel',
          (pair.querySelector('button').getAttribute('onclick') || '')
            .indexOf('artistToggleSplits(403)') > -1);
  }

  console.log('\n— the column follows the member lines —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    const pill = () => w.document.getElementById('splitsState-403').textContent;
    check('Pending while anyone is still owed', pill().indexOf('Pending') > -1);
    w.bandSplits.togglePaid(403, 0);
    await sleep();
    check('still Pending with one member ticked', pill().indexOf('Pending') > -1,
          'one member still owed is still pending');
    w.bandSplits.togglePaid(403, 1);
    await sleep();
    check('Paid once every line is ticked', pill().indexOf('Paid') > -1, pill());
    check('and the row data agrees, so a redraw keeps it',
          (w._artistEarnData || [])[0].splits_state === 'paid');
    w.bandSplits.togglePaid(403, 1);
    await sleep();
    check('and back to Pending if one is un-ticked',
          pill().indexOf('Pending') > -1, pill());
  }

  console.log('\n— every field locks in on Enter or on leaving it —');  console.log('\n— every field locks in on Enter or on leaving it —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    const row = memberRows(w, 403)[0];
    const inputs = row.querySelectorAll('input');
    check('there are fields to check', inputs.length >= 5, String(inputs.length));
    let locked = 0;
    inputs.forEach(function (el) {
      const k = el.getAttribute('onkeydown') || '';
      const b = el.getAttribute('onblur') || '';
      if (k.indexOf('Enter') > -1 && k.indexOf('blur()') > -1
          && b.indexOf('bandSplits.commit') > -1) locked++;
    });
    check('and every one of them commits on Enter and on blur',
          locked === inputs.length, locked + ' of ' + inputs.length);
    const tipBox = w.document.getElementById('splitsTips-403');
    check('including the tips box',
          (tipBox.getAttribute('onblur') || '').indexOf('commit') > -1
          && (tipBox.getAttribute('onkeydown') || '').indexOf('Enter') > -1);
  }

  console.log('\n— the panel, first time —');
  {
    const { w, calls } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    check('it asked the server to lay one out',
          calls.some(c => c.url.indexOf('/splits/start') > -1
                       && c.opts.method === 'POST'));
    const txt = panelText(w, 403);
    check('both band members are listed', memberRows(w, 403).length === 2,
          'one line per member, as the owner asked');
    const first = rowInputs(w, 403, 0);
    check('the name is there and editable',
          first[0] && first[0].value === 'Dana Player');
    check('and so is the second', rowInputs(w, 403, 1)[0].value === 'Sam Player');
    check('an even split is shown',
          pctInput(w, 403, 0).value === '50'
          && amtInput(w, 403, 0).value === '150.00');
    check('the running total reads 100%', txt.indexOf('100% · $300.00') > -1, txt.slice(0, 200));
    check('and it says GigsFill is not paying anyone',
          txt.indexOf('GigsFill doesn’t send these payments') > -1);
    check('there is a Paid button per line',
          memberRows(w, 403)[0].querySelectorAll('button').length === 2,
          'Paid, and the × that drops the line');
  }

  console.log('\n— nothing moves as the panel is used —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    const table = w.document.getElementById('splitsBody-403')
      .querySelector('table');
    const cols = table.querySelectorAll('colgroup col');
    check('the table is fixed-layout',
          (table.getAttribute('style') || '').indexOf('table-layout:fixed') > -1,
          'otherwise every column is sized from its widest content');
    check('with a width declared per column', cols.length === 8, cols.length);
    const cells = () => Array.from(memberRows(w, 403)[0].children)
      .map(td => td.getAttribute('style') || '');

    // The two things the owner caught moving.
    const before = cells();
    w.bandSplits.edit(403, 0, 'payment_method', 'other');
    check('choosing Other leaves the cells alone',
          JSON.stringify(cells()) === JSON.stringify(before));
    check('and the free-text box shares the cell rather than adding a line',
          memberRows(w, 403)[0]
            .querySelectorAll('td:nth-child(2) > div > *').length === 2,
          'select + box on one row');
    w.bandSplits.togglePaid(403, 0);
    check('pressing Paid leaves them alone too',
          JSON.stringify(cells()) === JSON.stringify(before));
    const btn = memberRows(w, 403)[0].querySelector('button');
    check('because the button is one fixed width, tick or no tick',
          (btn.getAttribute('style') || '').indexOf('width:100%') > -1);
  }

  console.log('\n— percentages drive the dollars —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    w.bandSplits.edit(403, 0, 'percent', '70');
    w.bandSplits.edit(403, 1, 'percent', '30');
    check('70% of $300 is $210', amtInput(w, 403, 0).value === '210.00',
          amtInput(w, 403, 0).value);
    check('30% is $90', amtInput(w, 403, 1).value === '90.00');
    check('the total still reads 100%',
          panelText(w, 403).indexOf('100% · $300.00') > -1);
  }

  console.log('\n— the Pay box puts the decimal in itself —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    const amt = amtInput(w, 403, 0);
    // Six digits typed; the cents fill from the right.
    amt.value = '20000';
    w.bandSplits.pay(403, 0, amt);
    check('20000 reads 200.00', amt.value === '200.00', amt.value);
    check('and the percentage follows',
          Math.abs(Number(pctInput(w, 403, 0).value) - 66.67) < 0.01,
          pctInput(w, 403, 0).value);
    amt.value = '7';
    w.bandSplits.pay(403, 0, amt);
    check('a single digit is seven cents', amt.value === '0.07', amt.value);
    amt.value = '12ab34';
    w.bandSplits.pay(403, 0, amt);
    check('letters are ignored', amt.value === '12.34', amt.value);
    amt.value = '123456789';
    w.bandSplits.pay(403, 0, amt);
    check('and it stops at six digits', amt.value === '1234.56', amt.value);
  }

  console.log('\n— tips, in the heading —');
  {
    const { w, calls } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    const tipBox = w.document.getElementById('splitsTips-403');
    check('there is a tips field in the heading', !!tipBox);
    check('labelled Tips', tipBox && tipBox.getAttribute('placeholder') === 'Tips');
    check('the heading reads pay + tips = total',
          panelText(w, 403).indexOf('Total Payout') > -1
          && panelText(w, 403).indexOf('$300.00') > -1,
          panelText(w, 403).slice(0, 170));

    tipBox.value = '5000';
    w.bandSplits.tips(403, tipBox);
    check('typing 5000 reads $50.00', tipBox.value === '$50.00', tipBox.value);
    check('the total payout grows',
          w.document.getElementById('splitsDivide-403').textContent === '$350.00',
          w.document.getElementById('splitsDivide-403').textContent);
    const cents = [0, 1].map(i => Math.round(Number(amtInput(w, 403, i).value) * 100));
    check('and the shares are worth more, still totalling the payout',
          cents.reduce((a, b) => a + b, 0) === 35000, JSON.stringify(cents));
    check('with the split still reading as finished',
          panelText(w, 403).indexOf('must add up to') === -1,
          panelText(w, 403).slice(0, 200));

    // Clicking away saves it.
    await w.bandSplits.commit(403);
    await sleep();
    const put = calls.filter(c => c.url.indexOf('/splits') > -1
                                && c.opts.method === 'PUT');
    check('the tips are sent', put.length === 1
          && JSON.parse(put[0].opts.body).tips_cents === 5000,
          put.length ? put[0].opts.body.slice(0, 80) : 'none');
  }

  console.log('\n— the wording when it does not add up —');
  {
    const { w } = build({ tips_cents: 500, pay_cents: 0 });
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    w.bandSplits.edit(403, 0, 'percent', '10');
    check('it names the figure to reach, not the problem',
          panelText(w, 403).indexOf('must add up to $5.00') > -1,
          panelText(w, 403).slice(0, 200));
    check('and the old wording is gone',
          panelText(w, 403).indexOf('add up yet') === -1);
  }

  console.log('\n— a split that does not add up says so —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    w.bandSplits.edit(403, 0, 'percent', '10');
    check('the running total warns as it is typed',
          panelText(w, 403).indexOf('must add up to $300.00') > -1,
          panelText(w, 403).slice(0, 160));
    // And on a fresh draw of the same state -- the two paths used to work
    // this out separately, so breaking one left the other telling the truth.
    w.bandSplits.addRow(403);
    check('and on a redraw',
          panelText(w, 403).indexOf('must add up to $300.00') > -1,
          panelText(w, 403).slice(0, 160));
    w.bandSplits.removeRow(403, 2);
    w.bandSplits.edit(403, 0, 'percent', '50');
    check('and goes quiet once it does add up',
          panelText(w, 403).indexOf('must add up to') === -1,
          panelText(w, 403).slice(0, 160));
    w.bandSplits.addRow(403);
    check('still quiet on a redraw',
          panelText(w, 403).indexOf('must add up to') === -1);
  }

  console.log('\n— dollars that disagree with the gig pay —');
  {
    // Percentages add to 100 but the dollars do not -- which is what a saved
    // split looks like after the gig pay changes underneath it (a door deal
    // settling higher, a corrected lineup). The percentage check alone would
    // call this finished.
    const { w } = build({ pay_cents: 30000, rows: [
      { id: 1, member_id: 11, name: 'Dana Player', payment_method: 'venmo',
        percent: 50, amount_cents: 10000, paid: 0 },
      { id: 2, member_id: 12, name: 'Sam Player', payment_method: 'venmo',
        percent: 50, amount_cents: 10000, paid: 0 }] });
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    check('the panel says it does not add up',
          panelText(w, 403).indexOf('must add up to') > -1,
          panelText(w, 403).slice(0, 170));
    check('and shows what the lines actually come to',
          panelText(w, 403).indexOf('$200.00') > -1);
  }

  console.log('\n— an awkward number of ways —');
  {
    const { w } = build({ pay_cents: 10000, rows: [
      { id: 1, member_id: 1, name: 'A', payment_method: 'venmo', percent: 33.3333,
        amount_cents: 3334, paid: 0 },
      { id: 2, member_id: 2, name: 'B', payment_method: 'venmo', percent: 33.3333,
        amount_cents: 3333, paid: 0 },
      { id: 3, member_id: 3, name: 'C', payment_method: 'venmo', percent: 33.3333,
        amount_cents: 3333, paid: 0 }] });
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    w.bandSplits.evenSplit(403);
    const cents = [0, 1, 2].map(i => Math.round(Number(amtInput(w, 403, i).value) * 100));
    check('three ways of $100 totals exactly $100',
          cents.reduce((a, b) => a + b, 0) === 10000, JSON.stringify(cents));
    check('and the odd cent goes somewhere rather than nowhere',
          cents.indexOf(3334) > -1, JSON.stringify(cents));
  }

  console.log('\n— the Paid button —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    const before = memberRows(w, 403)[0].querySelector('button');
    check('it starts dark', before.textContent.trim() === 'Paid'
          && before.getAttribute('style').indexOf('rgba(255,255,255,0.03)') > -1,
          before.getAttribute('style'));
    w.bandSplits.togglePaid(403, 0);
    const after = memberRows(w, 403)[0].querySelector('button');
    check('and lights up when pressed', after.textContent.indexOf('Paid') > -1
          && after.getAttribute('style').indexOf('#10b981') > -1);
    const dateIn = memberRows(w, 403)[0].querySelector('input[type="date"]');
    check('today’s date is filled in',
          /^\d{4}-\d{2}-\d{2}$/.test(dateIn.value), dateIn.value);
    w.bandSplits.togglePaid(403, 0);
    check('pressing again undoes it',
          memberRows(w, 403)[0].querySelector('button').textContent.trim() === 'Paid');
    check('and the date it filled in is left alone',
          memberRows(w, 403)[0].querySelector('input[type="date"]').value
            === dateIn.value,
          'typed dates must survive a mis-click');
  }

  console.log('\n— a paid date the manager typed —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    // Paid last Tuesday, entered by hand before the button was pressed.
    w.bandSplits.edit(403, 0, 'paid_date', '2026-11-03');
    w.bandSplits.togglePaid(403, 0);
    check('the button does not stamp today over it',
          memberRows(w, 403)[0].querySelector('input[type="date"]').value
            === '2026-11-03',
          memberRows(w, 403)[0].querySelector('input[type="date"]').value);
    w.bandSplits.togglePaid(403, 0);
    w.bandSplits.togglePaid(403, 0);
    check('nor on the way back through',
          memberRows(w, 403)[0].querySelector('input[type="date"]').value
            === '2026-11-03');
  }

  console.log('\n— adding and removing a line —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    await w.bandSplits.addRow(403);
    await sleep();
    check('a blank third line appears when the band list has nobody spare',
          memberRows(w, 403).length === 3);
    w.bandSplits.removeRow(403, 2);
    w.bandSplits.removeRow(403, 1);
    check('and lines can be dropped for a duo night',
          memberRows(w, 403).length === 1);
  }

  console.log('\n— adding somebody already on the band list —');
  {
    const { w } = build({ roster: [
      { id: 11, name: 'Dana Player', payment_method: 'venmo', payment_handle: '@dana' },
      { id: 12, name: 'Sam Player', payment_method: 'venmo', payment_handle: '' },
      { id: 13, name: 'Hired Horn', payment_method: 'cashapp', payment_handle: '$horn' }] });
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    await w.bandSplits.addRow(403);
    await sleep();
    check('the band list is offered', w.modals.length === 1);
    const body = String(w.modals[0].body || '');
    check('with the spare member on it', body.indexOf('Hired Horn') > -1);
    check('and their handle', body.indexOf('$horn') > -1,
          'typed once, not per gig');
    check('people already on tonight are not offered again',
          body.indexOf('Dana Player') === -1, body.slice(0, 200));
    check('"Someone new" is still there',
          (w.modals[0].buttons || []).some(b => /someone new/i.test(b.text || '')));
    w.closeAllModals = function () {};
    w.bandSplits.pickMember(403, 13);
    check('picking them adds a line', memberRows(w, 403).length === 3);
    check('pre-filled', memberRows(w, 403)[2].querySelector('input').value
          === 'Hired Horn');
  }

  console.log('\n— "Other" asks which —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    const otherBox = () => memberRows(w, 403)[0]
      .querySelector('input[placeholder="Which?"]');
    check('no free-text box while a named method is picked', !otherBox());
    w.bandSplits.edit(403, 0, 'payment_method', 'other');
    check('one appears for Other', !!otherBox(),
          'the owner: "Other (they can enter their own payment method)"');
    check('and it is kept with the line',
          memberRows(w, 403)[0].querySelectorAll('select option').length === 4);
  }

  console.log('\n— saving —');
  {
    const { w, calls, sent } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    w.bandSplits.edit(403, 0, 'payment_handle', '@dana');
    // A deliberate click locks itself in -- the owner: *"make everything
    // lock in with Enter key or clicking to another place."*
    w.bandSplits.togglePaid(403, 0);
    await sleep();
    const puts = () => calls.filter(c => c.url.indexOf('/splits') > -1
                                      && c.opts.method === 'PUT');
    check('pressing Paid saves by itself', puts().length === 1,
          String(puts().length));
    const first = JSON.parse(puts()[0].opts.body);
    check('carrying the handle typed a moment before',
          first.rows[0].payment_handle === '@dana');
    check('and the paid flag', first.rows[0].paid === 1);

    // Nothing is dirty now, so a commit is a no-op rather than a second PUT.
    await w.bandSplits.commit(403);
    await sleep();
    check('a commit with nothing pending sends nothing',
          puts().length === 1, String(puts().length));

    await w.bandSplits.save(403);
    await sleep();
    const put = puts();
    check('and the Save button still works', put.length === 2);
    const body = JSON.parse(put[put.length - 1].opts.body);
    check('with every line', body.rows.length === 2);
    check('the handle', body.rows[0].payment_handle === '@dana');
    check('the paid flag', body.rows[0].paid === 1);
    check('and a paid date', /^\d{4}-\d{2}-\d{2}$/.test(body.rows[0].paid_date));
    check('the panel says it saved',
          panelText(w, 403).indexOf('Saved') > -1, panelText(w, 403).slice(-80));
    check('and the server’s rows came back', (sent() || []).length === 2);
  }

  console.log('\n— a save the server refuses —');
  {
    const { w } = build({ saveFails: true });
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    await w.bandSplits.save(403);
    await sleep();
    check('the reason is shown in the panel',
          panelText(w, 403).indexOf('Nope, said the server.') > -1,
          panelText(w, 403).slice(-120));
  }

  console.log('\n— a gig that is not yours —');
  {
    const { w } = build({ openFails: true });
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    check('the panel says why rather than sitting blank',
          panelText(w, 403).indexOf('not yours') > -1,
          panelText(w, 403).slice(0, 120));
  }

  console.log('\n— closing it again —');
  {
    const { w } = build({});
    await w.loadArtistEarningsHistory();
    await w.artistToggleSplits(403);
    await sleep();
    await w.artistToggleSplits(403);
    check('the row is hidden',
          w.document.getElementById('splitsRow-403').style.display === 'none');
  }

  console.log(failures ? `\n${failures} FAILED` : '\nall ok');
  process.exit(failures ? 1 : 0);
})();
