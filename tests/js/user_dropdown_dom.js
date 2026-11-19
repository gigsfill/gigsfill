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
    // One per expandable section: My Artists and My Venues. Find Venues
    // deliberately has none -- it follows the artist the page is already
    // showing, so there is nothing to choose (2026-11-19).
    check('one caret per expandable section', carets.length === 2,
          'got ' + carets.length);
    check('Find Venues never expands',
          !w.document.getElementById('gf-dd-sub-find-venues'));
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

  console.log('\n— hovering a section opens it after a beat —');
  {
    // 2026-11-19, the owner: *"we have a delay when hovering over My
    // Artists and My Venues. Get rid of the delay, just expand
    // immediately when hovering over it. then, make it go away when you
    // stop hovering, so auto expand/collapse, but keep showing arrow."*
    const w = await build({ artists: A2, venues: V2 });
    const group = w.document.querySelector('.gf-dd-group');
    const sub = w.document.getElementById('gf-dd-sub-my-artists');
    check('closed to start with', !sub.classList.contains('open'));
    check('no dwell timer survives anywhere',
          typeof w.dropdownDwell === 'undefined'
          && typeof w.dropdownDwellOff === 'undefined');

    // jsdom has no real hover, so :hover never matches -- and the timer
    // re-checks it before opening. Stub it to say the pointer is still
    // on the group, which is the case under test.
    group.matches = () => true;
    const caret = group.querySelector('.gf-dd-caret');

    w.dropdownHoverOpen('my-artists');
    check('nothing happens on the way past', !sub.classList.contains('open'),
          'dragging toward Sign Out crosses both rows');
    await new Promise(r => setTimeout(r, 620));
    check('and it opens after about half a second',
          sub.classList.contains('open'));
    check('the arrow stays and turns', !!caret && caret.classList.contains('open')
          && caret.getAttribute('aria-expanded') === 'true');

    w.dropdownHoverClose('my-artists');
    check('it collapses the moment you leave — no delay out',
          !sub.classList.contains('open'));
    check('the arrow turns back', !caret.classList.contains('open')
          && caret.getAttribute('aria-expanded') === 'false');

    // A pending open must not fire after the pointer has gone.
    w.dropdownHoverOpen('my-artists');
    w.dropdownHoverClose('my-artists');
    await new Promise(r => setTimeout(r, 620));
    check('a cancelled open never lands', !sub.classList.contains('open'),
          'it would expand with the pointer somewhere else entirely');
  }

  console.log('\n— the submenu is INSIDE the hover target —');
  {
    // The trap. The submenu is a sibling of the row, so a leave handler on
    // the ROW fires the instant the pointer moves down into the list it
    // just opened: the list vanishes under the mouse on its way to the
    // name it came for. Both handlers must sit on the group that wraps
    // the row AND the submenu.
    const w = await build({ artists: A2, venues: V2 });
    const group = w.document.querySelector('.gf-dd-group');
    const row = group.querySelector('.gf-dd-row');
    const sub = w.document.getElementById('gf-dd-sub-my-artists');

    check('a group wrapper exists', !!group);
    check('the hover handlers are on the group',
          (group.getAttribute('onmouseenter') || '').indexOf('dropdownHoverOpen') > -1
          && (group.getAttribute('onmouseleave') || '').indexOf('dropdownHoverClose') > -1);
    check('and NOT on the row',
          !row.getAttribute('onmouseenter') && !row.getAttribute('onmouseleave'),
          'a leave on the row closes the submenu as you reach for it');
    check('the submenu is a descendant of the group',
          group.contains(sub),
          'otherwise moving into it counts as leaving');
    check('the row is too', group.contains(row));
    // One per entity section: My Artists, My Venues.
    check('one group per expandable section',
          w.document.querySelectorAll('.gf-dd-group').length === 2,
          'got ' + w.document.querySelectorAll('.gf-dd-group').length);
  }

  console.log('\n— a click still decides, for touch —');
  {
    // There is no hover on a phone, so the caret click is the only way
    // into the list at all.
    const w = await build({ artists: A2, venues: V2 });
    const group = w.document.querySelector('.gf-dd-group');
    const sub = w.document.getElementById('gf-dd-sub-my-artists');
    const ev = new w.Event('click', { bubbles: true, cancelable: true });
    Object.defineProperty(ev, 'currentTarget',
                          { value: group.querySelector('.gf-dd-caret') });
    w.toggleDropdownSection(ev, 'my-artists');
    check('the click opens it at once', sub.classList.contains('open'));
    w.toggleDropdownSection(ev, 'my-artists');
    check('and closes it again', !sub.classList.contains('open'));
    // A pending hover open must not undo a deliberate close.
    group.matches = () => true;
    w.dropdownHoverOpen('my-artists');
    w.toggleDropdownSection(ev, 'my-artists');   // opens
    w.toggleDropdownSection(ev, 'my-artists');   // closes
    await new Promise(r => setTimeout(r, 620));
    check('and a pending hover does not re-open it',
          !sub.classList.contains('open'));
  }

  console.log('\n— one act: nothing to expand —');
  {
    const w = await build({ artists: A1, venues: [] });
    const row = w.document.querySelector('.gf-dd-row');
    check('no group wrapper at all',
          w.document.querySelectorAll('.gf-dd-group').length === 0,
          'a single act has nothing to expand into');
    check('and no hover handler', !row.getAttribute('onmouseenter'),
          'there is no sub-list to open');
  }

  console.log('\n— Find Venues follows the page it is on —');
  {
    // 2026-11-19, the owner: *"Find Venues is a little confusing. It
    // should never expand to show users' artists like it currently does
    // ... Admin page AND user-profile page, don't show Find Venues
    // button. After User chooses an artist to view, now we can show 'Find
    // Venues', because we know which artist they are searching with."*
    const findLinks = (w) => [...w.document.querySelectorAll('.user-dropdown-menu a')]
      .filter(a => (a.getAttribute('href') || '').indexOf('venue-discovery') > -1);

    // On a page that names one of the viewer's own acts.
    let w = await build({ artists: A2, venues: V2,
                          pathname: '/app/artist-book-gigs.html?artist_id=' + A2[1].id });
    let links = findLinks(w);
    check('an artist page gets exactly one link', links.length === 1,
          'got ' + links.length);
    check('it reads "Find Venues"', links[0] && links[0].textContent.trim() === 'Find Venues');
    check('and carries THAT page\'s artist, not the first one',
          links[0] && new URL(links[0].href, 'http://x').searchParams.get('artist_id')
            === String(A2[1].id),
          links[0] && links[0].getAttribute('href'));
    check('with no sub-list', !w.document.getElementById('gf-dd-sub-find-venues'));

    // The user profile page: no artist chosen yet.
    w = await build({ artists: A2, venues: V2, pathname: '/app/user-profile.html' });
    check('the user profile shows none', findLinks(w).length === 0,
          'no act chosen yet, so there is nothing to search with');

    // The admin page.
    w = await build({ artists: A2, venues: V2, pathname: '/app/admin.html',
                      isAdmin: 'true' });
    check('the admin page shows none', findLinks(w).length === 0);

    // A venue page carries venue_id, not artist_id.
    w = await build({ artists: A2, venues: V2,
                      pathname: '/app/venue-create-gigs.html?venue_id=' + V2[0].id });
    check('a venue page shows none', findLinks(w).length === 0);
  }

  console.log('\n— a crafted artist_id earns nothing —');
  {
    // The id is checked against the viewer's OWN acts, or a URL someone
    // typed yields a link that asks for preferred status as another
    // person's band.
    const w = await build({ artists: A2, venues: V2,
                            pathname: '/app/artist-book-gigs.html?artist_id=999999' });
    const links = [...w.document.querySelectorAll('.user-dropdown-menu a')]
      .filter(a => (a.getAttribute('href') || '').indexOf('venue-discovery') > -1);
    check('an id the viewer does not own produces no link', links.length === 0);
  }

  console.log('\n— a venue-only user —');
  {
    const w = await build({ artists: [], venues: V2,
                            pathname: '/app/venue-create-gigs.html?venue_id=' + V2[0].id });
    const links = [...w.document.querySelectorAll('.user-dropdown-menu a')]
      .filter(a => (a.getAttribute('href') || '').indexOf('venue-discovery') > -1);
    check('gets no Find Venues link at all', links.length === 0,
          'it is the artist side of preferred status');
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
