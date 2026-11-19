/**
 * Platform Settings opens on Payment Settings.
 *
 * 2026-11-19, the owner: *"admin page, under Platform Settings, move the tab
 * Payment Settings to the far left, and have it be the default tab to open."*
 *
 * The trap this guards: every sub-tab's data loads LAZILY, from
 * `switchPsTab`. A panel marked `active` in the markup is never switched
 * TO, so making one the default by moving a CSS class alone gives you a
 * highlighted tab showing an empty panel. The tab-entry hook therefore
 * calls `switchPsTab('payment')`, which is also the only place that knows
 * which loaders each sub-tab needs — the same reason the Stats/DB/Logs tab
 * re-selects its own default sub-tab explicitly.
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const HTML = fs.readFileSync(path.join(ROOT, 'app/admin.html'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

console.log('— the strip —');
{
  // The Platform Settings strip only; `.ps-subtab` is shared with four other
  // tabs' strips, which is also why switchPsTab's selector is order-sensitive.
  const strip = HTML.slice(HTML.indexOf('<div class="ps-subtabs">'));
  const buttons = [...strip.slice(0, strip.indexOf('</div>'))
    .matchAll(/<button class="ps-subtab( active)?" onclick="switchPsTab\('([^']+)'\)">([^<]+)</g)]
    .map(m => ({ active: !!m[1], tab: m[2], label: m[3].trim() }));

  check('Payment Settings is the leftmost sub-tab',
        buttons[0] && buttons[0].tab === 'payment',
        buttons.map(b => b.tab).join(', '));
  check('and it is the one marked active',
        buttons[0] && buttons[0].active);
  check('exactly one sub-tab is marked active',
        buttons.filter(b => b.active).length === 1);
  check('the other sub-tabs are all still there',
        ['email', 'text', 'flags', 'digest', 'connect-health']
          .every(t => buttons.some(b => b.tab === t)),
        buttons.map(b => b.tab).join(', '));
}

console.log('\n— the panel —');
{
  check('#ps-payment is the active panel',
        /<div class="ps-subtab-content active" id="ps-payment">/.test(HTML));
  check('#ps-email is no longer active',
        /<div class="ps-subtab-content" id="ps-email">/.test(HTML));
}

console.log('\n— opening the tab actually loads it —');
{
  // Run the REAL switchPsTab against a DOM that mirrors the markup.
  const src = HTML.slice(HTML.indexOf('function switchPsTab(tab) {'));
  const body = src.slice(0, src.indexOf('\n}\n') + 3);

  const dom = new JSDOM(
    '<!doctype html><html><body>'
    + '<div class="ps-subtabs">'
    + ['payment', 'email', 'text', 'flags', 'digest', 'connect-health']
        .map((t, i) => `<button class="ps-subtab${i === 0 ? ' active' : ''}" `
                       + `onclick="switchPsTab('${t}')">${t}</button>`).join('')
    + '</div>'
    + ['payment', 'email', 'text', 'flags', 'digest', 'connect-health']
        .map((t, i) => `<div class="ps-subtab-content${i === 0 ? ' active' : ''}" `
                       + `id="ps-${t}"></div>`).join('')
    + '</body></html>',
    { url: 'https://gigsfill.com/app/admin.html', runScripts: 'outside-only' });
  const w = dom.window;
  const called = [];
  for (const fn of ['loadPaymentSettings', 'loadVenuePaymentOverrides',
                    'loadEmailSettings', 'loadFlaggedVenues', 'loadDigestStats',
                    'loadConnectHealth'])
    w[fn] = () => called.push(fn);
  w.eval(body);

  w.switchPsTab('payment');
  check('switchPsTab("payment") highlights the Payment button',
        w.document.querySelector('.ps-subtab.active').textContent === 'payment',
        w.document.querySelector('.ps-subtab.active').textContent);
  check('...shows the #ps-payment panel',
        w.document.getElementById('ps-payment').classList.contains('active'));
  check('...and fires BOTH payment loaders, so the panel is not empty',
        called.includes('loadPaymentSettings')
        && called.includes('loadVenuePaymentOverrides'),
        called.join(', '));
  check('...and fires no other tab\'s loader',
        !called.some(c => ['loadEmailSettings', 'loadFlaggedVenues',
                           'loadDigestStats', 'loadConnectHealth'].includes(c)),
        called.join(', '));

  // Switching away and back must still work.
  called.length = 0;
  w.switchPsTab('email');
  check('switching to Email still loads Email',
        called.includes('loadEmailSettings') && !called.includes('loadPaymentSettings'),
        called.join(', '));
  check('and only one sub-tab is highlighted at a time',
        w.document.querySelectorAll('.ps-subtab.active').length === 1
        && w.document.querySelectorAll('.ps-subtab-content.active').length === 1);
}

console.log('\n— the tab-entry hook —');
{
  const i = HTML.indexOf("if (tab === 'platform')");
  const line = HTML.slice(i, HTML.indexOf('\n', i));
  check('entering Platform Settings goes through switchPsTab',
        /switchPsTab\('payment'\)/.test(line), line.trim());
  check('it does not just call a loader directly, which would leave the '
        + 'highlight and the panel disagreeing',
        !/loadEmailSettings\(\)/.test(line), line.trim());
}

console.log('\n— a page LOAD, not a tab click —');
{
  // The regression this guards, reported 2026-11-19: *"refreshing the
  // Platform Settings tab page, and the Venue Free Trials doesn't
  // populate."* Platform Settings is the default top-level tab in the
  // MARKUP and nothing calls switchTab('platform') on load, so the
  // tab-entry hook never fires on a refresh and the default sub-tab's
  // lazy loaders never ran.
  //
  // Not cosmetic: autoSavePaymentSettings deliberately sends
  // `platform_fee_tiers` even when blank (an empty tier string means "go
  // back to the flat percentage"), so an unpopulated default panel plus
  // one Save would have erased the live declining fee schedule.
  check('Platform Settings is the default top-level tab in the markup',
        /<button class="tab active" onclick="switchTab\('platform'\)"/.test(HTML));
  check('...and its panel is active in the markup too',
        /<div class="tab-content active" id="platform-tab">/.test(HTML));

  const PLAT = fs.readFileSync(
    path.join(ROOT, 'app/static/js/admin-platform.js'), 'utf8');
  // There are ten DOMContentLoaded handlers in this file; anchor on the
  // one whose own comment says why it exists, not on the first match.
  const anchor = '// Also load on DOMContentLoaded since platform is the '
                 + 'default active tab';
  check('the page-load handler is still where its comment says it is',
        PLAT.includes(anchor));
  const i = PLAT.indexOf(anchor);
  const onLoad = PLAT.slice(i, PLAT.indexOf('\n  });', i));
  check('the page-load handler selects the default sub-tab',
        /switchPsTab\('payment'\)/.test(onLoad),
        'without this a refresh shows an empty Payment Settings panel');
  check('...guarded, since it lives in a different file than switchPsTab',
        /typeof switchPsTab === 'function'/.test(onLoad));
  check('...and switchPsTab is defined BEFORE this script loads',
        HTML.indexOf('function switchPsTab(tab) {')
          < HTML.indexOf('admin-platform.js?v='));

  // Today's other lesson: a fix nobody receives is not a fix.
  const m = HTML.match(/admin-platform\.js\?v=(\d+)/);
  check('admin-platform.js carries a cache-buster', !!m, String(m));
  check('...bumped past v=39, the build without this fix',
        m && Number(m[1]) >= 40, m && m[1]);
}

console.log('\n— why an empty panel was dangerous, not just ugly —');
{
  // The whole fix rests on an asymmetry in the saver. If that asymmetry
  // ever goes away the urgency does too, and if the function is renamed
  // the comments explaining the fix start pointing at nothing -- which is
  // exactly what happened: the first version of this said
  // `savePaymentSettings`, a function that does not exist.
  const PLAT = fs.readFileSync(
    path.join(ROOT, 'app/static/js/admin-platform.js'), 'utf8');
  check('the payment saver is named what the comments say it is',
        /window\.autoSavePaymentSettings\s*=\s*async function/.test(PLAT));
  check('...and no comment still refers to a savePaymentSettings',
        !/[^o]savePaymentSettings/.test(PLAT.replace(/autoSavePaymentSettings/g, 'X')));

  const i = PLAT.indexOf('window.autoSavePaymentSettings');
  const body = PLAT.slice(i, i + 4000);
  // The numeric fee fields are guarded against blank...
  check('blank numeric fee fields are skipped', /if \(venuePct !== ''\)/.test(body));
  check('...and so is the minimum fee', /if \(minFee !== ''\)/.test(body));
  // ...but the tier string is NOT, deliberately, which is the whole risk.
  check('the tier schedule is sent even when blank',
        /if \(tiers !== null && tiers !== undefined\)/.test(body),
        'an empty tier string means "back to the flat percentage"');
  check('the self-pay fee type is sent on element presence, not value',
        /if \(document\.getElementById\('selfPayFeeTypeFlat'\)\)/.test(body));
  check('the self-pay billing switch likewise',
        /if \(document\.getElementById\('selfPayBillingEnabled'\)\)/.test(body));
}

console.log(failures ? `\n${failures} FAILED` : '\nall ok');
process.exit(failures ? 1 : 0);
