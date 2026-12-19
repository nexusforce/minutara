"""The Mac version's own code paths, run here with a fake sounddevice: the
PyAudio adapter, recording your microphone without a loopback device, the
data folder in Application Support, the Pocket drive under /Volumes,
updates pointing at the download page, and the window on the Mac."""
import json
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

d = capture.list_input_devices()
check("devices: each microphone once, no speakers to pick", d["mics"] == ["MacBook Pro Microphone", "AirPods Pro"]
      and d["speakers"] == [] and d["default"] == "MacBook Pro Microphone", str(d))
check("devices: chosen microphone found by name", capture._pick_mic(p, "airpods")["name"] == "AirPods Pro")
try:
    capture._find_loopback(p)
    check("their side: explained", False)
except RuntimeError as e:
    check("their side: explained", "only your microphone is recorded" in str(e))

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
check("record: their side silent for now", np.abs(pcm[:, 1]).max() == 0)
check("record: the chosen microphone, at its own rate", OPENED[-1].device == 2 and OPENED[-1].rate == 24000)
check("record: no stream left running", not any(s.active for s in OPENED))

# ---- where the Mac app keeps its data -------------------------------------------------------
# Load everything that touches the network before pretending to be a Mac
# (Python's web library would look for the Mac's proxy settings).
import urllib.request  # noqa: E402,F401

import requests  # noqa: E402,F401

from minutara import config as config_mod, server as srv, updater, usb_ingest, window  # noqa: E402,F811

home = TMP / "home"
saved = (getattr(sys, "frozen", None), sys.platform, sys.executable)
import os  # noqa: E402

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
u = updater.Updater(config_mod.load(), app_root=TMP / "macapp")
check("updates: not installed in place on the Mac (yet)", u.can_apply is False
      and "download the new version" in u.status()["reason"])
try:
    u.install("1.0.40")
    check("updates: install explains", False)
except updater.UpdateError as e:
    check("updates: install explains", "release page" in str(e))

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
