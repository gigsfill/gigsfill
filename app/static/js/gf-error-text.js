/**
 * gf-error-text.js — the one reader of FastAPI's `{"detail": "..."}` body.
 *
 * ~33 sites across this tree answered every failed `fetch` with a hardcoded
 * string: `if (!res.ok) throw new Error('Delete failed')`. The backend had
 * already said WHY in the response body, and the throw discarded it — so a
 * venue whose gig could not be deleted because a charged transaction exists
 * read "Delete failed", and a user who could not resend their verification
 * email read "failed". A refusal that explains nothing reads as a broken
 * screen, which is the dead-button symptom this codebase has shipped
 * repeatedly.
 *
 * `window.apiGetSafe` / `apiPostSafe` / … in `api-globals.js` already do this
 * for code that goes through them. This file exists for the raw-`fetch` sites
 * that do not, because migrating them wholesale changes timeout behavior and
 * the unverified-email bounce as well as the message — and because
 * `api-globals.js` is absent from three of the pages that need this
 * (`index.html`, `artist-profile.html`, `public-gigs.html`), one of which
 * carries the resend-verification button. Account recovery is not a place to
 * print "failed".
 *
 * Call it so an absent script degrades to exactly today's behavior:
 *
 *     if (!res.ok) throw new Error(await window.gfErrText?.(res, 'Delete failed') || 'Delete failed');
 *
 * `?.()` on a missing global yields undefined rather than throwing, and the
 * `||` arm is the literal that was there before. The presence of this script
 * on every page hosting a caller is pinned by
 * `tests/js/a_refusal_says_why.js` — a `?.` whose fallback is the status quo
 * is honest, but it must not become the thing that is actually running.
 *
 * This function NEVER throws and NEVER rejects. It is called from inside a
 * failure path; a fault here would replace the real error with its own.
 */
(function () {
  'use strict';

  var MAX = 300;

  function _clean(s) {
    if (typeof s !== 'string') return '';
    s = s.trim();
    if (!s) return '';
    // An HTML error page (nginx's 502, a proxy's timeout page) is not a
    // message for a person. Falling back names the action instead.
    if (s.charAt(0) === '<') return '';
    return s.length > MAX ? s.slice(0, MAX - 1) + '…' : s;
  }

  /** FastAPI's `detail` is a string for an HTTPException and a LIST of
   *  objects for a 422 validation error. Rendering the list raw puts
   *  `[object Object]` in front of a user. */
  function _fromDetail(detail) {
    if (typeof detail === 'string') return _clean(detail);
    if (Array.isArray(detail)) {
      var msgs = detail
        .map(function (d) {
          if (typeof d === 'string') return d;
          return d && typeof d === 'object' ? (d.msg || '') : '';
        })
        .filter(Boolean);
      return _clean(msgs.join('; '));
    }
    if (detail && typeof detail === 'object') return _clean(detail.msg || detail.message || '');
    return '';
  }

  window.gfErrText = async function (res, fallback) {
    var fb = _clean(fallback) || 'Request failed';
    if (!res) return fb;

    var body = null;
    try {
      // clone() so a caller that still wants the body is not robbed of it.
      // It throws if the body was already read, hence the guard.
      body = await (typeof res.clone === 'function' ? res.clone() : res).json();
    } catch (_e) {
      body = null;
    }

    var msg = '';
    if (body && typeof body === 'object') {
      msg = _fromDetail(body.detail);
      if (!msg) msg = _clean(body.message || body.error || '');
    }
    if (msg) return msg;

    // No usable detail. Say what the status was rather than giving the same
    // sentence to a 403, a 502 and a dropped connection — `auth.guard.js`
    // reported one reason for four different failures and the column that
    // mattered read zero for months.
    var status = res && typeof res.status === 'number' ? res.status : 0;
    return status ? fb + ' (HTTP ' + status + ')' : fb;
  };
})();
