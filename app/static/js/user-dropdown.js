/**
 * User Dropdown Component
 * Displays user name with dropdown menu for Profile and Sign Out
 */

// Inject dropdown styles
(function injectDropdownStyles() {
  if (document.getElementById('user-dropdown-styles')) return;
  
  const styles = document.createElement('style');
  styles.id = 'user-dropdown-styles';
  styles.textContent = `
    .user-dropdown {
      position: relative;
      display: inline-block;
    }
    
    .user-dropdown-trigger {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 8px 16px;
      background: transparent;
      border: none;
      color: var(--text-gray, #9ca3af);
      font: 500 0.875rem/1.5 'Inter', -apple-system, sans-serif;
      cursor: pointer;
      transition: color 0.2s ease;
    }
    
    .user-dropdown-trigger:hover {
      color: var(--text, #e5e5e5);
    }
    
    .user-dropdown-trigger .user-name {
      max-width: 150px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    
    .user-dropdown-trigger .dropdown-arrow {
      font-size: 0.6rem;
      transition: transform 0.2s ease;
    }
    
    .user-dropdown.open .dropdown-arrow {
      transform: rotate(180deg);
    }
    
    /* 2026-11-19, the owner: *"make it wide enough to show the longest
       name in artists/venues, so it doesn't auto expand when a longer
       name is shown. now it is jumpy this way, nicer if it just locks
       into that width no matter what is shown. this can vary for each
       user depending on what is shown under these headings."*

       The menu is shrink-to-fit between these two bounds, so its width
       came from whatever was VISIBLE -- and a collapsed submenu was
       "display: none", contributing nothing. Opening one with a long band
       name then widened the whole menu under the pointer.

       The fix is in .gf-dd-sub below: collapsed is now zero HEIGHT
       rather than no display, so the names still take part in the width
       calculation while hidden. The menu therefore opens already sized
       for the longest name it contains, per user, and never changes
       width again. max-width is raised from 280px so a real band name
       fits rather than being ellipsised; the ellipsis stays as the cap
       for something unreasonable. */
    /* 2026-12-08: 'position: FIXED', with 'top'/'left' written by
       'positionUserDropdownMenu' below from the trigger's own rect. It
       was 'position: absolute; top: calc(100% + 4px); right: 0' inside
       '.user-dropdown' -- correct for eighteen months, and then
       invisible at every width a phone has.

       On 2026-12-07 the header wrap gave '.header-actions'
       'overflow-x: auto' at <=1024px -- that sideways scroll is what
       holds the header to two rows instead of letting row 2 wrap. But
       'overflow-x: auto' beside an 'overflow-y: visible' makes the
       VISIBLE one compute to 'auto' too, so that row became a scroll
       container on BOTH axes, and a scroll container clips every
       descendant whose containing block is inside it. This menu hangs
       entirely BELOW the row, so on every phone and every iPad in
       portrait it was clipped away whole -- reachable only by dragging
       the header row itself upward, with no scrollbar to hint at it
       ('scrollbar-width: none' three rules down). The owner, 2026-12-08:
       *"iphone, clicking on name in upper right corner pulldown, the
       pulldown is not on top so it is hidden under the tabs below it"*
       -- which is exactly how it looks, the menu stopping dead at the
       header's bottom edge, where the tab bar begins.

       'z-index' is NOT the fix, and was never the problem: CLIPPING IS
       NOT STACKING. The 9999 below already won -- '.app-header' is a
       stacking context at z-index 100 and '.tabs' is 90, so this menu
       has always painted above the tab bar. What a fixed box buys is
       that an ancestor's overflow clip does not apply to it, because
       that ancestor is not in its containing-block chain.

       THE ORIGIN IS MEASURED, NOT ASSUMED -- see the function below for
       why that is load-bearing rather than fussy. */
    .user-dropdown-menu {
      position: fixed;
      top: 0;
      left: 0;
      width: max-content;
      min-width: 200px;
      max-width: min(360px, 92vw);
      max-height: 78vh;
      overflow-y: auto;
      background: linear-gradient(135deg, #1a1f2e 0%, #0f1419 100%);
      border: 1px solid rgba(124, 107, 255, 0.3);
      border-radius: 8px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
      opacity: 0;
      visibility: hidden;
      transform: translateY(-8px);
      /* NOT 'transition: all', which is what this was until 2026-12-08
         and which broke the fix shipped the same day. 'top' and 'left'
         are written by JS now, so 'all' animated them -- and the
         positioner READS the rect back immediately after parking the
         menu at its containing block's 0,0, to learn where that origin
         is. Mid-transition, getBoundingClientRect reports where the box
         currently IS, not where it was just told to go: so the origin
         came back overstated by the previous offset, and every open
         after the first placed the menu at roughly the containing
         block's corner -- behind the header, most of it off screen.
         The first open looked fine, because there was no previous
         offset to animate from. Position is not animated here at all;
         only the fade and the 8px rise are. */
      transition: opacity 0.2s ease, visibility 0.2s ease, transform 0.2s ease;
      z-index: 9999;
      /* 2026-11-19: was a blanket "overflow: hidden", which silently
         overrode the "overflow-y: auto" above it -- so the "max-height:
         78vh" clipped the menu with no way to scroll to what was cut off.
         Latent until now; expanding a section adds height, which makes
         reaching Sign Out on a short window a real possibility. Split so
         the vertical axis scrolls and the horizontal one still clips to
         the border radius. */
      overflow-x: hidden;
      overflow-y: auto;
    }
    
    /* '.user-dropdown-menu.open', not '.user-dropdown.open
       .user-dropdown-menu'. The menu is moved to document.body at init
       -- see the portal note in initUserDropdown -- so it is no longer
       a descendant of '.user-dropdown' and a descendant selector would
       never match again. The ARROW keeps its own '.open' on the
       dropdown, which is why the arrow still turned while the menu
       stayed hidden through two attempts at this. */
    .user-dropdown-menu.open {
      opacity: 1;
      visibility: visible;
      transform: translateY(0);
    }
    
    .user-dropdown-menu a {
      display: block;
      padding: 10px 16px;
      color: var(--text-gray, #9ca3af);
      text-decoration: none;
      font: 500 0.875rem/1.5 'Inter', -apple-system, sans-serif;
      transition: all 0.15s ease;
    }
    
    .user-dropdown-menu a:hover {
      color: var(--text, #e5e5e5);
      background: rgba(255, 255, 255, 0.05);
    }
    
    .user-dropdown-menu .divider {
      height: 1px;
      background: rgba(255, 255, 255, 0.1);
      margin: 4px 0;
    }

    /* 2026-11-17: My Artists / My Venues, each with its own entities under
       an arrow. The row is a flex pair -- the label navigates to the
       profile tab, the chevron only expands -- so the two jobs never fight
       over one hit area. */
    .user-dropdown-menu .gf-dd-row {
      display: flex;
      align-items: stretch;
    }
    /* 2026-12-15, from an iPad: *"clicking upper far right pulldown menu
       for user, My Artists and My Venues is blank, i just see the arrow,
       click arrow and they come back"*. Only these two rows were blank --
       My Profile, Help and Sign Out render fine -- and the only thing
       separating them is this rule, which was the one place in the menu
       where a label could collapse to NOTHING instead of merely being
       cramped.

       'min-width: 0' is what permitted that. A flex item's automatic
       minimum size is its MIN-CONTENT width, which is the floor that
       stops a label vanishing; 'min-width: 0' removes the floor, and the
       item is then free to resolve to zero width inside a container whose
       own width is indefinite ('width: max-content' on the menu). With
       'overflow: hidden' over the top, a zero-width label does not
       overflow visibly -- it renders as nothing, which is exactly the
       report. Tapping the caret forces a reflow that resolves it again,
       which is why the words "come back".

       Chromium does NOT reproduce it: measured at 820px with this
       block's coarse-pointer rules forced on, the label box is 190px for
       a 61px word. So this is a WebKit/Chromium disagreement about an
       under-specified case, and the fix is to REMOVE the collapse
       mechanism rather than to tune it -- a width that cannot reach zero
       cannot disappear on either engine.

       Safe to remove because truncation was never needed here. Every
       '.gf-dd-row > a' in the tree is one of exactly two fixed strings,
       "My Artists" or "My Venues" (see 'entitySection', the only thing
       that builds this row, on both of its return paths), and the menu
       carries 'min-width: 200px'. The long, user-supplied names are the
       ENTITY rows in '.gf-dd-sub a', which keep their own ellipsis -- so
       the 2026-11-19 fixed-width decision is untouched. 'flex: 1 1 auto'
       stays, so the caret still sits against the right edge. */
    .user-dropdown-menu .gf-dd-row > a {
      flex: 1 1 auto;
      white-space: nowrap;
    }
    .user-dropdown-menu .gf-dd-caret {
      flex: none;
      background: none;
      border: none;
      color: var(--text-gray, #9ca3af);
      font-size: 0.6rem;
      padding: 0 14px 0 6px;
      cursor: pointer;
      transition: transform 0.2s ease, color 0.15s ease;
    }
    .user-dropdown-menu .gf-dd-caret:hover {
      color: var(--text, #e5e5e5);
    }
    .user-dropdown-menu .gf-dd-caret.open {
      transform: rotate(90deg);
    }
    /* Collapsed by HEIGHT, not by display, so the names inside still
       set the menu's width while hidden -- that is what stops the menu
       jumping when a section opens. "display: none" would take them out
       of layout entirely and the width would grow on expand.
       No transition: the owner asked for it to expand immediately. */
    .user-dropdown-menu .gf-dd-sub {
      max-height: 0;
      overflow: hidden;
      border-left: 2px solid rgba(124, 107, 255, 0.35);
      margin: 0 0 0 16px;
    }
    .user-dropdown-menu .gf-dd-sub.open {
      max-height: none;
      overflow: visible;
      margin-bottom: 4px;
    }
    .user-dropdown-menu .gf-dd-sub a {
      padding: 7px 16px 7px 12px;
      font-size: 0.8rem;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    /* ── A FINGER, NOT A POINTER (2026-12-08) ──────────────────────────
       Nothing in this menu was covered by mobile.css's coarse-pointer
       block, which lists '.btn', 'button.tab' and the form fields --
       and '.user-dropdown-trigger' is a bare <button> carrying neither
       class. Added up from the declarations above: the trigger is
       8+21+8 = 37px, a menu row 10+21+10 = 41, and a SUBMENU row --
       the venue or band name, which is the thing you actually aim at --
       7+19+7 = 33. 44 is Apple's figure and the one mobile.css already
       settled on for everything else.

       Done with padding and line-height, NOT 'display: flex' with
       'align-items: center'. Three of these rules depend on
       'text-overflow: ellipsis', which applies to a block container's
       inline content and does nothing on a flex container -- so
       centring them that way would silently drop the ellipsis that the
       2026-11-19 fixed-width decision rests on, and a long band name
       would blow the row out instead of trailing off.

       The caret gets a width rather than a height: it already stretches
       to the row ('align-items: stretch'), but at 6+8+14 it was ~28px
       across, and it is the control that only EXPANDS -- pressing it by
       accident navigates away instead. */
    @media (pointer: coarse) {
      .user-dropdown-trigger { min-height: 44px; }
      .user-dropdown-menu a {
        padding-top: 11px;
        padding-bottom: 11px;
        line-height: 22px;
      }
      .user-dropdown-menu .gf-dd-sub a {
        padding-top: 12px;
        padding-bottom: 12px;
        line-height: 20px;
      }
      .user-dropdown-menu .gf-dd-caret {
        min-width: 44px;
        display: flex;
        align-items: center;
        justify-content: center;
        padding: 0;
      }
    }
  `;
  document.head.appendChild(styles);
})();

