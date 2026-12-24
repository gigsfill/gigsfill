/**
 * Venue Stripe Payment Management
 * Handles: Save card via Stripe Elements, view/update/remove card, billing history
 */

let venueStripe = null;
let venueCardElement = null;

// Styled modal instead of alert()
function showPaymentModal(title, message, type) {
  type = type || 'info';
  const colors = {
    info: { border: 'rgba(99,91,255,0.4)', title: '#635bff' },
    success: { border: 'rgba(16,185,129,0.4)', title: '#10b981' },
    error: { border: 'rgba(239,68,68,0.4)', title: '#ef4444' },
    warning: { border: 'rgba(245,158,11,0.4)', title: '#f59e0b' }
  };
  var c = colors[type] || colors.info;
  var existing = document.getElementById('paymentModal');
  if (existing) existing.remove();
  var modal = document.createElement('div');
  modal.id = 'paymentModal';
  modal.innerHTML =
    '<div style="position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:10000;display:flex;align-items:center;justify-content:center;" onclick="if(event.target===this)event.stopPropagation()">' +
      '<div style="background:#1a1f2e;border:1px solid ' + c.border + ';border-radius:12px;padding:28px;max-width:420px;width:90%;text-align:center;box-shadow:0 20px 60px rgba(0,0,0,0.5);">' +
        '<h3 style="color:' + c.title + ';font-size:1rem;font-weight:700;margin:0 0 12px 0;">' + title + '</h3>' +
        '<p style="color:#9ca3af;font-size:0.85rem;line-height:1.6;margin:0 0 20px 0;">' + message + '</p>' +
        '<button onclick="this.closest(\'#paymentModal\').remove()" style="padding:10px 32px;background:' + c.title + ';color:white;border:none;border-radius:6px;font-size:0.85rem;font-weight:600;cursor:pointer;">OK</button>' +
      '</div>' +
    '</div>';
  document.body.appendChild(modal);
}

// Styled confirm modal
function showPaymentConfirm(title, message, onConfirm) {
  var existing = document.getElementById('paymentModal');
  if (existing) existing.remove();
  var modal = document.createElement('div');
  modal.id = 'paymentModal';
  modal.innerHTML =
    '<div style="position:fixed;inset:0;background:rgba(0,0,0,0.6);z-index:10000;display:flex;align-items:center;justify-content:center;">' +
      '<div style="background:#1a1f2e;border:1px solid rgba(239,68,68,0.4);border-radius:12px;padding:28px;max-width:420px;width:90%;text-align:center;box-shadow:0 20px 60px rgba(0,0,0,0.5);">' +
        '<h3 style="color:#ef4444;font-size:1rem;font-weight:700;margin:0 0 12px 0;">' + title + '</h3>' +
        '<p style="color:#9ca3af;font-size:0.85rem;line-height:1.6;margin:0 0 20px 0;">' + message + '</p>' +
        '<div style="display:flex;gap:10px;justify-content:center;">' +
          '<button onclick="this.closest(\'#paymentModal\').remove()" style="padding:10px 24px;background:transparent;color:#9ca3af;border:1px solid #333;border-radius:6px;font-size:0.85rem;cursor:pointer;">Cancel</button>' +
          '<button id="paymentConfirmBtn" style="padding:10px 24px;background:#ef4444;color:white;border:none;border-radius:6px;font-size:0.85rem;font-weight:600;cursor:pointer;">Confirm</button>' +
        '</div>' +
      '</div>' +
    '</div>';
  document.body.appendChild(modal);
  document.getElementById('paymentConfirmBtn').onclick = function() {
    modal.remove();
    onConfirm();
  };
}

// Initialize Stripe Elements
async function initVenueStripeCard() {
  // 2026-09-29: target the card pane, not the whole chooser. This function
  // writes error HTML into `cardSection`, and the chooser now also holds the
  // bank button and bank pane — blowing it away would take the working rail
  // down with the broken one.
  var cardSection = document.getElementById('venueCardPane')
                 || document.getElementById('venueAddCardSection');

  // Toggling the pane calls this again; don't stack a second Element on top
  // of a live iframe.
  var _mount = document.getElementById('venueCardElement');
  if (venueCardElement && _mount && _mount.children.length) return;
  if (_mount) _mount.innerHTML = '';
  try {
    var configRes = await fetch('/api/stripe/config', { credentials: 'include' });
    if (!configRes.ok) {
      cardSection.innerHTML = '<div style="text-align:center;padding:24px;background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.3);border-radius:8px;"><p style="color:#ef4444;font-size:0.85rem;margin:0;">Unable to connect to payment system. Please try again later.</p></div>';
      return;
    }
    var config = await configRes.json();
    if (!config.publishable_key) {
      cardSection.innerHTML = '<div style="text-align:center;padding:24px;background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.3);border-radius:8px;"><p style="color:#f59e0b;font-size:0.85rem;margin:0;">Stripe is not configured yet. Contact platform admin to add API keys in Admin → Payments.</p></div>';
      return;
    }
    // Wait for Stripe.js if still loading (async script)
    if (typeof Stripe === 'undefined') {
      for (let i = 0; i < 50; i++) {
        await new Promise(r => setTimeout(r, 100));
        if (typeof Stripe !== 'undefined') break;
      }
      if (typeof Stripe === 'undefined') {
        cardSection.innerHTML = '<div style="text-align:center;padding:24px;background:rgba(245,158,11,0.1);border:1px solid rgba(245,158,11,0.3);border-radius:8px;"><p style="color:#f59e0b;font-size:0.85rem;margin:0;">Stripe is still loading. Please try again in a moment.</p></div>';
        return;
      }
    }
    venueStripe = Stripe(config.publishable_key);
    var elements = venueStripe.elements();
    venueCardElement = elements.create('card', {
      style: {
        base: { color: '#ffffff', fontFamily: '"Inter", -apple-system, sans-serif', fontSize: '16px', '::placeholder': { color: '#6b7280' } },
        invalid: { color: '#ef4444' }
      }
    });
    var cardMount = document.getElementById('venueCardElement');
    if (cardMount) venueCardElement.mount('#venueCardElement');
  } catch (e) {
    console.error('Stripe init error:', e);
    cardSection.innerHTML = '<div style="text-align:center;padding:24px;background:rgba(239,68,68,0.1);border:1px solid rgba(239,68,68,0.3);border-radius:8px;"><p style="color:#ef4444;font-size:0.85rem;margin:0;">Failed to load Stripe. Check your internet connection and refresh.</p></div>';
  }
}

// Load saved card
async function loadVenueCard() {
  var params = new URLSearchParams(window.location.search);
  var venueId = params.get("venue_id");
  if (!venueId) return;
  
  // The fee rate, independent of card status.
  //
  // 2026-11-12: this read `platform_fee_percent` from /api/stripe/config,
  // which is `resolve_percents()[0]` -- the venue's SHARE of the fee, 100,
  // because artists are free. Every venue's Payments tab therefore read
  // "a GigsFill service fee of 100%". The RATE comes from the tier
  // schedule; /api/pricing computes it in one place (platform_fees.
  // headline_rates) so this panel, the homepage and the billing
  // preference below cannot quote three different prices. Same bug the
  // homepage had until 2026-11-11.
  try {
    var pricingRes = await fetch('/api/pricing?venue_id=' + encodeURIComponent(venueId),
                                 { credentials: 'include' });
    if (pricingRes.ok) {
      var pricing = await pricingRes.json();
      var feeEl = document.getElementById('venueFeePercent');
      if (feeEl && pricing.venue_rate_percent != null) {
        var rate = Number(pricing.venue_rate_percent);
        var txt = (rate % 1 === 0 ? rate : rate.toFixed(1)) + '%';
        var min = Number(pricing.venue_min_fee_dollars || 0);
        if (min > 0) {
          txt += ' ($' + (min % 1 === 0 ? min : min.toFixed(2)) + ' minimum)';
        }
        feeEl.textContent = txt;
      }
    }
  } catch(e) {}
  
  try {
    var res = await fetch('/api/stripe/venue/' + venueId + '/payment-method', { credentials: 'include' });
    if (!res.ok) { initVenueStripeCard(); return; }
    var data = await res.json();
    venueRenderSavedMethod(data);
  } catch (e) { console.error('Load payment method error:', e); venueRenderSavedMethod({}); }
}

