/* The Analytics tab, for a venue or an artist.
 *
 * 2026-11-21, the owner: *"Venue Analytic tab, same with Artist Analytic
 * tab, let's make these bubbles do more, show more to the user. now they
 * are pretty useless. make this robust and fairly detailed...if a known
 * artist or venue is on their pages, tell them, etc...who is looking at
 * them, etc..."*
 *
 * They were useless for a concrete reason: both tabs counted `gig_click`
 * events only -- 28 rows in the whole table -- while the hundreds of
 * page-view rows carrying a venue_id or artist_id went unread. Wolfe
 * Canyon's four bubbles read 0, 0, 0, 0 against 33 real profile views.
 *
 * ONE renderer for both sides, because the two tabs were near-identical
 * copies and the venue one had already drifted (different empty-state
 * wording, a fifth bubble the artist page never got). `side` is the only
 * difference that matters: a venue is shown which ARTISTS have been
 * looking, an artist which VENUES, and only the venue has gig clicks.
 *
 * Every number comes from `services/profile_analytics.py`, which excludes
 * bots, this droplet's own traffic, and the account's own team -- see that
 * file for why each exclusion exists.
 */
(function () {
  'use strict';

  function esc(v) {
    return String(v === null || v === undefined ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function num(n) {
    return Number(n || 0).toLocaleString('en-US');
  }

  /* "3 days ago", "today". A bare timestamp makes the reader do the
     arithmetic, and the question behind this table is always "recently?" */
  function ago(ts) {
    if (!ts) return '';
    var t = String(ts).replace(' ', 'T');
    if (!/[zZ]|[+-]\d\d:?\d\d$/.test(t)) t += 'Z';
    var then = new Date(t);
    if (isNaN(then.getTime())) return '';
    var days = Math.floor((Date.now() - then.getTime()) / 864e5);
    if (days <= 0) return 'today';
    if (days === 1) return 'yesterday';
    if (days < 30) return days + ' days ago';
    if (days < 60) return 'last month';
    return Math.floor(days / 30) + ' months ago';
  }

  /* The 7-day figure against the seven before it. A bare count answers
     "how many"; nobody asks that without then asking "more or fewer than
     before". `null` means there is no previous week to compare with --
     rendered as nothing rather than as "0%", which would read as flat. */
  function trend(pct) {
    if (pct === null || pct === undefined) return '';
    var up = pct >= 0;
    return '<span style="font-size:0.7rem; font-weight:700; color:'
      + (up ? '#22c55e' : '#f59e0b') + ';">'
      + (up ? '▲ ' : '▼ ') + Math.abs(pct) + '%</span>';
  }

  function bubble(id, value, label, extra, active) {
    return '<div class="analytics-bubble' + (active ? ' active' : '')
      + '" data-gfa-section="' + id + '" style="background:'
      + (active ? 'rgba(139,92,246,0.22)' : 'rgba(139,92,246,0.08)')
      + '; border:' + (active ? '2px solid rgba(139,92,246,0.55)'
                              : '1px solid rgba(139,92,246,0.2)')
      + '; border-radius:8px; padding:14px 12px; text-align:center;'
      + ' cursor:pointer; transition:all 0.15s;">'
      + '<div style="font-size:1.6rem; font-weight:700; color:var(--cyan);'
      + ' line-height:1.1;">' + value + '</div>'
      + '<div style="font-size:0.68rem; color:var(--text-gray);'
      + ' margin-top:2px;">' + label + '</div>'
      + (extra ? '<div style="margin-top:3px;">' + extra + '</div>' : '')
      + '</div>';
  }

  function empty(msg) {
    return '<p style="color:var(--text-muted); font-size:0.85rem;'
      + ' margin:0;">' + msg + '</p>';
  }

  function section(id, title, body, active) {
    return '<div class="gfa-section" data-gfa-panel="' + id + '"'
      + (active ? '' : ' hidden') + '>'
      + '<h3 style="font-size:0.875rem; font-weight:600; color:var(--text);'
      + ' margin:0 0 10px 0;">' + title + '</h3>' + body + '</div>';
  }

  /* ── who is looking ────────────────────────────────────────────────── */
  function viewersBody(d, side) {
    var want = side === 'venue' ? 'artists' : 'venues';
    var list = d.known_viewers || [];
    if (!list.length) {
      /* The honest empty state. It reports the two numbers that explain
         the emptiness rather than implying nobody came: most public
         traffic is signed out, and a signed-out view cannot be named. */
      var anon = Number(d.anonymous_views_90d || 0);
      var signed = Number(d.signed_in_views_90d || 0);
      if (!anon && !signed) {
        return empty('No views yet. This fills in as people open your page.');
      }
      return empty('No signed-in ' + want + ' have opened your page in the '
        + 'last 90 days. ' + num(anon) + ' of ' + num(anon + signed)
        + ' views were signed out, and a signed-out visitor cannot be '
        + 'named.');
    }
    var rows = list.map(function (k) {
      var isArtist = k.kind === 'artist';
      var href = isArtist
        ? '/app/artist-profile.html?artist_id=' + encodeURIComponent(k.id)
        : '/app/venue-profile.html?venue_id=' + encodeURIComponent(k.id);
      var badge = '<span style="font-size:0.6rem; font-weight:700;'
        + ' text-transform:uppercase; letter-spacing:0.04em; padding:1px 6px;'
        + ' border-radius:999px; background:'
        + (isArtist ? 'rgba(6,182,212,0.15); color:#67e8f9'
                    : 'rgba(124,107,255,0.18); color:#c4b5fd')
        + ';">' + (isArtist ? 'Artist' : 'Venue') + '</span>';
      var star = k.is_preferred
        ? ' <span title="One of your preferred artists" style="color:#f59e0b;">&#9733;</span>'
        : '';
      var where = (k.city || k.state)
        ? '<div style="font-size:0.68rem; color:var(--text-muted);">'
          + esc([k.city, k.state].filter(Boolean).join(', ')) + '</div>'
        : '';
      return '<tr style="border-bottom:1px solid var(--border);">'
        + '<td style="padding:8px;">'
        + '<a href="' + href + '" target="_blank" style="color:#7c6bff;'
        + ' text-decoration:none; font-weight:600;">' + esc(k.name) + '</a>'
        + star + where + '</td>'
        + '<td style="padding:8px;">' + badge + '</td>'
        + '<td style="padding:8px; text-align:right; font-weight:600;'
        + ' color:var(--cyan);">' + num(k.views) + '</td>'
        + '<td style="padding:8px; text-align:right; font-size:0.75rem;'
        + ' color:var(--text-gray); white-space:nowrap;">'
        + esc(ago(k.last_seen)) + '</td></tr>';
    }).join('');
    var th = 'text-align:left; padding:6px 8px; color:var(--text-gray);'
      + ' font-size:0.68rem; text-transform:uppercase;'
      + ' letter-spacing:0.04em;';
    return '<table style="width:100%; border-collapse:collapse;'
      + ' font-size:0.85rem;"><thead><tr style="border-bottom:1px solid'
      + ' var(--border);"><th style="' + th + '">Who</th>'
      + '<th style="' + th + '"></th>'
      + '<th style="' + th + ' text-align:right;">Views</th>'
      + '<th style="' + th + ' text-align:right;">Last</th>'
      + '</tr></thead><tbody>' + rows + '</tbody></table>'
      + '<p style="margin:10px 0 0; font-size:0.7rem;'
      + ' color:var(--text-muted);">Signed-in visitors over the last 90'
      + ' days. ' + num(d.anonymous_views_90d) + ' further views were'
      + ' signed out and cannot be named.</p>';
  }

  /* ── the last 30 days ──────────────────────────────────────────────── */
  function trendBody(d) {
    var days = d.views_by_day || [];
    if (!days.length) return empty('No views in the last 30 days.');
    var max = days.reduce(function (m, x) {
      return Math.max(m, Number(x.views || 0)); }, 0);
    if (!max) {
      return empty('No views in the last 30 days.');
    }
    /* Inline bars rather than a charting library: one number per day for
       thirty days does not earn 80KB of JavaScript, and the CSP only
       admits a handful of CDNs anyway. */
    var bars = days.map(function (x) {
      var v = Number(x.views || 0);
      var h = Math.max(v ? 3 : 1, Math.round(v * 56 / max));
      return '<div title="' + esc(x.date) + ': ' + v + ' view'
        + (v === 1 ? '' : 's') + '" style="flex:1; min-width:0;'
        + ' display:flex; flex-direction:column; justify-content:flex-end;'
        + ' height:60px;">'
        + '<div style="height:' + h + 'px; border-radius:2px 2px 0 0;'
        + ' background:' + (v ? 'rgba(124,107,255,0.75)'
                              : 'rgba(255,255,255,0.08)') + ';"></div>'
        + '</div>';
    }).join('');
    var first = days[0].date, last = days[days.length - 1].date;
    return '<div style="display:flex; align-items:flex-end; gap:2px;'
      + ' margin-bottom:6px;">' + bars + '</div>'
      + '<div style="display:flex; justify-content:space-between;'
      + ' font-size:0.65rem; color:var(--text-muted);">'
      + '<span>' + esc(first) + '</span><span>peak ' + num(max)
      + '/day</span><span>' + esc(last) + '</span></div>'
      + '<p style="margin:12px 0 0; font-size:0.8rem; color:var(--text-gray);">'
      + num(d.views_7d) + ' view' + (Number(d.views_7d) === 1 ? '' : 's')
      + ' in the last 7 days, against ' + num(d.views_prev_7d)
      + ' the week before. ' + trend(d.trend_pct) + '</p>';
  }

  /* ── where from ────────────────────────────────────────────────────── */
  function placesBody(d) {
    var cities = d.cities || [];
    var refs = d.referrers || [];
    if (!cities.length && !refs.length) {
      return empty('No location data yet.');
    }
    var th = 'text-align:left; padding:6px 8px; color:var(--text-gray);'
      + ' font-size:0.68rem; text-transform:uppercase;'
      + ' letter-spacing:0.04em;';
    var out = '';
    if (cities.length) {
      out += '<table style="width:100%; border-collapse:collapse;'
        + ' font-size:0.85rem; margin-bottom:16px;"><thead><tr'
        + ' style="border-bottom:1px solid var(--border);">'
        + '<th style="' + th + '">City</th><th style="' + th + '">State</th>'
        + '<th style="' + th + ' text-align:right;">Views</th></tr></thead>'
        + '<tbody>' + cities.map(function (c) {
          return '<tr style="border-bottom:1px solid var(--border);">'
            + '<td style="padding:8px;">' + esc(c.city || 'Unknown') + '</td>'
            + '<td style="padding:8px;">' + esc(c.state || '') + '</td>'
            + '<td style="padding:8px; text-align:right; font-weight:600;'
            + ' color:var(--cyan);">' + num(c.views) + '</td></tr>';
        }).join('') + '</tbody></table>';
    }
    if (refs.length) {
      out += '<h3 style="font-size:0.8rem; font-weight:600;'
        + ' color:var(--text); margin:0 0 8px 0;">How they got here</h3>'
        + refs.map(function (r) {
          return '<div style="display:flex; justify-content:space-between;'
            + ' padding:5px 8px; border-bottom:1px solid var(--border);'
            + ' font-size:0.82rem;"><span>' + esc(r.source) + '</span>'
            + '<span style="font-weight:600; color:var(--cyan);">'
            + num(r.views) + '</span></div>';
        }).join('');
    }
    return out;
  }

  /* ── gig clicks (venue only) ───────────────────────────────────────── */
  function gigsBody(d) {
    var gigs = d.clicks_by_gig || [];
    if (!gigs.length) {
      return empty('No gig clicks yet. This counts artists opening one of '
        + 'your gigs from the public calendar, which is a step past '
        + 'looking at your page.');
    }
    var th = 'text-align:left; padding:6px 8px; color:var(--text-gray);'
      + ' font-size:0.68rem; text-transform:uppercase;'
      + ' letter-spacing:0.04em;';
    return '<table style="width:100%; border-collapse:collapse;'
      + ' font-size:0.85rem;"><thead><tr style="border-bottom:1px solid'
      + ' var(--border);"><th style="' + th + '">Date</th>'
      + '<th style="' + th + '">Status</th>'
      + '<th style="' + th + ' text-align:right;">Clicks</th>'
      + '<th style="' + th + ' text-align:right;">Unique</th></tr></thead>'
      + '<tbody>' + gigs.map(function (g) {
        return '<tr style="border-bottom:1px solid var(--border);">'
          + '<td style="padding:8px;">' + esc(g.gig_date || '—') + '</td>'
          + '<td style="padding:8px;">' + esc(g.gig_status || '') + '</td>'
          + '<td style="padding:8px; text-align:right; font-weight:600;'
          + ' color:var(--cyan);">' + num(g.clicks) + '</td>'
          + '<td style="padding:8px; text-align:right;">'
          + num(g.unique_clicks) + '</td></tr>';
      }).join('') + '</tbody></table>';
  }

  /** Render the whole tab into `container`. `side` is 'venue'|'artist'. */
  window.gfRenderProfileAnalytics = function (container, d, side) {
    if (!container) return;
    d = d || {};
    var who = side === 'venue' ? 'Artists Looking' : 'Venues Looking';
    var secs = [
      ['viewers', side === 'venue' ? 'Who Is Looking At Your Venue'
                                   : 'Who Is Looking At Your Profile',
       viewersBody(d, side)],
      ['trend', 'The Last 30 Days', trendBody(d)],
      ['places', 'Where Your Visitors Are', placesBody(d)],
    ];
    if (side === 'venue') secs.push(['gigs', 'Most Clicked Gigs', gigsBody(d)]);

    var bubbles = [
      bubble('trend', num(d.views_30d), 'Views (30 days)',
             trend(d.trend_pct), false),
      bubble('places', num(d.viewers_30d), 'Visitors (30 days)', '', false),
      bubble('viewers', num(d.known_viewer_count), who, '', true),
    ];
    if (side === 'venue') {
      bubbles.push(bubble('gigs', num(d.total_clicks), 'Gig Clicks', '',
                          false));
    } else {
      bubbles.push(bubble('trend', num(d.views_total), 'Views (all time)',
                          '', false));
    }

    container.innerHTML =
      '<div style="display:grid; grid-template-columns:'
      + ' repeat(auto-fit, minmax(130px, 1fr)); gap:10px;'
      + ' margin-bottom:20px;" data-gfa-bubbles="1">'
      + bubbles.join('') + '</div>'
      + secs.map(function (s, i) {
          return section(s[0], s[1], s[2], s[0] === 'viewers');
        }).join('');

    /* One delegated handler on the container, bound once. The old tabs
       used an inline `onclick` per bubble calling a global, which is why
       the venue page had a `switchAnalyticsBubble` the artist page did
       not. */
    if (!container.dataset.gfaWired) {
      container.dataset.gfaWired = '1';
      container.addEventListener('click', function (e) {
        var hit = e.target.closest('[data-gfa-section]');
        if (!hit || !container.contains(hit)) return;
        var want = hit.getAttribute('data-gfa-section');
        container.querySelectorAll('[data-gfa-panel]').forEach(function (p) {
          p.hidden = (p.getAttribute('data-gfa-panel') !== want);
        });
        container.querySelectorAll('[data-gfa-section]').forEach(function (b) {
          var on = b.getAttribute('data-gfa-section') === want;
          b.classList.toggle('active', on);
          b.style.background = on ? 'rgba(139,92,246,0.22)'
                                  : 'rgba(139,92,246,0.08)';
          b.style.border = on ? '2px solid rgba(139,92,246,0.55)'
                              : '1px solid rgba(139,92,246,0.2)';
        });
      });
    }
  };
})();