/**
 * Initialize user dropdown
 * Call this after DOM is ready
 */
async function initUserDropdown() {
  try {
    // Fetch current user info
    const response = await fetch('/api/me', { credentials: 'include' });
    if (!response.ok) return;
    
    const user = await response.json();
    const userName = [user.first_name, user.last_name].filter(Boolean).join(' ') || user.email || 'User';
    
    // Fetch user's venues to determine if they can invite artists, and the
    // acts they control, for the My Artists / My Venues entries below.
    // Fetched together: the menu is built once, and a second round trip in
    // series would show the header a beat later on every page.
    let userVenues = [];
    let userArtists = [];
    const _list = async (url) => {
      try {
        const r = await fetch(url, { credentials: 'include' });
        if (!r.ok) return [];
        const j = await r.json();
        return Array.isArray(j) ? j : [];
      } catch (e) { return []; }
    };
    [userVenues, userArtists] = await Promise.all([
      _list('/api/my/venues'), _list('/api/my/artists'),
    ]);
    
    // Find the header-actions container
    const headerActions = document.querySelector('.header-actions');
    if (!headerActions) return;
    
    // Remove any existing dropdown first (in case we're re-initializing)
    /* A menu portaled to body by a previous init is not inside the
       dropdown any more, so removing the dropdown alone would leave it
       behind -- and then two menus answer `querySelector`. */
    document.querySelectorAll('body > .user-dropdown-menu').forEach((m) => m.remove());
    const existingDropdown = headerActions.querySelector('.user-dropdown');
    if (existingDropdown) {
      existingDropdown.remove();
    }
    
    // Remove existing User Profile link and Logout/Sign Out button
    const toRemove = [];
    headerActions.querySelectorAll('a, button').forEach(el => {
      const text = el.textContent.trim().toLowerCase();
      if (text === 'user profile' || text === 'logout' || text === 'sign out') {
        toRemove.push(el);
      }
    });
    toRemove.forEach(el => el.remove());
    
    // Build dropdown links — Invite Artists only on venue pages.
    // (Jun 2026) "My Invites" standalone page removed: the invitation
    // status tracking now lives inside the Email Center → Invite Artists
    // sub-tab in venue-create-gigs.html, where the venue user is already
    // managing invites in context. Keeping a separate top-level dropdown
    // entry just to open a list page was duplicate surface area.
    const isArtistPage = window.location.pathname.includes('artist-book-gigs');
    const inviteLink = (userVenues.length > 0 && !isArtistPage)
      ? '<a href="#" onclick="openInviteArtistsModal(event)">Invite Artists</a>\n'
      : '';

    // 2026-10-05: the Search Artists page is gone. It was a third place to
    // do a job the venue calendar already does — the same filter panel, the
    // same badges, and actions that overlapped both that panel and the
    // Artists tab. Finding an artist happens on the calendar, where the
    // venue already is when a date needs filling; managing an existing
    // relationship happens on the Artists tab.

    // 2026-11-17, the owner: *"under profile, I want to add My Artists and
    // My Venues, show them depending on what the User controls. If only
    // artists, don't show the My Venues option obviuosly... if they have
    // more than one artist or venue, add an arrow next to My Artists, the
    // user can click this and then expand under, showing the artists, so
    // they can go directly to that artist or venue"*.
    //
    // The label goes to the profile tab that lists them all; the caret only
    // expands, and appears only when there is more than one to choose
    // between. A user with one act gets a plain row, because an arrow over a
    // list of one is just another click.
    const entitySection = (label, items, tab, href) => {
      if (!items.length) return '';
      const key = tab;
      const caret = items.length > 1
        ? `<button class="gf-dd-caret" aria-expanded="false"
             title="Show each one" onclick="toggleDropdownSection(event, '${key}')">\u25b6</button>`
        : '';
      // 2026-11-19, the owner: *"we have a delay when hovering over My
      // Artists and My Venues. Get rid of the delay, just expand
      // immediately when hovering over it. then, make it go away when you
      // stop hovering, so auto expand/collapse, but keep showing arrow,
      // that tells user there's stuff under it."*
      //
      // That replaces the one-second dwell asked for on 2026-11-18.
      //
      // The hover handlers go on a GROUP that wraps the row AND the
      // submenu, not on the row alone. The submenu is a sibling of the
      // row, so a leave handler on the row fires the moment the pointer
      // moves down into the list it just opened -- the list would vanish
      // under the mouse on its way to the thing it came for. Wrapping
      // both means "still inside the group" covers reading the submenu.
      //
      // The caret stays, because it is the only affordance that says
      // there is anything under the row -- and on a touch screen there is
      // no hover at all, so its click is the only way in.
      const hover = items.length > 1
        ? ` onmouseenter="dropdownHoverOpen('${key}')" onmouseleave="dropdownHoverClose('${key}')"`
        : '';
      const sub = items.length > 1
        ? `<div class="gf-dd-sub" id="gf-dd-sub-${key}">` + items.map(it =>
            `<a href="${href(it)}">${escapeHtml(it.name || it.venue_name || 'Untitled')}</a>`
          ).join('') + '</div>'
        : '';
      if (items.length < 2) {
        return `<div class="gf-dd-row"><a href="/app/user-profile.html?tab=${key}">`
             + `${label}</a></div>`;
      }
      return `<div class="gf-dd-group"${hover}>`
           + `<div class="gf-dd-row"><a href="/app/user-profile.html?tab=${key}">`
           + `${label}</a>${caret}</div>${sub}</div>`;
    };
    // 2026-11-19, the owner: *"we don't have a way for artists to find
    // Venues? I've created a new venue Aztec Shawnee, and want to ask for
    // preferred status, but i can't find the venue anywhere on this
    // page."*
    //
    // The page existed and worked -- `venue-discovery.html` ("Find
    // Venues"): every venue from /api/venues/public, name/city/state
    // search, links to each public profile, and the request-preferred
    // dialog. It was linked from NOWHERE, so it may as well not have
    // existed. One entry here makes it reachable from all ten pages that
    // carry the header.
    //
    // ── Find Venues ────────────────────────────────────────────────────
    //
    // 2026-11-19, the owner: *"Find Venues is a little confusing. It
    // should never expand to show users' artists like it currently does,
    // this is confusing. Admin page AND user-profile page, don't show
    // Find Venues button. After User chooses an artist to view, now we
    // can show 'Find Venues', because we know which artist they are
    // searching with."*
    //
    // That last sentence removes the problem rather than decorating it.
    // `venue-discovery.html` acts AS one artist -- every Request
    // Preferred there is sent with the `artist_id` from its URL -- so the
    // earlier submenu existed only to ask "which of your acts?". But the
    // page the person is already ON usually answers that: the artist
    // calendar and the artist editor both carry `?artist_id=`. Where it
    // is known, link straight to it. Where it is not -- the admin page,
    // the user profile, any venue page -- show nothing, because the only
    // honest version of this link is a question nobody asked for.
    //
    // The id is checked against the viewer's OWN acts. A crafted
    // `?artist_id=` in the address bar must not produce a link that asks
    // for preferred status as somebody else's band.
    let findVenuesLink = '';
    try {
      const _pageArtistId = new URLSearchParams(window.location.search).get('artist_id');
      const _mine = _pageArtistId
        ? userArtists.find(a => String(a.id) === String(_pageArtistId))
        : null;
      if (_mine) {
        findVenuesLink =
          `<a href="/app/venue-discovery.html?artist_id=${encodeURIComponent(_mine.id)}">Find Venues</a>\n        `;
      }
    } catch (e) {
      // A link is not worth an exception on a menu everyone needs.
      findVenuesLink = '';
    }

    const entityLinks =
      entitySection('My Artists', userArtists, 'my-artists',
                    it => '/app/artist-book-gigs.html?artist_id=' + encodeURIComponent(it.id))
      + entitySection('My Venues', userVenues, 'my-venues',
                      it => '/app/venue-create-gigs.html?venue_id=' + encodeURIComponent(it.id));

    // 2026-11-17, the owner: *"upper right corner, 'Admin' link, let's move
    // this under the pulldown menu, put it at the very top with a separator
    // line under it."* It lived as a header button on user-profile.html
    // alone; in the menu it reaches all ten pages that carry the header,
    // which is where an admin actually wants it.
    // `is_admin` has had four forms -- true, 'true', 1, '1' -- and the
    // literal string 'false' is truthy in JS, so this is spelt out rather
    // than tested for truthiness (see CLAUDE.md).
    const _isAdmin = user.is_admin === true || user.is_admin === 'true'
                  || user.is_admin === 1 || user.is_admin === '1';
    const adminLink = _isAdmin
      ? '<a href="/app/admin.html">Admin</a>\n        <div class="divider"></div>\n        '
      : '';

    // Create dropdown HTML
    const dropdown = document.createElement('div');
    dropdown.className = 'user-dropdown';
    dropdown.innerHTML = `
      <button class="user-dropdown-trigger" onclick="toggleUserDropdown(event)">
        <span class="user-name">${escapeHtml(userName)}</span>
        <span class="dropdown-arrow">▼</span>
      </button>
      <div class="user-dropdown-menu">
        ${adminLink}<a href="/app/user-profile.html">My Profile</a>
        ${entityLinks}${findVenuesLink}        <div class="divider"></div>
        <a href="#" onclick="openHelpModal(event)">Help</a>
        <a href="#" onclick="openFeedbackModal(event)">Feedback</a>
        <a href="#" onclick="openRecommendModal(event)">Recommend GigsFill</a>
        ${inviteLink}        <div class="divider"></div>
        <a href="#" onclick="userDropdownSignOut(event)">Sign Out</a>
      </div>
    `;
    
    // Store user info globally for modals
    window._currentUserInfo = { id: user.id, name: userName, email: user.email || '', venues: userVenues, artists: userArtists };
    
    // Append to header actions
    headerActions.appendChild(dropdown);

    /* ── THE PORTAL, and why it is not optional ─────────────────────────
       The menu is moved OUT of '.header-actions' and parented to
       document.body, while the trigger stays put.

       '.header-actions' is a sideways scroller below 1024px (that is
       what holds the header to two rows) and it carries
       '-webkit-overflow-scrolling: touch'. On iOS that promotes it to a
       legacy accelerated scrolling layer, and a 'position: fixed'
       descendant of one of those is clipped to the scroller anyway --
       the one case where fixed does NOT escape an ancestor's overflow.
       So the 2026-12-08 fix placed the menu perfectly and iOS cut it
       off: the owner, on the third report of the same morning, *"the
       arrow changed but i cant see the menu options at all"*. Correctly
       positioned, correctly painted, clipped to a 50px-tall row.

       Moving the element is the only version of this that does not rest
       on how an engine treats fixed-inside-a-scroller. Done ONCE at
       init rather than on every open, so there is no DOM churn per
       click; the consequences are that the open class goes on the MENU
       (see the stylesheet above) and that anything asking "was this
       click inside the dropdown" has to ask the menu too -- which is
       what 'closeUserDropdown' and the click-away predicate below are
       for. A stray menu from a previous init is cleared above. */
    const _portalMenu = dropdown.querySelector('.user-dropdown-menu');
    if (_portalMenu) document.body.appendChild(_portalMenu);
    
    // Close dropdown when clicking outside (only add once)
    if (!window._userDropdownClickHandlerAdded) {
      document.addEventListener('click', (e) => {
        const dropdown = document.querySelector('.user-dropdown');
        const menu = userDropdownMenuEl();
        const inside = (dropdown && dropdown.contains(e.target))
                    || (menu && menu.contains(e.target));
        if (dropdown && !inside) closeUserDropdown();
      });
      window._userDropdownClickHandlerAdded = true;
    }
    
  } catch (error) {
    console.error('Error initializing user dropdown:', error);
  }
}

