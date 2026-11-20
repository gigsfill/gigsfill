/* The Add Artist / Add Venue modals on the user profile, against the real
 * page and the real script.
 *
 * 2026-11-17, reported by a real user: "Tried to add a third band under my
 * profile and kept 'Creating...' and never came back. Tried several times."
 * The create had worked -- 200 OK, the artist was in the database -- but the
 * success path never put the submit button back, and the modal is one node
 * reused for the next create. So the SECOND create was impossible: the
 * button reopened already disabled, nothing was ever sent, and the journal
 * showed one POST against several attempts. That is the regression this
 * file exists to catch, which is why it drives two creates in a row.
 *
 * Same report: "in the popup, if user clicks away, outside of the popup, it
 * closes, lose all work. shouldn't happen."
 *
 * Run: node tests/js/profile_create_modal_dom.js   (needs jsdom)
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const PAGE = path.resolve(__dirname, '../../app/user-profile.html');
const SRC = path.resolve(__dirname, '../../app/static/js/user-profile.js');
/* The page loads this FIRST, and user-profile.js renders the modal's three
   option lists out of the globals it sets. Evaluating only user-profile.js
   would leave GF_STYLES undefined and the lists empty for a reason the
   real page does not have. */
const TAX = path.resolve(__dirname, '../../app/static/js/gf-taxonomy.js');

let failed = 0;
const ok = (name, cond, extra) => {
  if (!cond) failed++;
  console.log((cond ? 'PASS  ' : 'FAIL  ') + name +
              (extra === undefined ? '' : '  ' + extra));
};
process.on('exit', () => {
  if (failed) { console.log(failed + ' FAILED'); process.exitCode = 1; }
});

/* The real page markup, with none of the page's own scripts run -- then the
 * real user-profile.js evaluated into it. Nothing about the modals is
 * reconstructed here, so if the button's selector or the field ids move,
 * this notices. */
function boot(routes) {
  const dom = new JSDOM(fs.readFileSync(PAGE, 'utf8'), {
    url: 'http://x/app/user-profile.html',
    runScripts: 'outside-only'
  });
  const win = dom.window;
  win.calls = [];
  win.esc = (s) => String(s === undefined || s === null ? '' : s);
  win.fetch = async (url, opts) => {
    win.calls.push({ url: String(url), body: opts && opts.body });
    for (const [frag, answer] of routes) {
      if (String(url).indexOf(frag) !== -1) {
        return {
          ok: answer.ok !== false,
          status: answer.ok === false ? 400 : 200,
          json: async () => answer.json || {},
          text: async () => answer.text || ''
        };
      }
    }
    return { ok: true, status: 200, json: async () => ({}), text: async () => '' };
  };
  win.eval(fs.readFileSync(TAX, 'utf8'));
  win.eval(fs.readFileSync(SRC, 'utf8'));
  // The page's own listeners are installed on DOMContentLoaded, which has
  // already fired by the time the script is evaluated.
  win.document.dispatchEvent(new win.Event('DOMContentLoaded'));
  return win;
}

const DEFAULT_ROUTES = [
  ['/api/validate-city', { json: { valid: true, state: 'KS' } }],
  ['/api/check-duplicate', { json: { duplicate: false } }],
  ['/api/me', { json: { email: 'jeff@example.com', first_name: 'Jeff', last_name: 'Carta' } }],
  ['/api/artists', { json: { id: 37 } }],
  ['/api/venues', { json: { id: 7 } }]
];

const btn = (win, modalId) =>
  win.document.querySelector('#' + modalId + ' .btn.primary[onclick*="submit"]');
const shown = (win, id) =>
  win.document.getElementById(id).style.display !== 'none';
const wait = (ms) => new Promise(r => setTimeout(r, ms));

function fillArtist(win, name) {
  const d = win.document;
  d.getElementById('modal_artistName').value = name;
  d.getElementById('modal_artistType').value = 'DJ';   // no styles/lineup
  d.getElementById('modal_artistCity').value = 'Overland Park';
  d.getElementById('modal_artistState').value = 'KS';
  d.getElementById('modal_artistBio').value = '';
}

