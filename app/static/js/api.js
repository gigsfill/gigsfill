/**
 * Simple fetch wrappers for ES module imports
 * Used by: artist.book-gigs.js, venue.discovery.js, notifications-all.js
 *
 * FIX (May 2026): on non-ok response, read the response body and surface the
 * backend's actual error message — instead of throwing a generic
 * "POST <url> failed: <status>" that hides what went wrong.
 *
 * FastAPI HTTPException returns JSON like { "detail": "..." } where detail can
 * be a string or a structured dict. We prefer the string detail; if detail is
 * a dict, we try to pull a `message` or `error` field; otherwise we fall back
 * to the raw status text. This way blackout 403s, validation 400s, etc. all
 * show the human-readable reason in the UI.
 */

// 2026-11-21: returns the message AND the parsed detail. The sibling
// `api-globals.js` carried the same flaw and was fixed in the same change --
// its header promises these two files behave the same, and a caller moving
// between them must not find one of them silently poorer. A structured
// FastAPI detail (`{message, slots: [...]}`) used to lose everything but the
// sentence, so a caller could not act on it; `venue-lineup.js` tried and its
// slot question was unreachable for as long as it existed.
async function _readError(res) {
  try {
    const ct = res.headers.get('content-type') || '';
    if (ct.includes('application/json')) {
      const body = await res.json();
      // FastAPI HTTPException: { "detail": "string" } or { "detail": { ... } }
      if (typeof body.detail === 'string') {
        return { message: body.detail, detail: body.detail };
      }
      if (body.detail && typeof body.detail === 'object') {
        // Structured detail (e.g. waitlist_conflict response)
        return {
          message: body.detail.message || body.detail.error
                   || JSON.stringify(body.detail),
          detail: body.detail,
        };
      }
      // Other API shapes
      if (typeof body.message === 'string') {
        return { message: body.message, detail: body };
      }
      if (typeof body.error === 'string') {
        return { message: body.error, detail: body };
      }
    } else {
      const text = await res.text();
      if (text) return { message: text, detail: null };
    }
  } catch (_e) {
    // Body wasn't readable as JSON or text — fall through to status text
  }
  return { message: res.statusText || `HTTP ${res.status}`, detail: null };
}

/**
 * The email-verification lock, handled the way `api-globals.js` has handled
 * it since 2026-08-15. `main.py`'s EmailVerificationMiddleware answers a
 * WRITE from an unverified session with
 *
 *     403 {"detail": "EMAIL_NOT_VERIFIED", "message": "Please verify ..."}
 *
 * and `_readError` below prefers `detail` when it is a string -- correctly,
 * for every other refusal in the tree -- so the sibling `message`, written
 * to be read by a person, reached nobody. An artist pressing Book on the
 * calendar saw the literal string `EMAIL_NOT_VERIFIED`: this module is what
 * `artist.book-gigs.js` books slots through, and it is the only one of the
 * three API helpers here without the bounce. `email-verify-banner.js` is on
 * `user-profile.html` alone, so nothing on the calendar explained it either.
 *
 * Three real artists are in this state today, each emailed the weekly digest
 * and invited back to a site that then refuses them.
 *
 * This file's own header already makes the argument: "the sibling
 * api-globals.js carried the same flaw and was fixed in the same change --
 * a caller moving between them must not find one of them silently poorer."
 *
 * `/app/verify-email.html` carries its own working resend button, so the
 * bounce lands somewhere the person can act.
 */
async function _bounceIfUnverified(res) {
  if (res.status !== 403) return false;
  try {
    const body = await res.clone().json();
    if (body && body.detail === 'EMAIL_NOT_VERIFIED') {
      const ret = encodeURIComponent(
        window.location.pathname + window.location.search + window.location.hash);
      window.location.href = '/app/verify-email.html?redirect=' + ret;
      return true;
    }
  } catch (_) { /* not JSON, or clone failed -- fall through */ }
  return false;
}

// One Error shape, matching `api-globals.js:_apiError`.
async function _apiError(res) {
  const read = await _readError(res);
  const err = new Error(read.message);
  err.status = res.status;
  err.detail = read.detail;
  return err;
}

export async function apiGet(url) {
  const res = await fetch(url, { credentials: 'include', cache: 'no-store' });
  if (!res.ok) {
    if (await _bounceIfUnverified(res)) throw new Error('EMAIL_NOT_VERIFIED');
    throw await _apiError(res);
  }
  return res.json();
}

export async function apiPost(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {})
  });
  if (!res.ok) {
    if (await _bounceIfUnverified(res)) throw new Error('EMAIL_NOT_VERIFIED');
    throw await _apiError(res);
  }
  return res.json();
}

export async function apiPut(url, body) {
  const res = await fetch(url, {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {})
  });
  if (!res.ok) {
    if (await _bounceIfUnverified(res)) throw new Error('EMAIL_NOT_VERIFIED');
    throw await _apiError(res);
  }
  return res.json();
}

export async function apiDelete(url) {
  const res = await fetch(url, {
    method: 'DELETE',
    credentials: 'include'
  });
  if (!res.ok) {
    if (await _bounceIfUnverified(res)) throw new Error('EMAIL_NOT_VERIFIED');
    throw await _apiError(res);
  }
  return res.json();
}
