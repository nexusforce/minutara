"""The Mac version's own code paths, run here with a fake sounddevice: the
PyAudio adapter, recording your microphone without a loopback device, the
data folder in Application Support, the Pocket drive under /Volumes,
updates pointing at the download page, and the window on the Mac."""
import json
import os
import sys
import threading
import time
import types
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fakes  # noqa: E402

import numpy as np  # noqa: E402

TMP = fakes.make_app_root("minutara-mac-")
failures = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        failures.append(name)


# ---- a Mac's audio, as sounddevice reports it -------------------------------------------
DEVS = [
    {"name": "MacBook Pro Microphone", "index": 0, "hostapi": 0, "max_input_channels": 1,
     "max_output_channels": 0, "default_samplerate": 48000.0},
    {"name": "MacBook Pro Speakers", "index": 1, "hostapi": 0, "max_input_channels": 0,
     "max_output_channels": 2, "default_samplerate": 48000.0},
    {"name": "AirPods Pro", "index": 2, "hostapi": 0, "max_input_channels": 1,
     "max_output_channels": 2, "default_samplerate": 24000.0},
    {"name": "AirPods Pro", "index": 3, "hostapi": 0, "max_input_channels": 1,   # listed twice
     "max_output_channels": 0, "default_samplerate": 24000.0},
]
OPENED = []
sd = types.ModuleType("sounddevice")
sd._terminate = sd._initialize = lambda: None


def query_devices(device=None, kind=None):
    if kind == "input":
        return DEVS[0]
    return DEVS if device is None else DEVS[device]


sd.query_devices = query_devices
sd.query_hostapis = lambda i: {"name": "Core Audio", "default_input_device": 0, "default_output_device": 1}


class RawInputStream:
    def __init__(self, samplerate, channels, dtype, device, blocksize, callback):
        assert dtype == "int16"
        self.rate, self.channels, self.device, self.block, self.cb = samplerate, channels, device, blocksize, callback
        self.active = False
        OPENED.append(self)

    def start(self):
        self.active = True

        def pump():
            t = np.arange(self.block) / self.rate
            while self.active:
                time.sleep(self.block / self.rate)
                data = (0.2 * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
                self.cb(memoryview(np.repeat(data, self.channels).tobytes()), self.block, None, None)
        threading.Thread(target=pump, daemon=True).start()

    def stop(self):
        self.active = False

    def close(self):
        self.active = False


sd.RawInputStream = RawInputStream
sys.modules["sounddevice"] = sd
sys.modules["pyaudiowpatch"] = None   # not installed on a Mac: importing it fails

from minutara import capture, pa_compat  # noqa: E402

check("capture: uses the sounddevice adapter, no loopback", capture.pyaudio is pa_compat and capture.LOOPBACK is False)
p = pa_compat.PyAudio()
check("adapter: devices in PyAudio's shape", p.get_device_count() == 4
      and p.get_device_info_by_index(2) == {"index": 2, "name": "AirPods Pro", "maxInputChannels": 1,
                                            "maxOutputChannels": 2, "defaultSampleRate": 24000.0,
                                            "hostApi": 0, "isLoopbackDevice": False})
check("adapter: default microphone", p.get_default_input_device_info()["name"] == "MacBook Pro Microphone")
try:
    p.get_host_api_info_by_type(pa_compat.paWASAPI)
    check("adapter: no WASAPI", False)
except OSError:
    check("adapter: no WASAPI", True)

os.environ.pop("MINUTARA_AUDIOTAP", None)
d = capture.list_input_devices()
check("devices: each microphone once", d["mics"] == ["MacBook Pro Microphone", "AirPods Pro"]
      and d["default"] == "MacBook Pro Microphone", str(d))
check("devices: chosen microphone found by name", capture._pick_mic(p, "airpods")["name"] == "AirPods Pro")
check("devices: no system audio without the helper", d["speakers"] == []
      and d["system_audio"]["available"] is False and d["system_audio"]["reason"], str(d))
try:
    capture._find_loopback(p)
    check("their side: explained", False)
except RuntimeError as e:
    check("their side: explained", "needs Windows or a Mac" in str(e), str(e))

out = TMP / "recordings" / "mac.wav"
stop = threading.Event()
threading.Timer(1.5, stop.set).start()
res = capture.record(out, stop, mic_name="AirPods")
with wave.open(str(out)) as w:
    pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, 2)
    rate, ch = w.getframerate(), w.getnchannels()
