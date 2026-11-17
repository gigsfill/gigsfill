/**
 * The payout-account panel on the artist Payments tab, driven in jsdom
 * against the REAL app/static/js/artist-stripe-payment.js and the REAL
 * markup lifted from app/artist-book-gigs.html.
 *
 * Two cases live in one panel, which is the thing worth testing:
 *   * no account yet  -> "Use this account", sent without `switch`
 *   * already set up  -> "Switch to this account", CONFIRMED first, and sent
 *     with `switch: true` (the endpoint refuses it otherwise)
 *
 * 2026-11-17, the owner: *"Payments tab, i do not see the option for which
 * payment method to see. i have 3 bands, they are all set up on stripe. but,
 * i should still have the option to use Fridays Past payment option or Fifty
 * Proof option"*.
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
  console.log('\n— first setup: nothing of its own yet —');
  {
    const { w, calls } = build({ status: { connected: false, can_manage: true },
                                 reusable: OPTS2 });
    await w.loadReusablePayoutAccounts();
    check('the panel is shown', vis(w, 'artistReuseAccount'));
    check('and the inline pair is not', !vis(w, 'artistSwitchSelect'),
          'there is nothing to switch away from yet');
    check('it offers the other act',
          w.document.getElementById('artistReuseSelect').textContent
            .indexOf('Fridays Past') > -1);
    check('the button says Use this account',
          w.document.getElementById('artistReuseBtn').textContent.trim()
            === 'Use this account');
    check('and the words say what sharing one account means',
          (w.document.getElementById('artistReuseBlurb').textContent || '')
            .indexOf('land in that one account') > -1);
    w.document.getElementById('artistReuseSelect').value = '1';
    await w.artistReusePayoutAccount();
    check('no confirmation is asked for a first setup', w.modals.length === 0);
    const sent = reuseCalls(calls);
    check('it was sent', sent.length === 1, JSON.stringify(sent));
    const body = JSON.parse(sent[0].opts.body);
    check('with the chosen act', body.source_artist_id === 1);
    check('and switch false', body.switch === false, JSON.stringify(body));
  }

  console.log('\n— already set up: the switch, on the row beside Remove —');
  {
    const { w, calls } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true,
                bank_name: 'Bank', bank_last4: '4242' },
      reusable: SWITCHABLE });
    await w.loadArtistConnectStatus();
    await w.loadReusablePayoutAccounts();
    check('the dropdown is on the connected row', vis(w, 'artistSwitchSelect'),
          'the reported miss: three acts, all set up, no option on screen');
    check('with its button beside it', vis(w, 'artistSwitchBtn'));
    check('labelled for the job',
          w.document.getElementById('artistSwitchBtn').textContent.trim()
            === 'Use this account');
    check('and it sits left of Remove',
          w.document.getElementById('artistSwitchSelect').compareDocumentPosition(
            w.document.getElementById('artistRemovePayoutBtn'))
          & w.Node.DOCUMENT_POSITION_FOLLOWING ? true : false);
    check('the block panel stays out of the way',
          !vis(w, 'artistReuseAccount'),
          'one control per state, not two');
    check('both other acts are offered',
          w.document.getElementById('artistSwitchSelect').options.length === 2);

    w.document.getElementById('artistSwitchSelect').value = '3';
    await w.artistReusePayoutAccount(true);
    check('it asks first', w.modals.length === 1,
          'moving where money lands is confirmed, not assumed');
    check('and the dialog carries the explanation the row has no room for',
          String(w.modals[0].body || '').indexOf('stays') > -1);
    check('nothing has been sent yet', reuseCalls(calls).length === 0);

    // Say yes, the way gf-modals calls the handler.
    const buttons = w.modals[0].buttons || [];
    const go = buttons.find(b => /switch/i.test(b.text || ''));
    check('the dialog has a Switch button and a Cancel',
          !!go && buttons.some(b => /cancel/i.test(b.text || '')));
    go.onClick();
    await new Promise(r => setTimeout(r, 0));
    const sent = reuseCalls(calls);
    check('now it is sent', sent.length === 1);
    const body = JSON.parse(sent[0].opts.body);
    check('with switch true', body.switch === true, JSON.stringify(body));
    check('and the act that was picked', body.source_artist_id === 3);
  }

  console.log('\n— cancelling the switch —');
  {
    const { w, calls } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true },
      reusable: SWITCHABLE });
    await w.loadReusablePayoutAccounts();
    w.document.getElementById('artistSwitchSelect').value = '1';
    await w.artistReusePayoutAccount(true);
    const cancel = (w.modals[0].buttons || [])
      .find(b => /cancel/i.test(b.text || ''));
    if (cancel && cancel.onClick) cancel.onClick();
    await new Promise(r => setTimeout(r, 0));
    check('nothing is sent', reuseCalls(calls).length === 0);
  }

  console.log('\n— a switch that the server refuses —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true },
      reusable: SWITCHABLE });
    await w.loadReusablePayoutAccounts();
    const btn = w.document.getElementById('artistSwitchBtn');
    w.fetch = async (url) => {
      if (url.indexOf('/payout-account/reuse') > -1) {
        return { ok: false, json: async () => ({
          detail: "This act has a payout that hasn't gone out yet." }) };
      }
      return { ok: true, json: async () => ({}) };
    };
    w.modals = [];
    await w._artistDoReuse(1, true, true);
    const shown = w.modals.map(m => String(m.body || '')).join(' ');
    check('the reason is shown in a dialog, since the row has no error line',
          shown.indexOf('gone out yet') > -1, shown.slice(0, 140));
    check('and the button comes back',
          btn.disabled === false
          && btn.textContent.trim() === 'Use this account', btn.textContent);
  }

  console.log('\n— a payout that has not gone out yet —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true, can_manage: true },
      reusable: Object.assign({}, SWITCHABLE, {
        can_switch: false,
        blocked_reason: "This act has a payout that hasn't gone out yet." }) });
    await w.loadReusablePayoutAccounts();
    check('no offer', !vis(w, 'artistReuseAccount')
          && !vis(w, 'artistSwitchSelect'));
    check('but the reason is on screen', vis(w, 'artistReuseBlocked'));
    check('in those words',
          w.document.getElementById('artistReuseBlocked').textContent
            .indexOf("hasn't gone out yet") > -1);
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
    check('the reason is on screen', vis(w, 'artistPayoutOwnerOnly'));
    check('and no reuse panel', !vis(w, 'artistReuseAccount'));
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

  console.log('\n— the button comes back after a failure —');
  {
    const { w } = build({
      status: { connected: false, can_manage: true }, reusable: OPTS2 });
    await w.loadReusablePayoutAccounts();
    const btn = w.document.getElementById('artistReuseBtn');
    const label = btn.textContent;
    w.fetch = async (url) => {
      if (url.indexOf('/payout-account/reuse') > -1) {
        return { ok: false, json: async () => ({ detail: 'Nope, said the server.' }) };
      }
      return { ok: true, json: async () => ({}) };
    };
    w.document.getElementById('artistReuseSelect').value = '1';
    await w.artistReusePayoutAccount();
    await new Promise(r => setTimeout(r, 0));
    check('it is enabled again', btn.disabled === false);
    check('with its label back', btn.textContent === label, btn.textContent);
    check('and the real reason shown',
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
    check('the Remove button is there for the owner',
          vis(w, 'artistRemovePayoutBtn'));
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
          btn.disabled === false && btn.textContent === 'Remove');
  }

  console.log('\n— a co-manager cannot remove it either —');
  {
    const { w } = build({
      status: { connected: true, onboarding_complete: true, can_manage: false },
      reusable: { can_manage: false, can_reuse: false, can_switch: false,
                  options: [], blocked_reason: null } });
    await w.loadArtistConnectStatus();
    check('the Remove button is hidden', !vis(w, 'artistRemovePayoutBtn'));
  }

  console.log(failures ? `\n${failures} FAILED` : '\nall ok');
  process.exit(failures ? 1 : 0);
})();
