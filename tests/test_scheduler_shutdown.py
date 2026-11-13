"""The scheduler must actually stop when systemd asks it to.

2026-11-13. `systemctl restart gigsfill-scheduler` was SIGKILLing the
service on roughly half of all restarts — 12 `State 'stop-sigterm' timed
out. Killing.` against 10 clean exits in the journal.

The main thread blocked in `time.sleep(60)` and the SIGTERM handler flipped
a module-level bool. Under PEP 475 a signal handler that returns normally
does not abort `time.sleep` — the sleep RESUMES for the remainder of its
term. So the flag was set promptly and then ignored for up to 60 seconds,
against the unit's `TimeoutStopSec=30`. Whether the process exited cleanly
came down to where in the sleep window the signal happened to land.

This process runs the payout sweep and every outbound blast, so a hard kill
lands mid-sweep: daemon threads die instantly, wherever they were.

`threading.Event.wait` has the property the bool lacked — the handler's
`set()` makes the retried wait return at once.
"""
import os
import signal
import subprocess
import sys
import textwrap
import time

import pytest


def _run(body, timeout=25):
    """Run `body` in a subprocess that SIGTERMs itself, return seconds to exit."""
    src = textwrap.dedent(body)
    t0 = time.time()
    p = subprocess.run([sys.executable, "-c", src], capture_output=True,
                       text=True, timeout=timeout)
    return time.time() - t0, p


# ── the property the fix depends on ───────────────────────────────────────

def test_time_sleep_ignores_a_signal_handler_that_returns():
    """Pins the PEP 475 behaviour the original code was written against.

    If this ever fails, Python changed and the comment in scheduler_main
    needs revisiting — but `Event` is correct either way.
    """
    elapsed, p = _run("""
        import os, signal, threading, time
        _running = True
        def h(s, f):
            global _running
            _running = False
        signal.signal(signal.SIGTERM, h)
        threading.Thread(target=lambda: (time.sleep(0.3),
                         os.kill(os.getpid(), signal.SIGTERM)), daemon=True).start()
        while _running:
            time.sleep(5)
    """)
    assert p.returncode == 0
    assert elapsed > 4, (
        f"time.sleep returned early ({elapsed:.2f}s) — PEP 475 behaviour changed")


def test_event_wait_returns_as_soon_as_the_handler_sets_it():
    elapsed, p = _run("""
        import os, signal, threading, time
        ev = threading.Event()
        signal.signal(signal.SIGTERM, lambda s, f: ev.set())
        threading.Thread(target=lambda: (time.sleep(0.3),
                         os.kill(os.getpid(), signal.SIGTERM)), daemon=True).start()
        while not ev.is_set():
            ev.wait(5)
    """)
    assert p.returncode == 0
    assert elapsed < 2.5, f"Event.wait did not return promptly ({elapsed:.2f}s)"


# ── and that scheduler_main uses it ───────────────────────────────────────

def test_scheduler_main_waits_on_an_event_not_a_sleep():
    """Structural: the bug is invisible on reading, so pin the shape.

    A `time.sleep` in the blocking loop is the defect, whatever flag it is
    paired with.
    """
    import pathlib
    src = pathlib.Path("backend/scheduler_main.py").read_text()
    loop = src[src.index("Scheduler service running"):]
    loop = loop[:loop.index("shutting down cleanly")]
    assert "time.sleep(" not in loop, (
        "the blocking loop sleeps — a SIGTERM handler cannot interrupt it, "
        "so systemd will SIGKILL this money-moving process on restart")
    assert ".wait(" in loop, "the blocking loop must wait on an Event"


def test_the_handler_sets_the_event():
    import backend.scheduler_main as sm
    assert isinstance(sm._shutdown, __import__("threading").Event().__class__)
    sm._shutdown.clear()
    try:
        sm._handle_signal(signal.SIGTERM, None)
        assert sm._shutdown.is_set(), "SIGTERM did not request shutdown"
    finally:
        sm._shutdown.clear()
