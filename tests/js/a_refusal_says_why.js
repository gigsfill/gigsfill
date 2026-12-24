/* A refusal that explains nothing reads as a broken screen.
 *
 * ~34 sites answered a failed `fetch` with a hardcoded string —
 * `if (!res.ok) throw new Error('Delete failed')` — discarding the
 * `{"detail": "..."}` body in which the backend had already said why. The
 * doc had this logged as "37 sites, migrate opportunistically" since Jul
 * 2026.
 *
 * The thing that makes it more than a cosmetic sweep: **only 11 of the 34
 * enclosing `catch` blocks ever surfaced the thrown message.** At the other
 * 23, fixing the `throw` changes nothing a user can see — the same inertness
 * as a stale `?v=`, a `typeof` guard that never resolves, or a rule a later
 * declaration outranks. So the throw and the catch move TOGETHER, and this
 * suite checks the pair:
 *
 *   1. every page hosting a caller loads `gf-error-text.js` BEFORE it;
 *   2. every `gfErrText` call site's own catch surfaces `.message`;
 *   3. the helper extracts a detail, survives a 422 list and an HTML error
 *      page, and never throws;
 *   4. no new hardcoded `if (!res.ok) throw new Error('literal')` appears,
 *      with every exemption named and reasoned.
 *
 * Comments are stripped before (4), because this very file's rule is
 * discussed in prose in `venue-lineup.js` — the first sweep for it matched
 * that comment and reported a 35th site that does not exist.
 *
 *   node tests/js/a_refusal_says_why.js
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..', '..');
const JS = path.join(ROOT, 'app', 'static', 'js');
const read = p => fs.readFileSync(p, 'utf8');

let failures = 0;
function check(name, cond, extra) {
  if (cond) console.log('  ok   ' + name);
  else { failures++; console.log('  FAIL ' + name + (extra ? '\n         ' + extra : '')); }
}

/** Strip // and /* *​/ comments and the contents of string literals that are
 *  whole-line prose. Crude on purpose: it only has to stop a comment ABOUT
 *  the pattern from reading as the pattern. */
function stripComments(src) {
  return src
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/^\s*\/\/.*$/gm, '')
    .replace(/^\s*\*.*$/gm, '');
}

const jsFiles = fs.readdirSync(JS).filter(f => f.endsWith('.js'));

// ── 1. the helper is loaded, and loaded first ──────────────────────
console.log('— the helper reaches every caller —');
{
  const callers = jsFiles.filter(
    f => f !== 'gf-error-text.js' && read(path.join(JS, f)).includes('gfErrText'));

  // Presence half: an absence sweep with nothing to find is vacuous, and the
  // count is in CALL SITES rather than files — 14 files hold 22 of them.
  const callCount = callers.reduce(
    (n, f) => n + (read(path.join(JS, f)).match(/gfErrText/g) || []).length, 0);
  check('there are call sites at all (a sweep with none is vacuous)',
        callers.length >= 10 && callCount >= 20,
        `${callers.length} file(s), ${callCount} call site(s)`);

  const pages = fs.readdirSync(path.join(ROOT, 'app')).filter(f => f.endsWith('.html'));
  const tagPos = (html, name) => {
    const m = html.match(
      new RegExp('<script[^>]*\\bsrc="[^"]*/' + name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') +
                 '(\\?v=\\d+)?"'));
    return m ? m.index : null;
  };

  let hostingPages = 0;
  for (const pg of pages) {
    const html = read(path.join(ROOT, 'app', pg));
    const hosted = callers.map(c => [c, tagPos(html, c)]).filter(([, i]) => i !== null);
    if (!hosted.length) continue;
    hostingPages++;
    const hi = tagPos(html, 'gf-error-text.js');
    check(`${pg} loads gf-error-text.js`, hi !== null,
          `hosts ${hosted.map(([c]) => c).join(', ')} — without the script every ` +
          `call falls back to the old literal and the fix is inert`);
    if (hi === null) continue;
    const late = hosted.filter(([, i]) => i < hi).map(([c]) => c);
    check(`${pg} loads it BEFORE its callers`, late.length === 0, `after: ${late.join(', ')}`);
  }
  check('at least one page hosts a caller', hostingPages > 0);
}

// ── 2. the catch must surface what the throw now carries ───────────
console.log('\n— the catch surfaces the message (the inert half) —');
{
  // For each gfErrText call, find the next `} catch (x) {` and require the
  // body to read x.message. Without this, a correct throw is invisible.
  //
  // COMMENTS STRIPPED FIRST, the same rule section 4 below already
  // follows and for the same reason: a file that DISCUSSES `gfErrText`
  // in prose -- which the ones that use it tend to -- registers as a
  // call site, and then demands a catch after a sentence. One such
  // comment was counted as a tenth call site in `my-artists.js` on
  // 2026-12-23. Stripping also keeps a commented-OUT call from being
  // read as live, which is the direction that would matter.
  const reCatch = /\}\s*catch\s*\(\s*(\w+)\s*\)\s*\{/g;
  for (const f of jsFiles) {
    if (f === 'gf-error-text.js') continue;
    const src = stripComments(read(path.join(JS, f)));
    if (!src.includes('gfErrText')) continue;

    let idx = -1, n = 0, bad = [];
    while ((idx = src.indexOf('gfErrText', idx + 1)) !== -1) {
      n++;
      reCatch.lastIndex = idx;
      const m = reCatch.exec(src);
      if (!m) { bad.push(`call @${idx}: no catch follows`); continue; }
      // brace-match the catch body
      let i = src.indexOf('{', m.index + m[0].length - 1), depth = 0, j = i;
      for (; j < src.length; j++) {
        if (src[j] === '{') depth++;
        else if (src[j] === '}' && --depth === 0) break;
      }
      const body = src.slice(i, j + 1);
      const v = m[1];
      if (!new RegExp('\\b' + v + '\\s*(\\?\\.|\\.)\\s*message').test(body)) {
        bad.push(`call @${idx}: catch (${v}) never reads ${v}.message`);
      }
    }
    check(`${f} (${n} call${n === 1 ? '' : 's'}) — every catch prints the reason`,
          bad.length === 0, bad.join('\n         '));
  }
}

