/**
 * The header dropdown's My Artists / My Venues entries, driven in jsdom
 * against the REAL app/static/js/user-dropdown.js.
 *
 * 2026-11-17, the owner: *"under profile, I want to add My Artists and My
 * Venues, show them depending on what the User controls. If only artists,
 * don't show the My Venues option obviuosly... if they have more than one
 * artist or venue, add an arrow next to My Artists, the user can click this
 * and then expand under, showing the artists, so they can go directly to
 * that artist or venue"*
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(
  path.join(ROOT, 'app/static/js/user-dropdown.js'), 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) { console.log('  ok   ' + name); }
  else { failures++; console.log('  FAIL ' + name + (extra ? '  — ' + extra : '')); }
}

async function build({ artists, venues, pathname, isAdmin }) {
  const dom = new JSDOM(
    '<!doctype html><html><head></head><body>' +
    '<div class="header-actions"></div></body></html>',
    { url: 'https://gigsfill.com' + (pathname || '/app/user-profile.html'),
      runScripts: 'outside-only' });
  const w = dom.window;
  w.fetch = async (url) => {
    const body =
      url.indexOf('/api/me') === 0
        ? { id: 1, first_name: 'Jo', last_name: 'Q',
            is_admin: isAdmin === undefined ? 'false' : isAdmin }
      : url.indexOf('/api/my/artists') === 0 ? artists
      : url.indexOf('/api/my/venues') === 0 ? venues
      : {};
    return { ok: true, json: async () => body };
  };
  w.eval(SRC);
  await w.initUserDropdown();
  return w;
}

function menu(w) {
  const el = w.document.querySelector('.user-dropdown-menu');
  return el ? el.innerHTML : '';
}
function labels(w) {
  return Array.from(w.document.querySelectorAll('.user-dropdown-menu a'))
    .map(a => a.textContent.trim());
}

const A2 = [{ id: 1, name: 'Fridays Past' }, { id: 3, name: 'Fifty Proof' }];
const A1 = [{ id: 1, name: 'Fridays Past' }];
const V2 = [{ id: 7, venue_name: 'Wolfe Canyon', name: 'Wolfe Canyon' },
            { id: 8, venue_name: 'The Other Bar', name: 'The Other Bar' }];

(async () => {
  console.log('\n— an artist-only user —');
  {
    const w = await build({ artists: A2, venues: [] });
    check('My Artists is offered', labels(w).includes('My Artists'));
    check('My Venues is NOT offered', !labels(w).includes('My Venues'),
          'the owner: "If only artists, don\'t show the My Venues option"');
    check('the label goes to the profile tab that lists them',
          menu(w).includes('user-profile.html?tab=my-artists'));
  }

  console.log('\n— a venue-only user —');
  {
    const w = await build({ artists: [], venues: V2 });
    check('My Venues is offered', labels(w).includes('My Venues'));
    check('My Artists is NOT offered', !labels(w).includes('My Artists'));
  }

  console.log('\n— a user with neither —');
  {
    const w = await build({ artists: [], venues: [] });
    check('neither entry appears',
          !labels(w).includes('My Artists') && !labels(w).includes('My Venues'));
    check('the rest of the menu is intact', labels(w).includes('My Profile'));
  }

  console.log('\n— one act: no arrow —');
  {
    const w = await build({ artists: A1, venues: [] });
    check('the row is there', labels(w).includes('My Artists'));
    check('but no caret', w.document.querySelectorAll('.gf-dd-caret').length === 0,
          'an arrow over a list of one is just another click');
    check('and no sub-list', w.document.querySelectorAll('.gf-dd-sub').length === 0);
  }

  console.log('\n— several acts: the arrow expands them —');
  {
    const w = await build({ artists: A2, venues: V2 });
    const carets = w.document.querySelectorAll('.gf-dd-caret');
    check('one caret per section', carets.length === 2,
          'got ' + carets.length);
    const sub = w.document.getElementById('gf-dd-sub-my-artists');
    check('the sub-list starts collapsed', sub && !sub.classList.contains('open'));

    // The caret's own click handler, as the markup wires it.
    const ev = new w.Event('click', { bubbles: true, cancelable: true });
    let propagationStopped = false;
    ev.stopPropagation = () => { propagationStopped = true; };
    Object.defineProperty(ev, 'currentTarget', { value: carets[0] });
    w.toggleDropdownSection(ev, 'my-artists');
    check('it opens', sub.classList.contains('open'));
    check('the caret turns', carets[0].classList.contains('open'));
    check('the menu is NOT closed by it', propagationStopped,
          'expanding is not choosing — the person is still deciding');
    check('aria follows', carets[0].getAttribute('aria-expanded') === 'true');

    w.toggleDropdownSection(ev, 'my-artists');
    check('and it closes again', !sub.classList.contains('open'));

    check('each act links straight to its own page',
          menu(w).includes('artist-book-gigs.html?artist_id=1')
          && menu(w).includes('artist-book-gigs.html?artist_id=3'));
    check('each venue links straight to its own page',
          menu(w).includes('venue-create-gigs.html?venue_id=7')
          && menu(w).includes('venue-create-gigs.html?venue_id=8'));
    check('the names are listed', labels(w).includes('Fridays Past')
          && labels(w).includes('Wolfe Canyon'));
  }

  console.log('\n— a name with markup in it —');
  {
    const w = await build({
      artists: [{ id: 1, name: '<img src=x onerror=alert(1)>' },
                { id: 2, name: 'Second' }], venues: [] });
    check('it is escaped, not rendered',
          w.document.querySelectorAll('.gf-dd-sub img').length === 0,
          menu(w).slice(0, 200));
  }

  console.log('\n— a failing endpoint —');
  {
    const dom = new JSDOM(
      '<!doctype html><html><body><div class="header-actions"></div></body></html>',
      { url: 'https://gigsfill.com/app/user-profile.html', runScripts: 'outside-only' });
    const w = dom.window;
    w.fetch = async (url) => {
      if (url.indexOf('/api/me') === 0) {
        return { ok: true, json: async () => ({ id: 1, first_name: 'Jo' }) };
      }
      throw new Error('network');
    };
    w.eval(SRC);
    await w.initUserDropdown();
    check('the menu still renders', labels(w).includes('My Profile'),
          'a dead entity endpoint must not cost the person their Sign Out');
    check('with no entity rows', !labels(w).includes('My Artists'));
  }

  console.log('\n— hovering a section opens it —');
  {
    const w = await build({ artists: A2, venues: V2 });
    const row = w.document.querySelector('.gf-dd-row');
    const sub = w.document.getElementById('gf-dd-sub-my-artists');
    check('it is wired on the row, not only the caret',
          (row.getAttribute('onmouseenter') || '').indexOf('dropdownDwell') > -1,
          'a mouse heading for "My Artists" lands on the label');
    check('closed to start with', !sub.classList.contains('open'));

    // jsdom has no real hover, so :hover never matches -- the guard that
    // re-checks it is the thing under test here, so it is stubbed to say
    // the pointer is still there.
    row.matches = () => true;
    w.dropdownDwell(row, 'my-artists');
    check('nothing happens immediately', !sub.classList.contains('open'),
          'brushing past must not make the menu jump about');
    await new Promise(r => setTimeout(r, 1100));
    check('and it opens after a second', sub.classList.contains('open'));
    const caret = row.querySelector('.gf-dd-caret');
    check('with the caret turned', caret.classList.contains('open')
          && caret.getAttribute('aria-expanded') === 'true');
  }

  console.log('\n— leaving before the second is up —');
  {
    const w = await build({ artists: A2, venues: V2 });
    const row = w.document.querySelector('.gf-dd-row');
    const sub = w.document.getElementById('gf-dd-sub-my-artists');
    row.matches = () => true;
    w.dropdownDwell(row, 'my-artists');
    w.dropdownDwellOff();
    await new Promise(r => setTimeout(r, 1100));
    check('it stays closed', !sub.classList.contains('open'));
  }

  console.log('\n— the mouse moved on, but the timer fired —');
  {
    const w = await build({ artists: A2, venues: V2 });
    const row = w.document.querySelector('.gf-dd-row');
    const sub = w.document.getElementById('gf-dd-sub-my-artists');
    row.matches = () => false;          // no longer hovered when it fires
    w.dropdownDwell(row, 'my-artists');
    await new Promise(r => setTimeout(r, 1100));
    check('it does not open behind the pointer',
          !sub.classList.contains('open'));
  }

  console.log('\n— a click still decides —');
  {
    const w = await build({ artists: A2, venues: V2 });
    const row = w.document.querySelector('.gf-dd-row');
    const sub = w.document.getElementById('gf-dd-sub-my-artists');
    const ev = new w.Event('click', { bubbles: true, cancelable: true });
    Object.defineProperty(ev, 'currentTarget',
                          { value: row.querySelector('.gf-dd-caret') });
    row.matches = () => true;
    w.dropdownDwell(row, 'my-artists');     // dwell pending
    w.toggleDropdownSection(ev, 'my-artists');
    check('the click opens it at once', sub.classList.contains('open'));
    w.toggleDropdownSection(ev, 'my-artists');
    check('and closes it again', !sub.classList.contains('open'));
    await new Promise(r => setTimeout(r, 1100));
    check('the cancelled dwell does not re-open it',
          !sub.classList.contains('open'),
          'a pending timer must not fight the click that just closed it');
  }

  console.log('\n— one act: nothing to dwell on —');
  {
    const w = await build({ artists: A1, venues: [] });
    const row = w.document.querySelector('.gf-dd-row');
    check('no dwell handler', !row.getAttribute('onmouseenter'),
          'there is no sub-list to open');
  }

  console.log('\n— the Admin link —');
  {
    const w = await build({ artists: [], venues: [], isAdmin: 'true' });
    const items = labels(w);
    check('an admin gets it', items.includes('Admin'));
    check('at the very top', items[0] === 'Admin',
          'the owner: "put it at the very top with a separator line under it"');
    const menu = w.document.querySelector('.user-dropdown-menu');
    const kids = Array.from(menu.children);
    check('with a separator under it',
          kids[0].tagName === 'A' && kids[0].textContent.trim() === 'Admin'
          && kids[1].className === 'divider',
          kids.slice(0, 2).map(k => k.tagName + '.' + k.className).join(','));
    check('and it goes to the admin page',
          (kids[0].getAttribute('href') || '').indexOf('/app/admin.html') === 0);
  }

  console.log('\n— a user who is not an admin —');
  {
    const w = await build({ artists: [], venues: [] });
    check('does not see it', !labels(w).includes('Admin'));
  }

  console.log('\n— is_admin as the string "false" —');
  {
    // The literal string 'false' is truthy in JS, which is how this goes
    // wrong: a truthiness test would hand every user the admin link.
    const w = await build({ artists: [], venues: [], isAdmin: 'false' });
    check('is still not an admin', !labels(w).includes('Admin'));
    const w2 = await build({ artists: [], venues: [], isAdmin: 0 });
    check('nor is 0', !labels(w2).includes('Admin'));
    const w3 = await build({ artists: [], venues: [], isAdmin: 1 });
    check('while 1 is', labels(w3).includes('Admin'));
    const w4 = await build({ artists: [], venues: [], isAdmin: true });
    check('and so is true', labels(w4).includes('Admin'));
  }

  console.log('\n— the rename —');
  {
    const w = await build({ artists: [], venues: [] });
    check('"Profile" now reads "My Profile"', labels(w).includes('My Profile'));
    check('and the old label is gone', !labels(w).includes('Profile'));
  }

  console.log(failures ? `\n${failures} FAILED` : '\nall ok');
  process.exit(failures ? 1 : 0);
})();
