"""Updates on a Mac: Minutara-macos.zip from the releases feed, unpacked into
a staged Minutara.app, then the real apply.sh (run here with /bin/sh) swaps
the app bundle, keeps the old one, and opens the new one; undo swaps back;
a failure puts the old app back. Where the app can't replace itself
(translocated, or a read-only folder) it says what to do instead."""
import hashlib
import io
import os
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import requests  # noqa: F401  (the real one, before fakes)

sys.path.insert(0, str(Path(__file__).parent))
os.environ["MINUTARA_UPDATE_API"] = "http://127.0.0.1:8828"
import fakes  # noqa: E402

TMP = fakes.make_app_root("minutara-updmac-")
failures = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        failures.append(name)


def wait_for(pred, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


OPENED = TMP / "opened.txt"


def mac_zip(version: str, inner="Minutara.app") -> bytes:
    """A Minutara.app whose program, when started, notes which version opened."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        exe = zipfile.ZipInfo(f"{inner}/Contents/MacOS/Minutara")
        exe.external_attr = (stat.S_IFREG | 0o755) << 16
        z.writestr(exe, f"#!/bin/sh\necho {version} >> '{OPENED}'\n")
        z.writestr(f"{inner}/Contents/Info.plist", f"<plist>{version}</plist>")
        z.writestr(f"{inner}/Contents/Frameworks/base_library.zip", "lib")
    return buf.getvalue()


ZIPS = {"1.0.40": mac_zip("1.0.40"), "1.0.39": mac_zip("1.0.39", inner="Other.app")}

from flask import Flask, Response, jsonify  # noqa: E402

gh = Flask("fake-github")


@gh.get("/repos/nexusforce/minutara/releases")
def releases():
    out = []
    for v, data in ZIPS.items():
        out.append({"tag_name": f"v{v}", "name": f"Minutara {v}", "published_at": "2026-12-20T10:00:00Z",
                    "html_url": f"https://github.com/nexusforce/minutara/releases/tag/v{v}", "body": "x",
                    "assets": [{"name": "Minutara-windows.zip", "size": 1, "digest": None,
                                "browser_download_url": "http://127.0.0.1:8828/nope"},
                               {"name": "Minutara-macos.zip", "size": len(data),
                                "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                                "browser_download_url": f"http://127.0.0.1:8828/dl/{v}"}]})
    return jsonify(out)


@gh.get("/dl/<v>")
def download(v):
    return Response(ZIPS[v], mimetype="application/zip")


threading.Thread(target=lambda: gh.run(port=8828, threaded=True), daemon=True).start()
time.sleep(0.8)

from minutara import config as config_mod, updater  # noqa: E402

updater.VERSION = "1.0.38"
cfg = config_mod.load()
DATA = TMP / "Application Support" / "Minutara"   # where the Mac keeps data (and updates/)
APPS = TMP / "Applications"
BUNDLE = APPS / "Minutara.app"
(BUNDLE / "Contents" / "MacOS").mkdir(parents=True)
(BUNDLE / "Contents" / "MacOS" / "Minutara").write_text("#!/bin/sh\necho 1.0.38 >> '%s'\n" % OPENED)
(BUNDLE / "Contents" / "MacOS" / "Minutara").chmod(0o755)
(BUNDLE / "Contents" / "Info.plist").write_text("<plist>1.0.38</plist>")
launched, quits = [], []


def make(**kw):
    kw.setdefault("launch", lambda s, e: launched.append((s, e)))
    return updater.Updater(cfg, quit_app=lambda: quits.append(1), app_root=DATA, platform="darwin",
                           bundle=BUNDLE, **kw)


def plist(app=BUNDLE):
    return (app / "Contents" / "Info.plist").read_text()


# ---- where it can't update itself --------------------------------------------------------------------
u = make(can_apply=None)
check("not frozen (from source): no install, says why", u.can_apply is False
      and "git pull" in u.status()["reason"])
TRANS = TMP / "private" / "var" / "folders" / "AppTranslocation" / "ABC" / "d" / "Minutara.app"
TRANS.mkdir(parents=True)
u = updater.Updater(cfg, app_root=DATA, platform="darwin", bundle=TRANS, can_apply=True)
check("run from Downloads (translocated): asks to move it to Applications", u.can_apply is False
      and "move Minutara into your Applications folder" in u.status()["reason"])
check("the bundle is found from the running program",
      updater._bundle_of(str(BUNDLE / "Contents" / "MacOS" / "Minutara")) == BUNDLE
      and updater._bundle_of("/usr/bin/python3") is None)

# ---- check, download, stage --------------------------------------------------------------------------
u = make(can_apply=True)
check("can install here", u.can_apply is True and u.status()["reason"] == "")
st = u.check()
check("check: the Mac download is offered", st["available"] == "1.0.40" and u.asset == "Minutara-macos.zip"
      and [r["version"] for r in st["releases"]] == ["1.0.40", "1.0.39"], str(st.get("error")))
u.install("1.0.40")
check("install: hands over to apply.sh", wait_for(lambda: launched) and quits == [1])
script, env = launched[-1]
staged = DATA / "updates" / "staged" / "Minutara.app"
check("install: the new app staged, whole", script.name == "apply.sh"
      and plist(staged) == "<plist>1.0.40</plist>" and os.access(staged / "Contents" / "MacOS" / "Minutara", os.X_OK))
check("install: the helper is told where the app is", env["MIN_APP"] == str(BUNDLE)
      and env["MIN_SRC"] == str(DATA / "updates" / "staged") and env["MIN_BAK"] == str(DATA / "updates" / "previous"))


def run_helper(env, pid=None):
    """Run apply.sh for real, as if Minutara (pid) had just quit."""
    OPENED.unlink(missing_ok=True)
    dead = subprocess.Popen(["true"])
    dead.wait()
    e = dict(env, MIN_PID=str(pid or dead.pid), PATH=os.environ["PATH"])
    subprocess.run(["/bin/sh", str(script)], env=e, timeout=30, check=True)
    wait_for(lambda: OPENED.exists(), 10)


run_helper(env)
check("helper: the new app is in Applications", plist() == "<plist>1.0.40</plist>")
check("helper: the old app is kept", plist(DATA / "updates" / "previous" / "Minutara.app") == "<plist>1.0.38</plist>")
check("helper: the new version was opened", OPENED.exists() and OPENED.read_text().strip() == "1.0.40")
check("helper: logged", "done" in (DATA / "updates" / "update.log").read_text())

updater.VERSION = "1.0.40"
u = make(can_apply=True)
st = u.status()
check("after update: success, undo offered", st["last_result"]["ok"] and st["last_result"]["version"] == "1.0.40"
      and st["previous"] == "1.0.38")
check("after update: staging cleaned up", not (DATA / "updates" / "staged").exists())

# ---- undo ------------------------------------------------------------------------------------------------
launched.clear()
u.undo()
script, env = launched[-1]
check("undo: no download, the kept app goes back", env["MIN_ACTION"] == "undo" and env["MIN_TO"] == "1.0.38"
      and plist(Path(env["MIN_SRC"]) / "Minutara.app") == "<plist>1.0.38</plist>")
run_helper(env)
check("undo: the old app is back in Applications and opened", plist() == "<plist>1.0.38</plist>"
      and OPENED.read_text().strip() == "1.0.38")
updater.VERSION = "1.0.38"
st = make(can_apply=True).status()
check("undo: reported, and the update kept to redo", st["last_result"]["ok"] and st["last_result"]["action"] == "undo"
      and st["previous"] == "1.0.40")

# ---- a failure leaves the running version in place -------------------------------------------------------
u = make(can_apply=True)
u.check()
launched.clear()
u.install("1.0.39")   # its zip holds "Other.app": not a Minutara release
check("a download that isn't Minutara: refused", wait_for(lambda: u.job["state"] == "failed")
      and "doesn't look like a Minutara release" in u.job["message"] and not launched)

u = make(can_apply=True)
u.check()
u.install("1.0.40")
check("second install: handed over", wait_for(lambda: launched))
script, env = launched[-1]
# macOS refuses to let the app be moved (App Management): mv fails on it.
FAKE_BIN = TMP / "bin"
FAKE_BIN.mkdir()
(FAKE_BIN / "mv").write_text(f'''#!/bin/sh
if [ "$1" = "{BUNDLE}" ]; then echo "mv: Operation not permitted" >&2; exit 1; fi
exec /bin/mv "$@"
''')
(FAKE_BIN / "mv").chmod(0o755)
env = dict(env, PATH=f"{FAKE_BIN}:{os.environ['PATH']}")
OPENED.unlink(missing_ok=True)
dead = subprocess.Popen(["true"])
dead.wait()
subprocess.run(["/bin/sh", str(script)], env=dict(env, MIN_PID=str(dead.pid)), timeout=30, check=True)
wait_for(lambda: OPENED.exists(), 10)
st = make(can_apply=True).status()
check("refused by macOS: the old app untouched and reopened", plist() == "<plist>1.0.38</plist>"
      and OPENED.exists() and OPENED.read_text().strip() == "1.0.38")
check("refused by macOS: explained", st["last_result"]["ok"] is False
      and "App Management" in st["last_result"]["reason"], st["last_result"])
check("refused by macOS: undo still offered", st["previous"] == "1.0.40", st["previous"])

# Minutara never quits: nothing is touched.
OPENED.unlink(missing_ok=True)
u = make(can_apply=True)
u.check()
launched.clear()
u.install("1.0.40")
wait_for(lambda: launched)
script, env = launched[-1]
sleeper = subprocess.Popen(["sleep", "300"])
e = dict(env, MIN_PID=str(sleeper.pid))
helper = subprocess.Popen(["/bin/sh", str(script)], env=e)
time.sleep(2)
check("waits while Minutara is still running", helper.poll() is None and plist() == "<plist>1.0.38</plist>")
helper.kill()
sleeper.kill()

print()
if failures:
    print(f"{len(failures)} FAILURE(S): {failures}")
    sys.exit(1)
print("ALL PASS")