// ── Payment method display (2026-09-29 rewrite) ─────────────────────
// Previously the saved method was replaced by the add-card form and the
// bank option lived under a divider inside it. Now the saved method always
// stays on screen, and the two rails are peer choices that expand.

// Renders whatever is on file. Handles both card and us_bank_account: the
// endpoint used to read pm.card.* unconditionally, so a venue who had just
// linked a bank saw the empty "add a payment method" form as though nothing
// had happened.
// What's currently on file, so picking that same method in the dropdown can
// show it back rather than an empty form the venue would fill in for nothing.
var venueSavedMethod = { type: null, label: '' };

function venueRenderSavedMethod(data) {
  var saved   = document.getElementById('venueCurrentCard');
  var chooser = document.getElementById('venueAddCardSection');
  var intro   = document.getElementById('venuePmIntro');
  if (!saved || !chooser) return;

  if (data && data.has_card) {
    var label   = document.getElementById('venuePmLabel');
    var brandEl = document.getElementById('venueCardBrand');
    var last4El = document.getElementById('venueCardLast4');
    var subline = document.getElementById('venuePmSubline');

    if (data.type === 'us_bank_account') {
      venueSavedMethod = {
        type: 'bank',
        label: (data.bank_name || 'Bank account') + ' ••••' + (data.last4 || '')
      };
      if (label)   label.textContent = 'Saved Bank Account';
      if (brandEl) brandEl.textContent = data.bank_name || 'BANK ACCOUNT';
      if (last4El) last4El.textContent = data.last4 || '';
      if (subline) {
        var acct = (data.account_type || '').trim();
        subline.textContent = acct
          ? acct.charAt(0).toUpperCase() + acct.slice(1) + ' account · debited the day after each gig'
          : 'Debited the day after each gig';
      }
    } else {
      venueSavedMethod = {
        type: 'card',
        label: (data.brand || 'Card').toUpperCase() + ' ••••' + (data.last4 || '')
      };
      if (label)   label.textContent = 'Saved Card';
      if (brandEl) brandEl.textContent = (data.brand || 'Card').toUpperCase();
      if (last4El) last4El.textContent = data.last4 || '';
      if (subline) {
        subline.textContent = (data.exp_month && data.exp_year)
          ? 'Expires ' + data.exp_month + '/' + data.exp_year
          : 'Charged the day after each gig';
      }
    }

    saved.style.display = 'block';
    chooser.style.display = 'none';
    venueCollapsePanes();
  } else {
    venueSavedMethod = { type: null, label: '' };
    saved.style.display = 'none';
    chooser.style.display = 'block';
    if (intro) intro.textContent = "Choose how you'd like to pay for gig bookings.";
    var cancelRow = document.getElementById('venueCancelChangeRow');
    if (cancelRow) cancelRow.style.display = 'none';
    venueCollapsePanes();
    venueCheckAchAvailable();
  }

  venueRenderAchPending();
}

// A bank still awaiting microdeposits isn't "saved" — it can't be charged.
// Surfaced separately so the venue doesn't assume they're finished.
async function venueRenderAchPending() {
  var box = document.getElementById('venueAchPending');
  if (!box) return;
  var params = new URLSearchParams(window.location.search);
  var venueId = params.get('venue_id');
  if (!venueId) { box.style.display = 'none'; return; }
  try {
    var r = await fetch('/api/stripe/venue/' + venueId + '/ach-pending-verification', { credentials: 'include' });
    if (!r.ok) { box.style.display = 'none'; return; }
    var d = await r.json();
    if (!d.pending) { box.style.display = 'none'; return; }
    var l4 = document.getElementById('venueAchPendingLast4');
    if (l4) l4.textContent = d.bank_last4 || '';
    var link = document.getElementById('venueAchVerifyLink');
    if (link) {
      if (d.verification_url) { link.href = d.verification_url; link.style.display = 'inline-block'; }
      else { link.style.display = 'none'; }
    }
    box.style.display = 'block';
  } catch (e) { box.style.display = 'none'; }
}

// The select states the current choice outright, so there's no active/
// inactive styling to maintain — which is what the two-button version was
// straining to express.
function venueCollapsePanes() {
  ['venueCardPane', 'venueBankPane',
   'venueCardPaneCurrent', 'venueBankPaneCurrent'].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.style.display = 'none';
  });
  ['venueCardPaneForm', 'venueBankPaneForm'].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.style.display = 'block';
  });
  var sel = document.getElementById('venuePmChoice');
  if (sel) sel.value = '';
}

window.venueCancelChange = function () {
  loadVenueCard();
};

window.venuePickMethod = function (which) {
  var cardPane = document.getElementById('venueCardPane');
  var bankPane = document.getElementById('venueBankPane');
  if (!cardPane || !bankPane) return;

  cardPane.style.display = (which === 'card') ? 'block' : 'none';
  bankPane.style.display = (which === 'bank') ? 'block' : 'none';
  if (!which) return;

  // Picking the method already on file is a no-op, so show what they have
  // and make them ask for the setup form explicitly — otherwise a venue
  // re-enters a card they already gave us and ends up with the same one.
  var isCurrent = (venueSavedMethod.type === which);
  venueShowPaneMode(which, isCurrent ? 'current' : 'form');
};

// mode: 'current' shows what's on file; 'form' shows the setup flow.
function venueShowPaneMode(which, mode) {
  var ids = (which === 'card')
    ? { cur: 'venueCardPaneCurrent', form: 'venueCardPaneForm', label: 'venueCardCurrentLabel' }
    : { cur: 'venueBankPaneCurrent', form: 'venueBankPaneForm', label: 'venueBankCurrentLabel' };

  var cur  = document.getElementById(ids.cur);
  var form = document.getElementById(ids.form);
  var lbl  = document.getElementById(ids.label);

  if (mode === 'current') {
    if (lbl)  lbl.textContent = venueSavedMethod.label || '';
    if (cur)  cur.style.display = 'block';
    if (form) form.style.display = 'none';
    return;
  }

  if (cur)  cur.style.display = 'none';
  if (form) form.style.display = 'block';
  // Mount the Stripe Element only once its container is visible — mounting
  // into a hidden node gives a zero-height iframe.
  if (which === 'card') initVenueStripeCard();
}

// "Use a different card / bank account" — drop the summary, show the form.
window.venueProceedChange = function (which) {
  venueShowPaneMode(which, 'form');
};

