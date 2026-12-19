"""Settings on a Mac: the Windows-only parts are explained, not shown broken."""
import sys
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fakes  # noqa: E402

TMP = fakes.make_app_root("minutara-uimac-")
OUT = Path(__file__).parent / "shots"
OUT.mkdir(exist_ok=True)

from minutara import config as config_mod  # noqa: E402
import minutara.server as srv  # noqa: E402

srv.sys = types.SimpleNamespace(**{k: getattr(sys, k) for k in dir(sys) if not k.startswith("__")})
srv.sys.platform = "darwin"   # what the page is told
SA = {"available": False, "reason": "recording the other side of calls needs macOS 14.2 or later "
                                     "(this Mac has 13.6); only your microphone is recorded"}
srv._system_audio = lambda: dict(SA)
cfg = config_mod.load()
app, rec = srv.create_app(cfg)
threading.Thread(target=lambda: app.run(host="127.0.0.1", port=8806, threaded=True), daemon=True).start()
time.sleep(1.2)
from playwright.sync_api import sync_playwright  # noqa: E402

problems, errors = [], []


def expect(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        problems.append(name)


with sync_playwright() as p:
    browser = p.chromium.launch(**fakes.chromium())
    pg = browser.new_page(viewport={"width": 1100, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"http://127.0.0.1:8806/?token={cfg.server_token}#/settings")
    pg.wait_for_selector("#s-mic")
    pg.wait_for_timeout(800)
    # An older Mac: no system audio, and the note says why and what to do.
    expect("older Mac: note says why", pg.is_visible("#mac-note")
           and "needs macOS 14.2" in pg.inner_text("#mac-note")
           and "speakers rather than headphones" in pg.inner_text("#mac-note"), pg.inner_text("#mac-note"))
    expect("older Mac: no speakers picker or system audio test", pg.is_hidden("#row-spk") and pg.is_hidden("#t-spk"))
    expect("Mac: mic test still there", pg.is_visible("#t-mic"))
    expect("older Mac: no meeting detection settings", pg.is_hidden("#meet-group") and pg.is_hidden("#meet-settings"))

    # macOS 14.2+: their side is recorded; the test button checks it.
    SA.update(available=True, reason="")
    pg.reload()
    pg.wait_for_selector("#s-mic")
    pg.wait_for_timeout(800)
    note = pg.inner_text("#mac-note")
    expect("Mac: note explains system audio and the permission", "what your Mac plays" in note
           and "allow it" in note and "speakers rather than headphones" not in note, note)
    expect("Mac: a system audio test, no speakers picker", pg.is_visible("#t-spk") and pg.is_hidden("#row-spk")
           and "Test system audio" in pg.inner_text("#t-spk"), pg.inner_text("#t-spk"))
    expect("Mac: meeting detection and floating recorder settings", pg.is_visible("#meet-group")
           and pg.is_visible("#meet-settings") and pg.is_visible("#m-rec-preview")
           and "FaceTime" in pg.inner_text("#m-detect-text") and "Any web page" in pg.inner_text("#m-detect-text"))
    pg.click("#meet-settings summary")
    expect("Mac: no browser title setting (macOS doesn't allow reading them)", pg.is_hidden("#row-titles")
           and pg.is_visible("[data-key=meeting_browsers]"))
    TESTS = []

    def fake_test(route):
        TESTS.append(route.request.post_data_json)
        route.fulfill(json={"ok": False, "verdict": "quiet", "device": "System audio (all apps)",
                            "host_api": "Core Audio tap", "rate": 48000, "channels": 1, "seconds": 4,
                            "sent_s": 4, "peak_db": None, "rms_db": None, "audio": "",
                            "message": "Nothing came through. If you heard the chime, macOS hasn't let "
                                       "Minutara record system audio yet: open System Settings → Privacy & "
                                       "Security → Screen & System Audio Recording…"})
    pg.route(lambda url: "/api/devices/test" in url, fake_test)
    pg.click("#t-spk")
    pg.wait_for_selector("#t-result:not([hidden])", timeout=8000)
    expect("Mac: system audio test runs and explains the permission",
           TESTS and TESTS[-1]["kind"] == "speakers" and "Screen & System Audio Recording" in pg.inner_text("#t-msg"),
           pg.inner_text("#t-msg"))
    pg.locator("#mac-note").scroll_into_view_if_needed()
    pg.screenshot(path=str(OUT / "mac-settings.png"))
    browser.close()

expect("no page errors", not errors, str(errors))
print("UI FAILURES:", problems or "none")
sys.exit(1 if problems else 0)