/**
 * Toggle dropdown open/closed
 */
/* The menu is parented to document.body (see the portal note in
   initUserDropdown), so it cannot be reached from the dropdown. There is
   only ever one per page. */
function userDropdownMenuEl() {
  return document.querySelector('.user-dropdown-menu');
}

/* ONE closer, because the open state now lives in two places -- `.open`
   on the dropdown drives the arrow, `.open` on the menu drives the menu
   -- and four menu items used to close it by clearing the dropdown's
   class alone. After the portal that would have turned the arrow back
   and left the menu sitting on screen. */
function closeUserDropdown() {
  const dd = document.querySelector('.user-dropdown');
  if (dd) dd.classList.remove('open');
  const menu = userDropdownMenuEl();
  if (menu) menu.classList.remove('open');
  unbindUserDropdownReposition();
}

function toggleUserDropdown(event) {
  event.stopPropagation();
  const dropdown = event.target.closest('.user-dropdown');
  if (!dropdown) return;
  if (dropdown.classList.toggle('open')) {
    const menu = userDropdownMenuEl();
    if (menu) menu.classList.add('open');
    positionUserDropdownMenu(dropdown);
    bindUserDropdownReposition();
  } else {
    closeUserDropdown();
  }
}

/**
 * Place the open menu, in viewport terms, under the right-hand edge of
 * its own trigger.
 *
 * The menu is `position: fixed` (see the stylesheet above for the bug
 * that made it so), which means somebody has to do the arithmetic the
 * `absolute; top: 100%; right: 0` used to do for free.
 *
 * WHY THE ORIGIN IS READ BACK INSTEAD OF ASSUMED. This file ships on
 * nine pages and they do not share a base stylesheet. Eight load
 * `gigsfill.css`; `notifications-all.html` loads `gigsfill-modern.css`
 * instead, whose `.app-header` carries `backdrop-filter: blur(20px)` --
 * and a `backdrop-filter` makes that element the containing block for
 * its fixed-position descendants. So `top: 0` means the VIEWPORT's top
 * edge on eight pages and the HEADER's on the ninth. Writing viewport
 * coordinates straight in would be right eight times and silently off
 * by the header's own offset once, which is the per-page drift a single
 * shared file exists to prevent. So: park the menu at its containing
 * block's 0,0, ask the browser where that actually landed, and offset
 * by the difference. Self-correcting whatever the reason for the
 * containing block -- and it stays right on a landscape phone, where
 * `.app-header` is `position: static` and scrolls away with the page.
 *
 * Do not re-derive that list by grepping for the sheet's NAME:
 * `artist-book-gigs`, `venue-create-gigs` and `venue-discovery` all
 * mention `gigsfill-modern.css` in a COMMENT and link no such sheet, so
 * a plain `grep -l` reports four pages where only one is real. Match on
 * `href=` or strip comments first.
 */
function positionUserDropdownMenu(dropdown) {
  if (!dropdown) return;
  const menu = userDropdownMenuEl();
  const trigger = dropdown.querySelector('.user-dropdown-trigger');
  if (!menu || !trigger) return;

  const GAP = 4, EDGE = 6;
  const t = trigger.getBoundingClientRect();
  const top = t.bottom + GAP;

  /* Fit the menu between the trigger and the bottom of what is ACTUALLY
     VISIBLE, rather than taking the stylesheet's flat 78vh: on a
     landscape phone 78vh measured from below an 86px header runs off
     the bottom, and the `overflow-y: auto` up there then has nothing to
     scroll inside, so the last item is simply unreachable.

     `visualViewport.height` and not `window.innerHeight`, because on
     iOS Safari `innerHeight` is the LAYOUT viewport and includes the
     strip behind the collapsible bottom toolbar -- roughly 60-90px of
     it. Capping to that puts the end of the menu under the toolbar,
     which is Sign Out, on the one browser this was reported from.
     Positioning stays in layout-viewport terms, since that is what a
     fixed box is placed against; only the HEIGHT follows the visual
     viewport. */
  const visibleH = (window.visualViewport && window.visualViewport.height) || window.innerHeight;
  menu.style.maxHeight = Math.max(160, Math.round(visibleH - top - EDGE)) + 'px';

  /* `right` is stated explicitly, not left to the default. A stylesheet
     `right` plus this `left` plus a non-auto `width` is OVER-CONSTRAINED,
     and the LTR tie-break silently discards `right` -- so such a rule
     would look harmless and place the menu correctly by accident.
     `mobile.css` had exactly that, dropped the same day; this line is
     what stops the next one mattering. */
  menu.style.right = 'auto';

  /* Park the menu at its containing block's 0,0 and read back where
     that landed. Transitions are suppressed across the measurement --
     belt and braces against the stylesheet above ever going back to
     `transition: all`, because mid-transition the rect reports where
     the box IS rather than where it was just sent, and this whole
     calculation is then offset by however far it had left to travel. */
  const wasTransition = menu.style.transition;
  menu.style.transition = 'none';
  menu.style.top = '0px';
  menu.style.left = '0px';
  const origin = menu.getBoundingClientRect();

  /* Right-aligned to the trigger, then kept on screen. The clamp earns
     its place on a phone: the trigger sits in a row that scrolls
     sideways, so its right edge is not necessarily on screen at all. */
  let left = t.right - origin.width;
  left = Math.min(left, window.innerWidth - origin.width - EDGE);
  left = Math.max(EDGE, left);

  menu.style.top = Math.round(top - origin.top) + 'px';
  menu.style.left = Math.round(left - origin.left) + 'px';
  menu.style.transition = wasTransition;
}

/* A fixed menu is placed once, so it has to be re-placed when the thing
   it was measured against moves. Capture phase, because the trigger
   lives INSIDE `.header-actions` -- the very element that scrolls -- and
   a scroll there does not bubble to window. The handler re-reads the
   open dropdown each time and unbinds itself when there is none, so the
   four menu items that close the menu by removing `.open` directly
   (Help, Send Feedback, Recommend, Invite Artists) need no change. */
let _userDropdownRepositioner = null;
function bindUserDropdownReposition() {
  unbindUserDropdownReposition();
  _userDropdownRepositioner = (event) => {
    const dd = document.querySelector('.user-dropdown.open');
    if (!dd) { unbindUserDropdownReposition(); return; }
    /* A scroll INSIDE the menu is not the menu moving. The menu is a
       scroll container itself (`overflow-y: auto` plus the max-height
       above), so a finger dragging through a long list fires scroll on
       every frame -- and re-placing it mid-drag means parking it at 0,0
       and back under the finger, 60 times a second, on the one surface
       where that is most likely to be felt. */
    const scrolledMenu = userDropdownMenuEl();
    if (event && event.target && scrolledMenu && scrolledMenu.contains(event.target)) return;
    positionUserDropdownMenu(dd);
  };
  window.addEventListener('scroll', _userDropdownRepositioner, { capture: true, passive: true });
  window.addEventListener('resize', _userDropdownRepositioner);
  /* The iOS toolbar collapsing changes what is visible without firing a
     window resize, and the height cap above is measured against it. */
  if (window.visualViewport) {
    window.visualViewport.addEventListener('resize', _userDropdownRepositioner);
  }
}
function unbindUserDropdownReposition() {
  if (!_userDropdownRepositioner) return;
  window.removeEventListener('scroll', _userDropdownRepositioner, { capture: true });
  window.removeEventListener('resize', _userDropdownRepositioner);
  if (window.visualViewport) {
    window.visualViewport.removeEventListener('resize', _userDropdownRepositioner);
  }
  _userDropdownRepositioner = null;
}

