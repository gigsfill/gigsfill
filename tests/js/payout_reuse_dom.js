/**
 * The payout-account card on the artist Payments tab, driven in jsdom against
 * the REAL app/static/js/artist-stripe-payment.js and the REAL markup lifted
 * from app/artist-book-gigs.html.
 *
 * One control per state, which is the thing worth testing:
 *   * no account yet -> a dark dropdown of the user's other acts; picking one
 *     IS the action (confirm, then link). No second button repeating it.
 *   * already set up -> Stripe Dashboard and Remove, and nothing else.
 *     2026-11-17, the owner: *"when the user chooses a payment method, they
 *     shouldn't have the dropdown listed, only remove and dashboard are the
 *     options...then, if remove, we have the dropdown option."*
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/artist-stripe-payment.js'), 'utf8');
const PAGE = fs.readFileSync(
  path.join(ROOT, 'app/artist-book-gigs.html'), 'utf8');

// The real Payout Account card, markup and all.
const CARD = (() => {
  const from = PAGE.indexOf('<!-- Not Connected State -->');
  const to = PAGE.indexOf('<!-- My Waitlists -->');
  if (from < 0 || to < 0) throw new Error('payout card not found in the page');
  return PAGE.slice(from, to);
})();

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

function build({ status, reusable }) {
  const dom = new JSDOM(
    '<!doctype html><html><body>' + CARD + '</body></html>',
    { url: 'https://gigsfill.com/app/artist-book-gigs.html?artist_id=42',
      runScripts: 'outside-only' });
  const w = dom.window;
  const calls = [];
  w.esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  w.getArtistId = () => 42;
  w.modals = [];
  w.showStyledModal = function (title, body, buttons) {
    w.modals.push({ title, body, buttons });
    return {};
  };
  w.fetch = async (url, opts) => {
    calls.push({ url, opts });
    if (url.indexOf('/connect-status') > -1) {
      return { ok: true, json: async () => status };
    }
    if (url.indexOf('/payout-account/reusable') > -1) {
      return { ok: true, json: async () => reusable };
    }
    if (url.indexOf('/payout-account/reuse') > -1) {
      return { ok: true, json: async () => ({ ok: true }) };
    }
    return { ok: true, json: async () => ({}) };
  };
  w.eval(SRC);
  return { w, calls };
}

const OPTS2 = {
  can_manage: true, has_own_account: false, already_shared: false,
  can_reuse: true, can_switch: false, blocked_reason: null,
  options: [{ artist_id: 1, artist_name: 'Fridays Past', shared_with_count: 1,
              is_current: false }],
};
const SWITCHABLE = {
  can_manage: true, has_own_account: true, already_shared: false,
  can_reuse: false, can_switch: true, blocked_reason: null,
  options: [{ artist_id: 1, artist_name: 'Fridays Past', shared_with_count: 1,
              is_current: false },
            { artist_id: 3, artist_name: 'Fifty Proof', shared_with_count: 1,
              is_current: false }],
};

function vis(w, id) {
  const el = w.document.getElementById(id);
  return !!el && el.style.display !== 'none';
}
function reuseCalls(calls) {
  return calls.filter(c => c.url.indexOf('/payout-account/reuse') > -1);
}

(async () => {
  console.log('\n— no account yet: dropdown plus the button that commits it —');
  {
    const { w, calls } = build({ status: { connected: false, can_manage: true },
                                 reusable: OPTS2 });
    await w.loadReusablePayoutAccounts();
    check('the panel is shown', vis(w, 'artistReuseAccount'));
    const sel = w.document.getElementById('artistReuseSelect');
    const btn = w.document.getElementById('artistReuseBtn');
    check('it offers the other act',
          sel.textContent.indexOf('Fridays Past') > -1);
    check('the first row is a prompt, not an act',
          sel.options[0].value === '' && sel.value === '',
          'so nothing is linked by a stray arrow key over a focused select');
    check('there is exactly one button beside it',
          w.document.querySelectorAll('#artistReuseAccount button').length === 1);
    check('labelled for the job', btn.textContent.trim() === 'Use This Account');

    // Pressed while the prompt is still showing.
    await w.artistUseChosenAccount();
    check('it says to pick one rather than doing nothing',
          vis(w, 'artistReuseErr')
          && w.document.getElementById('artistReuseErr').textContent
               .indexOf('Pick which act') > -1);
    check('and nothing was sent', reuseCalls(calls).length === 0);

    sel.value = String(sel.options[1].value);
    await w.artistUseChosenAccount();
    const sent = reuseCalls(calls);
    check('a click on a chosen act sends it', sent.length === 1,
          JSON.stringify(sent));
    const body = JSON.parse(sent[0].opts.body);
    check('with the chosen act', body.source_artist_id === 1);
    check('and no switch flag', body.switch === undefined,
          'a first setup is not a switch');
    check('no dialog is stacked on a deliberate click', w.modals.length === 0);
    check('the error line was cleared on the way',
          !vis(w, 'artistReuseErr'));
  }

  console.log('\n— the panel says what it is for —');
  {
    const { w } = build({ status: { connected: false, can_manage: true },
                          reusable: OPTS2 });
    await w.loadReusablePayoutAccounts();
    const txt = w.document.getElementById('artistReuseAccount').textContent;
    check('in the owner\'s own words',
          txt.indexOf('Already set up a payment account for another act?') > -1,
          txt.slice(0, 90));
    check('and says where the money lands',
          txt.indexOf('land in that one account') > -1);
  }

  console.log('\n— an act that is already set up —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true,
                bank_name: 'Bank', bank_last4: '4242' },
      reusable: SWITCHABLE });
    await w.loadArtistConnectStatus();
    await w.loadReusablePayoutAccounts();
    check('no dropdown', !vis(w, 'artistReuseAccount'),
          'the owner: only remove and dashboard are the options');
    check('Stripe Dashboard is there', vis(w, 'artistDashboardBtn'));
    check('Remove is there', vis(w, 'artistRemovePayoutBtn'));
    const tip = w.document.getElementById('artistRemovePayoutBtn')
      .getAttribute('data-tooltip') || '';
    check('and its hover text mentions what Remove makes possible',
          tip.indexOf('other acts') > -1,
          'the owner: "the hover text over remove can add that explanation '
          + 'if the user has multiple artists to choose from"');
  }

  console.log('\n— an act that is set up, with nothing else to point at —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true },
      reusable: { can_manage: true, has_own_account: true, can_reuse: false,
                  can_switch: false, options: [], blocked_reason: null } });
    await w.loadArtistConnectStatus();
    await w.loadReusablePayoutAccounts();
    const tip = w.document.getElementById('artistRemovePayoutBtn')
      .getAttribute('data-tooltip') || '';
    check('the hover text is the plain one', tip.indexOf('other acts') === -1,
          'nothing to offer, so nothing is promised');
    check('and it still says what Remove costs',
          tip.indexOf('book gigs') > -1);
  }

  console.log('\n— a payment still on its way —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true },
      reusable: Object.assign({}, SWITCHABLE, {
        can_switch: false,
        blocked_reason: "A payment on its way means this payout account can't "
                        + "be removed just yet." }) });
    await w.loadReusablePayoutAccounts();
    check('the reason is on screen before Remove is clicked',
          vis(w, 'artistReuseBlocked'));
    check('in those words',
          w.document.getElementById('artistReuseBlocked').textContent
            .indexOf("can't be removed") > -1);
  }

  console.log('\n— one act, nothing to offer —');
  {
    const { w } = build({ status: { connected: false, can_manage: true },
                          reusable: { can_manage: true, can_reuse: false,
                                      can_switch: false, options: [],
                                      blocked_reason: null } });
    await w.loadReusablePayoutAccounts();
    check('the panel stays hidden', !vis(w, 'artistReuseAccount'),
          'the common case: no empty dropdown');
    check('and nothing is explained away either',
          !vis(w, 'artistReuseBlocked'));
  }

  console.log('\n— a co-manager —');
  {
    const { w } = build({
      status: { connected: false, can_manage: false },
      reusable: { can_manage: false, can_reuse: false, can_switch: false,
                  options: [{ artist_id: 1, artist_name: 'Fridays Past',
                              shared_with_count: 1, is_current: false }],
                  blocked_reason: null } });
    await w.loadArtistConnectStatus();
    await w.loadReusablePayoutAccounts();
    check('the Connect button is hidden', !vis(w, 'artistConnectBtn'));
    check('the Stripe Dashboard button is hidden', !vis(w, 'artistDashboardBtn'),
          'the Express dashboard can change the bank account');
    check('Remove is hidden', !vis(w, 'artistRemovePayoutBtn'));
    check('the reason is on screen', vis(w, 'artistPayoutOwnerOnly'));
    check('and no dropdown', !vis(w, 'artistReuseAccount'));
  }

  console.log('\n— the owner —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true,
                bank_name: 'Bank', bank_last4: '4242' },
      reusable: SWITCHABLE });
    await w.loadArtistConnectStatus();
    check('the dashboard button is theirs to use', vis(w, 'artistDashboardBtn'));
    check('and no owner-only note', !vis(w, 'artistPayoutOwnerOnly'));
  }

  console.log('\n— an older cached response with no can_manage —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true },
      reusable: SWITCHABLE });
    await w.loadArtistConnectStatus();
    check('the owner is not locked out of their own setup',
          vis(w, 'artistDashboardBtn') && !vis(w, 'artistPayoutOwnerOnly'));
  }

  console.log('\n— the controls come back after a failure —');
  {
    const { w } = build({
      status: { connected: false, can_manage: true }, reusable: OPTS2 });
    await w.loadReusablePayoutAccounts();
    const sel = w.document.getElementById('artistReuseSelect');
    const btn = w.document.getElementById('artistReuseBtn');
    const label = btn.textContent.trim();
    sel.value = '1';
    w.fetch = async (url) => {
      if (url.indexOf('/payout-account/reuse') > -1) {
        return { ok: false, json: async () => ({ detail: 'Nope, said the server.' }) };
      }
      return { ok: true, json: async () => ({}) };
    };
    await w.artistUseChosenAccount();
    check('both are usable again',
          sel.disabled === false && btn.disabled === false);
    check('the button has its label back', btn.textContent.trim() === label,
          btn.textContent);
    check('and the real reason is shown',
          w.document.getElementById('artistReuseErr').textContent
            .indexOf('Nope, said the server.') > -1);
  }

  console.log('\n— removing the payout account —');
  {
    const { w, calls } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true,
                bank_name: 'Bank', bank_last4: '4242' },
      reusable: SWITCHABLE });
    await w.loadArtistConnectStatus();
    w.artistRemovePayoutAccount();
    check('it confirms first', w.modals.length === 1);
    const body = String(w.modals[0].body || '');
    check('and says what it costs them',
          body.indexOf('book gigs') > -1 && body.indexOf('preferred') > -1,
          'the owner: "this puts them back into the checklist popup, can\'t '
          + 'ask for preferred, book gigs"');
    const unlinked = () => calls.filter(
      c => c.url.indexOf('/payout-account/unlink') > -1);
    check('nothing sent yet', unlinked().length === 0);
    const go = (w.modals[0].buttons || []).find(b => /remove/i.test(b.text || ''));
    check('the confirm button is the destructive one', go && go.style === 'danger');
    go.onClick();
    await new Promise(r => setTimeout(r, 0));
    check('now it is sent', unlinked().length === 1);
    check('as a POST', (unlinked()[0].opts || {}).method === 'POST');
  }

  console.log('\n— removal refused: a booked gig GigsFill pays for —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true },
      reusable: SWITCHABLE });
    await w.loadArtistConnectStatus();
    const btn = w.document.getElementById('artistRemovePayoutBtn');
    w.fetch = async (url) => {
      if (url.indexOf('/payout-account/unlink') > -1) {
        return { ok: false, json: async () => ({
          detail: 'You have a booked gig where the venue pays you through GigsFill.' }) };
      }
      return { ok: true, json: async () => ({}) };
    };
    w.modals = [];
    await w._artistDoRemove();
    const shown = w.modals.map(m => String(m.body || '')).join(' ');
    check('the backend\'s own sentence is shown',
          shown.indexOf('pays you through GigsFill') > -1, shown.slice(0, 160));
    check('and the button comes back',
          btn.disabled === false && btn.textContent.trim() === 'Remove');
  }

  console.log(failures ? `\n${failures} FAILED` : '\nall ok');
  process.exit(failures ? 1 : 0);
})();
