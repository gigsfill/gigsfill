/**
 * GigsFill — Artist Reviews UI
 * =============================
 * Renders star ratings, review cards, and the submit-review form.
 * Used on:
 *   - artist-profile.html  (public view: rating summary + review list)
 *   - venue-create-gigs.html  (post-gig prompt to rate the artist)
 */

// ── STAR RENDERING HELPERS ─────────────────────────────────────────────────

/**
 * Render filled/half/empty stars as HTML.
 * @param {number|null} rating  e.g. 4.3
 * @param {number} size         icon size in px (default 16)
 */
function renderStars(rating, size = 16) {
  if (!rating) return `<span style="color:#9ca3af;font-size:${size * 0.75}px;">No reviews yet</span>`;
  const stars = [];
  for (let i = 1; i <= 5; i++) {
    if (rating >= i) {
      stars.push(`<span style="color:#f59e0b;font-size:${size}px;">★</span>`);
    } else if (rating >= i - 0.5) {
      stars.push(`<span style="color:#f59e0b;font-size:${size}px;">⯨</span>`);
    } else {
      stars.push(`<span style="color:#d1d5db;font-size:${size}px;">★</span>`);
    }
  }
  return stars.join('');
}

/**
 * Render clickable star input for the review form.
 * @param {string} containerId  ID of element to render into
 * @param {function} onChange   called with numeric rating 1-5
 */
function renderStarInput(containerId, onChange) {
  const container = document.getElementById(containerId);
  if (!container) return;

  let selected = 0;

  function render(hover = 0) {
    container.innerHTML = '';
    for (let i = 1; i <= 5; i++) {
      const star = document.createElement('span');
      star.textContent = '★';
      star.style.cssText = `
        font-size:32px; cursor:pointer; padding:0 2px; transition:color .1s;
        color:${i <= (hover || selected) ? '#f59e0b' : '#d1d5db'};
      `;
      star.addEventListener('mouseenter', () => render(i));
      star.addEventListener('mouseleave', () => render(0));
      star.addEventListener('click', () => {
        selected = i;
        render(0);
        if (onChange) onChange(i);
      });
      container.appendChild(star);
    }
  }

  render(0);
  return {
    getValue: () => selected,
    setValue: (v) => { selected = v; render(0); }
  };
}


// ── RATING SUMMARY WIDGET ──────────────────────────────────────────────────

/**
 * Render the full rating summary (avg + bar breakdown) for an artist profile.
 * @param {string} containerId
 * @param {number} artistId
 */
async function renderRatingSummary(containerId, artistId) {
  const container = document.getElementById(containerId);
  if (!container) return;

  container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;">Loading ratings...</div>`;

  try {
    const res = await fetch(`/api/artists/${artistId}/reviews/summary`, { credentials: 'include' });
    const data = await res.json();

    // Mirror the venue Reviews-tab badge ("Reviews (N)") on the artist tab —
    // sits inside the Reviews tab button on artist-profile.html.
    const tabBadge = document.getElementById('reviewsBadge');
    if (tabBadge) {
      tabBadge.textContent = data.review_count > 0 ? `(${data.review_count})` : '';
    }

    if (!data.review_count) {
      container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;">No reviews yet</div>`;
      return;
    }

    const avg = data.avg_rating || 0;
    const total = data.review_count;
    const breakdown = [5, 4, 3, 2, 1].map(n => ({
      stars: n,
      count: data[`${['','one','two','three','four','five'][n]}_star`] || 0
    }));

    container.innerHTML = `
      <div style="display:flex;align-items:flex-start;gap:24px;flex-wrap:wrap;">
        <!-- Left: big average -->
        <div style="text-align:center;min-width:80px;">
          <div style="font-size:2.5rem;font-weight:800;color:var(--text);line-height:1;">${avg.toFixed(1)}</div>
          <div style="margin:4px 0;">${renderStars(avg, 18)}</div>
          <div style="font-size:0.7rem;color:var(--text-gray);">${total} review${total !== 1 ? 's' : ''}</div>
        </div>

        <!-- Right: breakdown bars -->
        <div style="flex:1;min-width:160px;">
          ${breakdown.map(({ stars, count }) => {
            const pct = total > 0 ? Math.round((count / total) * 100) : 0;
            return `
              <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">
                <span style="font-size:0.72rem;color:var(--text-gray);width:32px;text-align:right;">${stars}★</span>
                <div style="flex:1;height:8px;background:var(--border);border-radius:4px;overflow:hidden;">
                  <div style="width:${pct}%;height:100%;background:#f59e0b;border-radius:4px;transition:width .3s;"></div>
                </div>
                <span style="font-size:0.72rem;color:var(--text-gray);width:24px;">${count}</span>
              </div>
            `;
          }).join('')}
        </div>
      </div>
    `;
  } catch (e) {
    container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;">Could not load ratings</div>`;
  }
}


