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
    throw await _apiError(res);
  }
  return res.json();
}