// Save card via SetupIntent
async function venueSaveCard() {
  var params = new URLSearchParams(window.location.search);
  var venueId = params.get("venue_id");
  if (!venueId || !venueStripe || !venueCardElement) {
    showPaymentModal('Setup Required', 'Stripe is still loading. Please wait a moment and try again.', 'warning');
    return;
  }
  var btn = document.getElementById('venueAddCardBtn');
  var errorEl = document.getElementById('venueCardError');
  var successEl = document.getElementById('venueCardSuccess');
  btn.disabled = true; btn.textContent = 'Saving...';
  errorEl.style.display = 'none'; successEl.style.display = 'none';
  try {
    var setupRes = await fetch('/api/stripe/venue/' + venueId + '/setup-intent', { method: 'POST', credentials: 'include' });
    if (!setupRes.ok) {
      var err = await setupRes.json().catch(function() { return {}; });
      throw new Error(err.detail || 'Failed to initialize card setup. Check that Stripe is configured in Admin → Payments.');
    }
    var setup = await setupRes.json();
    var result = await venueStripe.confirmCardSetup(setup.client_secret, { payment_method: { card: venueCardElement } });
    if (result.error) { errorEl.textContent = result.error.message; errorEl.style.display = 'block'; return; }
    var saveRes = await fetch('/api/stripe/venue/' + venueId + '/save-payment-method', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
      body: JSON.stringify({ payment_method_id: result.setupIntent.payment_method })
    });
    if (!saveRes.ok) throw new Error(await window.gfErrText?.(saveRes, 'Failed to save card on file') || 'Failed to save card on file');
    // The second sentence depends on who pays the artist — see
    // gfCardChargeSentence in venue-billing-mode.js. Falls back to the
    // full-service wording if that panel has not loaded.
    showPaymentModal('Card Saved', 'Your card has been securely saved. ' +
      (window.gfCardChargeSentence ? window.gfCardChargeSentence()
        : 'It will be charged the day after each gig is performed.'), 'success');
    setTimeout(function() { loadVenueCard(); }, 500);
  } catch (e) {
    showPaymentModal('Card Setup Failed', e.message || 'Failed to save card. Please try again.', 'error');
  } finally { btn.disabled = false; btn.textContent = 'Save Card'; }
}

// ── ACH / bank payments (2026-09-29) ────────────────────────────────
// Separate from the card flow on purpose. Folding both into a single
// Payment Element would mean rewriting a live, working card path; this is
// additive and can't break it.
//
// Stripe's bank flow is two steps: collectBankAccountForSetup() opens the
// bank-login modal and attaches the account, then confirmUsBankAccountSetup()
// records the mandate. The mandate is a Nacha requirement for debiting a US
// bank account, which is why the button text below states the authorization.

// Reveal the bank option only when the platform has ACH turned on. The
// setup-intent response tells us, so the frontend needs no separate view
// of the platform setting.
async function venueCheckAchAvailable() {
  var params = new URLSearchParams(window.location.search);
  var venueId = params.get("venue_id");
  if (!venueId) return;
  try {
    var res = await fetch('/api/stripe/venue/' + venueId + '/setup-intent', {
      method: 'POST', credentials: 'include'
    });
    if (!res.ok) return;
    var setup = await res.json();
    var opt = document.getElementById('venuePmChoiceBank');
    if (opt && setup.ach_enabled) opt.hidden = false;
  } catch (e) { /* bank option simply stays hidden */ }
}

async function venueSaveBankAccount() {
  var params = new URLSearchParams(window.location.search);
  var venueId = params.get("venue_id");
  var btn = document.getElementById('venueAddBankBtn');
  var errorEl = document.getElementById('venueBankError');
  if (errorEl) { errorEl.style.display = 'none'; errorEl.textContent = ''; }

  if (!venueId || !venueStripe) {
    showPaymentModal('Setup Required', 'Stripe is still loading. Please wait a moment and try again.', 'warning');
    return;
  }

  if (btn) { btn.disabled = true; btn.textContent = 'Connecting…'; }
  try {
    var setupRes = await fetch('/api/stripe/venue/' + venueId + '/setup-intent', {
      method: 'POST', credentials: 'include'
    });
    if (!setupRes.ok) {
      var err = await setupRes.json().catch(function () { return {}; });
      throw new Error(err.detail || 'Could not start bank setup.');
    }
    var setup = await setupRes.json();
    if (!setup.ach_enabled) throw new Error('Bank payments are not enabled on this platform.');

    // Stripe requires a billing name and email for us_bank_account. These
    // come from the setup-intent response — resolved server-side, because
    // `venues` has no email column and the contact address lives on the
    // owning user account.
    var billingName = (setup.billing_name || '').trim();
    var billingEmail = (setup.billing_email || '').trim();
    if (!billingName || !billingEmail) {
      throw new Error('We could not find a contact email for this venue. Add one to your user profile, then try again.');
    }

    var collected = await venueStripe.collectBankAccountForSetup({
      clientSecret: setup.client_secret,
      params: {
        payment_method_type: 'us_bank_account',
        payment_method_data: { billing_details: { name: billingName, email: billingEmail } }
      },
      expand: ['payment_method']
    });
    if (collected.error) throw new Error(collected.error.message);
    // The customer closed the bank window without finishing.
    if (!collected.setupIntent || !collected.setupIntent.payment_method) return;

    // Record the ACH mandate. Skipped if Stripe already has it.
    if (collected.setupIntent.status === 'requires_confirmation') {
      var confirmed = await venueStripe.confirmUsBankAccountSetup(setup.client_secret);
      if (confirmed.error) throw new Error(confirmed.error.message);
      collected.setupIntent = confirmed.setupIntent || collected.setupIntent;
    }

    // Microdeposit fallback: banks Financial Connections can't verify
    // instantly leave the SetupIntent in `requires_action`. A payment
    // method exists but CANNOT be charged until the venue confirms two
    // small deposits in 1-2 business days. Saving it as the active method
    // here would make the venue look ready to book while every charge
    // failed, so park it instead and let the webhook promote it.
    var na = collected.setupIntent.next_action || {};
    if (collected.setupIntent.status === 'requires_action' &&
        na.type === 'verify_with_microdeposits') {
      var pending = await fetch('/api/stripe/venue/' + venueId + '/ach-pending-verification', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
        body: JSON.stringify({ setup_intent_id: collected.setupIntent.id })
      });
      var pdata = await pending.json().catch(function () { return {}; });
      var url = pdata.verification_url || (na.verify_with_microdeposits || {}).hosted_verification_url || '';
      showPaymentModal(
        'Check Your Bank in 1–2 Days',
        // Deliberately does not say how many deposits or what to enter.
        // Stripe uses either two amounts or a single $0.01 deposit carrying a
        // 6-character code, depending on the account (next_action's
        // microdeposit_type). Its hosted page states the right thing; asserting
        // it here risks telling the venue to look for the wrong item.
        'Your bank could not be verified instantly, so Stripe is sending a small ' +
        'test deposit to the account. It arrives in 1–2 business days.' +
        (url ? ' Finish setup here: <a href="' + url +
               '" target="_blank" rel="noopener" style="color:#06b6d4;">Verify bank account</a>' +
               ' — that page tells you exactly what to look for on your statement.'
             : ' Watch for an email from Stripe with a link to confirm it.') +
        ' Until you confirm, this account cannot be charged and your existing payment method stays active.',
        'warning'
      );
      setTimeout(function () { loadVenueCard(); }, 500);
      return;
    }

    var pmId = collected.setupIntent.payment_method;
    if (pmId && typeof pmId === 'object') pmId = pmId.id;

    var saveRes = await fetch('/api/stripe/venue/' + venueId + '/save-payment-method', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
      body: JSON.stringify({ payment_method_id: pmId })
    });
    if (!saveRes.ok) {
      var serr = await saveRes.json().catch(function () { return {}; });
      throw new Error(serr.detail || 'Failed to save bank account on file.');
    }

    showPaymentModal(
      'Bank Account Saved',
      'Your bank account is saved and will be debited the day after each gig. ' +
      'Bank payments take a few business days to clear, and the artist is paid ' +
      'once they do — so please keep the account funded.',
      'success'
    );
    setTimeout(function () { loadVenueCard(); }, 500);
  } catch (e) {
    if (errorEl) {
      errorEl.textContent = e.message || 'Could not save bank account.';
      errorEl.style.display = 'block';
    } else {
      showPaymentModal('Bank Setup Failed', e.message || 'Please try again.', 'error');
    }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Connect Bank Account'; }
  }
}