// ── REVIEW LIST ────────────────────────────────────────────────────────────

/**
 * Render paginated list of reviews for an artist.
 * @param {string} containerId
 * @param {number} artistId
 * @param {number} page
 */
async function renderReviews(containerId, artistId, page = 1) {
  const container = document.getElementById(containerId);
  if (!container) return;

  container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;padding:16px 0;">Loading reviews...</div>`;

  try {
    const res = await fetch(`/api/artists/${artistId}/reviews?page=${page}&limit=5`, { credentials: 'include' });
    const data = await res.json();

    if (!data.reviews || data.reviews.length === 0) {
      container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;padding:16px 0;">No reviews yet — be the first venue to rate this artist!</div>`;
      return;
    }

    // Jul 25 2026: removed the per-review Edit/Delete buttons from
    // this public-facing render. The public artist profile is a
    // read-only presentation surface — even a viewer who happens
    // to own the review's authoring venue shouldn't see edit chrome
    // here (it reads as if random visitors can modify the artist's
    // page). Review management belongs on the venue-side "My Artists"
    // tab where the venue owner already has an inline star/comment
    // control. Mirrors the existing behavior of renderVenueReviews
    // on venue-profile, which never had these buttons.
    //
    // 2026-12-16, that control VERIFIED rather than assumed: it is the
    // `._rateArtistBtn` in my-artists.js, which `review-modal.js` opens as
    // "Edit Your Review" (pre-filled, with its own Delete Review button)
    // whenever `_checkAndMarkArtistReviewed` finds one. `actionBtns` is
    // deliberately the empty string and not a dead variable to tidy away --
    // it is where the buttons WOULD go, and the reason they do not.
    const reviewsHtml = data.reviews.map(r => {
      const actionBtns = '';
      return `
      <div style="border:1px solid var(--border);border-radius:8px;padding:14px;margin-bottom:10px;background:var(--card);">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;">
          <div>
            <div style="margin-bottom:2px;">${renderStars(r.rating, 15)}</div>
            <div style="font-size:0.72rem;color:var(--text-gray);">
              ${esc(r.venue_name)}${r.city ? ` · ${esc(r.city)}${r.state ? ', ' + esc(r.state) : ''}` : ''}
            </div>
          </div>
          <div style="font-size:0.7rem;color:var(--text-gray);">${r.gig_date ? 'Gig played on: ' + esc(r.gig_date.slice(0, 10)) : ''}</div>
        </div>
        ${r.review_text ? `<p style="margin:0;font-size:0.8rem;color:var(--text);line-height:1.5;">${esc(r.review_text)}</p>` : ''}
        ${actionBtns}
      </div>`;
    }).join('');

    const paginationHtml = data.pages > 1 ? `
      <div style="display:flex;gap:8px;justify-content:center;margin-top:12px;">
        ${page > 1 ? `<button onclick="renderReviews('${containerId}', ${artistId}, ${page - 1})" class="btn btn-sm">← Prev</button>` : ''}
        <span style="font-size:0.8rem;color:var(--text-gray);align-self:center;">Page ${page} of ${data.pages}</span>
        ${page < data.pages ? `<button onclick="renderReviews('${containerId}', ${artistId}, ${page + 1})" class="btn btn-sm">Next →</button>` : ''}
      </div>
    ` : '';

    container.innerHTML = reviewsHtml + paginationHtml;
  } catch (e) {
    container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;padding:16px 0;">Could not load reviews</div>`;
  }
}


