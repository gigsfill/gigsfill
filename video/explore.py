#!/usr/bin/env python3
"""Stand up the demo instance and look around it in Chromium.

Not part of a build -- this is the thing you run while writing a flow,
to find out what the page actually calls its buttons. Screenshots land
in the directory given as the first argument.

    systemd-run --scope -q -p MemoryMax=1400M -p MemorySwapMax=0 \
      /opt/gigsfill/venv/bin/python video/explore.py /tmp/shots
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from video import demo_env                                    # noqa: E402


def main(outdir):
    out = pathlib.Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    with demo_env.running() as demo:
        with sync_playwright() as pw:
            b = pw.chromium.launch(args=["--no-sandbox"])
            pg = b.new_page(viewport={"width": 1600, "height": 950})
            errors = []
            pg.on("console", lambda m: errors.append(m.text)
                  if m.type == "error" else None)
            # Which request failed, not just that one did.
            pg.on("response", lambda r: errors.append(
                f"HTTP {r.status} {r.url}") if r.status >= 400 else None)

            pg.goto(demo.base_url + "/app/index.html", wait_until="networkidle")
            pg.screenshot(path=str(out / "01-home.png"))

            # Log in as the venue.
            pg.goto(demo.base_url + "/app/index.html#login")
            pg.wait_for_timeout(500)
            print("login controls:", pg.eval_on_selector_all(
                "input, button",
                "els => els.slice(0, 25).map(e => (e.id || e.name || '') + ':' "
                "+ e.tagName + ':' + (e.type || '') + ':' "
                "+ (e.textContent || '').trim().slice(0, 24))"))
            pg.screenshot(path=str(out / "02-login.png"))

            ok = pg.evaluate("""async ([email, pw]) => {
                const r = await fetch('/api/login', {
                  method: 'POST', credentials: 'include',
                  headers: {'Content-Type': 'application/json'},
                  body: JSON.stringify({email, password: pw}),
                });
                return [r.status, await r.text()];
            }""", [demo.venue["email"], demo.password])
            print("login:", ok)

            me = pg.evaluate("""async () => {
                const r = await fetch('/api/me', {credentials: 'include'});
                return await r.json();
            }""")
            print("me:", str(me)[:400])

            vid = (me.get("venues") or [{}])[0].get("id")
            pg.goto(f"{demo.base_url}/app/venue-create-gigs.html?venue_id={vid}",
                    wait_until="networkidle")
            pg.wait_for_timeout(2500)
            pg.screenshot(path=str(out / "03-venue-calendar.png"), full_page=False)

            print("month:", pg.inner_text("#monthLabel")
                  if pg.query_selector("#monthLabel") else "?")
            print("day cells:", pg.eval_on_selector_all(
                "[class*=day]",
                "els => els.slice(0,6).map(e => e.className)"))
            print("gig bubbles:", pg.eval_on_selector_all(
                "[class*=gig]",
                "els => els.slice(0,8).map(e => e.className + '|' "
                "+ e.textContent.trim().slice(0,40))"))
            # The night the Post a Gig video fills: click it and see what
            # the venue is actually given.
            print("overlays before click:", pg.eval_on_selector_all(
                ".gfm-modal-overlay, [class*=overlay], [class*=modal]",
                "els => els.filter(e => e.offsetParent).map(e => "
                "e.className + '|' + (e.id || '') + '|' + "
                "getComputedStyle(e).display + '|' + "
                "(e.textContent || '').trim().slice(0, 40))"))
            day = demo.empty_friday.split("-")[-1].lstrip("0")
            cell = pg.query_selector(
                f'xpath=//div[contains(@class,"day")][.//*[normalize-space(text())="{day}"]]')
            if cell:
                cell.click()
                pg.wait_for_timeout(1500)
                pg.screenshot(path=str(out / "04-create-gig.png"))
                print("open modals:", pg.eval_on_selector_all(
                    "div[id]",
                    "els => els.filter(e => e.offsetParent && "
                    "getComputedStyle(e).position === 'fixed').map(e => e.id)"))
                print("slot selects:", pg.eval_on_selector_all(
                    "select",
                    "els => els.map(e => (e.id||'?') + '|' + "
                    "(e.className||'') + '|' + (e.offsetParent ? 'vis':'hid') + "
                    "'|' + (e.closest('[class]') ? e.closest('[class]').className : '') + "
                    "'|' + Array.from(e.options).slice(0,3).map(o=>o.text.trim()).join(','))"))
                print("slot rows:", pg.eval_on_selector_all(
                    "[class*=slot]",
                    "els => els.slice(0,8).map(e => e.tagName + '.' + e.className + "
                    "'#' + (e.id||''))"))
                print("time/pay inputs:", pg.eval_on_selector_all(
                    "#gigModal input, .gfm-modal input, [id*=odal] input",
                    "els => els.filter(e=>e.offsetParent).map(e => (e.id||'?') + '|' + "
                    "(e.className||'') + '|' + e.type + '|' + (e.value||''))"))
                # Hold Gig and Recurring Gig: what do they open?
                for name, sel in (("hold", "text=Hold Gig"),
                                  ("recurring", "text=Recurring Gig")):
                    el = pg.query_selector(sel)
                    print(f"{name} button:", bool(el),
                          "| enabled:" , el.is_enabled() if el else None,
                          "| classes:", el.get_attribute("class") if el else None)
                    if el and el.is_enabled():
                        el.click()
                        pg.wait_for_timeout(1200)
                        pg.screenshot(path=str(out / f"06-{name}.png"))
                        print(f"  after {name}, visible fields:",
                              pg.eval_on_selector_all(
                                  "input, select, button",
                                  "els => els.filter(e => e.offsetParent).map(e => "
                                  "(e.id||'?') + ':' + e.tagName.toLowerCase() + ':' + "
                                  "(e.type||'') + ':' + (e.textContent||'').trim().slice(0,18))"
                              )[-14:])
                        el2 = pg.query_selector(sel)
                        if el2:
                            el2.click(); pg.wait_for_timeout(700)

                print("rows before:", pg.eval_on_selector_all(
                    ".slot-row", "e => e.length"))
                pg.click("#addSlotBtn")
                pg.wait_for_timeout(1200)
                print("rows after:", pg.eval_on_selector_all(
                    ".slot-row", "e => e.length"))
                print("row2 inputs:", pg.eval_on_selector_all(
                    ".slot-row:nth-of-type(2) input, .slot-row",
                    "els => els.map(e => e.tagName + '.' + e.className)"))
                pg.screenshot(path=str(out / "05-two-slots.png"))
                print("visible fields:", pg.eval_on_selector_all(
                    "input, select, textarea, button",
                    "els => els.filter(e => e.offsetParent).map(e => "
                    "(e.id || e.name || '?') + ':' + e.tagName.toLowerCase() + "
                    "':' + (e.type || '') + ':' + (e.textContent || '').trim().slice(0,22))"))
            else:
                print("no cell found for day", day)

            print("errors:")
            [print("   ", e) for e in errors[:10]]
            print("empty friday to film:", demo.empty_friday)
            b.close()
    print("shots in", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/gf-shots")
