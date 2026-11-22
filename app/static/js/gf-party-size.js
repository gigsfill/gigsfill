/**
 * How many of you? — one list, two pages.
 *
 * 2026-11-22, the owner, about the reply form on the artist's public
 * calendar: *"instead of one to whatever do it like we did on the other
 * page where it has 123456789+ or however we did it"*.
 *
 * The other page is `app/showcase.html`, which had this list inline. Rather
 * than paste a second copy it lives here, because the list is not arbitrary
 * — its last value IS the server's cap. `MAX_PARTY = 20` in
 * `backend/routes/showcases.py` clamps every `party_size`, so an option
 * above it would be silently reduced on save and the visitor would be shown
 * a number the platform never stored. `tests/test_party_size_one_list.py`
 * fails if the two drift, or if a third copy appears.
 *
 * Why it thins out after 8: the gap between 1 and 2 matters (it is the
 * difference between a head and a couple), the gap between 15 and 16 does
 * not, and a 20-row dropdown is harder to use than a 12-row one. The last
 * option carries a "+" because it is a ceiling, not a count — somebody
 * bringing thirty picks 20 and the artist asks them.
 *
 * Deliberately no module system and no dependencies: `showcase.html` is an
 * unauthenticated page that loads two stylesheets and one tracker, and this
 * must not be the thing that makes it need a bundle.
 */
(function (root) {
  'use strict';

  /* Must end at MAX_PARTY. See the file comment. */
  var SIZES = [1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20];

  /* `<option>` markup, with `selected` on whichever value is nearest at or
   * below the one asked for -- a row already holding `party_size = 9` has
   * no exact option, and silently showing "1" would invite the visitor to
   * save a smaller number than the one they gave. */
  function options(selected) {
    var want = parseInt(selected, 10);
    if (!want || want < 1) want = 1;
    var pick = SIZES[0];
    for (var i = 0; i < SIZES.length; i++) {
      if (SIZES[i] <= want) pick = SIZES[i];
    }
    var last = SIZES[SIZES.length - 1];
    return SIZES.map(function (n) {
      return '<option value="' + n + '"' + (n === pick ? ' selected' : '') +
             '>' + n + (n === last ? '+' : '') + '</option>';
    }).join('');
  }

  var api = { sizes: SIZES, max: SIZES[SIZES.length - 1], options: options };
  if (root) {
    /* Assigned to `window` BY NAME rather than through the `root` alias.
       `tests/test_no_silent_no_ops.py` sweeps for globals that are called
       and defined nowhere -- the shape where a guarded `window.x && x()`
       leaves a button that silently does nothing -- and it looks for
       `window.X =`. Through the alias this file defines nothing as far as
       that sweep, or a reader, can tell. `root` is only truthy when
       `window` exists, so this is the same assignment. */
    window.gfPartySizes = SIZES;
    window.gfPartyOptions = options;
    window.gfPartySize = api;
  }
  if (typeof module === 'object' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : null);