/**
 * Hovering a section opens it after a short beat; leaving closes it.
 *
 * The history matters, because this setting has now been wrong in both
 * directions. 2026-11-18 it was one second, which read as broken.
 * 2026-11-19 it became instant, and the owner: *"add a slight delay, now
 * it's too jumpy, not sure what it was before. but .5 seconds maybe?"*
 * So: 500ms, and the number lives in one named constant.
 *
 * What "jumpy" was: dragging the pointer down the menu toward Sign Out
 * crosses both section rows, and an instant open/close snapped each
 * submenu out and back, shoving every row below it up and down. The
 * delay means passing through costs nothing. CLOSING stays immediate --
 * there is nothing to protect against on the way out, and a lingering
 * open section is what leaves the menu looking stuck.
 *
 * Both handlers sit on ".gf-dd-group", which wraps the row AND the
 * submenu. On the row alone, "mouseleave" fires as soon as the pointer
 * moves down into the list it just opened, and the list disappears under
 * the mouse. The caret is left in place and keeps turning, because it is
 * the only thing that says there is more under the row -- and a touch
 * screen has no hover, so the caret's click is the only way in there.
 */
var GF_DD_HOVER_DELAY_MS = 500;
var _gfHoverTimer = null;

function _gfSetSection(key, open) {
  var sub = document.getElementById('gf-dd-sub-' + key);
  if (!sub) return;
  sub.classList.toggle('open', open);
  var group = sub.closest ? sub.closest('.gf-dd-group') : null;
  var caret = group && group.querySelector ? group.querySelector('.gf-dd-caret') : null;
  if (caret) {
    caret.classList.toggle('open', open);
    caret.setAttribute('aria-expanded', open ? 'true' : 'false');
  }
}
function dropdownHoverOpen(key) {
  clearTimeout(_gfHoverTimer);
  _gfHoverTimer = setTimeout(function () {
    // Re-checked on fire, not only on enter: the pointer may have left
    // the group in the meantime, and a section that opens behind it is
    // the jump this delay exists to prevent.
    var sub = document.getElementById('gf-dd-sub-' + key);
    var group = sub && sub.closest ? sub.closest('.gf-dd-group') : null;
    if (group && group.matches && !group.matches(':hover')) return;
    _gfSetSection(key, true);
  }, GF_DD_HOVER_DELAY_MS);
}
function dropdownHoverClose(key) {
  // Cancel a pending open as well as closing an open one, or a section
  // the pointer has already left still expands half a second later.
  clearTimeout(_gfHoverTimer);
  _gfSetSection(key, false);
}
window.dropdownHoverOpen = dropdownHoverOpen;
window.dropdownHoverClose = dropdownHoverClose;

/**
 * Expand/collapse one of the entity sections. Stops the click from reaching
 * the document handler that closes the whole menu -- expanding is not
 * choosing, and the person is still deciding where to go.
 */
function toggleDropdownSection(event, key) {
  event.preventDefault();
  event.stopPropagation();
  // A click decides it, so cancel any pending hover open -- otherwise a
  // deliberate close is re-opened half a second later. The caret is also
  // the only way in on touch, where there is no hover at all.
  clearTimeout(_gfHoverTimer);
  const sub = document.getElementById('gf-dd-sub-' + key);
  const caret = event.currentTarget;
  if (!sub) return;
  const open = sub.classList.toggle('open');
  if (caret) {
    caret.classList.toggle('open', open);
    caret.setAttribute('aria-expanded', open ? 'true' : 'false');
  }
}
window.toggleDropdownSection = toggleDropdownSection;

/**
 * Handle sign out
 */
async function userDropdownSignOut(event) {
  event.preventDefault();
  try {
    await fetch('/api/logout', { method: 'POST', credentials: 'include' });
  } catch (e) {
    // Ignore errors
  }
  window.location.href = '/';
}

/**
 * Escape HTML to prevent XSS
 */
function escapeHtml(text) {
  const div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

// Auto-initialize when DOM is ready
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => { initUserDropdown(); injectGlobalModals(); });
// Exposed so pages that mutate the user's profile (e.g. user-profile.js
// after a successful Save Changes) can trigger the header re-render
// without a full page reload. Jul 22 2026.
window.initUserDropdown = initUserDropdown;
} else {
  initUserDropdown();
  injectGlobalModals();
}

/**
 * Inject Help and Recommend modal HTML + styles into page
 */