function venueUpdateCard() {
  document.getElementById('venueCurrentCard').style.display = 'none';
  document.getElementById('venueAddCardSection').style.display = 'block';
  var intro = document.getElementById('venuePmIntro');
  if (intro) intro.textContent = 'Choose a different payment method. Your current one stays active until you save the new one.';
  var cancelRow = document.getElementById('venueCancelChangeRow');
  if (cancelRow) cancelRow.style.display = 'block';
  var succ = document.getElementById('venueCardSuccess');
  var err  = document.getElementById('venueCardError');
  if (succ) succ.style.display = 'none';
  if (err)  err.style.display = 'none';
  var el = document.getElementById('venueCardElement');
  if (el) el.innerHTML = '';
  venueCardElement = null;
  venueCollapsePanes();
  // Switching method is exactly when a venue would pick bank over card, so
  // the bank option has to be offered here too, not only on first setup.
  venueCheckAchAvailable();
}


function venueRemoveCard() {
  showPaymentConfirm('Remove Card?', "You won't be able to book gigs until you add a new card.", function() {
    var params = new URLSearchParams(window.location.search);
    var venueId = params.get("venue_id");
    if (!venueId) return;
    fetch('/api/stripe/venue/' + venueId + '/payment-method', { method: 'DELETE', credentials: 'include' }).then(function() { loadVenueCard(); });
  });
}

function checkVenuePaymentMethod() {
  // A demo venue has no card and never will — it exists to be shown to a
  // real business, and it cannot charge anyone. Blocking gig creation on it
  // blocks the single thing the demo is for. `_venuePaymentStatus` is set by
  // venue-payment-guard.js from /api/stripe/venue/{id}/payment-status on
  // every page load. 2026-10-14.
  // 2026-11-15: and a FREE TRIAL, for the same reason one step removed —
  // it owes nothing, so a card cannot be the price of posting a gig. The
  // server answers that with `card_required`, which covers is_test too.
  if (window._venuePaymentStatus &&
      (window._venuePaymentStatus.is_test ||
       window._venuePaymentStatus.card_required === false)) return true;

  var cardDisplay = document.getElementById('venueCurrentCard');
  if (cardDisplay && cardDisplay.style.display !== 'none') {
    return true;
  }
  showPaymentModal('Payment Method Required',
    'Please add a payment card in the <strong>Payments</strong> tab before creating gigs. ' +
    (window.gfCardChargeSentence ? window.gfCardChargeSentence()
      : 'Your card will be charged the day after each gig is performed.'),
    'warning');
  return false;
}
window.checkVenuePaymentMethod = checkVenuePaymentMethod;

async function loadVenueBillingHistory() {
  var params = new URLSearchParams(window.location.search);
  var venueId = params.get("venue_id");
  if (!venueId) return;
  try {
    var res = await fetch('/api/stripe/venue/' + venueId + '/transactions', { credentials: 'include' });
    if (!res.ok) return;
    var txns = await res.json();
    var container = document.getElementById('venueBillingHistory');
    if (!txns || txns.length === 0) { container.innerHTML = '<p style="color:var(--text-muted);font-size:0.875rem;">No billing history yet</p>'; return; }

    // Store data for sorting/pagination/export
    var nowMs = Date.now();
    // Note: pre-gig cancellations DELETE the transaction entirely (in
    // cleanup_gig_records) so they never reach this list. Rows here with
    // status='payment_cancelled' are post-gig payment cancellations.
    window._venueBillingData = txns.map(function(t) {
      // FIX (May 2026): backend computes effective_status for venue_charge parent rows.
      // Parent status='charged' even after children are paid out — effective_status
      // promotes to 'paid' when all children have been paid.
      var rawStatus = t.effective_status || t.status;
      // Venue-perspective status:
      //   - Upcoming  : booking confirmed, gig hasn't started yet
      //   - Processing: gig started, artist payout pending (venue's been charged)
      //   - Paid ✓    : artist payout completed
      var statusMap = { paid:'Paid ✓', charged:'Processing', test:'Test', scheduled:'Scheduled', pending:'Upcoming', charge_retry:'Retrying', payment_failed:'Failed', pending_transfer:'Processing', transfer_failed:'Processing', payment_cancelled:'Cancelled', free_trial:'🎟 Free Trial' };
      var colorMap = { paid:'#10b981', charged:'#f59e0b', test:'#60a5fa', scheduled:'#8b5cf6', pending:'#8b5cf6', charge_retry:'#f97316', payment_failed:'#ef4444', pending_transfer:'#f59e0b', transfer_failed:'#f59e0b', payment_cancelled:'#f97316', free_trial:'#f59e0b' };
      // Format time from "HH:MM" 24h or similar to 12h display.
      // Jul 2026: also format end_time when available and show the full
      // range ("8:00 PM - 11:00 PM") to match how gig times render
      // elsewhere on the site.
      function _fmt12(raw) {
        if (!raw || raw.indexOf(':') < 0) return raw || '';
        var p = raw.split(':');
        var h = parseInt(p[0], 10);
        var m = p[1] || '00';
        var ampm = h >= 12 ? 'PM' : 'AM';
        h = h % 12 || 12;
        return h + ':' + m + ' ' + ampm;
      }
      var rawTime = t.gig_time || t.start_time || '';
      var rawEnd  = t.gig_end_time || t.end_time || '';
      var displayTime = _fmt12(rawTime);
      if (rawEnd) displayTime = displayTime + ' - ' + _fmt12(rawEnd);
      var isCx = t.status === 'payment_cancelled';
      var isFreeTrial = t.status === 'free_trial';
      var gigFeeCents = t.amount_cents || 0;
      // For cancelled: platform fee = commission_cents (set at booking time).
      // If commission_cents is 0 (legacy row), fall back to venue_charge_cents - amount_cents,
      // or estimate from amount at 50% default fee split.
      var _rawCommission = t.commission_cents || 0;
      var _rawVcFee = (t.venue_charge_cents || 0) - (t.amount_cents || 0);
      var platformFeeCents = isCx
        ? (_rawCommission || _rawVcFee || Math.round((gigFeeCents || 0) * 0.50))
        : (isFreeTrial ? 0 : _rawVcFee);
      // For cancelled: total = platform fee owed. Venue doesn't pay gig fee to artist.
      // For free trial: venue_charge_cents=0 (no GigsFill charge), but the row
      // should show the gig pay amount so the Payments tab "looks normal" with
      // a 🎟 Free Trial badge in the status column instead of 'Paid'.
      var totalPaidCents = isCx
        ? platformFeeCents
        : (isFreeTrial ? gigFeeCents : (t.venue_charge_cents || 0));
      // FIX (May 2026): override status label for non-terminal txns whose gig
      // hasn't started yet. Without this, an "8pm tonight" gig that was charged
      // earlier in the day shows "Paid ✓" — misleading because the gig hasn't
      // even happened yet. Show "Upcoming" until the gig start time has passed.
      // Lifecycle:
      //   Future (dtSort > nowMs): "Upcoming" purple, regardless of status
      //   Past + non-terminal status: "Processing" orange (gig started, awaiting payout)
      //   Terminal: use status map (Paid ✓ green, Cancelled orange, etc.)
      // free_trial is terminal — no money will ever move for this row, so the
      // "Upcoming/Processing" override doesn't apply. Always show 🎟 Free Trial.
      var TERMINAL = { paid:1, payment_cancelled:1, payment_failed:1, transfer_failed:1, free_trial:1 };
      var dtSort = t.gig_date ? new Date(t.gig_date + 'T' + (t.gig_time || t.start_time || '00:00') + ':00').getTime() : 0;
      var displayStatus = statusMap[rawStatus] || 'Pending';
      var displayColor  = colorMap[rawStatus] || '#f59e0b';
      if (!TERMINAL[rawStatus]) {
        if (dtSort > nowMs) {
          displayStatus = 'Upcoming';
          displayColor  = '#8b5cf6';  // purple
        } else {
          // Gig has started/finished but no terminal status yet → Processing
          displayStatus = 'Processing';
          displayColor  = '#f59e0b';  // orange
        }
      }

      return {
        artist_name: t.artist_name || 'Artist',
        artist_id: t.resolved_artist_id || t.artist_id || '',
        gig_date: t.gig_date || '',
        gig_date_sort: dtSort,
        gig_time: displayTime,
        gig_fee: gigFeeCents / 100,
        platform_fee: platformFeeCents / 100,
        total_paid: totalPaidCents / 100,
        amount: totalPaidCents / 100,
        status: displayStatus,
        statusColor: displayColor,
        rawStatus: rawStatus,
        txn_id: t.id,
        cancel_reason: t.cancel_reason || '',
        // Cancelled artist_payout rows (per-slot cancel) carry their
        // slot id so the Reinstate click routes through the
        // per-slot endpoint. NULL for parent venue_charge rows.
        cancelled_slot_id: t.cancelled_slot_id != null ? Number(t.cancelled_slot_id) : null,
        // Per-slot breakdown — populated for ANY slot that's a door
        // deal so the venue Payments row can render
        // "Slot 2 (Fridays Past): $10 guarantee + 50% door · $15 receipts"
        // sub-lines under Gig Fee. Flat-pay slots render nothing.
        slot_details: Array.isArray(t.slot_details) ? t.slot_details : [],
        // What this night recovered toward the venue's own public
        // performance licenses. Summed server-side off the artist_payout
        // children (see `_enrich_venue_txns_with_pro_deduction`) rather
        // than off `slot_details`, which is empty on a legacy gig with no
        // slot rows.
        pro_deduction: (parseInt(t.pro_deduction_cents, 10) || 0) / 100
      };
    });
    window._venueBillSort = { col: 'gig_date_sort', dir: -1 };  // all = descending (most recent first)
    window._venueBillFilter = 'all';
    window._venueBillPage = 1;
    // Set dropdown to "pending"
    var sel = document.getElementById('venueBillShowFilter');
    if (sel) sel.value = 'all';
    renderVenueBillingTable();
  } catch (e) { console.error('Load history error:', e); }
}

