/**
 * email-template-shield.js
 * Carry {{mustache}} tags safely through a WYSIWYG round-trip.
 *
 * ── The problem ────────────────────────────────────────────────────────────
 * Every email template is an HTML table, and the conditional blocks wrap
 * table ROWS:
 *
 *     {{#band_formats}}<tr><td>Lineup</td><td>{{band_formats}}</td></tr>{{/band_formats}}
 *
 * `{{#band_formats}}` is a character token sitting in HTML5's "in table"
 * insertion mode, and the spec says to FOSTER-PARENT character tokens: move
 * them out of the table, before it. TinyMCE sets content with innerHTML and
 * reads it back with getContent(), so opening one of these templates and
 * pressing Save rewrote it as:
 *
 *     {{#artist_type}}{{/artist_type}}
 *     {{#band_formats}}{{/band_formats}}
 *     <table>… <tr><td>Lineup</td>…</tr> …</table>
 *
 * — the open and close tags collapsed together above the table, and the rows
 * they used to guard now render unconditionally. Measured 2026-11-16 against
 * the real 69 templates through a spec-compliant parser: 23 would have been
 * silently destroyed this way. None had been yet, so nothing needed repairing.
 *
 * ── The fix ────────────────────────────────────────────────────────────────
 * A COMMENT token in "in table" mode is inserted into the current node, not
 * foster-parented. So a tag the parser would move gets wrapped in a comment
 * for the duration of the edit. Two shapes come back out:
 *
 *   {{#x}}<tr>…</tr>{{/x}}  ->  <tr data-gf-if="x">…</tr>
 *       A real attribute on a real row. It survives any round-trip, it is
 *       visible in the code view, content_style can mark it in the editor,
 *       and deleting the row deletes the whole conditional rather than
 *       leaving an orphaned {{#x}}{{/x}} pair behind.
 *
 *   anything else in table context  ->  <!--gf:{{…}}-->
 *       {{slots_html}}, {{fee_row}}, {{line_items}} — bare variables that
 *       expand to rows. Nothing valid can carry them, so they ride as
 *       comments.
 *
 * Tags OUTSIDE a table are left exactly as they are: {{artist_name}} in a
 * paragraph must stay visible and editable, which is the whole point of the
 * editor.
 *
 * Pure functions over a DOM that is passed in, so node can drive them with
 * jsdom — see tests/js/email_template_shield.js.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.EmailTemplateShield = api;
})(typeof window !== 'undefined' ? window : null, function () {
  'use strict';

  var TAG_RE = /\{\{[^{}]*\}\}/g;
  var MARK = 'gf:';

  /**
   * Shield only the tags that live in TEXT. A tag inside an attribute value
   * -- `href="...?artist_id={{artist_id}}&open_gig={{gig_id}}"`, which a
   * dozen templates use for their CTA button -- must be left alone: a
   * comment cannot exist inside an attribute, so it would be escaped to
   * `&lt;!--gf:{{artist_id}}--&gt;` on the way out and shielded AGAIN on the
   * next open, nesting one layer deeper per save. Found exactly that way:
   * the round-trip was stable in its tags and conditionals but the body
   * grew 32 bytes every pass.
   *
   * Attribute values cannot contain `<` or `>` unescaped, so "inside a tag"
   * is just "after an unmatched `<`".
   */
  function _shieldText(html, wrap) {
    var out = '', i = 0, n = html.length;
    while (i < n) {
      var lt = html.indexOf('<', i);
      if (lt === -1) { out += html.slice(i).replace(TAG_RE, wrap); break; }
      out += html.slice(i, lt).replace(TAG_RE, wrap);
      var gt = html.indexOf('>', lt);
      if (gt === -1) { out += html.slice(lt); break; }   // malformed; leave it
      out += html.slice(lt, gt + 1);                     // a tag: verbatim
      i = gt + 1;
    }
    return out;
  }
  // The elements whose child text gets foster-parented out of the table.
  var TABLE_CTX = { TABLE: 1, TBODY: 1, THEAD: 1, TFOOT: 1, TR: 1 };
  var CHIP_CLASS = 'mceNonEditable gf-var';

  function _doc(dom) {
    if (dom && dom.createElement) return dom;
    if (typeof document !== 'undefined') return document;
    throw new Error('email-template-shield needs a document');
  }

  function _host(dom, html) {
    var d = _doc(dom);
    var el = d.createElement('div');
    el.innerHTML = html;
    return el;
  }

  function _comments(d, root) {
    // TreeWalker over comments; collected eagerly because we mutate as we go.
    var out = [];
    var w = d.createTreeWalker(root, 128 /* SHOW_COMMENT */, null, false);
    var n;
    while ((n = w.nextNode())) out.push(n);
    return out;
  }

  /**
   * Template source -> what the editor should hold.
   * Idempotent: running it on already-shielded HTML changes nothing.
   */
  function toEditor(html, dom) {
    var d = _doc(dom);
    if (html == null) return '';
    // 1. Shield every tag, so the parser cannot move any of them, then let
    //    the real parser tell us where each one actually lives.
    var shielded = _shieldText(String(html), function (m) {
      return '<!--' + MARK + m + '-->';
    });
    var host = _host(d, shielded);

    // 2. The ones NOT in table context become ATOMIC CHIPS — visible, but
    //    a single indivisible node.
    //
    //    Known issue 25 in the reference doc, reported by admins: styling
    //    text that contains a placeholder makes the editor wrap a <span>
    //    around HALF of it, so `{{venue_name}}` is saved as
    //    `{<span style="font-size:18px">{venue_name}}</span>`. Nothing looks
    //    wrong in the editor. `email_service.render_template` matches
    //    `{{venue_name}}` literally, finds nothing, and the raw placeholder
    //    goes out in the email.
    //
    //    TinyMCE 6 treats `.mceNonEditable` as one unit in core — no plugin
    //    — so a formatter cannot get inside it and a caret cannot land
    //    mid-placeholder. fromEditor unwraps them again.
    _comments(d, host).forEach(function (c) {
      if (c.nodeValue.indexOf(MARK) !== 0) return;
      var parent = c.parentNode;
      if (parent && TABLE_CTX[parent.nodeName]) return;      // keep shielded
      // Already chipped: this is a second pass over editor content. Put the
      // text back and leave the existing chip alone, or chips nest one layer
      // deeper on every open. Caught by the idempotence test, which is the
      // second time that check has earned its place in this file.
      if (parent && parent.getAttribute &&
          parent.getAttribute('data-gf-var') !== null) {
        parent.replaceChild(
          d.createTextNode(c.nodeValue.slice(MARK.length)), c);
        return;
      }
      var chip = d.createElement('span');
      chip.className = CHIP_CLASS;
      chip.setAttribute('data-gf-var', '1');
      chip.setAttribute('contenteditable', 'false');
      chip.textContent = c.nodeValue.slice(MARK.length);
      parent.replaceChild(chip, c);
    });

    // 3. Fold `{{#x}} <tr>… {{/x}}` onto the rows themselves.
    //    A conditional may guard SEVERAL consecutive rows -- hold_series_
    //    offer_artist wraps a spacer row and a Notes row in one
    //    {{#notes_to_artist}} -- so every row in the run is marked, and
    //    fromEditor merges a consecutive run back into one block. Marking
    //    each row rather than the run as a whole is what makes a single row
    //    individually deletable; `{{#x}}a{{/x}}{{#x}}b{{/x}}` and
    //    `{{#x}}ab{{/x}}` render identically, so splitting one costs nothing.
    _comments(d, host).forEach(function (open) {
      if (!open.parentNode) return;                           // already folded
      var m = /^gf:\{\{#(\w+)\}\}$/.exec(open.nodeValue);
      if (!m) return;
      var rows = [];
      var n = open.nextSibling;
      while (n) {
        if (n.nodeType === 3 && !n.nodeValue.trim()) { n = n.nextSibling; continue; }
        if (n.nodeName === 'TR') { rows.push(n); n = n.nextSibling; continue; }
        break;
      }
      if (!rows.length) return;
      if (!n || n.nodeType !== 8 || n.nodeValue !== 'gf:{{/' + m[1] + '}}') return;
      rows.forEach(function (row) { row.setAttribute('data-gf-if', m[1]); });
      open.parentNode.removeChild(open);
      n.parentNode.removeChild(n);
    });

    return host.innerHTML;
  }

  /**
   * What the editor holds -> template source. The inverse of toEditor.
   */
  function fromEditor(html, dom) {
    var d = _doc(dom);
    if (html == null) return '';
    var host = _host(d, String(html));

    // 1. Rows carrying a conditional get their wrapper back, as comments so
    //    that this output can be re-parsed without foster-parenting. A run
    //    of consecutive rows under the same name is re-wrapped once, which
    //    is what restores a multi-row conditional to the shape it came in.
    var marked = Array.prototype.slice.call(host.querySelectorAll('tr[data-gf-if]'));
    while (marked.length) {
      var first = marked.shift();
      var name = first.getAttribute('data-gf-if');
      if (!/^\w+$/.test(name)) { first.removeAttribute('data-gf-if'); continue; }
      var run = [first];
      // Walk forward over siblings carrying the same name.
      var n = first.nextSibling;
      while (n) {
        if (n.nodeType === 3 && !n.nodeValue.trim()) { n = n.nextSibling; continue; }
        if (n.nodeName === 'TR' && n.getAttribute('data-gf-if') === name) {
          run.push(n);
          marked.splice(marked.indexOf(n), 1);
          n = n.nextSibling;
          continue;
        }
        break;
      }
      var last = run[run.length - 1];
      run.forEach(function (row) { row.removeAttribute('data-gf-if'); });
      first.parentNode.insertBefore(d.createComment(MARK + '{{#' + name + '}}'), first);
      if (last.nextSibling) {
        last.parentNode.insertBefore(d.createComment(MARK + '{{/' + name + '}}'), last.nextSibling);
      } else {
        last.parentNode.appendChild(d.createComment(MARK + '{{/' + name + '}}'));
      }
    }

    // 2. Chips become plain text again. textContent, not innerHTML, so a
    //    style the editor did manage to apply INSIDE one is discarded rather
    //    than saved into the middle of a placeholder.
    var chips = Array.prototype.slice.call(host.querySelectorAll('[data-gf-var]'));
    chips.forEach(function (chip) {
      chip.parentNode.replaceChild(d.createTextNode(chip.textContent), chip);
    });

    // 3. Every remaining shield becomes plain text again.
    var out = host.innerHTML.replace(
      /<!--gf:(\{\{[^{}]*\}\})-->/g, function (_, tag) { return tag; });

    return out;
  }

  // A placeholder with markup anywhere inside it, braces included. The
  // reported shape is `{<span style="font-size:18px">{venue_name}}</span>`:
  // the editor's <span> landed BETWEEN the two opening braces, so a pattern
  // anchored on a literal `{{` sees nothing wrong.
  var SPLIT_RE =
    /\{(?:<[^>]*>|\s)*\{((?:[^{}<>]|<[^>]*>)*?)\}(?:<[^>]*>|\s)*\}/g;

  /**
   * Placeholders broken apart by inline markup, as they currently read.
   *
   * Detection only, deliberately. Rewriting the braces back together would
   * strip an opening tag and leave its close behind, unbalancing the markup
   * around it -- so the editor PREVENTS the split (atomic chips, see
   * toEditor) and the save REFUSES anything that arrives split anyway, from
   * a paste or from a template the old editor already mangled. Refusing says
   * which placeholder and leaves the admin a code view to fix it in; a
   * silent half-repair would not.
   */
  function splitPlaceholders(html) {
    var out = [];
    String(html == null ? '' : html).replace(SPLIT_RE, function (whole, inner) {
      if (whole.indexOf('<') !== -1) {
        out.push(inner.replace(/<[^>]*>/g, '').trim());
      }
      return whole;
    });
    return out;
  }

  /**
   * The tags a body contains, in document order. Comparing this before and
   * after an edit is how the editor can refuse to save a round-trip that
   * lost or reordered a conditional.
   */
  function tags(html) {
    return String(html == null ? '' : html).match(TAG_RE) || [];
  }

  /**
   * Conditionals that no longer wrap anything — `{{#x}}{{/x}}` — which is
   * the exact signature of the foster-parenting bug, and also of an admin
   * deleting the contents of a conditional row by hand.
   */
  function emptyConditionals(html) {
    var out = [];
    var re = /\{\{#(\w+)\}\}\s*\{\{\/\1\}\}/g;
    var m;
    while ((m = re.exec(String(html == null ? '' : html)))) out.push(m[1]);
    return out;
  }

  /**
   * Conditionals whose open and close no longer pair up.
   */
  function unbalancedConditionals(html) {
    var stack = [], bad = [];
    tags(html).forEach(function (t) {
      var o = /^\{\{#(\w+)\}\}$/.exec(t);
      var c = /^\{\{\/(\w+)\}\}$/.exec(t);
      if (o) stack.push(o[1]);
      else if (c) {
        if (!stack.length || stack[stack.length - 1] !== c[1]) bad.push(c[1]);
        else stack.pop();
      }
    });
    return bad.concat(stack);
  }

  return {
    toEditor: toEditor,
    fromEditor: fromEditor,
    splitPlaceholders: splitPlaceholders,
    tags: tags,
    emptyConditionals: emptyConditionals,
    unbalancedConditionals: unbalancedConditionals,
  };
});