(async () => {
  // 0. The harness is driving the real thing.
  let w = boot(DEFAULT_ROUTES);
  ok('the real script defines the create flow',
     typeof w.submitArtistModal === 'function' &&
     typeof w.openAddArtistModal === 'function');
  ok('the real page carries the submit button',
     !!btn(w, 'addArtistModal'),
     btn(w, 'addArtistModal') && btn(w, 'addArtistModal').textContent);

  // 1. First create: the button goes busy and the modal closes.
  await w.openAddArtistModal();
  ok('the button starts ready',
     btn(w, 'addArtistModal').disabled === false &&
     /Create Artist/.test(btn(w, 'addArtistModal').textContent));
  fillArtist(w, 'Begin the Begin');
  await w.submitArtistModal();
  await wait(10);
  ok('the artist was posted',
     w.calls.some(c => c.url === '/api/artists' &&
                       /Begin the Begin/.test(c.body || '')),
     JSON.stringify(w.calls.map(c => c.url)));
  ok('the modal closes on success', !shown(w, 'addArtistModal'));

  // 2. THE REGRESSION. Second create, same page, same modal node.
  ok('the button is ready again after a success',
     btn(w, 'addArtistModal').disabled === false,
     'disabled=' + btn(w, 'addArtistModal').disabled);
  ok('and it does not still say Creating...',
     btn(w, 'addArtistModal').textContent === 'Create Artist',
     JSON.stringify(btn(w, 'addArtistModal').textContent));
  await w.openAddArtistModal();
  ok('reopening leaves it ready', btn(w, 'addArtistModal').disabled === false);

  // ...and open fixes it even when the modal was hidden WITHOUT going
  // through close, which is the other way a dead button survives.
  btn(w, 'addArtistModal').disabled = true;
  btn(w, 'addArtistModal').textContent = 'Creating...';
  w.document.getElementById('addArtistModal').style.display = 'none';
  await w.openAddArtistModal();
  ok('opening alone revives a button left busy',
     btn(w, 'addArtistModal').disabled === false &&
     btn(w, 'addArtistModal').textContent === 'Create Artist',
     btn(w, 'addArtistModal').textContent);
  fillArtist(w, 'A Third Band');
  await w.submitArtistModal();
  await wait(10);
  ok('a SECOND artist really posts',
     w.calls.filter(c => c.url === '/api/artists').length === 2,
     w.calls.filter(c => c.url === '/api/artists').length + ' posts');

  // 3. A failed create keeps the modal open AND the button usable, so the
  //    work is still on screen to retry.
  w = boot([['/api/artists', { ok: false, text: 'boom' }]].concat(DEFAULT_ROUTES));
  await w.openAddArtistModal();
  fillArtist(w, 'Doomed');
  await w.submitArtistModal();
  await wait(10);
  ok('a failed create stays open', shown(w, 'addArtistModal'));
  ok('a failed create re-enables the button',
     btn(w, 'addArtistModal').disabled === false &&
     btn(w, 'addArtistModal').textContent === 'Create Artist');
  ok('a failed create keeps what was typed',
     w.document.getElementById('modal_artistName').value === 'Doomed');
  ok('a failed create says so',
     /Failed to create artist/.test(
       w.document.getElementById('artistModalError').textContent));

  // 4. An outside click must not throw the form away.
  w = boot(DEFAULT_ROUTES);
  await w.openAddArtistModal();
  fillArtist(w, 'Half Typed');
  const overlay = w.document.getElementById('addArtistModal');
  overlay.dispatchEvent(new w.Event('click', { bubbles: true }));
  await wait(5);
  ok('a backdrop click leaves the artist modal open', shown(w, 'addArtistModal'));
  ok('and keeps every field',
     w.document.getElementById('modal_artistName').value === 'Half Typed' &&
     w.document.getElementById('modal_artistCity').value === 'Overland Park');

  w.openAddVenueModal();
  const vOverlay = w.document.getElementById('addVenueModal');
  w.document.getElementById('modal_venueName').value = 'The Room';
  vOverlay.dispatchEvent(new w.Event('click', { bubbles: true }));
  await wait(5);
  ok('a backdrop click leaves the venue modal open', shown(w, 'addVenueModal'));
  ok('and keeps its fields',
     w.document.getElementById('modal_venueName').value === 'The Room');

  // ...but Cancel and the X still close it, which are deliberate.
  w.closeAddArtistModal();
  ok('Cancel still closes', !shown(w, 'addArtistModal'));

  // 5. Nothing else on this page closes on an outside click either. The
  //    old listener also named #deleteConfirmModal, which does not exist
  //    here (the account-delete overlay is #deleteAccountModal and was
  //    never wired to it), so the listener went entirely rather than
  //    keeping a branch that cannot fire.
  ok('the dead id really is absent from the page',
     w.document.getElementById('deleteConfirmModal') === null);
  const acct = w.document.getElementById('deleteAccountModal');
  ok('the account-delete overlay is the one that exists', !!acct);
  if (acct) {
    acct.style.display = 'flex';
    acct.dispatchEvent(new w.Event('click', { bubbles: true }));
    await wait(5);
    ok('and it is unaffected by a backdrop click, as before',
       acct.style.display === 'flex', acct.style.display);
  }

  // 6. A name already taken in that city: nothing is created, and the
  //    dialog has to say so -- the owner went looking in the admin panel
  //    and in the database for a profile that was never written.
  w = boot([['/api/check-duplicate', { json: {
    duplicate: true, entity_id: 10, name: 'Test Artist',
    city: 'Thousand Oaks', state: 'CA', owner_id: 35, type: 'artist'
  } }]].concat(DEFAULT_ROUTES));
  await w.openAddArtistModal();
  fillArtist(w, 'Test Artist');
  w.submitArtistModal();
  await wait(20);
  const dup = w.document.getElementById('profileDupModal');
  ok('the duplicate dialog opens', !!dup);
  const dupText = dup ? dup.textContent : '';
  ok('it says nothing was created', /nothing was created/i.test(dupText), dupText.slice(0, 200));
  ok('it says the name belongs to another account',
     /another GigsFill account/i.test(dupText));
  ok('it offers the way through', /Request Access/.test(dupText));
  ok('and no artist was posted',
     !w.calls.some(c => c.url === '/api/artists'),
     JSON.stringify(w.calls.map(c => c.url)));

  // 7. Live Band: the three required lists must have CHOICES in them,
  //    on a modal opened for the first time.
  //
  //    2026-11-20, the owner: *"Add New Artist signup, this got messed
  //    up...choosing Live Band, the 3 options appear below, but the
  //    choices are not visible. i only see: Lineup (select at least one)
  //    Repertoire (select at least one) Styles (select at least one)"*
  //
  //    The lists are rendered from `gf-taxonomy.js` (CLAUDE.md: the
  //    option lists live there and in `gig_pay.py`, nowhere else) by
  //    `renderModalTaxonomy`. The call existed and its comment said
  //    "Rendered on open" -- but it sat in `closeAddArtistModal`, so the
  //    boxes were written only after the modal had been opened once and
  //    dismissed. Every first-time user got three required headings over
  //    three empty rows and could not create an artist at all.
  //
  //    So this opens a FRESH page and never closes the modal.
  w = boot(DEFAULT_ROUTES);
  await w.openAddArtistModal();
  w.document.getElementById('modal_artistType').value = 'Live Band';
  w.toggleModalBandFormats();

  const boxes = (id) => Array.from(
    w.document.querySelectorAll('#' + id + ' input[type="checkbox"]'))
    .map(cb => cb.value);

  const lineup = boxes('modal_lineupOptions');
  const rep = boxes('modal_repertoireOptions');
  const styles = boxes('modal_stylesOptions');

  ok('Lineup has its choices on a first open',
     lineup.join(',') === 'Solo,Duo,Trio,Full Band', '| ' + lineup.join(','));
  ok('Repertoire has its choices on a first open',
     rep.join(',') === 'Covers,Originals,Tribute', '| ' + rep.join(','));
  ok('Styles has its choices on a first open',
     styles.length >= 8, '| ' + styles.join(','));

  // The lists are the canonical ones, not a sixth copy that can drift:
  // the Styles list here had still offered the retired `Indie` and not
  // `Rap`, which is what moved them onto gf-taxonomy.js.
  ok('Styles comes from gf-taxonomy, so Rap is in and Indie is out',
     styles.indexOf('Rap') !== -1 && styles.indexOf('Indie') === -1,
     '| ' + styles.join(','));
  ok('and it IS the shared list, value for value',
     styles.join(',') === (w.GF_STYLES || []).join(','),
     '| page=' + styles.join(',') + ' | shared=' + (w.GF_STYLES || []).join(','));

  // Visible, not merely present: the three wrappers are un-hidden by the
  // type change, which is the other half of what the owner could see.
  ok('all three fields are showing for a Live Band',
     ['modal_lineupField', 'modal_repertoireField', 'modal_bandFormatsField']
       .every(id => w.document.getElementById(id).style.display === 'block'));
  ok('and hidden again for a DJ', (() => {
    w.document.getElementById('modal_artistType').value = 'DJ';
    w.toggleModalBandFormats();
    return ['modal_lineupField', 'modal_repertoireField',
            'modal_bandFormatsField']
      .every(id => w.document.getElementById(id).style.display === 'none');
  })());

  // 8. The pills: the gig modals' bubble, and the SAME save path.
  //
  //    2026-11-20, the owner: *"Let's use the same bubbles we use on the
  //    Gig modals, so user clicks and highlights each bubble, so the look
  //    is consistent."*
  //
  //    What matters here is that the markup changed and the read did not:
  //    `submitArtistModal` finds the ticked values with
  //    `querySelectorAll('[name=...]:checked')`, which works on a hidden
  //    input inside a label exactly as it worked on a visible box. So this
  //    ticks pills and then checks what is POSTED.
  const pills = (id) => Array.from(
    w.document.querySelectorAll('#' + id + ' label'));
  ok('every option is a .gf-pill, like the gig modal',
     ['modal_lineupOptions', 'modal_repertoireOptions', 'modal_stylesOptions']
       .every(id => pills(id).length > 0 &&
                    pills(id).every(l => l.className === 'gf-pill')),
     '| ' + pills('modal_stylesOptions').map(l => l.className).join(','));
  ok('each pill wraps its own checkbox, so the label toggles it',
     pills('modal_stylesOptions').every(l => {
       const cb = l.querySelector('input[type="checkbox"]');
       return cb && cb.name === 'modal_artist_style' && !!cb.value;
     }));
  ok('the three rows are .gf-pill-row',
     ['modal_lineupOptions', 'modal_repertoireOptions', 'modal_stylesOptions']
       .every(id => w.document.getElementById(id).className === 'gf-pill-row'));
  ok('the page loads the shared pill stylesheet', (() => {
    const hrefs = Array.from(w.document.querySelectorAll('link[rel=stylesheet]'))
      .map(l => l.getAttribute('href') || '');
    return hrefs.some(h => h.indexOf('gf-pills.css') !== -1);
  })());

  //    Tick three pills and create: the values have to arrive.
  //    Back to Live Band first -- the check above left the type on DJ, and
  //    `submitArtistModal` only collects these three for a Live Band.
  w.document.getElementById('modal_artistType').value = 'Live Band';
  w.toggleModalBandFormats();
  w.document.getElementById('modal_artistName').value = 'The Pill Test';
  w.document.getElementById('modal_artistCity').value = 'Overland Park';
  w.document.getElementById('modal_artistState').value = 'KS';
  const tick = (id, value) => {
    const cb = Array.from(w.document.querySelectorAll(
      '#' + id + ' input[type="checkbox"]')).find(c => c.value === value);
    cb.checked = true;
    cb.dispatchEvent(new w.Event('change', { bubbles: true }));
  };
  tick('modal_lineupOptions', 'Duo');
  tick('modal_repertoireOptions', 'Covers');
  tick('modal_stylesOptions', 'Country');
  w.document.getElementById('modal_hasOwnEquipment').checked = true;
  await w.submitArtistModal();
  await wait(10);
  const posted = w.calls.filter(c => c.url === '/api/artists').pop();
  ok('a pill-built artist really posts', !!posted,
     JSON.stringify(w.calls.map(c => c.url)));
  const body = posted ? JSON.parse(posted.body) : {};
  ok('the ticked Lineup pill arrives', body.band_formats === 'Duo', '| ' + body.band_formats);
  ok('the ticked Repertoire pill arrives', body.repertoire === 'Covers', '| ' + body.repertoire);
  ok('the ticked Styles pill arrives', body.styles === 'Country', '| ' + body.styles);
  ok('and the equipment answer still rides along',
     body.has_own_equipment === true, '| ' + body.has_own_equipment);

  // 9. The equipment checkbox says what the owner asked it to say.
  //    *"change 'We bring our own PA / equipment' to 'We have our own
  //    sound equipment'"*
  const page = fs.readFileSync(PAGE, 'utf8');
  ok('the equipment checkbox reads "We have our own sound equipment"',
     page.indexOf('We have our own sound equipment') !== -1 &&
     page.indexOf('We bring our own PA') === -1);

  // The tribute free text follows the tick, as it does in artist.edit.js.
  w = boot(DEFAULT_ROUTES);
  await w.openAddArtistModal();
  w.document.getElementById('modal_artistType').value = 'Live Band';
  w.toggleModalBandFormats();
  const trib = Array.from(w.document.querySelectorAll(
    '#modal_repertoireOptions input[type="checkbox"]'))
    .find(cb => cb.value === 'Tribute');
  ok('a Tribute tick reveals "Tribute to..."', (() => {
    trib.checked = true;
    trib.dispatchEvent(new w.Event('change', { bubbles: true }));
    return w.document.getElementById('modal_tributeToWrap').style.display
           === 'block';
  })());
  ok('and un-ticking it hides and clears the box', (() => {
    w.document.getElementById('modal_tributeTo').value = 'Tom Petty';
    trib.checked = false;
    trib.dispatchEvent(new w.Event('change', { bubbles: true }));
    return w.document.getElementById('modal_tributeToWrap').style.display
             === 'none' &&
           w.document.getElementById('modal_tributeTo').value === '';
  })());
})();