function injectGlobalModals() {
  if (document.getElementById('gf-global-modals')) return;
  
  // Styles
  const modalStyles = document.createElement('style');
  modalStyles.textContent = `
    .gf-modal-overlay {
      display: none;
      position: fixed;
      inset: 0;
      background: rgba(0,0,0,0.6);
      z-index: 10000;
      align-items: center;
      justify-content: center;
    }
    .gf-modal-overlay.open {
      display: flex;
    }
    .gf-modal {
      background: linear-gradient(135deg, #1a1f2e 0%, #0f1419 100%);
      border: 1px solid rgba(6,182,212,0.3);
      border-radius: 12px;
      width: 90%;
      max-width: 480px;
      max-height: 90vh;
      overflow-y: auto;
      box-shadow: 0 20px 60px rgba(0,0,0,0.5);
    }
    .gf-modal-header {
      padding: 20px 24px 16px;
      border-bottom: 1px solid rgba(255,255,255,0.1);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .gf-modal-header h2 {
      margin: 0;
      font-size: 1rem;
      font-weight: 700;
      color: #06b6d4;
      text-transform: uppercase;
      letter-spacing: 0.08em;
    }
    .gf-modal-close {
      background: none;
      border: none;
      color: #9ca3af;
      font-size: 1.2rem;
      cursor: pointer;
      padding: 4px 8px;
    }
    .gf-modal-close:hover { color: #e5e5e5; }
    .gf-modal-body {
      padding: 20px 24px 24px;
    }
    .gf-modal-body label {
      display: block;
      font-size: 0.75rem;
      font-weight: 600;
      color: #9ca3af;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      margin-bottom: 6px;
    }
    .gf-modal-body input,
    .gf-modal-body select,
    .gf-modal-body textarea {
      width: 100%;
      padding: 10px 12px;
      background: rgba(255,255,255,0.05);
      border: 1px solid rgba(255,255,255,0.15);
      border-radius: 6px;
      color: #e5e5e5;
      font: 0.9rem/1.5 'Inter', -apple-system, sans-serif;
      margin-bottom: 16px;
      box-sizing: border-box;
    }
    .gf-modal-body textarea {
      resize: vertical;
      min-height: 80px;
    }
    .gf-modal-body input:focus,
    .gf-modal-body select:focus,
    .gf-modal-body textarea:focus {
      outline: none;
      border-color: rgba(6,182,212,0.5);
    }
    .gf-modal-body select option {
      background: #151b28;
      color: #e5e5e5;
    }
    .gf-modal-actions {
      display: flex;
      gap: 12px;
      justify-content: flex-end;
      margin-top: 8px;
    }
    .gf-btn {
      padding: 8px 20px;
      border-radius: 6px;
      font: 600 0.85rem 'Inter', sans-serif;
      cursor: pointer;
      border: none;
      transition: all 0.2s;
    }
    .gf-btn-primary {
      background: #06b6d4;
      color: #fff;
    }
    .gf-btn-primary:hover { background: #0891b2; }
    .gf-btn-primary:disabled { opacity: 0.5; cursor: not-allowed; }
    .gf-btn-ghost {
      background: transparent;
      color: #9ca3af;
      border: 1px solid rgba(255,255,255,0.15);
    }
    .gf-btn-ghost:hover { color: #e5e5e5; border-color: rgba(255,255,255,0.3); }
    .gf-modal-status {
      text-align: center;
      font-size: 0.8rem;
      margin-top: 12px;
      min-height: 20px;
    }
  `;
  document.head.appendChild(modalStyles);
  
  // Modal HTML
  const container = document.createElement('div');
  container.id = 'gf-global-modals';
  container.innerHTML = `
    <!-- HELP / SUPPORT MODAL -->
    <div class="gf-modal-overlay" id="helpModal" onclick="if(event.target===this)event.stopPropagation()">
      <div class="gf-modal">
        <div class="gf-modal-header">
          <h2>Help & Support</h2>
          <button class="gf-modal-close" onclick="closeHelpModal()">&times;</button>
        </div>
        <div class="gf-modal-body">
          <p style="color:#9ca3af;font-size:0.85rem;margin:0 0 20px;line-height:1.5;">Have an issue or need help? Fill out this form and our team will get back to you.</p>
          
          <label for="helpCategory">Category</label>
          <select id="helpCategory">
            <option value="">Select a category...</option>
            <option value="Payment Issue">Payment Issue</option>
            <option value="Booking Problem">Booking Problem</option>
            <option value="Technical Issue">Technical Issue</option>
            <option value="Account Issue">Account Issue</option>
            <option value="Feedback">Feedback / Suggestion</option>
            <option value="Other">Other</option>
          </select>
          
          <label for="helpSubject">Subject</label>
          <input type="text" id="helpSubject" placeholder="Brief summary of your issue" maxlength="200">
          
          <label for="helpDescription">Description</label>
          <textarea id="helpDescription" rows="5" placeholder="Please describe your issue in detail..." maxlength="5000"></textarea>
          
          <div class="gf-modal-actions">
            <button class="gf-btn gf-btn-ghost" onclick="closeHelpModal()">Cancel</button>
            <button class="gf-btn gf-btn-primary" id="helpSubmitBtn" onclick="submitHelpTicket()">Submit</button>
          </div>
          <div class="gf-modal-status" id="helpStatus"></div>
        </div>
      </div>
    </div>

    <!-- FEEDBACK MODAL -->
    <div class="gf-modal-overlay" id="feedbackModal" onclick="if(event.target===this)event.stopPropagation()">
      <div class="gf-modal">
        <div class="gf-modal-header">
          <h2>Share Feedback</h2>
          <button class="gf-modal-close" onclick="closeFeedbackModal()">&times;</button>
        </div>
        <div class="gf-modal-body">
          <p style="color:#9ca3af;font-size:0.85rem;margin:0 0 20px;line-height:1.5;">GigsFill is new and growing — your suggestions shape what gets built next. Let us know what's working, what's confusing, or what you wish the site did.</p>

          <label for="feedbackSubject">Subject</label>
          <input type="text" id="feedbackSubject" placeholder="Brief headline for your feedback" maxlength="200">

          <label for="feedbackDescription">Description</label>
          <textarea id="feedbackDescription" rows="6" placeholder="Tell us what's on your mind. Suggestions, frustrations, what's working well — all useful." maxlength="5000"></textarea>

          <div class="gf-modal-actions">
            <button class="gf-btn gf-btn-ghost" onclick="closeFeedbackModal()">Cancel</button>
            <button class="gf-btn gf-btn-primary" id="feedbackSubmitBtn" onclick="submitFeedback()">Send Feedback</button>
          </div>
          <div class="gf-modal-status" id="feedbackStatus"></div>
        </div>
      </div>
    </div>

    <!-- RECOMMEND GIGSFILL MODAL -->
    <div class="gf-modal-overlay" id="recommendModal" onclick="if(event.target===this)event.stopPropagation()">
      <div class="gf-modal">
        <div class="gf-modal-header">
          <h2>Recommend GigsFill</h2>
          <button class="gf-modal-close" onclick="closeRecommendModal()">&times;</button>
        </div>
        <div class="gf-modal-body">
          <p style="color:#9ca3af;font-size:0.85rem;margin:0 0 10px;line-height:1.5;">Know a venue that books live music? Send them an invite &mdash; the email explains what GigsFill is, so they don&rsquo;t need to know us already.</p>
          <div hidden data-aff-only style="background:rgba(16,185,129,0.08);border:1px solid rgba(16,185,129,0.30);border-radius:8px;padding:10px 14px;margin:0 0 20px;color:#a7f3d0;font-size:0.78rem;line-height:1.5;">
            <strong style="color:#10b981;">💰 Affiliate Perk:</strong> Anyone can refer a venue — artist or venue, it doesn't matter who you are. If a <strong>venue</strong> signs up using your link and starts booking, you earn a commission on <strong>every gig they book</strong>. Track your referrals and earnings on the Affiliate tab of your profile.
            <div style="color:#6b7280;margin-top:4px;font-size:0.72rem;">(Artist signups don't trigger affiliate credit — see <a href="/app/legal.html#affiliate" style="color:#06b6d4;" target="_blank">Terms</a>.)</div>
          </div>

          <label for="recName">Their Name <span style="font-weight:400;text-transform:none;color:#6b7280;">(optional)</span></label>
          <input type="text" id="recName" placeholder="e.g. John Smith" maxlength="100">
          
          <label for="recEmail">Their Email</label>
          <input type="email" id="recEmail" placeholder="friend@email.com">
          
          <label for="recMessage">Add a personal note <span style="font-weight:400;text-transform:none;color:#6b7280;">(optional)</span></label>
          <div style="color:#6b7280;font-size:0.74rem;margin:-4px 0 6px;line-height:1.45;">The invite email is written for you. This appears near the end, quoted, with your name under it.</div>
          <textarea id="recMessage" rows="3" placeholder="A line in your own words — how you know them, why you think it fits their room." maxlength="1000"></textarea>
          
          <div class="gf-modal-actions">
            <button class="gf-btn gf-btn-ghost" onclick="closeRecommendModal()">Cancel</button>
            <button class="gf-btn gf-btn-primary" id="recSubmitBtn" onclick="submitRecommendation()">Send Recommendation</button>
          </div>
          <div class="gf-modal-status" id="recStatus"></div>
        </div>
      </div>
    </div>

    <!-- INVITE ARTISTS MODAL (part 10p: multi-venue) -->
    <div class="gf-modal-overlay" id="inviteArtistsModal" onclick="if(event.target===this)event.stopPropagation()">
      <div class="gf-modal" style="max-width:600px;">
        <div class="gf-modal-header">
          <h2>Invite Artists to GigsFill</h2>
          <button class="gf-modal-close" onclick="closeInviteArtistsModal()">&times;</button>
        </div>
        <div class="gf-modal-body">
          <p style="color:#9ca3af;font-size:0.85rem;margin:0 0 16px;line-height:1.5;">
            Invite artists to join GigsFill. They'll get one email mentioning every venue you select below. After signup (or login, if they already have an account) they'll be asked whether to request preferred-artist status at the venues you picked &mdash; one click instead of three.
          </p>

          <label style="margin-bottom:8px;">Inviting from <span id="invVenuesCount" style="color:#9ca3af;font-weight:400;text-transform:none;letter-spacing:0;font-size:0.78rem;"></span></label>
          <div id="invVenuesList" style="background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:6px;padding:10px 12px;max-height:160px;overflow-y:auto;margin-bottom:4px;">
            <div style="color:#6b7280;font-size:0.8rem;">Loading your venues&hellip;</div>
          </div>
          <div style="display:flex;gap:8px;margin-bottom:14px;">
            <button type="button" onclick="_invToggleAllVenues(true)" style="background:transparent;border:1px solid rgba(124,107,255,0.4);color:#a78bfa;font-size:0.7rem;padding:3px 10px;border-radius:4px;cursor:pointer;">Select all</button>
            <button type="button" onclick="_invToggleAllVenues(false)" style="background:transparent;border:1px solid rgba(255,255,255,0.15);color:#9ca3af;font-size:0.7rem;padding:3px 10px;border-radius:4px;cursor:pointer;">Select none</button>
          </div>

          <label for="invEmails">Email Addresses</label>
          <textarea id="invEmails" rows="4" placeholder="Enter email addresses separated by commas, spaces, or one per line&#10;&#10;artist1@email.com, artist2@email.com&#10;artist3@email.com" style="font-size:0.85rem;"></textarea>
          <div style="color:#6b7280;font-size:0.75rem;margin-top:4px;" id="invEmailCount">0 emails entered</div>

          <label for="invMessage" style="margin-top:12px;">Add a personal note to your artists <span style="font-weight:400;text-transform:none;color:#6b7280;">(optional)</span></label>
          <div style="color:#6b7280;font-size:0.74rem;margin:-4px 0 6px;line-height:1.45;">The invite email is written for you. This appears near the end, quoted, with your name under it.</div>
          <textarea id="invMessage" rows="3" placeholder="A line in your own words — why you moved your bookings here, what it means for them." maxlength="1000" style="font-size:0.85rem;"></textarea>
          <div id="invNoteModeHint" style="display:none;color:#f59e0b;font-size:0.74rem;margin:6px 0 0;line-height:1.45;"></div>

          <div class="gf-modal-actions">
            <button class="gf-btn gf-btn-ghost" onclick="closeInviteArtistsModal()">Cancel</button>
            <button class="gf-btn gf-btn-primary" id="invSubmitBtn" onclick="submitArtistInvitations()">Send Invitations</button>
          </div>
          <div class="gf-modal-status" id="invStatus"></div>
        </div>
      </div>
    </div>
  `;
  document.body.appendChild(container);
}

// ===== HELP MODAL =====
function openHelpModal(event) {
  if (event) event.preventDefault();
  closeUserDropdown();
  document.getElementById('helpModal').classList.add('open');
  document.getElementById('helpCategory').value = '';
  document.getElementById('helpSubject').value = '';
  document.getElementById('helpDescription').value = '';
  document.getElementById('helpStatus').textContent = '';
  document.getElementById('helpSubmitBtn').disabled = false;
  document.getElementById('helpSubmitBtn').textContent = 'Submit';
}

function closeHelpModal() {
  document.getElementById('helpModal').classList.remove('open');
}

async function submitHelpTicket() {
  const category = document.getElementById('helpCategory').value;
  const subject = document.getElementById('helpSubject').value.trim();
  const description = document.getElementById('helpDescription').value.trim();
  const status = document.getElementById('helpStatus');
  const btn = document.getElementById('helpSubmitBtn');
  
  if (!category || !subject || !description) {
    status.textContent = 'Please fill in all fields.';
    status.style.color = '#ef4444';
    return;
  }
  
  btn.disabled = true;
  btn.textContent = 'Submitting...';
  status.textContent = '';
  
  const userInfo = window._currentUserInfo || {};

  try {
    const payload = {
      category, subject, description,
      user_id: userInfo.id,
      user_email: userInfo.email,
      user_name: userInfo.name
    };
    // Use apiPostSafe so users see the real backend `detail` message
    // (rate limit, missing field, etc.) instead of a generic "Failed".
    if (typeof window.apiPostSafe === 'function') {
      await window.apiPostSafe('/api/support/ticket', payload);
    } else {
      const response = await fetch('/api/support/ticket', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(payload)
      });
      if (!response.ok) {
        let detail = `Failed to submit (${response.status})`;
        try { const j = await response.json(); if (j && j.detail) detail = j.detail; } catch (_) {}
        throw new Error(detail);
      }
    }

    status.textContent = '✓ Ticket submitted! We\'ll get back to you soon.';
    status.style.color = '#22c55e';
    btn.textContent = 'OK';
    btn.disabled = false;
    btn.onclick = () => closeHelpModal();
    // Auto-close after 3s so the user isn't forced to click OK — they
    // still can if they want to dismiss sooner.
    setTimeout(function () {
      var m = document.getElementById('helpModal');
      if (m && m.classList.contains('open')) closeHelpModal();
    }, 3000);
  } catch (error) {
    console.error('Error submitting help ticket:', error);
    status.textContent = (error && error.message) || 'Failed to submit. Please try again.';
    status.style.color = '#ef4444';
    btn.disabled = false;
    btn.textContent = 'Submit';
  }
}

// ===== FEEDBACK MODAL =====
// Same backend as Help (POST /api/support/ticket) but with category
// hardcoded to "Feedback" so the existing admin Support tab + email
// routing + ticket lifecycle just work — no backend or DB changes.
function openFeedbackModal(event) {
  if (event) event.preventDefault();
  closeUserDropdown();
  document.getElementById('feedbackModal').classList.add('open');
  document.getElementById('feedbackSubject').value = '';
  document.getElementById('feedbackDescription').value = '';
  document.getElementById('feedbackStatus').textContent = '';
  document.getElementById('feedbackSubmitBtn').disabled = false;
  document.getElementById('feedbackSubmitBtn').textContent = 'Send Feedback';
}