// ── SUBMIT REVIEW FORM ─────────────────────────────────────────────────────

/**
 * Render and handle the post-gig review form.
 * @param {string} containerId
 * @param {number} venueId
 * @param {number} gigId
 * @param {string} artistName
 * @param {function} onSuccess  called after successful submit
 */
async function renderReviewForm(containerId, venueId, gigId, artistName, onSuccess) {
  const container = document.getElementById(containerId);
  if (!container) return;

  // Check if already reviewed
  try {
    const check = await fetch(`/api/venues/${venueId}/gigs/${gigId}/review`, { credentials: 'include' });
    const existing = await check.json();
    if (existing.review) {
      container.innerHTML = `
        <div style="background:rgba(34,197,94,0.1);border:1px solid rgba(34,197,94,0.3);border-radius:8px;padding:12px;text-align:center;">
          <div style="margin-bottom:4px;">${renderStars(existing.review.rating, 18)}</div>
          <div style="font-size:0.8rem;color:var(--text-gray);">Review submitted ✓</div>
          ${existing.review.review_text ? `<p style="margin:8px 0 0;font-size:0.8rem;color:var(--text);">"${esc(existing.review.review_text)}"</p>` : ''}
        </div>
      `;
      return;
    }
  } catch (e) { /* first time */ }

  let selectedRating = 0;

  container.innerHTML = `
    <div style="background:var(--card);border:1px solid var(--border);border-radius:10px;padding:16px;">
      <div style="font-size:0.85rem;font-weight:600;color:var(--text);margin-bottom:4px;">⭐ Rate ${esc(artistName)}</div>
      <div style="font-size:0.75rem;color:var(--text-gray);margin-bottom:12px;">How was the performance?</div>
      <div id="reviewStarInput_${gigId}" style="margin-bottom:12px;"></div>
      <textarea id="reviewText_${gigId}" placeholder="Optional: Share details about the performance..."
        style="width:100%;box-sizing:border-box;background:var(--bg);border:1px solid var(--border);border-radius:6px;
               padding:8px 10px;color:var(--text);font-size:0.8rem;resize:vertical;min-height:70px;"></textarea>
      <div style="display:flex;align-items:center;gap:8px;margin-top:8px;">
        <button id="reviewSubmitBtn_${gigId}" onclick="submitReview(${venueId}, ${gigId})"
          style="background:var(--cyan);color:#fff;border:none;border-radius:6px;padding:8px 16px;
                 font-size:0.8rem;font-weight:600;cursor:pointer;" disabled>
          Submit Review
        </button>
        <span id="reviewMsg_${gigId}" style="font-size:0.75rem;color:var(--text-gray);"></span>
      </div>
    </div>
  `;

  const starInput = renderStarInput(`reviewStarInput_${gigId}`, (rating) => {
    selectedRating = rating;
    const btn = document.getElementById(`reviewSubmitBtn_${gigId}`);
    if (btn) btn.disabled = false;
  });

  // Expose submit function globally for onclick
  window.submitReview = async function(venueId, gigId) {
    const btn = document.getElementById(`reviewSubmitBtn_${gigId}`);
    const msg = document.getElementById(`reviewMsg_${gigId}`);
    const reviewText = document.getElementById(`reviewText_${gigId}`)?.value?.trim() || '';

    if (!selectedRating) {
      if (msg) msg.textContent = 'Please select a star rating first';
      return;
    }

    if (btn) { btn.disabled = true; btn.textContent = 'Submitting...'; }

    try {
      const res = await fetch(`/api/venues/${venueId}/gigs/${gigId}/review`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ rating: selectedRating, review_text: reviewText })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Failed');

      container.innerHTML = `
        <div style="background:rgba(34,197,94,0.1);border:1px solid rgba(34,197,94,0.3);border-radius:8px;padding:12px;text-align:center;">
          <div style="margin-bottom:4px;">${renderStars(selectedRating, 18)}</div>
          <div style="font-size:0.8rem;color:#22c55e;font-weight:600;">Review submitted! Thank you.</div>
        </div>
      `;
      if (onSuccess) onSuccess(selectedRating);
    } catch (e) {
      if (btn) { btn.disabled = false; btn.textContent = 'Submit Review'; }
      if (msg) msg.textContent = e.message || 'Failed to submit';
    }
  };
}


