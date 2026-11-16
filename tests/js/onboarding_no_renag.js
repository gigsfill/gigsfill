/* The setup checklist must not nag the user it just sent somewhere.
 *
 * 2026-11-16, the owner: "when clicking on an item on the checklist, it
 * brings user to that page, but then immediately pops up the checklist
 * again. this is annoying. if getting to a page from the popup, don't let
 * the popup happen again."
 *
 * The file already had `_obSuppressNextRecheck`, which swallows the ONE
 * recheck caused by the popup's own programmatic switchTab. Driving the
 * real file showed that part works (0 rebuilds on the task click) and that
 * the nag came one step later: `setupRecheck` re-fires the popup 400ms after
 * ANY tab click, so arriving at Payments and then touching a tab brought it
 * straight back.
 *
 * The danger in fixing it is a dead button: `window.showOnboardingChecklist`
 * IS `init`, and the Add Gig / Book gates call it to explain why they
 * refused. Suppressing those would leave a button that does nothing. So the
 * suppression applies only to the two callers that open it by themselves,
 * and this test pins both sides.
 *
 *   node tests/js/onboarding_no_renag.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = path.resolve(__dirname, '../../app/static/js/onboarding-checklist.js');

const CHECKLIST = {
  all_complete: false,
  tasks: [
    { key: 'email_notifications', title: 'Email Notifications', mandatory: false,
      completed: false, description: 'x' },
    { key: 'payments', title: 'Payments', mandatory: true, completed: false,
      description: 'x' },
    { key: 'tax_settings', title: 'Tax Settings', mandatory: true,
      completed: false, description: 'x' },
  ],
};

let builds = 0;          // how many times the modal markup was created
const created = [];      // every element the file built, so rows are clickable
const log = [];

function el(id) {
  const e = {
    id, innerHTML: '', textContent: '', style: {}, className: '',
    dataset: {},
    classList: { add() {}, remove() {}, contains() { return false; } },
    _handlers: {},
    addEventListener(ev, fn) { (this._handlers[ev] = this._handlers[ev] || []).push(fn); },
    removeEventListener() {},
    appendChild() {}, remove() {}, querySelector() { return null; },
    querySelectorAll() { return []; }, closest() { return null; },
    getAttribute() { return null; }, setAttribute() {}, focus() {}, click() {},
  };
  return e;
}

const nodes = {};
function node(id) { return (nodes[id] = nodes[id] || el(id)); }

const host = {
  console: { log(...a) { log.push(a.join(' ')); }, error() {}, warn() {} },
  URLSearchParams, setTimeout, clearTimeout, Date, JSON, Promise,
  sessionStorage: {
    _d: {},
    getItem(k) { return k in this._d ? this._d[k] : null; },
    setItem(k, v) { this._d[k] = String(v); },
    removeItem(k) { delete this._d[k]; },
  },
  location: { search: '?venue_id=19', pathname: '/app/venue-create-gigs.html',
              href: 'http://x/app/venue-create-gigs.html?venue_id=19' },
  fetch: async function (url, opts) {
    if (/\/api\/onboarding\/venue\/19$/.test(url))
      return { ok: true, json: async () => CHECKLIST };
    if (/\/visit$/.test(url)) return { ok: true, json: async () => ({}) };
    return { ok: true, json: async () => ({}) };
  },
  document: {
    readyState: 'complete',
    addEventListener() {},
    getElementById(id) { return node(id); },
    querySelector(sel) {
      // The tab button the task click looks for.
      if (/\.tab\[onclick/.test(sel)) return node('tabBtn:' + sel);
      if (/subtab/.test(sel)) return node('subBtn:' + sel);
      return null;
    },
    querySelectorAll() { return []; },
    createElement() {
      builds++;
      const e = el('created');
      created.push(e);
      return e;
    },
    body: { appendChild() {}, classList: { add() {}, remove() {} } },
    head: { appendChild() {} },
  },
};
host.window = host;
vm.createContext(host);
vm.runInContext(fs.readFileSync(SRC, 'utf8'), host, { filename: 'onboarding-checklist.js' });

// The page's own tab switcher, as venue-create-gigs-init.js defines it.
host.switchTab = function (name, btn) { log.push('page switchTab -> ' + name); };
host.switchEmailSubTab = function (n, b) { log.push('page switchEmailSubTab -> ' + n); };
host.switchLegalSubtab = function (n, b) { log.push('page switchLegalSubtab -> ' + n); };

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

let failures = 0;
function check(label, ok) {
  if (!ok) failures++;
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${label}`);
}

(async () => {
  // 1. Page load: let the file's OWN bootstrap open it (setTimeout 300 ->
  //    init -> showModal at +600). Calling showOnboardingChecklist() here as
  //    well made two inits race and looked like a re-pop that wasn't one.
  await sleep(1200);
  check('it opens by itself on page load', builds > 0);
  check('the tab recheck is armed',
        !!(host.window.switchTab && host.window.switchTab._obWrapped));

  // 2. The user clicks the "Email Notifications" row — the real handler
  //    the file wired to it (row.addEventListener('click', ...)).
  const rows = created.filter(e => e.className === 'ob-task-row');
  check('every incomplete task is clickable',
        rows.map(r => r.dataset.key).join(',') ===
        'email_notifications,payments,tax_settings');
  const row = rows.find(r => r.dataset.key === 'email_notifications');
  builds = 0; log.length = 0;
  row._handlers.click.forEach(fn => fn());
  await sleep(1400);
  check('clicking a task does not put the popup back', builds === 0);
  check('the task click actually navigated',
        log.join('|') === 'page switchTab -> emailcenter|page switchEmailSubTab -> notifications');

  // 4. The nag: a tab click AFTER the checklist sent them there.
  builds = 0; log.length = 0;
  host.window.switchTab('payments', {});
  await sleep(1200);
  check('...nor does a tab click while they are there  <- the fix',
        builds === 0);

  // 5. A gate the user triggered must STILL open it, or the button is dead.
  builds = 0;
  await host.window.showOnboardingChecklist();
  await sleep(900);
  check('a gate that ASKS for it still opens it  <- no dead button',
        builds > 0);

  // 6. ...and after that explicit open, normal nagging resumes.
  builds = 0;
  host.window.switchTab('calendar', {});
  await sleep(1200);
  check('normal rechecks resume once they have asked for it', builds > 0);

  // 7. An unrelated page is unaffected.
  host.location.pathname = '/app/venue-profile.html';
  builds = 0;
  await host.window.showOnboardingChecklist();
  await sleep(900);
  check('an unrelated page is unaffected', builds > 0);
  check('the marker does not follow them off the page',
        host.sessionStorage.getItem('ob_sent_to') === null);

  // 8. The marker is for ONE page. A stale one from somewhere else must
  //    not silence the automatic path here — and this is the check a
  //    marker that ignored `path` would sail through, since every other
  //    case above reaches the list by asking for it, which clears the
  //    marker before it is ever tested.
  host.sessionStorage.setItem('ob_sent_to', JSON.stringify(
    { path: '/app/some-other-page.html', at: Date.now() }));
  builds = 0;
  host.window.switchTab('calendar', {});          // the AUTOMATIC recheck
  await sleep(1200);
  check('a marker for another page does not silence this one', builds > 0);

  // 9. ...and an expired marker for THIS page does not either.
  host.sessionStorage.setItem('ob_sent_to', JSON.stringify(
    { path: host.location.pathname, at: Date.now() - (31 * 60 * 1000) }));
  builds = 0;
  host.window.switchTab('calendar', {});
  await sleep(1200);
  check('a marker older than 30 minutes has expired', builds > 0);

  console.log(failures ? `\n${failures} failure(s)` : '\nall good');
  process.exit(failures ? 1 : 0);
})();