function closeFeedbackModal() {
  document.getElementById('feedbackModal').classList.remove('open');
}

async function submitFeedback() {
  const subject = document.getElementById('feedbackSubject').value.trim();
  const description = document.getElementById('feedbackDescription').value.trim();
  const status = document.getElementById('feedbackStatus');
  const btn = document.getElementById('feedbackSubmitBtn');

  if (!subject || !description) {
    status.textContent = 'Please fill in both fields.';
    status.style.color = '#ef4444';
    return;
  }

  btn.disabled = true;
  btn.textContent = 'Sending...';
  status.textContent = '';

  const userInfo = window._currentUserInfo || {};

  try {
    const payload = {
      category: 'Feedback', subject, description,
      user_id: userInfo.id,
      user_email: userInfo.email,
      user_name: userInfo.name
    };
    if (typeof window.apiPostSafe === 'function') {
      await window.apiPostSafe('/api/support/ticket', payload);
    } else {
      const response = await fetch('/api/support/ticket', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(payload)
      });
      if (!response.ok) {
        let detail = `Failed to send (${response.status})`;
        try { const j = await response.json(); if (j && j.detail) detail = j.detail; } catch (_) {}
        throw new Error(detail);
      }
    }

    status.textContent = '✓ Thanks! Your feedback is in front of us.';
    status.style.color = '#22c55e';
    btn.textContent = 'OK';
    btn.disabled = false;
    btn.onclick = () => closeFeedbackModal();
    // Auto-close after 3s (parity with Help modal).
    setTimeout(function () {
      var m = document.getElementById('feedbackModal');
      if (m && m.classList.contains('open')) closeFeedbackModal();
    }, 3000);
  } catch (error) {
    console.error('Error submitting feedback:', error);
    status.textContent = (error && error.message) || 'Failed to send. Please try again.';
    status.style.color = '#ef4444';
    btn.disabled = false;
    btn.textContent = 'Send Feedback';
  }
}

// ===== RECOMMEND MODAL =====
// Starting points for the two "personal note" boxes. A blank box was tried and
// dropped: it asks someone to write an advert for a product they do not sell,
// and most sent nothing. These are deliberately plain and first-person — the
// job is to give them something to edit, not something to send unread. Each is
// about one thing the sender actually did, so it stays true if they keep it,
// and the box can be cleared entirely, which drops the quote from the email.
// "Recommend GigsFill" is in the dropdown for every user, not just venues —
// and what it recommends is always a venue, because that is the only signup
// affiliate credit follows. So an artist sending this would have opened the
// box on "We moved our bookings...", which is not something an artist can say.
// The note is picked from who is sending it.
var RECOMMEND_DEFAULT_NOTE_VENUE =
  "We moved our bookings to GigsFill last month. It will make the entire " +
  "booking process much easier for everyone involved.";

var RECOMMEND_DEFAULT_NOTE_ARTIST =
  "GigsFill is designed to eliminate all the back and forth when booking a " +
  "single gig. Check it out \u2014 I think you'll love how much time it will " +
  "save you.";

function recommendDefaultNote() {
  var info = window._currentUserInfo || {};
  var hasVenue = Array.isArray(info.venues) && info.venues.length > 0;
  // Which side you are ACTING as, not which you happen to own.
  //
  // Owning a venue is common for people who also gig — the founder's own
  // account does — and keying only on ownership put "We moved our bookings
  // to GigsFill" in front of an artist sitting on the artist calendar,
  // offering to say something on behalf of a band that no band can say.
  // The page you are on is the better signal: nobody opens the artist
  // calendar while thinking as a venue.
  if (/artist-book-gigs|artist-edit/.test(window.location.pathname || ''))
    return RECOMMEND_DEFAULT_NOTE_ARTIST;
  return hasVenue ? RECOMMEND_DEFAULT_NOTE_VENUE : RECOMMEND_DEFAULT_NOTE_ARTIST;
}

// Aimed at the artists, not at another venue: what changes for them.
// 2026-11-16, the owner's wording, as the first real venue invites the acts
// it already books: it opens like a note to the room rather than an
// announcement, says "auto-book" because booking themselves is the actual
// change, and names support — an act who stalls on signup otherwise asks
// the venue, which is the opposite of streamlining anything.
//
// 2026-11-24: there are two processes, so there are two notes. At a
// `venue_books` venue "auto-book the dates that work for you" is the one
// thing that does NOT happen — the acts fill in availability and the venue
// curates the calendar — so that text would announce the wrong product to
// the room on day one. The owner's wording for that case, verbatim.
var INVITE_DEFAULT_NOTE_ARTIST_BOOKS =
  "Hey everyone, we are moving our bookings over to GigsFill. It will make " +
  "it easier for you to see our open dates and auto-book the dates that " +
  "work for you, streamlining the entire booking process. If you have any " +
  "problems setting up your account, reach out to GigsFill support, they " +
  "can help you. Thanks!";

var INVITE_DEFAULT_NOTE_VENUE_BOOKS =
  "Hey everyone, we are moving our bookings over to GigsFill. It will make " +
  "it easier for you to see all of our dates and fill in your availability. " +
  "We will then curate the calendar and let you know what dates you are " +
  "playing, if any. If you have any problems setting up your account, " +
  "reach out to GigsFill support, they can help you. Thanks!";

// Both processes in one send. Every sentence about who books is false for
// half of it, so this one says nothing about the mechanism and keeps only
// what is true either way — and what the 11-16 wording was built around:
// what changes for the artist, and that support exists.
var INVITE_DEFAULT_NOTE_MIXED =
  "Hey everyone, we are moving our bookings over to GigsFill. It will make " +
  "it easier for you to see all of our open dates and get on the calendar. " +
  "If you have any problems setting up your account, reach out to GigsFill " +
  "support, they can help you. Thanks!";

// id -> true when that venue hand-books. Filled when the list loads.
var _invVenueBooks = {};
// The last note this dialog generated. A box still holding it is a box
// nobody has written in, and the only one safe to overwrite.
var _invGeneratedNote = '';

function inviteDefaultNote(handBooked) {
  var hands = 0, others = 0;
  for (var i = 0; i < handBooked.length; i++) {
    if (handBooked[i]) hands++; else others++;
  }
  if (hands && others) return INVITE_DEFAULT_NOTE_MIXED;
  if (hands) return INVITE_DEFAULT_NOTE_VENUE_BOOKS;
  return INVITE_DEFAULT_NOTE_ARTIST_BOOKS;
}

// The modes of the venues currently ticked, in list order.
function _invTickedModes() {
  return Array.prototype.map.call(
    document.querySelectorAll('#invVenuesList input.inv-venue-cb:checked'),
    function (cb) { return !!_invVenueBooks[parseInt(cb.value, 10) || 0]; });
}

function _invApplyDefaultNote() {
  var box = document.getElementById('invMessage');
  if (!box) return;
  var modes = _invTickedModes();
  // Nothing ticked is not an answer about process — leave the words alone.
  // Send already refuses an empty selection.
  if (!modes.length) return;
  var note = inviteDefaultNote(modes);
  var hint = document.getElementById('invNoteModeHint');
  if (hint) {
    var mixed = note === INVITE_DEFAULT_NOTE_MIXED;
    hint.style.display = mixed ? 'block' : 'none';
    hint.textContent = mixed
      ? ('Some of the venues you picked have artists book themselves and '
         + 'others have you curate the calendar, so this note leaves out '
         + 'who books. Invite from one kind at a time to get wording that '
         + 'says it.')
      : '';
  }
  // Only replace a box nobody has written in.
  var cur = box.value || '';
  if (cur === '' || cur === _invGeneratedNote) {
    box.value = note;
    _invGeneratedNote = note;
  }
}

function openRecommendModal(event) {
  if (event) event.preventDefault();
  closeUserDropdown();
  document.getElementById('recommendModal').classList.add('open');
  // This modal's markup is injected by this file, so it can miss the gate's
  // initial pass; re-apply so the affiliate block obeys the switch.
  if (window.affiliateGateApply) window.affiliateGateApply();
  document.getElementById('recName').value = '';
  document.getElementById('recEmail').value = '';
  document.getElementById('recMessage').value = recommendDefaultNote();
  document.getElementById('recStatus').textContent = '';
  document.getElementById('recSubmitBtn').disabled = false;
  document.getElementById('recSubmitBtn').textContent = 'Send Recommendation';
}

function closeRecommendModal() {
  document.getElementById('recommendModal').classList.remove('open');
}