// ── INLINE STAR BADGE (for artist cards in search/booking) ────────────────

/**
 * Returns a compact inline HTML badge like "★ 4.3 (12)"
 * for use inside artist listing cards.
 */
function starBadge(avg_rating, review_count) {
  if (!review_count || !avg_rating) {
    return `<span style="font-size:0.7rem;color:#9ca3af;">No reviews</span>`;
  }
  return `
    <span style="font-size:0.72rem;color:#f59e0b;font-weight:600;">★ ${Number(avg_rating).toFixed(1)}</span>
    <span style="font-size:0.7rem;color:#9ca3af;"> (${review_count})</span>
  `;
}


// ── VENUE EDIT / DELETE OWN REVIEW — removed 2026-12-16 ──────────────────────
//
// `_ensureReviewModals`, `editReview`, `deleteReview`, `_submitReviewEdit`,
// `_submitReviewDelete` and the two close handlers were here. Nothing in the
// tree ever called `editReview()` or `deleteReview()`, on any of the three
// pages this file ships with, and the review cards above render no owner
// controls -- the Jul 2026 decision directly beneath `renderReviews` is that
// they must not, a public profile being a read-only surface.
//
// THE FEATURE ALREADY EXISTS, and it is `review-modal.js`. `openReviewModal`
// fetches the venue's existing review, switches its own title to "Edit Your
// Review", pre-fills the text, offers "Update Review", and carries a Delete
// Review button of its own; `_checkAndMarkArtistReviewed` (in
// venue-create-gigs-init.js) turns every `._rateArtistBtn` into
// "✏️ Edit Review" when one exists. Its entry points are the Rate Artist
// button in My Artists, the gig modal's per-slot control, and the calendar's
// booked-gig panel. So this block was a SECOND implementation of a finished
// feature, reachable from nowhere.
//
// Deleted rather than wired to a new button: two editors for one review is
// two ways for the venue's rating to move, and the right place for the
// control was settled in Jul 2026. Deleted rather than left in place because
// a dead helper with a confident comment is what the next reader calls --
// this one had just been CORRECTED on 2026-12-16 (its PUT went to
// /api/reviews/undefined, a path that serves DELETE only), which made it look
// more live than ever. The server side it used is untouched and still
// access-checked: PUT /api/venues/{vid}/artists/{aid}/review and
// DELETE /api/reviews/{id} both exist, both now refresh the artist's cached
// rating, and the DELETE the live modal really calls is the pair-scoped one.

// ── VENUE RATING SUMMARY (mirrors renderRatingSummary for venues) ─────────────