function renderVenueBillingTable() {
  var container = document.getElementById('venueBillingHistory');
  var data = (window._venueBillingData || []).slice();
  var sort = window._venueBillSort || { col: 'gig_date_sort', dir: 1 };
  var page = window._venueBillPage || 1;
  var perPage = 10;

  // Apply pending/completed/all filter
  var now = Date.now();
  var filterMode = window._venueBillFilter || 'all';
  data = data.filter(function(t) {
    if (filterMode === 'all') return true;
    var isPast = t.gig_date_sort < now;
    return filterMode === 'completed' ? isPast : !isPast;
  });

  // Sort
  data.sort(function(a, b) {
    var av = a[sort.col], bv = b[sort.col];
    if (typeof av === 'string') av = av.toLowerCase();
    if (typeof bv === 'string') bv = bv.toLowerCase();
    if (av < bv) return -1 * sort.dir;
    if (av > bv) return 1 * sort.dir;
    return 0;
  });

  var totalPages = Math.max(1, Math.ceil(data.length / perPage));
  if (page > totalPages) page = totalPages;
  window._venueBillPage = page;
  var start = (page - 1) * perPage;
  var pageData = data.slice(start, start + perPage);

  var arrow = function(col) {
    if (sort.col !== col) return ' <span style="opacity:0.3;font-size:0.65rem;">⇅</span>';
    return sort.dir === 1 ? ' <span style="font-size:0.65rem;">▲</span>' : ' <span style="font-size:0.65rem;">▼</span>';
  };

  var hdrStyle = 'cursor:pointer;user-select:none;padding:8px 10px;font-size:0.75rem;font-weight:700;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.05em;border-bottom:1px solid rgba(255,255,255,0.08);white-space:nowrap;';
  // min-width 720px ensures the 7-column table stays readable — the
  // wrapper (#venueBillingHistory) has overflow-x:auto so on a 375px
  // portrait phone the table scrolls sideways instead of squishing
  // every cell to ~40px and wrapping "Platform Fee" over 3 lines.
  var html = '<table style="width:100%;min-width:720px;border-collapse:collapse;table-layout:fixed;">';
  // Order: Date | Time | Artist | Gig Fee | Platform Fee | Total Paid | Status.
  // Date column tightened to 11% (fits "Dec 24, 2026"), Time widened
  // to 15% for "8:00 PM - 11:00 PM" ranges; Artist absorbs the surplus.
  html += '<colgroup><col style="width:11%"><col style="width:15%"><col style="width:22%"><col style="width:12%"><col style="width:14%"><col style="width:14%"><col style="width:12%"></colgroup>';
  html += '<thead><tr>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="venueBillSortBy(\'gig_date_sort\')">Date' + arrow('gig_date_sort') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;">Time</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="venueBillSortBy(\'artist_name\')">Artist' + arrow('artist_name') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="venueBillSortBy(\'gig_fee\')">Gig Fee' + arrow('gig_fee') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="venueBillSortBy(\'platform_fee\')">Platform Fee' + arrow('platform_fee') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="venueBillSortBy(\'total_paid\')">Total Paid' + arrow('total_paid') + '</th>';
  html += '<th style="' + hdrStyle + 'text-align:left;" onclick="venueBillSortBy(\'status\')">Status' + arrow('status') + '</th>';
  html += '</tr></thead><tbody>';

  pageData.forEach(function(t) {
    // Multi-slot gigs render the artist column as a comma-separated list of names.
    // We can't link each name individually (only one artist_id is returned), so
    // multi-artist cells render as plain text. Single-artist cells stay clickable.
    // Audit fix (May 2026 part 8): escape artist_name in the venue billing table.
    var _vsp_esc = function(s){return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});};
    var isMulti = (t.artist_name || '').indexOf(',') !== -1;
    var link = (t.artist_id && !isMulti)
      ? '<a href="/app/artist-profile.html?artist_id=' + (parseInt(t.artist_id, 10) || 0) + '" style="color:var(--text-white);text-decoration:none;border-bottom:1px dashed rgba(255,255,255,0.3);" onmouseover="this.style.color=\'#a78bfa\'" onmouseout="this.style.color=\'var(--text-white)\'">' + _vsp_esc(t.artist_name) + '</a>'
      : _vsp_esc(t.artist_name);
    var isCancelled = t.rawStatus === 'payment_cancelled';
    // Jul 2026: per-status hover explanation — venue sees what "Processing"
    // vs "Paid ✓" actually means in the payment lifecycle without having
    // to ask support. Returns a plain string for `title=` (browser-native
    // tooltip, no CSS/layout risk).
    function _statusExplain(rawStatus, displayStatus) {
      var explanations = {
        // Terminal states
        paid:             'Paid ✓ — your card was successfully charged and the artist has been paid from those funds. Nothing more to do on this gig.',
        payment_cancelled:'Cancelled — the payment for this gig was cancelled. If the artist still needs to be paid, click "Pay Artist?" to reinstate it.',
        payment_failed:   'Failed — after 3 charge attempts we still could not collect payment. Your venue account is now suspended. Update your card in Payments → Payment Method to reactivate.',
        transfer_failed:  'Transfer Failed — we successfully charged your card but could not transfer funds to the artist. Support will resolve this manually; the artist has been notified.',
        free_trial:       '🎟 Free Trial — this gig used a free-trial credit. No money was charged to your card.',
        // Non-terminal
        scheduled:        'Scheduled — the gig is confirmed and booked. Your card will be charged the day after the gig at 5:00 PM local time.',
        pending:          'Upcoming — the gig is confirmed and booked. Your card will be charged the day after the gig at 5:00 PM local time.',
        charged:          'Processing — the gig has started or completed. Your card was charged and we are now processing the artist payout. This typically completes within 1 business day.',
        pending_transfer: 'Processing — your card was charged; the artist transfer is queued. Should complete within a few hours.',
        charge_retry:     'Retrying — your card was declined on the first attempt. We will automatically retry over the next 48 hours. Please update your payment card in Payments → Payment Method if the card is expired or changed.',
      };
      // Fall back on displayStatus when the raw status isn't in the map.
      return explanations[rawStatus] ||
        (displayStatus === 'Upcoming'
          ? 'Upcoming — the gig is confirmed and booked. Your card will be charged the day after the gig at 5:00 PM local time.'
          : displayStatus === 'Processing'
            ? 'Processing — the gig has started or completed. Your card was charged and we are now processing the artist payout. This typically completes within 1 business day.'
            : 'Status: ' + displayStatus);
    }
    var _statusTip = _vsp_esc(_statusExplain(t.rawStatus, t.status));
    var statusCell = '<span title="' + _statusTip + '" style="color:' + t.statusColor + ';cursor:help;">' + t.status + '</span>';
    if (isCancelled) {
      // Cancelled artist_payout child → per-slot reinstate (passes
      // slot_id to the new endpoint). Cancelled venue_charge parent
      // → legacy whole-gig reinstate (no slot_id). The dispatcher
      // is showReinstatePaymentModal(txnId, slotId).
      var _slotArg = t.cancelled_slot_id != null ? ', ' + parseInt(t.cancelled_slot_id, 10) : '';
      statusCell = '<span title="' + _statusTip + '" style="color:#f97316;cursor:help;">Cancelled</span> '
        + '<a href="javascript:void(0)" onclick="showReinstatePaymentModal(' + t.txn_id + _slotArg + ')" '
        + 'style="color:#a78bfa;font-size:0.7rem;text-decoration:none;border-bottom:1px dashed rgba(167,139,250,0.5);cursor:pointer;white-space:nowrap;">Pay Artist?</a>';
    }
    // Door-deal breakdown — moved to a hover tooltip on the Gig Fee
    // amount. Always render the tooltip when there's at least one
    // door slot on the gig, but include EVERY booked slot (flat too)
    // so the venue sees the full picture and doesn't worry "where's
    // Slot 1?" The flat slots are tagged "flat" in the breakdown
    // column for clarity.
    var feeAmt = '$' + t.gig_fee.toFixed(2);
    var feeStyled = isCancelled
      ? '<span style="color:#9ca3af;text-decoration:line-through;font-size:0.8rem;">' + feeAmt + '</span>'
      : feeAmt;
    // Hover tooltip — render for EVERY row regardless of deal type.
    // Flat slots render their pay with a muted "flat" tag; door
    // slots render the guarantee + door-share breakdown. For legacy
    // rows that pre-date the gig_slots table (slot_details empty),
    // synthesize one slot from the row's existing data so the hover
    // still appears with the artist's name + listed pay.
    var hoverHtml = '';
    if (window.buildPaySlotTooltip) {
      var slotsForHover = (Array.isArray(t.slot_details) && t.slot_details.length)
        ? t.slot_details
        : [{
            slot_number: null,
            artist_name: t.artist_name || '',
            pay: t.gig_fee,
            deal_type: 'flat',
          }];
      hoverHtml = window.buildPaySlotTooltip(slotsForHover, '');
    }
    var gigFeeCell = hoverHtml
      ? '<span class="gf-pay-hover-host" style="position:relative;cursor:help;border-bottom:1px dashed rgba(255,255,255,0.25);">' + feeStyled + hoverHtml + '</span>'
      : feeStyled;
    // Jul 2026: hover tooltip on the Total Paid amount — shows the
    // venue what actually gets charged to their card and how it breaks
    // down. Terminal-state ("paid") wording is past-tense; non-terminal
    // wording is future-tense.
    var _amtTerminal = { paid:1, payment_cancelled:1, payment_failed:1, free_trial:1 }[t.rawStatus];
    var _amtTip;
    if (t.rawStatus === 'payment_cancelled') {
      _amtTip = 'Platform fee owed on the cancelled booking: $' + t.total_paid.toFixed(2) + '. The gig fee is not owed (artist did not perform). Click "Pay Artist?" to reinstate the payment.';
    } else if (t.rawStatus === 'free_trial') {
      _amtTip = '🎟 Free trial — nothing was charged to your card. Amount shown is what the gig would have cost.';
    } else if (t.rawStatus === 'payment_failed') {
      _amtTip = 'This is the amount we tried to charge your card ($' + t.gig_fee.toFixed(2) + ' gig fee + $' + t.platform_fee.toFixed(2) + ' platform fee). All 3 attempts failed. Update your card to retry.';
    } else if (_amtTerminal) {
      _amtTip = 'Your card was charged $' + t.total_paid.toFixed(2) + ' — $' + t.gig_fee.toFixed(2) + ' gig fee (paid to artist) + $' + t.platform_fee.toFixed(2) + ' platform fee (GigsFill).';
    } else {
      _amtTip = 'Your card will be charged $' + t.total_paid.toFixed(2) + ' the day after the gig — $' + t.gig_fee.toFixed(2) + ' gig fee (paid to artist) + $' + t.platform_fee.toFixed(2) + ' platform fee (GigsFill).';
    }
    /* Public performance licensing (2026-12-24, the owner: *"the Total
       Paid hover text shows gig fee of $199. + $20 platform fee. but it
       should also show the licensing fee held back if venue user is
       doing that"*).

       The gig fee in every sentence above is ALREADY net of the
       recovery, so the breakdown added up and still did not explain
       itself: a $200 night read as $199 with nothing naming the
       dollar. This states the gross, the share held back and what the
       act therefore receives -- the figure the venue set is the one
       they remember.

       Not on the cancelled row: the gig fee is not owed there at all
       (only the platform fee is), so a licensing clause would describe
       a deduction from money that is not moving.

       And the platform fee is NOT affected -- a $200 night stays a $200
       night to the fee (`basis_cents`), which is why this sentence can
       name the gross without the arithmetic ceasing to add up. */
    if (t.pro_deduction > 0 && t.rawStatus !== 'payment_cancelled') {
      _amtTip += ' The gig pays $' + (t.gig_fee + t.pro_deduction).toFixed(2)
        + '; $' + t.pro_deduction.toFixed(2)
        + ' of that is held back toward your public performance licenses'
        + ' (ASCAP, BMI and the like), so the artist receives $'
        + t.gig_fee.toFixed(2) + '. Your platform fee is charged on the'
        + ' full $' + (t.gig_fee + t.pro_deduction).toFixed(2) + '.';
    }
    var _amtTipEsc = _vsp_esc(_amtTip);
    var totalPaidCell = isCancelled
      ? '<span title="' + _amtTipEsc + '" style="font-weight:700;color:#f97316;cursor:help;border-bottom:1px dashed rgba(249,115,22,0.4);">$' + t.total_paid.toFixed(2) + '</span><div style="font-size:0.7rem;color:var(--text-muted);">platform fee</div>'
      : '<span title="' + _amtTipEsc + '" style="font-weight:700;cursor:help;border-bottom:1px dashed rgba(255,255,255,0.25);">$' + t.total_paid.toFixed(2) + '</span>';
    html += '<tr style="border-bottom:1px solid rgba(255,255,255,0.04);">';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-gray);">' + t.gig_date + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-gray);">' + (t.gig_time || '') + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-white);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + link + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-white);">' + gigFeeCell + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-muted);">$' + t.platform_fee.toFixed(2) + '</td>';
    html += '<td style="padding:10px;font-size:0.85rem;color:var(--text-white);">' + totalPaidCell + '</td>';
    html += '<td style="padding:10px;font-size:0.75rem;font-weight:600;">' + statusCell + '</td>';
    html += '</tr>';
  });
  html += '</tbody></table>';

  // Pagination
  if (totalPages > 1) {
    var btnStyle = 'background:rgba(255,255,255,0.05);border:1px solid var(--glass-border,rgba(255,255,255,0.1));color:var(--text);padding:4px 10px;border-radius:4px;font-size:0.75rem;cursor:pointer;';
    var disStyle = btnStyle + 'opacity:0.3;cursor:default;';
    html += '<div style="display:flex;justify-content:flex-end;align-items:center;gap:8px;margin-top:10px;font-size:0.75rem;color:var(--text-muted);">';
    html += '<span>Page ' + page + ' of ' + totalPages + '</span>';
    html += '<button onclick="venueBillGoPage(' + (page - 1) + ')" style="' + (page <= 1 ? disStyle : btnStyle) + '" ' + (page <= 1 ? 'disabled' : '') + '>◀ Prev</button>';
    html += '<button onclick="venueBillGoPage(' + (page + 1) + ')" style="' + (page >= totalPages ? disStyle : btnStyle) + '" ' + (page >= totalPages ? 'disabled' : '') + '>Next ▶</button>';
    html += '</div>';
  }
  container.innerHTML = html;
}

