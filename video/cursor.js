/* A cursor the recording can see.
 *
 * Playwright moves a real mouse -- hover states, tooltips and :active all
 * fire -- but nothing in the captured frame shows where it is. This draws
 * one that follows the real pointer, so the footage has a hand in it
 * without the automation having to fake any of the interaction.
 *
 * Injected with add_init_script, so it survives every navigation.
 */
(() => {
  "use strict";
  if (window.__gfCursorInstalled) return;
  window.__gfCursorInstalled = true;

  const install = () => {
    if (!document.body || document.getElementById("__gfCursor")) return;

    const dot = document.createElement("div");
    dot.id = "__gfCursor";
    dot.innerHTML =
      '<svg width="26" height="34" viewBox="0 0 26 34">' +
      // Black fill, white edge: legible on the app's dark UI and on a
      // white modal, which a single-colour cursor is not.
      '<path d="M2 1 L2 25 L8.6 19.2 L12.6 28.6 L16.9 26.8 L13 17.7 L21.6 17.2 Z"' +
      ' fill="#0b0b12" stroke="#ffffff" stroke-width="1.6" stroke-linejoin="round"/>' +
      "</svg>";
    Object.assign(dot.style, {
      position: "fixed", left: "0", top: "0", zIndex: "2147483647",
      pointerEvents: "none", transform: "translate(-100px, -100px)",
      filter: "drop-shadow(0 2px 3px rgba(0,0,0,0.55))",
    });
    document.documentElement.appendChild(dot);

    document.addEventListener("mousemove", (e) => {
      dot.style.transform = `translate(${e.clientX - 2}px, ${e.clientY - 1}px)`;
    }, true);

    // A ring on click. Without it a click reads as "the page changed by
    // itself" -- the pointer does not move and nothing marks the moment.
    document.addEventListener("mousedown", (e) => {
      const r = document.createElement("div");
      Object.assign(r.style, {
        position: "fixed", left: (e.clientX - 6) + "px", top: (e.clientY - 6) + "px",
        width: "12px", height: "12px", borderRadius: "50%",
        border: "2px solid rgba(167,139,250,0.95)", zIndex: "2147483646",
        pointerEvents: "none", transition: "all 420ms cubic-bezier(.2,.7,.3,1)",
        opacity: "1",
      });
      document.documentElement.appendChild(r);
      requestAnimationFrame(() => {
        r.style.left = (e.clientX - 26) + "px";
        r.style.top = (e.clientY - 26) + "px";
        r.style.width = "52px";
        r.style.height = "52px";
        r.style.opacity = "0";
      });
      setTimeout(() => r.remove(), 600);
    }, true);
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", install);
  } else {
    install();
  }
  // Some pages swap large parts of the DOM; cheap insurance.
  setInterval(install, 1000);
})();