async function renderVenueRatingSummary(containerId, venueId) {
  const container = document.getElementById(containerId);
  if (!container) return;

  container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;">Loading ratings...</div>`;

  try {
    const res = await fetch(`/api/venues/${venueId}/reviews/summary`, { credentials: 'include' });
    const data = await res.json();

    const badge = document.getElementById('reviewsBadge');
    if (badge) badge.textContent = data.review_count > 0 ? `(${data.review_count})` : '';

    if (!data.review_count) {
      container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;">No reviews yet</div>`;
      return;
    }

    const avg = data.avg_rating || 0;
    const total = data.review_count;
    const breakdown = [5, 4, 3, 2, 1].map(n => ({
      stars: n,
      count: data[['','one','two','three','four','five'][n] + '_star'] || 0
    }));

    container.innerHTML = `
      <div style="display:flex;align-items:flex-start;gap:24px;flex-wrap:wrap;">
        <div style="text-align:center;min-width:80px;">
          <div style="font-size:2.5rem;font-weight:800;color:var(--text);line-height:1;">${Number(avg).toFixed(1)}</div>
          <div style="margin:4px 0;">${renderStars(avg, 18)}</div>
          <div style="font-size:0.7rem;color:var(--text-gray);">${total} review${total !== 1 ? 's' : ''}</div>
        </div>
        <div style="flex:1;min-width:160px;">
          ${breakdown.map(({ stars, count }) => {
            const pct = total > 0 ? Math.round((count / total) * 100) : 0;
            return `
              <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">
                <span style="font-size:0.72rem;color:var(--text-gray);width:32px;text-align:right;">${stars}★</span>
                <div style="flex:1;height:8px;background:var(--border);border-radius:4px;overflow:hidden;">
                  <div style="width:${pct}%;height:100%;background:#f59e0b;border-radius:4px;transition:width .3s;"></div>
                </div>
                <span style="font-size:0.72rem;color:var(--text-gray);width:24px;">${count}</span>
              </div>`;
          }).join('')}
        </div>
      </div>`;
  } catch (e) {
    container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;">Could not load ratings</div>`;
  }
}


// ── VENUE REVIEW LIST (mirrors renderReviews for venues) ──────────────────────

async function renderVenueReviews(containerId, venueId, page = 1) {
  const container = document.getElementById(containerId);
  if (!container) return;

  container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;padding:16px 0;">Loading reviews...</div>`;

  try {
    const res = await fetch(`/api/venues/${venueId}/reviews?page=${page}&limit=5`, { credentials: 'include' });
    const data = await res.json();

    if (!data.reviews || data.reviews.length === 0) {
      container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;padding:16px 0;">No reviews yet — artists who have performed here can leave a review!</div>`;
      return;
    }

    const reviewsHtml = data.reviews.map(r => {
      return `
      <div style="border:1px solid var(--border);border-radius:8px;padding:14px;margin-bottom:10px;background:var(--card);">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;">
          <div>
            <div style="margin-bottom:2px;">${renderStars(r.rating, 15)}</div>
            <div style="font-size:0.72rem;color:var(--text-gray);">
              <a href="/app/artist-profile.html?artist_id=${r.artist_id}" target="_blank"
                 style="color:var(--cyan);text-decoration:none;font-weight:600;">${esc(r.artist_name || 'Artist')}</a>
            </div>
          </div>
          <div style="font-size:0.7rem;color:var(--text-gray);">${r.created_at ? formatUTC(r.created_at, 'date', false) : ''}</div>
        </div>
        ${r.review_text ? `<p style="margin:0;font-size:0.8rem;color:var(--text);line-height:1.5;">${esc(r.review_text)}</p>` : ''}
      </div>`;
    }).join('');

    const paginationHtml = data.pages > 1 ? `
      <div style="display:flex;gap:8px;justify-content:center;margin-top:12px;">
        ${page > 1 ? `<button onclick="renderVenueReviews('${containerId}', ${venueId}, ${page - 1})" class="btn btn-sm">← Prev</button>` : ''}
        <span style="font-size:0.8rem;color:var(--text-gray);align-self:center;">Page ${page} of ${data.pages}</span>
        ${page < data.pages ? `<button onclick="renderVenueReviews('${containerId}', ${venueId}, ${page + 1})" class="btn btn-sm">Next →</button>` : ''}
      </div>` : '';

    container.innerHTML = reviewsHtml + paginationHtml;
  } catch (e) {
    container.innerHTML = `<div style="color:var(--text-gray);font-size:0.8rem;padding:16px 0;">Could not load reviews</div>`;
  }
}