function venueBillSortBy(col) {
  var s = window._venueBillSort;
  if (s.col === col) { s.dir *= -1; } else { s.col = col; s.dir = col === 'gig_date_sort' ? -1 : 1; }
  window._venueBillPage = 1;
  renderVenueBillingTable();
}
function venueBillGoPage(p) { window._venueBillPage = p; renderVenueBillingTable(); }

window.setVenueBillShow = function(mode) {
  window._venueBillFilter = mode;
  window._venueBillPage = 1;
  // Pending = ascending (soonest first), completed = descending (most recent first)
  window._venueBillSort = { col: 'gig_date_sort', dir: (mode === 'completed' || mode === 'all') ? -1 : 1 };
  renderVenueBillingTable();
};

function exportVenueBilling(format) {
  var data = window._venueBillingData;
  if (!data || data.length === 0) return;
  if (format === 'excel') {
    // 2026-09-16 formatting pass:
    //   • Prepend "$" to every money column so Excel renders it as
    //     currency-looking text instead of a bare number.
    //   • Strip decorative glyphs from the status ("Paid ✓" → "Paid",
    //     "🎟 Free Trial" → "Free Trial") because Excel's default
    //     Windows-1252 CSV import turns UTF-8 characters like ✓ into
    //     mojibake ("Paid âœ""), which is what the user was seeing.
    //   • Emit a UTF-8 BOM at the very top so any status text we DO
    //     leave in (venue names with accents, etc.) still renders
    //     correctly if Excel does open the file as UTF-8.
    var _stripDecor = function(s) {
      return String(s == null ? '' : s)
        // Explicit list — the current status labels only use ✓ (U+2713),
        // and 🎟 (U+1F39F, a surrogate pair 🎟). A broader
        // "strip all non-ASCII" would eat accents in venue/artist
        // names elsewhere in the row, so we scope narrowly.
        .replace(/[✓✔✅]/g, '')
        .replace(/\uD83C[\uDF9F\uDFAB]/g, '')
        .replace(/\s+/g, ' ')
        .trim();
    };
    var BOM = '﻿';
    var csv = BOM + 'Date,Time,Artist,Gig Fee,Platform Fee,Total Paid,Status\n';
    data.forEach(function(t) {
      var isCx = t.rawStatus === 'payment_cancelled';
      var gigFee    = isCx ? 0                          : t.gig_fee;
      var totalPaid = isCx ? t.platform_fee              : t.total_paid;
      csv += t.gig_date + ',' +
             (t.gig_time || '') + ',' +
             '"' + t.artist_name.replace(/"/g,'""') + '",' +
             '$' + gigFee.toFixed(2)          + ',' +
             '$' + t.platform_fee.toFixed(2)  + ',' +
             '$' + totalPaid.toFixed(2)       + ',' +
             _stripDecor(t.status) + '\n';
    });
    var blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    var a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'billing_history.csv'; a.click();
  } else if (format === 'pdf') {
    // Audit fix (May 2026 part 8): escape every interpolated field in the
    // print-export popup. Previously artist_name + status went raw — XSS
    // via a malicious artist name.
    var _esc_pe = function(s){return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});};
    var w = window.open('', '_blank');
    w.document.write('<html><head><title>Billing History</title><style>' +
      '@page{size:landscape;margin:10mm 12mm;}' +
      'body{font-family:Arial,sans-serif;padding:10px 15px;}' +
      // 2026-09-16: darker + explicit vertical/horizontal grid so
      // every column separator is visible in print (some browsers/
      // drivers drop very light borders). border-collapse:collapse
      // + border on every th/td gives a clean lattice.
      'table{width:100%;border-collapse:collapse;margin-top:12px;border:1px solid #333;}' +
      'th,td{border:1px solid #666;padding:6px 8px;text-align:left;font-size:12px;white-space:nowrap;}' +
      'th{background:#f4f4f4;font-weight:bold;border-bottom:2px solid #333;}' +
      'tr:nth-child(even){background:#fafafa;}' +
      // 2026-09-16: thicker top border on the first row of a new date
      // group so runs of same-date rows read as belonging together
      // and the boundary between date groups is obvious.
      'tr.date-boundary td{border-top:2px solid #333;}' +
      '.right{text-align:right;}' +
      '.cancelled{color:#ef4444;}' +
      '</style></head><body>');
    w.document.write('<h2 style="margin-bottom:4px;">Billing History</h2><p style="margin-top:0;font-size:12px;color:#666;">Exported: ' + _esc_pe(new Date().toLocaleDateString()) + '</p>');
    w.document.write('<table><tr><th>Date</th><th>Time</th><th>Artist</th><th class="right">Gig Fee</th><th class="right">Platform Fee</th><th class="right">Total Paid</th><th>Status</th></tr>');
    // Track prev row's date so we can flag every row that starts a new
    // date group with a thicker top border (see .date-boundary in CSS
    // above). The very first data row also counts as a boundary so
    // there's a clean line between the header and the first date's
    // block of rows.
    var _prevDate = null;
    data.forEach(function(t) {
      var isCx = t.rawStatus === 'payment_cancelled';
      var gigFeeStr = isCx ? '<span class="cancelled">$0.00 ($' + t.gig_fee.toFixed(2) + ')</span>' : '$' + t.gig_fee.toFixed(2);
      var totalPaidStr = isCx ? '$' + t.platform_fee.toFixed(2) : '$' + t.total_paid.toFixed(2);
      // Strip the status decorations same as the CSV path — the print
      // sheet already colors Cancelled red, so a bare "Paid" / "Free
      // Trial" reads cleanly without checkmark / ticket glyphs.
      var _statusPlain = String(t.status || '').replace(/[✓✔✅]/g, '').replace(/\uD83C[\uDF9F\uDFAB]/g, '').replace(/\s+/g, ' ').trim();
      var statusStr = isCx ? '<span class="cancelled">Cancelled</span>' : _esc_pe(_statusPlain);
      var rowClass = (_prevDate !== t.gig_date) ? ' class="date-boundary"' : '';
      _prevDate = t.gig_date;
      w.document.write('<tr' + rowClass + '><td>' + _esc_pe(t.gig_date) + '</td><td>' + _esc_pe(t.gig_time || '') + '</td><td>' + _esc_pe(t.artist_name) + '</td><td class="right">' + gigFeeStr + '</td><td class="right">$' + t.platform_fee.toFixed(2) + '</td><td class="right">' + totalPaidStr + '</td><td>' + statusStr + '</td></tr>');
    });
    w.document.write('</table></body></html>');
    w.document.close();
    w.print();
  }
  // Close dropdown
  var dd = document.getElementById('venueBillExportDD');
  if (dd) dd.style.display = 'none';
}

