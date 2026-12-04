"""Updates: checking GitHub's releases, downloading and checking a release,
handing over to the helper, reading its result, undo and going back.
(The helper script itself runs for real in the Windows CI.)"""
import hashlib
import io
import json
import os
import sys
import threading
import time
import zipfile
from pathlib import Path

import requests  # the real one

sys.path.insert(0, str(Path(__file__).parent))
os.environ["MINUTARA_UPDATE_API"] = "http://127.0.0.1:8827"
import fakes  # noqa: E402

TMP = fakes.make_app_root("minutara-upd-")
failures = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        failures.append(name)


def wait_for(pred, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def release_zip(extra=None, inner="Minutara"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{inner}/Minutara.exe", b"MZ new exe")
        z.writestr(f"{inner}/minutara-cli.exe", b"MZ new cli")
        z.writestr(f"{inner}/_internal/base_library.zip", b"lib")
        z.writestr(f"{inner}/README.md", "readme")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


ZIPS = {"good": release_zip(), "evil": release_zip({"../../escape.txt": "x"}),
        "notours": release_zip(inner="Other")}
FEED = {"digest": "ok"}

from flask import Flask, Response, jsonify  # noqa: E402

gh = Flask("fake-github")


def asset(name, kind="good", size=None, digest=True):
    data = ZIPS[kind]
    return {"name": name, "size": len(data) if size is None else size,
            "digest": ("sha256:" + hashlib.sha256(data).hexdigest()) if digest else None,
            "browser_download_url": f"http://127.0.0.1:8827/dl/{kind}"}


@gh.get("/repos/nexusforce/minutara/releases")
def releases():
    good_digest = FEED["digest"] == "ok"
    rels = [
        {"tag_name": "v1.0.31", "name": "Minutara 1.0.31", "draft": True, "assets": [asset("Minutara-windows.zip")]},
        {"tag_name": "v1.0.32-beta", "name": "beta", "prerelease": True, "assets": [asset("Minutara-windows.zip")]},
        {"tag_name": "v1.0.30", "name": "Minutara 1.0.30", "published_at": "2026-12-01T10:00:00Z",
         "html_url": "https://github.com/nexusforce/minutara/releases/tag/v1.0.30",
         "body": "## Install\n1. Download it\n\n## What's Changed\n* Transcript accuracy by @nexusforce in https://github.com/nexusforce/minutara/pull/15\n",
         "assets": [dict(asset("Minutara-windows.zip"), **({} if good_digest else {"digest": "sha256:" + "0" * 64}))]},
        {"tag_name": "v1.0.29", "name": "Minutara 1.0.29", "published_at": "2026-11-20T10:00:00Z", "body": "Older",
         "assets": [asset("Minutara-windows.zip", "evil")]},
        {"tag_name": "v1.0.28", "name": "Minutara 1.0.28", "published_at": "2026-11-10T10:00:00Z",
         "assets": [asset("Minutara-windows.zip", "notours")]},
        {"tag_name": "v1.0.27", "name": "Minutara 1.0.27", "published_at": "2026-11-01T10:00:00Z",
         "assets": [asset("Minutara-windows.zip", size=5, digest=False)]},
        {"tag_name": "v1.0.20", "name": "Scribe 1.0.20", "assets": [asset("Scribe-windows.zip")]},
    ]
    return jsonify(rels)


@gh.get("/dl/<kind>")
def download(kind):
    return Response(ZIPS[kind], mimetype="application/zip")


threading.Thread(target=lambda: gh.run(port=8827, threaded=True), daemon=True).start()
time.sleep(0.8)

from minutara import config as config_mod, updater  # noqa: E402

updater.VERSION = "1.0.28"
cfg = config_mod.load()
check("defaults: daily check on, official repo", cfg.update_check is True and cfg.update_repo == "nexusforce/minutara")

# ---- small pieces ---------------------------------------------------------------------
check("versions: parsed", updater.parse_version("v1.0.30") == (1, 0, 30)
      and updater.parse_version("1.0.30-test") == (1, 0, 30) and updater.parse_version("dev") is None)
notes = updater._whats_new("## Install\nsteps\n\n## What's Changed\n* A\n* B\n\n**Full Changelog**: x")
check("notes: just what changed", notes.startswith("* A") and "steps" not in notes, notes)
check("notes: whole text without that heading", updater._whats_new("Plain notes") == "Plain notes")

# ---- checking ---------------------------------------------------------------------------
launched, quits = [], []
APP = TMP / "app"
(APP / "_internal").mkdir(parents=True)
(APP / "Minutara.exe").write_bytes(b"MZ current")
busy = {"why": ""}


def make(**k):
    return updater.Updater(cfg, busy=lambda: busy["why"], quit_app=lambda: quits.append(1), app_root=APP,
                           launch=lambda script, env: launched.append((script, env)), **k)


u = make(can_apply=False)
st = u.check()
versions = [r["version"] for r in st["releases"]]
check("check: drafts, pre-releases and pre-rename releases left out", versions == ["1.0.30", "1.0.29", "1.0.28", "1.0.27"],
      str(versions))
check("check: newer version offered", st["available"] == "1.0.30" and st["latest"]["notes"].startswith("* Transcript accuracy"))
check("check: remembered", st["checked_at"] and json.loads((APP / "updates" / "state.json").read_text())["checked"] > 0)
try:
    u.install("1.0.30")
    check("from source: install refused", False)
except updater.UpdateError as e:
    check("from source: install refused", "git pull" in str(e))
updater.VERSION = "1.0.30"
check("up to date: nothing offered", u.newer() is None)
updater.VERSION = "dev"
check("dev: nothing offered", u.newer() is None)
updater.VERSION = "1.0.28"

# ---- installing ---------------------------------------------------------------------------
u = make(can_apply=True)
u.check()
busy["why"] = "transcribing"
try:
    u.install("1.0.30")
    check("busy: refused", False)
except updater.UpdateError as e:
    check("busy: refused", "transcribing" in str(e))
busy["why"] = ""
try:
    u.install("9.9.9")
    check("unknown version refused", False)
except updater.UpdateError as e:
    check("unknown version refused", "isn't on the releases page" in str(e))

FEED["digest"] = "bad"
u.check()
u.install("1.0.30")
wait_for(lambda: u.job["state"] == "failed")
check("checksum mismatch: stopped, nothing changed", u.job["state"] == "failed" and "checksum" in u.job["message"]
      and not launched and (APP / "Minutara.exe").read_bytes() == b"MZ current", u.job)
FEED["digest"] = "ok"
u.check()
for ver, word in (("1.0.29", "unexpected paths"), ("1.0.28", "doesn't look like"), ("1.0.27", "expected size")):
    u.install(ver)
    wait_for(lambda: u.job["state"] == "failed")
    check(f"bad download ({word}): stopped", u.job["state"] == "failed" and word in u.job["message"]
          and not launched, u.job)
check("evil zip: nothing written outside", not (TMP / "escape.txt").exists() and not (APP / "escape.txt").exists())

prev = APP / "updates" / "previous"
prev.mkdir(parents=True)
(prev / "Minutara.exe").write_bytes(b"MZ older")
u.install("1.0.30")
check("install: hands over to the helper", wait_for(lambda: launched), u.job)
script, env = launched[-1]
staged = APP / "updates" / "staged"
check("install: release unpacked and checked", (staged / "Minutara.exe").read_bytes() == b"MZ new exe"
      and (staged / "_internal").is_dir())
check("install: older kept version set aside until this one works",
      (APP / "updates" / "previous-old" / "Minutara.exe").exists() and not prev.exists())
check("install: helper told where everything is", env["MIN_APP"] == str(APP) and env["MIN_SRC"] == str(staged)
      and env["MIN_BAK"] == str(prev) and env["MIN_PID"] == str(os.getpid()) and env["MIN_ACTION"] == "update"
      and env["MIN_TO"] == "1.0.30")
text = script.read_bytes()
check("install: helper script written for cmd", text.startswith(b"@echo off\r\n") and b"\r\n:swap\r\n" in text
      and b"\n" not in text.replace(b"\r\n", b""))
for item in updater.PROGRAM_FILES:
    check(f"helper moves {item} only", item.encode() in text)
check("helper never touches your data", not any(d in text for d in (b"notes", b"recordings", b"transcripts", b"config.json", b"models")))
check("install: Minutara asked to quit", quits == [1])
check("install: remembered as pending", json.loads((APP / "updates" / "state.json").read_text())["pending"]
      == {**json.loads((APP / "updates" / "state.json").read_text())["pending"], "action": "update", "to": "1.0.30", "from": "1.0.28"})
check("download folder cleaned", not (APP / "updates" / "download").exists())


# ---- after the helper: what the next start sees --------------------------------------------------------
def helper_did(result, moved_current_to_previous=True):
    """Do what apply.cmd does, the way it would have done it."""
    import shutil
    d = APP / "updates"
    if moved_current_to_previous:
        p = d / "previous"
        p.mkdir(exist_ok=True)
        for f in list(APP.iterdir()):
            if f.name in updater.PROGRAM_FILES:
                os.replace(f, p / f.name)
        for f in list((d / "staged").iterdir()) if (d / "staged").exists() else []:
            os.replace(f, APP / f.name)
        shutil.rmtree(d / "staged", ignore_errors=True)
    (d / "last-result.txt").write_text(result + "\n")


helper_did("ok update 1.0.30")
updater.VERSION = "1.0.30"
u2 = make(can_apply=True)
st = u2.status()
check("after update: success reported once", st["last_result"]["ok"] and st["last_result"]["version"] == "1.0.30"
      and not (APP / "updates" / "last-result.txt").exists())
check("after update: undo offered back to the old version", st["previous"] == "1.0.28")
check("after update: only one older version kept", not (APP / "updates" / "previous-old").exists())
check("after update: new files in place", (APP / "Minutara.exe").read_bytes() == b"MZ new exe"
      and (APP / "updates" / "previous" / "Minutara.exe").read_bytes() == b"MZ current")

launched.clear()
quits.clear()
u2.undo()
script, env = launched[-1]
check("undo: no download, swaps the kept version back", env["MIN_ACTION"] == "undo" and env["MIN_TO"] == "1.0.28"
      and Path(env["MIN_SRC"]).name == "rollback" and (Path(env["MIN_SRC"]) / "Minutara.exe").read_bytes() == b"MZ current"
      and quits == [1])

# The undo fails (a file in use): the helper put 1.0.30 back.
(APP / "updates" / "last-result.txt").write_text("failed undo 1.0.28 a program file was in use\n")
u3 = make(can_apply=True)
st = u3.status()
check("failed undo: reported with the reason", st["last_result"]["ok"] is False
      and "in use" in st["last_result"]["reason"])
check("failed undo: the kept version is still there to try again", st["previous"] == "1.0.28"
      and (APP / "updates" / "previous" / "Minutara.exe").read_bytes() == b"MZ current")
u3.mark_result_shown()
check("result shown once", make(can_apply=True).status()["last_result"]["shown"] is True)

try:
    import shutil
    shutil.rmtree(APP / "updates" / "previous")
    make(can_apply=True).undo()
    check("undo with nothing kept: refused", False)
except updater.UpdateError as e:
    check("undo with nothing kept: refused", "no previous version" in str(e))

# ---- through the app ----------------------------------------------------------------------------------------
from minutara import server as srv  # noqa: E402

updater.VERSION = "1.0.28"
RealUpdater = updater.Updater
srv.updater.Updater = lambda cfg, busy, quit_app: RealUpdater(
    cfg, busy=busy, quit_app=lambda: quits.append("app"), app_root=TMP / "app2", can_apply=True,
    launch=lambda s, e: launched.append((s, e)))
(TMP / "app2" / "_internal").mkdir(parents=True)
(TMP / "app2" / "Minutara.exe").write_bytes(b"MZ")
app, rec = srv.create_app(cfg)
c = app.test_client()
H = {"X-Token": cfg.server_token}
st = c.get("/api/update", headers=H).get_json()
check("api: status before any check", st["available"] == "" and st["can_install"] is True and st["releases"] == [])
st = c.post("/api/update/check", headers=H).get_json()
check("api: check finds the update", st["available"] == "1.0.30" and st["latest"]["page"].endswith("v1.0.30"))
s = c.get("/api/status", headers=H).get_json()
check("api: status carries the update notice", s["update"]["available"] == "1.0.30")
r = c.post("/api/update/install", headers=H, json={"version": "nope"})
check("api: bad version explained", r.status_code == 409 and "isn't on the releases page" in r.get_json()["message"])
c.post("/api/start", headers=H, json={"title": "busy"})
r = c.post("/api/update/install", headers=H, json={"version": "1.0.30"})
check("api: not while recording", r.status_code == 409 and "busy" in r.get_json()["message"], r.get_json())
c.post("/api/stop", headers=H)
wait_for(lambda: c.get("/api/status", headers=H).get_json()["state"] == "idle" and
         not c.get("/api/status", headers=H).get_json()["transcriber"]["busy"], 20)
launched.clear()
r = c.post("/api/update/install", headers=H, json={"version": "1.0.30"})
check("api: install starts", r.status_code == 200 and r.get_json()["job"]["state"] in ("downloading", "checking", "installing"))
check("api: app quits for the helper", wait_for(lambda: "app" in quits) and launched)
c.post("/api/config", headers=H, json={"update_check": False})
check("api: daily check can be turned off", cfg.update_check is False
      and json.loads((TMP / "config.json").read_text())["update_check"] is False)

print()
if failures:
    print(f"{len(failures)} FAILURE(S): {failures}")
    sys.exit(1)
print("ALL PASS")
