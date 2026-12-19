# PyInstaller spec for the Mac — builds dist/Minutara.app (Apple Silicon).
#
# Build:  python build/make_icon.py && python -m PyInstaller build/minutara-mac.spec --noconfirm --clean
# (GitHub Actions does this on every pull request and release.)
#
# The app reads and writes nothing inside itself: its data lives in
# ~/Library/Application Support/Minutara (see config._app_root), so the
# bundle can be replaced whole on update. Run it from a terminal for the
# command line: Minutara.app/Contents/MacOS/Minutara doctor

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent  # noqa: F821  (SPECPATH is provided by PyInstaller)
ICON = ROOT / "build" / "minutara.icns"
VERSION = {}
exec((ROOT / "minutara" / "version.py").read_text(), VERSION)
VERSION = VERSION["VERSION"]
SHORT = VERSION.split("-")[0] if VERSION[0].isdigit() else "0.0.0"

datas = [(str(ROOT / "minutara" / "web"), "minutara/web")]
binaries = []
# The system-audio helper (their side of calls), built from build/audiotap first:
#   swiftc -O -target arm64-apple-macos14.2 build/audiotap/main.swift -o build/minutara-audiotap
TAP = ROOT / "build" / "minutara-audiotap"
if TAP.exists():
    binaries.append((str(TAP), "."))
else:
    print("minutara-mac.spec: build/minutara-audiotap not built; the app will record the mic only")
hiddenimports = collect_submodules("minutara") + [
    "qrcode.image.svg", "webview.platforms.cocoa",
    "objc", "Foundation", "AppKit", "WebKit", "Quartz", "Security", "UniformTypeIdentifiers"]

# Libraries that load native code, models or data files at runtime: bring everything.
for pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "av", "soundfile",
            "_soundfile_data", "sounddevice", "_sounddevice_data", "tokenizers", "webview"):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:
        print(f"minutara-mac.spec: skipping {pkg}: {e}")

for dist in ("faster-whisper", "ctranslate2", "huggingface-hub", "tokenizers", "tqdm",
             "requests", "packaging", "filelock", "numpy", "anthropic", "openai",
             "httpx", "pydantic", "flask", "werkzeug", "jinja2", "qrcode", "pywebview",
             "sounddevice"):
    try:
        datas += copy_metadata(dist)
    except Exception:
        pass

a = Analysis(  # noqa: F821
    [str(ROOT / "build" / "entry_app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "torch", "tensorflow",
              "pyaudiowpatch", "pycaw", "comtypes", "pythonnet", "clr_loader"],
    noarchive=False,
)
exe = EXE(  # noqa: F821
    PYZ(a.pure),  # noqa: F821
    a.scripts,
    [],
    exclude_binaries=True,
    name="Minutara",
    console=False,
    argv_emulation=False,
    target_arch="arm64",
    icon=str(ICON) if ICON.exists() else None,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Minutara", upx=False)  # noqa: F821
app = BUNDLE(  # noqa: F821
    coll,
    name="Minutara.app",
    icon=str(ICON) if ICON.exists() else None,
    bundle_identifier="com.vandevs.minutara",
    version=SHORT,
    info_plist={
        "CFBundleName": "Minutara",
        "CFBundleDisplayName": "Minutara",
        "CFBundleShortVersionString": SHORT,
        "CFBundleVersion": SHORT,
        "LSMinimumSystemVersion": "13.0",
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription":
            "Minutara records your microphone during the meetings you choose to record. "
            "Recordings stay on your Mac.",
        "NSAudioCaptureUsageDescription":
            "Minutara records what your Mac plays (the other side of your calls) during the "
            "meetings you choose to record. Recordings stay on your Mac.",
        "NSHumanReadableCopyright": "Copyright © 2026 Armando Hechavarria (VanDevs). MIT License.",
    },
)