async function loadVenuePaymentSettings() {
  await loadVenueCard();
  loadVenueBillingHistory();
  // Who Pays the Artist (venue-billing-mode.js). It loads itself on
  // DOMContentLoaded too; this is for the tab being opened later, and for
  // the refresh after a card is added — "self-pay" is disabled without one.
  if (window.loadVenueBillingMode) window.loadVenueBillingMode();
}

window.venueSaveCard = venueSaveCard;
window.venueUpdateCard = venueUpdateCard;
window.venueRemoveCard = venueRemoveCard;
window.showPaymentModal = showPaymentModal;
window.loadVenuePaymentSettings = loadVenuePaymentSettings;
window.loadVenueBillingHistory = loadVenueBillingHistory;
window.venueBillSortBy = venueBillSortBy;
window.venueBillGoPage = venueBillGoPage;
window.setVenueBillShow = window.setVenueBillShow; // already defined above
window.exportVenueBilling = exportVenueBilling;

// Auto-refresh when a settle event fires. Settle is the only flow
// that mutates already-loaded venue transactions (recompute moves
// amount_cents / venue_charge_cents / commission_cents on the parent
// + every child). Without this listener the Payments tab kept
// showing the pre-settle snapshot until the user manually refreshed.
window.addEventListener('gigsfill:payments-stale', function () {
  if (document.getElementById('venueBillingHistory')) {
    loadVenueBillingHistory();
  }
});