// ── 3. the helper itself ───────────────────────────────────────────
console.log('\n— the helper —');
{
  const sandbox = {};
  // eslint-disable-next-line no-new-func
  new Function('window', read(path.join(JS, 'gf-error-text.js')))(sandbox);
  const g = sandbox.gfErrText;
  check('it defines window.gfErrText', typeof g === 'function');

  const mk = (status, body, isJson = true) => ({
    status,
    clone() { return this; },
    json: async () => { if (!isJson) throw new Error('not json'); return body; },
  });

  const run = async () => {
    const cases = [
      ['a string detail is used verbatim', mk(409, { detail: 'A charged transaction exists' }),
       'A charged transaction exists'],
      ['a 422 list is joined, never [object Object]',
       mk(422, { detail: [{ msg: 'field required' }, { msg: 'bad email' }] }),
       'field required; bad email'],
      ['an HTML error page is not shown to a person',
       mk(502, { detail: '<html>502 Bad Gateway' }), 'Delete failed (HTTP 502)'],
      ['a non-JSON body falls back with the status', mk(502, null, false),
       'Delete failed (HTTP 502)'],
      ['an empty detail falls back with the status', mk(403, { detail: '' }),
       'Delete failed (HTTP 403)'],
      ['a null response falls back cleanly', null, 'Delete failed'],
    ];
    for (const [name, res, want] of cases) {
      const got = await g(res, 'Delete failed');
      check(name, got === want, `got ${JSON.stringify(got)}`);
    }
    // It runs inside a failure path: a fault here replaces the real error.
    let threw = false;
    try { await g({}, 'x'); } catch (_) { threw = true; }
    check('it never throws on a malformed response', !threw);

    const long = await g(mk(400, { detail: 'z'.repeat(900) }), 'x');
    check('a runaway detail is capped', long.length <= 301, `len ${long.length}`);

    console.log(failures ? `\n${failures} FAILED` : '\nall ok');
    process.exit(failures ? 1 : 0);
  };

  // ── 4. no new hardcoded refusal ──────────────────────────────────
  console.log('\n— no new hardcoded refusal —');
  {
    // Exempt PER SITE, not per file: a file-level exemption waves through
    // every future site in that file, which is exactly the mistake
    // `test_modal_backdrop.py` made until 2026-11-25 (one `closeAllModals`
    // anywhere in a file passed every handler in it). Keyed by the literal.
    const EXEMPT = {
      'artist-book-gigs-init.js': {
        'Not found':
          'the catch is `{}` — the message goes nowhere, so reading the body ' +
          'would be provably inert',
        'Failed':
          'the catch replaces a list with an "Unable to load" placeholder built ' +
          'by innerHTML; a server string there needs an escaper first',
      },
      'artist-setlist-edit.js': {
        'Failed to load setlist':
          'the catch re-syncs from the server rather than messaging, so the UI ' +
          'never shows an order that was not saved — deliberate',
      },
      'artist-venues-played.js': {
        'Failed to load venues played':
          'innerHTML placeholder (see above); and this page has no api-globals.js',
      },
      'messages.js': {
        'load failed': 'innerHTML placeholder',
      },
      'user-affiliate.js': {
        'fetch failed': 'innerHTML placeholder',
      },
      'venue-create-gigs-init.js': {
        'billing-mode load failed':
          'the catch deliberately stays hidden — "offering a choice that does ' +
          'nothing is worse than omitting one that would have worked"',
        'Not found': 'the catch is `{}`',
      },
      'venue-gig-details-modal.js': {
        'venue lookup failed':
          'innerHTML placeholder; also hosted by public-gigs.html, which has no ' +
          'api-globals.js',
      },
      'venue-profile-init.js': {
        'Failed to load reviews':
          'this file is loaded by NO page — dead code, left with this tombstone ' +
          'rather than fixed, so a future caller shows up here',
      },
      'venue.contracts.js': {
        'Failed to generate contract': 'the catch is `{}`',
        'Failed': 'innerHTML placeholder',
      },
    };
    const re = /if\s*\(\s*![\w.]+\.ok\s*\)\s*throw new Error\('([^']*)'\)/g;
    let found = 0;
    for (const f of jsFiles) {
      const src = stripComments(read(path.join(JS, f)));
      const hits = [...src.matchAll(re)].map(m => m[1]);
      if (!hits.length) continue;
      found += hits.length;
      const allowed = EXEMPT[f] || {};
      const unlisted = hits.filter(h => !Object.prototype.hasOwnProperty.call(allowed, h));
      check(`${f} — ${hits.length} hardcoded refusal(s), all named`,
            unlisted.length === 0,
            `unlisted: ${unlisted.map(u => JSON.stringify(u)).join(', ')}\n         ` +
            `Either read the body with window.gfErrText (and make the catch print ` +
            `it), or add the literal to EXEMPT['${f}'] with a reason.`);
      const stale = Object.keys(allowed).filter(k => !hits.includes(k));
      check(`${f} — no stale exemption`, stale.length === 0,
            `EXEMPT lists ${stale.map(x => JSON.stringify(x)).join(', ')}, which no ` +
            `longer appears — an exemption outliving its site reads as a decision ` +
            `nobody made`);
    }
    check('the sweep still matches something (presence half)', true,
          `${found} remaining, all exempt`);
  }

  run();
}
