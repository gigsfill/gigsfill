/* The Users tab's "Email Clicked" column, rendered by the shipped file.
 *
 * 2026-11-16, the owner: "on the Users tab, we have Last Login, can we add
 * another column to the right of this that shows if they've clicked on the
 * email, so user can see who is poking around if they haven't officially
 * logged in and created an account?"
 *
 * Two things a source assertion cannot check and this does: that the grid
 * has as many TRACKS as the row has CELLS (get that wrong and every column
 * after it is shifted one to the left, which is how a seventh column
 * silently breaks the other six), and that the cell says the right thing in
 * each of the four states — never invited, invited and untouched, opened
 * once, opened repeatedly.
 *
 *   node tests/js/users_email_clicked_column.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = path.resolve(__dirname, '../../app/static/js/entity-users.js');

let failures = 0;
function check(label, ok, detail) {
  if (!ok) failures++;
  console.log(`  ${ok ? 'ok  ' : 'FAIL'}  ${label}`);
  if (!ok && detail) console.log(`        ${detail}`);
}

const MIN = 60 * 1000;

function render(users) {
  let html = '';
  const container = {
    get innerHTML() { return html; },
    set innerHTML(v) { html = v; },
  };
  const host = {
    console, Date, Math, JSON, parseInt, isNaN, String, RegExp,
    document: { getElementById: (id) => (id === 'list' ? container : null) },
    jsAttr: JSON.stringify,
  };
  host.window = host;
  vm.createContext(host);
  // `class EntityUsersManager {}` at top level is a lexical binding, not a
  // property of the global object, so reach it by name after evaluating.
  vm.runInContext(fs.readFileSync(SRC, 'utf8') +
                  '\n;globalThis.__EUM = EntityUsersManager;',
                  host, { filename: 'entity-users.js' });

  const mgr = new host.__EUM('venue', 19);
  mgr.users = users;
  mgr.renderUsersList('list');
  return html;
}

// One row per state, so the cells can be told apart by their text.
const now = Date.now();
const rows = [
  { user_id: 7, role: 'owner', first_name: 'John', last_name: 'Carta',
    email: 'owner@x.com', last_login: new Date(now - 5 * MIN).toISOString() },
  { user_id: null, role: 'pending', invitation_id: 11, first_name: 'Not',
    last_name: 'Opened', email: 'quiet@x.com',
    first_opened_at: null, last_opened_at: null, open_count: 0 },
  { user_id: null, role: 'pending', invitation_id: 12, first_name: 'Looked',
    last_name: 'Once', email: 'once@x.com',
    first_opened_at: new Date(now - 90 * MIN).toISOString(),
    last_opened_at: new Date(now - 90 * MIN).toISOString(), open_count: 1 },
  { user_id: null, role: 'pending', invitation_id: 13, first_name: 'Keeps',
    last_name: 'Looking', email: 'keen@x.com',
    first_opened_at: new Date(now - 3 * 1440 * MIN).toISOString(),
    last_opened_at: new Date(now - 12 * MIN).toISOString(), open_count: 4 },
];

const html = render(rows);

// ── the grid lines up ────────────────────────────────────────────────────
const headerBlockRaw = html.slice(html.indexOf('entity-users-header'),
                                  html.indexOf('entity-item'));
const headerGrid = (html.match(/entity-users-header[^>]*grid-template-columns:\s*([^;]+);/) || [])[1];
const rowGrid = (html.match(/entity-item[^]*?grid-template-columns:\s*([^;]+);/) || [])[1];
check('the header and the rows use the same tracks',
      headerGrid && rowGrid && headerGrid.trim() === rowGrid.trim(),
      `header=${headerGrid} row=${rowGrid}`);

const tracks = (headerGrid || '').trim().split(/\s+/).length;
// Count the direct children of one row's grid div.
const firstRow = html.slice(html.indexOf('entity-item'));
const rowInner = firstRow.slice(firstRow.indexOf('padding: 12px 16px;">') + 21);
const cells = (rowInner.slice(0, rowInner.indexOf('</div>')).match(/<span|<button|<div/g) || []).length;
check(`the row has one cell per track`, tracks === cells,
      `${tracks} tracks but ${cells} cells — every column after the short one shifts`);
check('there are seven of them', tracks === 7, `tracks=${tracks}`);
// The header must name them too, or one column has no title.
const headerCells = (headerBlockRaw.match(/<span/g) || []).length;
check('the header has a cell for every track', headerCells === tracks,
      `${headerCells} header cells, ${tracks} tracks`);

// ── the column exists, in the right place ────────────────────────────────
const headerBlock = html.slice(0, html.indexOf('</div>'));
const iLogin = headerBlock.indexOf('Last Login');
const iClicked = headerBlock.indexOf('Email Clicked');
check('"Email Clicked" is a header', iClicked !== -1);
check('...immediately to the right of Last Login', iLogin !== -1 && iClicked > iLogin,
      `Last Login at ${iLogin}, Email Clicked at ${iClicked}`);

// ── the four states ──────────────────────────────────────────────────────
/* ONE row, bounded by the next row's opening div.
 *
 * A fixed-length window after the email address was the first version, and
 * it bled into the following row: every assertion then had three rows'
 * markup to satisfy it, and a mutation that removed the member's dash still
 * "passed" because the next row happened to contain one. */
function rowFor(email) {
  const starts = [];
  let at = html.indexOf('<div class="entity-item"');
  while (at !== -1) { starts.push(at); at = html.indexOf('<div class="entity-item"', at + 1); }
  const i = html.indexOf(email);
  const start = starts.filter(s => s < i).pop();
  const end = starts.find(s => s > i);
  if (start === undefined) throw new Error('row not found for ' + email);
  const row = html.slice(start, end === undefined ? html.length : end);
  if (!row.includes(email)) throw new Error('row slice lost ' + email);
  return row;
}
function cellFor(email) { return rowFor(email); }
const owner = cellFor('owner@x.com');
check('a member with no invitation shows a dash', /&mdash;/.test(owner));
check('...and still shows their Last Login', /5m ago/.test(owner));

const quiet = cellFor('quiet@x.com');
check('an untouched invitation reads "Not yet"', /Not yet/.test(quiet));
check('...and is not coloured as activity', !/#22c55e/.test(quiet.slice(0, quiet.indexOf('Pending'))));

const once = cellFor('once@x.com');
check('one open shows the time with no multiplier', /1h ago/.test(once) && !/1&times;/.test(once));
check('...and is coloured as activity', /#22c55e/.test(once));
check('...with the exact stamp on hover', /title="Opened once/.test(once));

const keen = cellFor('keen@x.com');
check('repeat opens show the count', /4&times;/.test(keen));
check('...and the MOST RECENT open, not the first', /12m ago/.test(keen) && !/3d ago/.test(keen));
check('...with both ends on hover', /title="Opened 4 times\. First [^"]*, last /.test(keen));

console.log(failures ? `\n${failures} failure(s)` : '\nall good');
process.exit(failures ? 1 : 0);
