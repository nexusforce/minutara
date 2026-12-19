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
    expect("Mac: note about their side of calls", pg.is_visible("#mac-note")
           and "speakers rather than headphones" in pg.inner_text("#mac-note"))
    expect("Mac: no speakers picker or speakers test", pg.is_hidden("#row-spk") and pg.is_hidden("#t-spk"))
    expect("Mac: mic test still there", pg.is_visible("#t-mic"))
    expect("Mac: meeting detection settings hidden for now", pg.is_hidden("#meet-group") and pg.is_hidden("#meet-settings"))
    pg.locator("#mac-note").scroll_into_view_if_needed()
    pg.screenshot(path=str(OUT / "mac-settings.png"))
    browser.close()

expect("no page errors", not errors, str(errors))
print("UI FAILURES:", problems or "none")
sys.exit(1 if problems else 0)
