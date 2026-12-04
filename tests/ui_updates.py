"""Settings → About → updates, and the sidebar notice, in Chromium."""
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ["MINUTARA_UPDATE_API"] = "http://127.0.0.1:8828"
import fakes  # noqa: E402

TMP = fakes.make_app_root("minutara-uiu-")
OUT = Path(__file__).parent / "shots"
OUT.mkdir(exist_ok=True)

import io  # noqa: E402
import zipfile  # noqa: E402

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("Minutara/Minutara.exe", b"MZ")
    z.writestr("Minutara/_internal/x", b"x")
ZIP = buf.getvalue()

from flask import Flask, Response, jsonify  # noqa: E402

gh = Flask("fake-github")


@gh.get("/repos/nexusforce/minutara/releases")
def releases():
    def rel(v, day, notes):
        return {"tag_name": f"v{v}", "name": f"Minutara {v}", "published_at": f"2026-11-{day}T10:00:00Z",
                "html_url": f"https://github.com/nexusforce/minutara/releases/tag/v{v}",
                "body": f"## Install\nSteps.\n\n## What's Changed\n{notes}",
                "assets": [{"name": "Minutara-windows.zip", "size": len(ZIP),
                            "browser_download_url": "http://127.0.0.1:8828/dl"}]}
    return jsonify([rel("1.0.30", "30", "* Transcript accuracy: names and terms, no drift\n* Echo removal"),
                    rel("1.0.29", "20", "* Something"), rel("1.0.28", "10", "* Older")])


@gh.get("/dl")
def dl():
    time.sleep(0.5)
    return Response(ZIP, mimetype="application/zip")


threading.Thread(target=lambda: gh.run(port=8828, threaded=True), daemon=True).start()

from minutara import config as config_mod, updater  # noqa: E402
import minutara.server as srv  # noqa: E402

updater.VERSION = srv.VERSION = "1.0.28"
APP = TMP / "app"
(APP / "_internal").mkdir(parents=True)
(APP / "Minutara.exe").write_bytes(b"MZ old")
launched, quits = [], []
RealUpdater = updater.Updater
srv.updater.Updater = lambda cfg, busy, quit_app: RealUpdater(
    cfg, busy=busy, quit_app=lambda: quits.append(1), app_root=APP, can_apply=True,
    launch=lambda s, e: launched.append(e))

cfg = config_mod.load()
app, rec = srv.create_app(cfg)
threading.Thread(target=lambda: app.run(host="127.0.0.1", port=8804, threaded=True), daemon=True).start()
time.sleep(1.2)
from playwright.sync_api import sync_playwright  # noqa: E402

base, T = "http://127.0.0.1:8804", cfg.server_token
problems, errors = [], []


def expect(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        problems.append(name)


with sync_playwright() as p:
    browser = p.chromium.launch(**fakes.chromium())
    pg = browser.new_page(viewport={"width": 1100, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    dialogs = []
    pg.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    pg.goto(f"{base}/?token={T}#/settings")
    pg.wait_for_selector("#u-check")
    pg.wait_for_timeout(700)
    expect("version shown", "1.0.28" in pg.inner_text("#s-version"))
    expect("no notice before checking", pg.is_hidden("#upd-pill") and pg.is_hidden("#u-new"))
    expect("daily check on by default", pg.is_checked('[data-key="update_check"]'))
    pg.click("#u-check")
    pg.wait_for_selector("#u-new:not([hidden])")
    expect("newer version offered", "Minutara 1.0.30 is available" in pg.inner_text("#u-new-title"))
    expect("what's new shown, not the install steps", "Transcript accuracy" in pg.inner_text("#u-notes")
           and "Steps." not in pg.inner_text("#u-notes"))
    pg.wait_for_selector("#upd-pill:not([hidden])", timeout=5000)
    expect("sidebar notice", "Update available: 1.0.30" in pg.inner_text("#upd-pill"))
    opts = pg.eval_on_selector_all("#u-other option", "os => os.map(o => o.value)")
    expect("other versions listed (not the current one)", opts == ["", "1.0.30", "1.0.29"], str(opts))
    expect("no undo before any update", pg.is_hidden("#u-undo"))
    pg.locator("#upd").scroll_into_view_if_needed()
    pg.screenshot(path=str(OUT / "updates-available.png"))

    pg.click("#u-install")
    pg.wait_for_function("document.querySelector('#u-job-text') && /Installing|Downloading|Checking/.test(document.querySelector('#u-job-text').textContent)")
    expect("asked first, explaining the restart", dialogs and "close, update and reopen" in dialogs[-1])
    deadline = time.time() + 10
    while time.time() < deadline and not quits:
        time.sleep(0.1)
    expect("installs and hands over", quits and launched and launched[-1]["MIN_TO"] == "1.0.30")
    pg.wait_for_function("document.querySelector('#u-job-text').textContent.includes('Installing')")
    pg.screenshot(path=str(OUT / "updates-installing.png"))
    browser.close()

# ---- "after the restart": a new app that finds the helper's result ------------------------------------
(APP / "updates" / "previous").mkdir(exist_ok=True)
(APP / "updates" / "previous" / "Minutara.exe").write_bytes(b"MZ old")
(APP / "updates" / "last-result.txt").write_text("ok update 1.0.30\n")
updater.VERSION = srv.VERSION = "1.0.30"
app2, _ = srv.create_app(cfg)
threading.Thread(target=lambda: app2.run(host="127.0.0.1", port=8805, threaded=True), daemon=True).start()
time.sleep(1.0)
with sync_playwright() as p:
    browser = p.chromium.launch(**fakes.chromium())
    pg = browser.new_page(viewport={"width": 1100, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("dialog", lambda d: d.accept())
    pg.goto(f"http://127.0.0.1:8805/?token={T}#/")
    pg.wait_for_selector("#toast:not([hidden]), .toast", timeout=8000)
    expect("toast after restarting", "Updated to Minutara 1.0.30" in pg.inner_text("body"))
    pg.goto(f"http://127.0.0.1:8805/?token={T}#/settings")
    pg.wait_for_selector("#u-undo:not([hidden])", timeout=8000)
    expect("undo offered back to the old version", "back to 1.0.28" in pg.inner_text("#u-undo"))
    launched.clear()
    pg.click("#u-undo")
    deadline = time.time() + 5
    while time.time() < deadline and not launched:
        time.sleep(0.1)
    expect("undo hands over", launched and launched[-1]["MIN_ACTION"] == "undo" and launched[-1]["MIN_TO"] == "1.0.28")
    pg.set_viewport_size({"width": 390, "height": 800})
    pg.wait_for_timeout(300)
    expect("phone: no sideways scroll", not pg.evaluate("document.documentElement.scrollWidth > innerWidth + 1"))
    browser.close()

expect("no page errors", not errors, str(errors))
print("UI FAILURES:", problems or "none")
sys.exit(1 if problems else 0)