check("record: a 16 kHz stereo WAV like on Windows", rate == 16000 and ch == 2)
check("record: the length of the recording", 1.2 <= res.duration_s <= 2.2, res.duration_s)
check("record: your microphone on the left", np.abs(pcm[:, 0]).max() > 3000, int(np.abs(pcm[:, 0]).max()))
check("record: their side silent without system audio", np.abs(pcm[:, 1]).max() == 0)
check("record: the chosen microphone, at its own rate", OPENED[-1].device == 2 and OPENED[-1].rate == 24000)
check("record: no stream left running", not any(s.active for s in OPENED))

# ---- their side: the system audio helper (a stand-in for the Swift one) ----------------------
helper = TMP / "minutara-audiotap"
helper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).parent / "fake_audiotap.py"}" "$@"\n')
helper.chmod(0o755)
os.environ["MINUTARA_AUDIOTAP"] = str(helper)
PROCS = []
real_popen = capture.subprocess.Popen


def spy_popen(*a, **k):
    proc = real_popen(*a, **k)
    PROCS.append(proc)
    return proc


capture.subprocess.Popen = spy_popen
os.environ["FAKE_TAP"] = "tone"
d = capture.list_input_devices()
check("system audio: offered as their side", d["speakers"] == ["System audio (all apps)"]
      and d["loopback"] == "System audio (all apps)" and d["system_audio"] == {"available": True, "reason": ""}, str(d))
check("system audio: the doctor's check runs the helper", capture.check_system_audio()
      == "48000 Hz from MacBook Pro Speakers")

out = TMP / "recordings" / "mac-both.wav"
stop = threading.Event()
threading.Timer(2.0, stop.set).start()
res = capture.record(out, stop)
with wave.open(str(out)) as w:
    pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, 2)