async function submitRecommendation() {
  const recipientName = document.getElementById('recName').value.trim();
  const recipientEmail = document.getElementById('recEmail').value.trim();
  const message = document.getElementById('recMessage').value.trim();
  const status = document.getElementById('recStatus');
  const btn = document.getElementById('recSubmitBtn');

  if (!recipientEmail || !recipientEmail.includes('@')) {
    status.textContent = 'Please enter a valid email address.';
    status.style.color = '#ef4444';
    return;
  }

  btn.disabled = true;
  btn.textContent = 'Sending...';
  status.textContent = '';

  // FIX (May 2026): point at the affiliate-aware endpoint so the user gets
  // affiliate credit if their friend signs up. The legacy /api/recommend
  // (in backend/main.py) doesn't include the user's affiliate code in the
  // signup link, so referrals from this header button were going uncredited.
  // Field names: 'message' (legacy) → 'personal_note' (affiliate API).
  // user_id / user_name are not needed — the affiliate endpoint uses session auth.
  try {
    const response = await fetch('/api/affiliate/recommend', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({
        recipient_email: recipientEmail,
        recipient_name: recipientName,
        personal_note: message
      })
    });

    let data = null;
    try { data = await response.json(); } catch (_) { /* non-JSON response */ }

    if (!response.ok) {
      // HTTP error (e.g. 400 "No affiliate code assigned") — show server detail if any
      const detail = (data && data.detail) || 'Failed to send. Please try again.';
      status.textContent = detail;
      status.style.color = '#ef4444';
      btn.disabled = false;
      btn.textContent = 'Send Recommendation';
      return;
    }

    // Both of these mean "nothing was sent", and both were a one-line status
    // message the eye skips on the way back to the Send button — which is how
    // a batch of invitations quietly turns into a batch of nothing. They
    // interrupt now, and each says what it means for the sender rather than
    // only what happened. (2026-10-05)
    const halted = (title, body) => {
      status.textContent = '';
      btn.disabled = false;
      btn.textContent = 'Send Recommendation';
      if (window.showStyledModal) {
        window.showStyledModal(title,
          `<p style="margin:0;font-size:0.9rem;line-height:1.6;">${body}</p>`,
          [{ text: 'OK', style: 'primary' }]);
      } else {
        status.textContent = title;
        status.style.color = '#f59e0b';
      }
    };

    if (data && data.bounced) {
      halted('Address refused',
        'The receiving mail server refused that address, so the invitation could not be ' +
        'delivered. It is listed as <strong>Bounced</strong> on your Affiliate tab, and the ' +
        'address is not claimed \u2014 anyone can still recommend them at a working address.');
      return;
    }

    if (data && data.send_failed) {
      halted('Not sent',
        'The invitation could not be sent just now. <strong>Nothing was recorded</strong>, ' +
        'so this address is still free to try again in a moment.');
      return;
    }

    if (data && data.already_member) {
      halted('Already on GigsFill',
        'That email address already has a GigsFill account, so no invitation was sent. ' +
        'Referral credit is only earned on a new venue signup, so there is nothing to ' +
        'claim here either.');
      return;
    }

    if (data && data.already_claimed) {
      halted('Already recommended',
        'Someone else recommended that email address first, so it is attached to their ' +
        'affiliate account. <strong>No invitation was sent and no credit would be earned</strong>, ' +
        'so it is worth checking with them before following up.');
      return;
    }

    if (data && data.ok === false) {
      status.textContent = data.detail || 'Failed to send. Please try again.';
      status.style.color = '#ef4444';
      btn.disabled = false;
      btn.textContent = 'Send Recommendation';
      return;
    }

    status.textContent = '✓ Recommendation sent!';
    status.style.color = '#22c55e';
    btn.textContent = 'OK';
    btn.disabled = false;
    btn.onclick = () => closeRecommendModal();
    // Tell the Affiliate dashboard's "Sent Recommendations" table to
    // refresh if the user is currently viewing it. user-affiliate.js
    // listens for this event and re-fetches GET /api/affiliate/my-emails.
    try { window.dispatchEvent(new CustomEvent('affRecommendSent')); } catch (_) {}
  } catch (error) {
    console.error('Error sending recommendation:', error);
    status.textContent = 'Failed to send. Please try again.';
    status.style.color = '#ef4444';
    btn.disabled = false;
    btn.textContent = 'Send Recommendation';
  }
}


// ===== INVITE ARTISTS MODAL =====

function _parseInviteEmails() {
  const raw = (document.getElementById('invEmails')?.value || '').trim();
  if (!raw) return [];
  const list = raw.split(/[,;\s\n]+/).filter(e => {
    e = e.trim();
    return e && e.includes('@') && e.split('@')[1].includes('.');
  });
  // De-duplicate (case-insensitive)
  const seen = {};
  return list.filter(e => {
    const lc = e.toLowerCase();
    if (seen[lc]) return false;
    seen[lc] = true;
    return true;
  });
}

function _updateInviteEmailCount() {
  const emails = _parseInviteEmails();
  const el = document.getElementById('invEmailCount');
  if (el) {
    const n = emails.length;
    el.textContent = n === 0 ? '0 emails entered' : n === 1 ? '1 email entered' : n + ' emails entered';
    // Amber (not red) over 50 — part 10p removed the hard limit. The color
    // just hints "that's a lot, double-check" without implying a cap.
    el.style.color = n > 50 ? '#f59e0b' : '#6b7280';
  }
}

function _invToggleAllVenues(checked) {
  document.querySelectorAll('#invVenuesList input[type="checkbox"]').forEach(cb => { cb.checked = checked; });
  _updateInviteVenueCount();
}

function _updateInviteVenueCount() {
  const el = document.getElementById('invVenuesCount');
  if (!el) return;
  const total = document.querySelectorAll('#invVenuesList input[type="checkbox"]').length;
  const sel = document.querySelectorAll('#invVenuesList input[type="checkbox"]:checked').length;
  el.textContent = '(' + sel + ' of ' + total + ' selected)';
  // Every way the selection changes comes through here — a row's
  // onchange, Select all, Select none — so the note is re-derived in one
  // place rather than wired to three.
  _invApplyDefaultNote();
}

function openInviteArtistsModal(event) {
  if (event) event.preventDefault();
  closeUserDropdown();

  const list = document.getElementById('invVenuesList');
  list.innerHTML = '<div style="color:#6b7280;font-size:0.8rem;">Loading your venues&hellip;</div>';

  // Reset rest of the form
  document.getElementById('invEmails').value = '';
  // Left blank until the venue list lands, because the note depends on
  // which processes are ticked and a paragraph that rewrites itself a
  // moment later reads as a glitch. Every path out of that fetch fills
  // it: a blank box was tried and dropped — most sent nothing.
  document.getElementById('invMessage').value = '';
  _invVenueBooks = {};
  _invGeneratedNote = '';
  document.getElementById('invStatus').textContent = '';
  document.getElementById('invSubmitBtn').disabled = false;
  document.getElementById('invSubmitBtn').textContent = 'Send Invitations';
  document.getElementById('invSubmitBtn').onclick = submitArtistInvitations;
  _updateInviteEmailCount();
  document.getElementById('invEmails').oninput = _updateInviteEmailCount;

  document.getElementById('inviteArtistsModal').classList.add('open');

  // Fetch venues the current user controls — owner OR member via entity_users.
  fetch('/api/my/venues', { credentials: 'include' })
    .then(r => r.ok ? r.json() : Promise.reject(new Error('Could not load your venues')))
    .then(venues => {
      if (!Array.isArray(venues) || venues.length === 0) {
        list.innerHTML = '<div style="color:#f59e0b;font-size:0.8rem;">You don\'t control any venues yet, so there\'s no venue context to invite from. Create or join a venue first.</div>';
        document.getElementById('invSubmitBtn').disabled = true;
        return;
      }
      list.innerHTML = venues.map(v => {
        const vid = parseInt(v.id, 10) || 0;
        const name = escapeHtml(v.venue_name || v.name || 'Venue');
        const loc = (v.city || v.state) ? ' <span style="color:#6b7280;font-size:0.75rem;">' + escapeHtml([v.city, v.state].filter(Boolean).join(', ')) + '</span>' : '';
        // Which process this room runs, beside its name: it is why the
        // starting note below changes as venues are ticked, and without
        // it that rewrite looks arbitrary.
        const hand = !!v.venue_books;
        _invVenueBooks[vid] = hand;
        const mode = ' <span style="color:#6b7280;font-size:0.72rem;">\u00b7 ' +
          (hand ? 'you curate' : 'artists book') + '</span>';
        return '<label style="display:flex;align-items:center;gap:8px;cursor:pointer;padding:4px 0;font-size:0.85rem;color:#e5e7eb;font-weight:400;text-transform:none;letter-spacing:0;">' +
          '<input type="checkbox" class="inv-venue-cb" value="' + vid + '" checked onchange="_updateInviteVenueCount()" style="accent-color:#06b6d4;width:14px;height:14px;cursor:pointer;">' +
          '<span><strong style="color:#fff;">' + name + '</strong>' + loc + mode + '</span>' +
          '</label>';
      }).join('');
      _updateInviteVenueCount();
    })
    .catch(err => {
      list.innerHTML = '<div style="color:#ef4444;font-size:0.8rem;">' + escapeHtml(err.message || 'Could not load your venues.') + '</div>';
      // No modes, so no claim about who books — but not an empty box
      // either, which is the failure this default exists to prevent.
      const box = document.getElementById('invMessage');
      if (box && (box.value || '') === '') {
        box.value = INVITE_DEFAULT_NOTE_MIXED;
        _invGeneratedNote = INVITE_DEFAULT_NOTE_MIXED;
      }
    });
}

function closeInviteArtistsModal() {
  document.getElementById('inviteArtistsModal').classList.remove('open');
}

async function submitArtistInvitations() {
  const emails = _parseInviteEmails();
  const message = (document.getElementById('invMessage')?.value || '').trim();
  const status = document.getElementById('invStatus');
  const btn = document.getElementById('invSubmitBtn');
  const venueIds = Array.from(document.querySelectorAll('#invVenuesList input.inv-venue-cb:checked'))
    .map(cb => parseInt(cb.value, 10)).filter(n => n > 0);

  if (emails.length === 0) {
    status.textContent = 'Please enter at least one valid email address.';
    status.style.color = '#ef4444';
    return;
  }
  if (venueIds.length === 0) {
    status.textContent = 'Select at least one venue to invite from.';
    status.style.color = '#ef4444';
    return;
  }

  btn.disabled = true;
  btn.textContent = 'Sending ' + emails.length + ' invitation' + (emails.length > 1 ? 's' : '') + '...';
  status.textContent = '';

  try {
    const response = await fetch('/api/me/invite-artists', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({
        emails: emails.join(','),
        venue_ids: venueIds,
        message: message,
      })
    });

    if (!response.ok) {
      const err = await response.json().catch(() => ({}));
      throw new Error(err.detail || ('Failed to send (HTTP ' + response.status + ')'));
    }

    const result = await response.json();

    // Build a friendly summary
    const parts = [];
    if (result.sent_count > 0) parts.push('✓ ' + result.sent_count + ' invitation' + (result.sent_count === 1 ? '' : 's') + ' sent across ' + result.venues + ' venue' + (result.venues === 1 ? '' : 's'));
    if (result.bounced_count > 0) parts.push(result.bounced_count + ' bounced');
    if (result.skipped_already_pending_count > 0) parts.push(result.skipped_already_pending_count + ' skipped (already invited within 24h)');
    if (result.invalid_count > 0) parts.push(result.invalid_count + ' invalid email' + (result.invalid_count === 1 ? '' : 's'));
    status.innerHTML = parts.join('<br>');
    status.style.color = result.sent_count > 0 ? '#22c55e' : '#f59e0b';

    btn.textContent = 'Done';
    btn.disabled = false;
    btn.onclick = () => closeInviteArtistsModal();

    // Refresh any per-venue tracker if visible
    if (typeof loadInvitedArtists === 'function') {
      venueIds.forEach(vid => { try { loadInvitedArtists(vid); } catch(_) {} });
    }
  } catch (error) {
    console.error('Error inviting artists:', error);
    status.textContent = error.message || 'Failed to send invitations. Please try again.';
    status.style.color = '#ef4444';
    btn.disabled = false;
    btn.textContent = 'Send Invitations';
  }
}