// Close export dropdown on outside click
document.addEventListener('click', function(e) {
  var dd = document.getElementById('venueBillExportDD');
  if (dd && dd.style.display === 'block' && !e.target.closest('[onclick*="venueBillExportDD"]') && !dd.contains(e.target)) {
    dd.style.display = 'none';
  }
});

// ============================================
// REINSTATE PAYMENT
// ============================================
// txnId is the cancelled transaction's id. slotId (optional, when
// the cancelled row is an artist_payout child of a multi-slot gig)
// routes through the new per-slot reinstate which is safe within
// the pre-5pm window: it refunds the cancellation fee and flips
// the child back to 'scheduled' so the normal payout pipeline
// handles it. Without slotId we hit the legacy whole-gig endpoint
// (used by older cancelled-parent rows).
function showReinstatePaymentModal(txnId, slotId) {
  var isSlot = slotId != null;
  var headline = isSlot ? 'Reinstate Slot Payment?' : 'Reinstate Payment?';
  var bodyText = isSlot
    ? "You cancelled this slot's payment earlier. Reinstating will refund the cancellation fee and put the artist back on the payout schedule."
    : 'You cancelled this payment earlier. Are you sure you want to pay the artist their gig fee now?';
  var footnote = isSlot
    ? 'The original payout will fire at the next 5 PM sweep along with the rest of the gig.'
    : 'The GigsFill platform fee was already collected when you cancelled, so it will not be charged again.';
  var actionLabel = isSlot ? 'Yes, Reinstate' : 'Yes, Pay Artist';

  var overlay = document.createElement('div');
  overlay.id = 'reinstatePayOverlay';
  overlay.style.cssText = 'position:fixed;inset:0;z-index:10001;background:rgba(0,0,0,0.75);display:flex;align-items:center;justify-content:center;';
  overlay.innerHTML = '<div style="background:var(--card-bg,#1a1a2e);border:1px solid rgba(139,92,246,0.3);border-radius:12px;max-width:460px;width:92%;padding:28px;box-shadow:0 20px 60px rgba(0,0,0,0.5);">'
    + '<h3 style="margin:0 0 12px 0;color:#a78bfa;font-size:1.05rem;">💰 ' + headline + '</h3>'
    + '<p style="color:var(--text-muted,#999);font-size:0.85rem;line-height:1.5;margin:0 0 8px 0;">' + bodyText + '</p>'
    + '<p style="color:var(--text-muted,#777);font-size:0.75rem;margin:0 0 18px 0;line-height:1.4;"><em>Note: ' + footnote + '</em></p>'
    + '<div style="display:flex;gap:10px;justify-content:flex-end;">'
    + '<button id="reinstateClose" class="btn ghost" style="background:transparent;border:1px solid rgba(255,255,255,0.15);color:var(--text-gray);padding:8px 18px;font-size:0.85rem;border-radius:6px;cursor:pointer;">Cancel</button>'
    + '<button id="reinstateConfirm" class="btn primary" style="padding:8px 18px;font-size:0.85rem;">' + actionLabel + '</button>'
    + '</div>'
    + '<div id="reinstateStatus" style="margin-top:10px;text-align:center;font-size:0.85rem;"></div>'
    + '</div>';
  document.body.appendChild(overlay);

  overlay.querySelector('#reinstateClose').onclick = function() { overlay.remove(); };
  overlay.addEventListener('click', function(e) { if (e.target === overlay) e.stopPropagation(); });

  overlay.querySelector('#reinstateConfirm').onclick = async function() {
    var btn = overlay.querySelector('#reinstateConfirm');
    var status = overlay.querySelector('#reinstateStatus');
    btn.disabled = true;
    btn.textContent = 'Processing...';

    try {
      var url, body;
      if (isSlot) {
        url = '/api/stripe/reinstate-slot-payment';
        body = JSON.stringify({ slot_id: slotId });
      } else {
        url = '/api/stripe/reinstate-gig-payment';
        body = JSON.stringify({ transaction_id: txnId });
      }
      var res = await fetch(url, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: body
      });

      if (!res.ok) {
        var err = await res.json().catch(function() { return {}; });
        throw new Error(err.detail || 'Reinstate failed');
      }

      var result = await res.json();
      status.style.color = '#22c55e';
      if (isSlot) {
        var refundMsg = result.fee_refunded_cents
          ? ' Refunded the $' + (result.fee_refunded_cents / 100).toFixed(2) + ' cancellation fee.' : '';
        status.textContent = '✓ Reinstated. ' + (result.artist_name || 'Artist')
          + ' is back on the payout schedule.' + refundMsg;
        if (result.refund_error) {
          status.style.color = '#f59e0b';
          status.innerHTML = (status.textContent || '') +
            '<br><strong>⚠️ Cancellation fee refund failed</strong> — admin will follow up.';
        }
      } else {
        status.textContent = '✓ Payment processed! Artist payout of $' + (result.artist_payout / 100).toFixed(2) + ' sent.';
      }
      btn.style.display = 'none';
      overlay.querySelector('#reinstateClose').textContent = 'Close';

      // Refresh billing table + activity + emit stale event so other
      // open Payments tabs in the same browser refetch.
      setTimeout(function() {
        loadVenueBillingHistory();
        if (window.activityCenterVenue) window.activityCenterVenue.loadNotifications();
        try {
          window.dispatchEvent(new CustomEvent('gigsfill:payments-stale', {
            detail: { reason: isSlot ? 'slot-reinstate' : 'gig-reinstate' }
          }));
        } catch (_) {}
      }, 1500);

    } catch(e) {
      btn.disabled = false;
      btn.textContent = actionLabel;
      status.style.color = '#ef4444';
      status.textContent = '✗ ' + e.message;
    }
  };
}
window.showReinstatePaymentModal = showReinstatePaymentModal;