check("both sides: the length of the recording", 1.7 <= res.duration_s <= 2.7, res.duration_s)
check("both sides: your microphone on the left", np.abs(pcm[:, 0]).max() > 3000)
right = pcm[:, 1].astype(np.float32) / 32768
check("both sides: what the Mac plays on the right", np.abs(right).max() > 0.2, float(np.abs(right).max()))
# 1 kHz at 16 kHz: 2 sign changes every 16 samples, so the resampling kept the pitch.
zc = np.count_nonzero(np.diff(np.signbit(right[16000 // 4: 16000]))) / (16000 * 0.75)
check("both sides: resampled from 48 kHz at the right pitch", 0.11 <= zc <= 0.14, zc)
check("both sides: the helper stopped with the recording", PROCS and all(pr.poll() is not None for pr in PROCS),
      [pr.poll() for pr in PROCS])

r = capture.test_device("speakers", seconds=1.5)
check("system audio test: works", r["verdict"] == "good" and r["host_api"] == "Core Audio tap"
      and r["rate"] == 48000 and "what your Mac plays" in r["message"], str({k: v for k, v in r.items() if k != "audio"}))

os.environ["FAKE_TAP"] = "silent"   # what macOS sends before the permission is given
r = capture.test_device("speakers", seconds=1.5)
check("system audio test: silence explains the permission", r["verdict"] == "quiet"
      and "System Audio Recording Only" in r["message"], r["message"])

os.environ["FAKE_TAP"] = "fail"
r = capture.test_device("speakers", seconds=1.5)
check("system audio test: a helper failure is explained", r["ok"] is False and r["verdict"] == "error"
      and "couldn't create the system audio tap" in r["message"], r["message"])
try:
    capture.check_system_audio()
    check("doctor: a helper failure is reported", False)
except RuntimeError as e:
    check("doctor: a helper failure is reported", "couldn't create the system audio tap" in str(e), str(e))
out = TMP / "recordings" / "mac-fail.wav"
stop = threading.Event()
threading.Timer(1.2, stop.set).start()
res = capture.record(out, stop)
with wave.open(str(out)) as w:
    pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).reshape(-1, 2)
check("helper failure: the microphone is still recorded", np.abs(pcm[:, 0]).max() > 3000
      and np.abs(pcm[:, 1]).max() == 0 and res.duration_s >= 1.0)

os.environ["FAKE_TAP"] = "hang"
capture._TapStream.HEADER_TIMEOUT_S = 1.0
t0 = time.monotonic()
r = capture.test_device("speakers", seconds=1.0)
check("a helper that never answers: gives up quickly", r["verdict"] == "error"
      and "didn't start in time" in r["message"] and time.monotonic() - t0 < 8, r["message"])
time.sleep(0.5)
check("no helper left running", all(pr.poll() is not None for pr in PROCS), [pr.poll() for pr in PROCS])
capture._TapStream.HEADER_TIMEOUT_S = 8.0
os.environ["FAKE_TAP"] = "tone"

os.environ["MINUTARA_AUDIOTAP"] = str(TMP / "nowhere" / "minutara-audiotap")
check("a missing helper is explained", capture.system_audio() == (False, (
    "the system audio helper is missing from this copy of Minutara; only your microphone is recorded")))
os.environ["MINUTARA_AUDIOTAP"] = str(helper)
capture.subprocess.Popen = real_popen

# ---- where the Mac app keeps its data -------------------------------------------------------
# Load everything that touches the network before pretending to be a Mac
# (Python's web library would look for the Mac's proxy settings).
import urllib.request  # noqa: E402,F401

import requests  # noqa: E402,F401

from minutara import config as config_mod, server as srv, updater, usb_ingest, window  # noqa: E402,F811

home = TMP / "home"
saved = (getattr(sys, "frozen", None), sys.platform, sys.executable)

os.environ["HOME"] = str(home)
sys.frozen, sys.platform, sys.executable = True, "darwin", "/Applications/Minutara.app/Contents/MacOS/Minutara"
root = config_mod._app_root()
check("Mac app: data in Application Support, not inside the app",
      root == home / "Library" / "Application Support" / "Minutara" and root.is_dir(), str(root))
sys.executable = r"C:\Minutara\Minutara.exe"
sys.platform = "win32"
check("Windows app: data next to the app", config_mod._app_root() == Path(r"C:\Minutara\Minutara.exe").parent)
sys.platform = "darwin"

# ---- the Pocket drive appears under /Volumes ---------------------------------------------------

usb_ingest.VOLUMES = TMP / "Volumes"
(usb_ingest.VOLUMES / "Macintosh HD").mkdir(parents=True)
(usb_ingest.VOLUMES / "POCKET" / "RECORD").mkdir(parents=True)
check("Pocket drive found under /Volumes", usb_ingest.find_pocket_drive() == usb_ingest.VOLUMES / "POCKET" / "RECORD")

# ---- updates: the Mac download, from its release page ----------------------------------------------
import importlib  # noqa: E402


updater = importlib.reload(updater)
check("updates: look for the Mac download", updater.ASSET == "Minutara-macos.zip")
sys.executable = "/Applications/Minutara.app/Contents/MacOS/Minutara"
u = updater.Updater(config_mod.load(), app_root=TMP / "macapp")
check("updates: the app found from the running program", u.mac and u.bundle == Path("/Applications/Minutara.app"))
check("updates: where it can't replace itself, says what to do", u.can_apply is False
      and "Applications folder" in u.status()["reason"], u.status()["reason"])
try:
    u.install("1.0.40")
    check("updates: install explains", False)
except updater.UpdateError as e:
    check("updates: install explains", "Applications folder" in str(e))
(TMP / "Apps" / "Minutara.app").mkdir(parents=True)
u = updater.Updater(config_mod.load(), app_root=TMP / "macapp", bundle=TMP / "Apps" / "Minutara.app")
check("updates: installed in place on the Mac", u.can_apply is True and u.status()["can_install"] is True)

# ---- meeting detection: Core Audio's list of apps using the mic, via the helper ---------------------
from minutara import meetings  # noqa: E402

MIC = TMP / "mic-users.json"
os.environ["FAKE_MIC_FILE"] = str(MIC)


def using_mic(*procs):
    MIC.write_text(json.dumps([dict(pid=1000 + i, **p) for i, p in enumerate(procs)]))


ZOOM = {"bundle": "us.zoom.xos", "path": "/Applications/zoom.us.app/Contents/MacOS/zoom.us"}
TEAMS = {"bundle": "com.microsoft.teams2", "path": "/Applications/Microsoft Teams.app/Contents/MacOS/MSTeams"}
WEBEX = {"bundle": "Cisco-Systems.Spark", "path": "/Applications/Webex.app/Contents/MacOS/Webex"}
CHROME = {"bundle": "com.google.Chrome.helper", "path": "/Applications/Google Chrome.app/Contents/Frameworks/"
          "Google Chrome Framework.framework/Versions/1/Helpers/Google Chrome Helper.app/Contents/MacOS/Google Chrome Helper"}
SAFARI = {"bundle": "com.apple.WebKit.GPU", "path": "/System/Library/Frameworks/WebKit.framework/Versions/A/"
          "XPCServices/com.apple.WebKit.GPU.xpc/Contents/MacOS/com.apple.WebKit.GPU"}
OURS = {"bundle": "com.vandevs.minutara.audiotap", "path": "/Applications/Minutara.app/Contents/Frameworks/minutara-audiotap"}
mcfg = config_mod.load()
mcfg.meeting_apps = meetings.WIN_APPS     # saved before the Mac had detection
mcfg.meeting_browsers = False
watch = meetings.MacMicWatch(helper=helper)
mw = meetings.MeetingWatcher(mcfg, reader=watch, titles=meetings.window_titles)


def detected(*procs, settle=0.6):
    using_mic(*procs)
    time.sleep(settle)
    mw.tick()
    return mw.snapshot()["app"]


check("meetings: nothing using the mic", detected() == "")
check("meetings: Zoom picks up the mic", detected(ZOOM) == "Zoom", mw.snapshot())
check("meetings: the app's name in the log's list", "zoom.us (us.zoom.xos)" in mw.snapshot()["mic_users"],
      mw.snapshot()["mic_users"])
check("meetings: Zoom lets go: ended", detected() == "" and mw.snapshot()["ended"] == "Zoom")
mw.clear_ended()
check("meetings: new Teams", detected(TEAMS) == "Teams")
check("meetings: Webex", detected(WEBEX) == "Webex")
check("meetings: Minutara's own recording isn't a meeting", detected(OURS) == "")
check("meetings: a browser doesn't count unless switched on", detected(CHROME) == "")
mcfg.meeting_browsers = True
check("meetings: Chrome, when any web page counts", detected(CHROME) == "Chrome")
check("meetings: Safari (WebKit's process)", detected(SAFARI) == "Safari")
mcfg.meeting_browsers = False
check("meetings: the Windows app list carried over still works", meetings.patterns(meetings.WIN_APPS, False)
      == [p.strip() for p in meetings.MAC_APPS.split(",")])
first = watch.proc
first.kill()
first.wait()
check("meetings: the helper is restarted if it stops", detected(ZOOM, settle=0.3) == "Zoom"
      and watch.proc is not first and watch.proc.poll() is None)
watch.stop()
check("meetings: the helper stops with Minutara", first.poll() is not None)
broken = meetings.MeetingWatcher(mcfg, reader=meetings.MacMicWatch(helper=TMP / "nowhere"))
broken.tick()
check("meetings: a missing helper shows as a detection error", broken.snapshot()["error"] != ""
      and broken.snapshot()["app"] == "")
os.environ["MINUTARA_AUDIOTAP"] = str(TMP / "nowhere" / "minutara-audiotap")
meetings._mac_watch = meetings.MacMicWatch()
try:
    meetings.mic_users()
    check("meetings: without the helper, says why", False)
except RuntimeError as e:
    check("meetings: without the helper, says why", "meeting detection" in str(e) and "missing" in str(e), str(e))
os.environ["MINUTARA_AUDIOTAP"] = str(helper)
meetings._mac_watch = meetings.MacMicWatch()

# ---- the window ----------------------------------------------------------------------------------------

wv = types.ModuleType("webview")
plat = types.ModuleType("webview.platforms")
plat.cocoa = types.ModuleType("webview.platforms.cocoa")
sys.modules.update({"webview": wv, "webview.platforms": plat, "webview.platforms.cocoa": plat.cocoa})
check("window: opens natively on the Mac", window.available() == (True, "WKWebView"))
import subprocess  # noqa: E402

real_run = subprocess.run
subprocess.run = lambda *a, **k: types.SimpleNamespace(stdout="Dark\n")
check("window: follows dark mode", window._background() == "#1b1b1d")
subprocess.run = lambda *a, **k: types.SimpleNamespace(stdout="")
check("window: and light mode", window._background() == "#FFFFFF")

# ---- the server on a Mac ---------------------------------------------------------------------------------

OPENS = []
subprocess.run = lambda args, **k: OPENS.append(args) or types.SimpleNamespace(returncode=0)
cfg = config_mod.load()
app, rec = srv.create_app(cfg)
c = app.test_client()
H = {"X-Token": cfg.server_token}
conf = c.get("/api/config", headers=H).get_json()
check("api: tells the page it's a Mac", conf["platform"] == "darwin")
check("api: and that it can record their side", conf["system_audio"] == {"available": True, "reason": ""},
      str(conf["system_audio"]))
r = c.post("/api/export/open-folder", headers=H)
check("open folder: in Finder", r.status_code == 200 and OPENS and OPENS[-1][0] == "open"
      and OPENS[-1][1] == str(cfg.export_dir), str(OPENS))
subprocess.run = real_run
sys.frozen, sys.platform, sys.executable = saved
if saved[0] is None:
    del sys.frozen

print()
if failures:
    print(f"{len(failures)} FAILURE(S): {failures}")
    sys.exit(1)
print("ALL PASS")