// ─────────────────────────────────────────────────────────────────────────────
// Part 10p: Pending-artist-invite popup
// ─────────────────────────────────────────────────────────────────────────────
// On every authenticated page load, ask the backend whether the current user
// has an unconsumed artist-invitation token. If yes, show a modal listing the
// inviter's venues with pre-checked checkboxes for venues where the user isn't
// already preferred. Skipped or accepted → token row stamped `preferred_requested_at`
// so the popup never reappears for that token.
(function _pendingArtistInvitePopup() {
  // Don't fire on signup / login / static pages — those have their own banners.
  const skip = ['/app/index.html', '/app/signup-new.html', '/app/verify-email.html', '/app/legal.html'];
  if (skip.some(p => window.location.pathname.endsWith(p))) return;
  // Don't fire twice per page load (e.g. if the user-dropdown script gets included twice)
  if (window._pendingInviteHookFired) return;
  window._pendingInviteHookFired = true;

  function _showPopup(inv) {
    // Build the modal HTML
    const inviter = String(inv.inviter_name || 'A venue').replace(/</g,'&lt;');
    const venues = inv.venues || [];
    const eligible = venues.filter(v => !v.already_preferred && !['pending','denied','revoked','banned'].includes(v.preferred_status || ''));
    // If every venue is already preferred → friendly "nothing to do" + dismiss
    if (eligible.length === 0) {
      const msg = venues.length === 0
        ? 'Nothing to request.'
        : 'You\'re already a preferred artist (or have a pending request) at every venue ' + inviter + ' invited you for — no action needed.';
      _renderTokenPopup({
        title: '🎶 You\'re all set!',
        bodyHtml: '<p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#d1d5db;">' + msg + '</p>',
        primaryLabel: 'Got it',
        showSecondary: false,
        onPrimary: () => _dismissToken(inv.token).then(_closePopup),
      });
      return;
    }
    const rows = venues.map(v => {
      const vid = parseInt(v.venue_id, 10) || 0;
      const nameSafe = String(v.venue_name || 'Venue').replace(/</g,'&lt;');
      if (v.already_preferred) {
        return '<label style="display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:4px;background:rgba(34,197,94,0.06);font-size:0.85rem;color:#86efac;cursor:default;">' +
          '<span style="width:14px;text-align:center;">✓</span>' +
          '<span><strong>' + nameSafe + '</strong> <span style="color:#6b7280;font-size:0.75rem;">already preferred</span></span>' +
          '</label>';
      }
      if (['pending','denied','revoked'].includes(v.preferred_status || '')) {
        const stat = v.preferred_status === 'pending' ? 'request pending' : (v.preferred_status === 'denied' ? 'previously denied' : 'previously revoked');
        return '<label style="display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:4px;background:rgba(245,158,11,0.06);font-size:0.85rem;color:#fbbf24;cursor:default;">' +
          '<span style="width:14px;text-align:center;">!</span>' +
          '<span><strong>' + nameSafe + '</strong> <span style="color:#9ca3af;font-size:0.75rem;">' + stat + ' — skip</span></span>' +
          '</label>';
      }
      return '<label style="display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:4px;background:rgba(6,182,212,0.06);font-size:0.85rem;color:#e5e7eb;cursor:pointer;">' +
        '<input type="checkbox" class="_inv-pop-cb" value="' + vid + '" checked style="accent-color:#06b6d4;width:14px;height:14px;cursor:pointer;">' +
        '<span><strong>' + nameSafe + '</strong></span>' +
        '</label>';
    }).join('');
    _renderTokenPopup({
      title: '🎶 Request Preferred Status',
      bodyHtml:
        '<p style="margin:0 0 12px;font-size:14px;line-height:1.6;color:#d1d5db;">' +
        '<strong>' + inviter + '</strong> invited you to GigsFill. Want to request preferred-artist status at the venues below in one click?</p>' +
        '<div style="display:flex;flex-direction:column;gap:4px;max-height:240px;overflow-y:auto;margin-bottom:16px;">' + rows + '</div>' +
        '<p style="margin:0;font-size:11px;color:#6b7280;line-height:1.5;">Preferred artists can book gigs at a venue directly without venue approval. You can always request later from your profile.</p>',
      primaryLabel: 'Request Preferred Status',
      secondaryLabel: 'Maybe later',
      showSecondary: true,
      onPrimary: () => {
        const vids = Array.from(document.querySelectorAll('._inv-pop-cb:checked')).map(cb => parseInt(cb.value, 10)).filter(n => n > 0);
        if (vids.length === 0) { _dismissToken(inv.token).then(_closePopup); return; }
        const btn = document.getElementById('_invPopPrimary');
        if (btn) { btn.disabled = true; btn.textContent = 'Requesting…'; }
        fetch('/api/artist-invitations/' + encodeURIComponent(inv.token) + '/accept-preferred', {
          method: 'POST', credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ venue_ids: vids })
        })
          .then(r => r.ok ? r.json() : r.json().then(b => Promise.reject(new Error(b.detail || 'Request failed'))))
          .then(res => {
            const parts = [];
            if ((res.requested || []).length > 0) parts.push('✓ Requested at ' + res.requested.length + ' venue' + (res.requested.length === 1 ? '' : 's'));
            if ((res.skipped_already_preferred || []).length > 0) parts.push((res.skipped_already_preferred.length) + ' already preferred');
            const msg = parts.join(' · ') || 'Done';
            _renderTokenPopup({
              title: '🎉 Done!',
              bodyHtml: '<p style="margin:0;font-size:14px;color:#86efac;">' + msg + '</p><p style="margin:12px 0 0;font-size:13px;color:#9ca3af;line-height:1.5;">Each venue will get a notification and email about your request.</p>',
              primaryLabel: 'OK',
              showSecondary: false,
              onPrimary: _closePopup,
            });
          })
          .catch(err => {
            if (btn) { btn.disabled = false; btn.textContent = 'Request Preferred Status'; }
            const errEl = document.getElementById('_invPopErr');
            if (errEl) { errEl.textContent = err.message || 'Request failed'; errEl.style.display = 'block'; }
          });
      },
      onSecondary: () => _dismissToken(inv.token).then(_closePopup),
    });
  }

  function _renderTokenPopup({ title, bodyHtml, primaryLabel, secondaryLabel, showSecondary, onPrimary, onSecondary }) {
    _closePopup();
    const overlay = document.createElement('div');
    overlay.id = '_inviteTokenOverlay';
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.7);z-index:100000;display:flex;align-items:center;justify-content:center;padding:20px;';
    const card = document.createElement('div');
    card.style.cssText = 'background:#1a1a2e;border:1px solid rgba(124,107,255,0.3);border-radius:10px;padding:24px 28px;max-width:480px;width:100%;box-shadow:0 20px 60px rgba(0,0,0,0.5);';
    card.innerHTML =
      '<h2 style="margin:0 0 16px;font-size:1.1rem;font-weight:700;color:#fff;">' + title + '</h2>' +
      '<div>' + bodyHtml + '</div>' +
      '<div id="_invPopErr" style="display:none;background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.4);color:#fca5a5;font-size:0.8rem;padding:8px 12px;border-radius:4px;margin-top:12px;"></div>' +
      '<div style="display:flex;gap:10px;justify-content:flex-end;margin-top:20px;">' +
        (showSecondary ? '<button id="_invPopSecondary" style="background:transparent;border:1px solid rgba(255,255,255,0.2);color:#d1d5db;padding:8px 16px;border-radius:6px;cursor:pointer;font-size:0.85rem;">' + (secondaryLabel || 'Cancel') + '</button>' : '') +
        '<button id="_invPopPrimary" style="background:#06b6d4;border:none;color:#fff;padding:8px 18px;border-radius:6px;cursor:pointer;font-size:0.85rem;font-weight:600;">' + primaryLabel + '</button>' +
      '</div>';
    overlay.appendChild(card);
    document.body.appendChild(overlay);
    document.getElementById('_invPopPrimary').onclick = onPrimary;
    if (showSecondary) document.getElementById('_invPopSecondary').onclick = onSecondary;
  }
  function _closePopup() {
    const el = document.getElementById('_inviteTokenOverlay');
    if (el && el.parentNode) el.parentNode.removeChild(el);
  }
  function _dismissToken(token) {
    return fetch('/api/artist-invitations/' + encodeURIComponent(token) + '/dismiss', {
      method: 'POST', credentials: 'include'
    }).catch(() => {});
  }

  // Kick off the check. Wait for the user-dropdown's auth load so we know
  // who the user is. If /api/me returns 401 (not logged in) this no-ops.
  function _checkPending() {
    // Don't fire for venue users — invitations are artist-only and the popup
    // doesn't apply. Use /api/me/pending-artist-invite which returns
    // {pending: false} for users without a matching invite anyway, but we
    // can short-circuit on the role too.
    fetch('/api/me/pending-artist-invite', { credentials: 'include' })
      .then(r => r.ok ? r.json() : null)
      .then(d => {
        if (!d || !d.pending || !d.token) return;
        return fetch('/api/artist-invitations/by-token/' + encodeURIComponent(d.token), { credentials: 'include' })
          .then(r => r.ok ? r.json() : null)
          .then(inv => { if (inv) _showPopup(inv); });
      })
      .catch(() => {});
  }
  // Defer a tick so the rest of the dropdown init can finish first.
  if (document.readyState === 'complete') {
    setTimeout(_checkPending, 300);
  } else {
    window.addEventListener('load', () => setTimeout(_checkPending, 300));
  }
})();
