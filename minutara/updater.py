"""
updater.py — new versions straight from GitHub, and a way back.

Minutara's releases are on GitHub (github.com/nexusforce/minutara/releases),
each with a Minutara-windows.zip. This module:

  * checks which releases exist (once a day if allowed, or on request);
  * downloads the zip of the one you pick, checks it (size, and the SHA-256
    digest GitHub publishes for every release file), and unpacks it into
    updates/staged;
  * hands over to a small helper script (apply.cmd). A running program can't
    replace its own files on Windows, so Minutara quits; the helper waits
    for it to close, moves the current program files into updates/previous,
    moves the new ones in, and starts Minutara again. If anything fails it
    puts the old files back and starts the old version;
  * "Undo last update" swaps updates/previous back in the same way, with no
    download. Any other released version can be installed from the list too.

Only the program files are touched (Minutara.exe, minutara-cli.exe, their
.config files, _internal, README.md, LICENSE). Your notes, recordings,
transcripts, settings and the speech model are never moved.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import requests

from .config import APP_ROOT
from .log import get
from .version import VERSION

log = get("minutara.updater")

ASSET = "Minutara-macos.zip" if sys.platform == "darwin" else "Minutara-windows.zip"
API = os.environ.get("MINUTARA_UPDATE_API", "https://api.github.com").rstrip("/")
CHECK_EVERY_S = 20 * 3600
PROGRAM_FILES = ("_internal", "Minutara.exe", "minutara-cli.exe", "Minutara.exe.config",
                 "minutara-cli.exe.config", "README.md", "LICENSE")


class UpdateError(RuntimeError):
    """A problem worth showing as-is."""


def parse_version(v: str) -> tuple[int, ...] | None:
    """'v1.0.30' / '1.0.30-test' → (1, 0, 30); 'dev' → None."""
    m = re.match(r"^v?(\d+(?:\.\d+)*)", (v or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def _whats_new(body: str) -> str:
    """The changes part of a release's notes (GitHub's generated "What's
    Changed"), or the whole notes if there's no such part."""
    body = (body or "").replace("\r\n", "\n")
    m = re.search(r"^##+ What's Changed\s*$(.*?)(?=^##+ |\Z)", body, re.M | re.S | re.I)
    text = m.group(1) if m else body
    return text.strip()[:4000]


# The helper that swaps the files once Minutara has closed. Paths arrive as
# environment variables (no quoting trouble). Sleeps use ping: `timeout`
# refuses to run without a console.
APPLY_CMD = r"""@echo off
setlocal EnableExtensions
set "LOG=%MIN_UPD%\update.log"
set "RESULT=%MIN_UPD%\last-result.txt"
set "ITEMS=_internal Minutara.exe minutara-cli.exe Minutara.exe.config minutara-cli.exe.config README.md LICENSE"
set "SYS=%SystemRoot%\System32"
>>"%LOG%" echo.
>>"%LOG%" echo [%date% %time%] %MIN_ACTION% to %MIN_TO%: waiting for Minutara (pid %MIN_PID%) to close
set /a N=0
:wait
"%SYS%\tasklist.exe" /NH /FI "PID eq %MIN_PID%" 2>nul | "%SYS%\find.exe" "%MIN_PID%" >nul
if errorlevel 1 goto closed
set /a N+=1
if %N% GEQ 120 goto notclosed
"%SYS%\PING.EXE" -n 2 127.0.0.1 >nul
goto wait
:closed
"%SYS%\PING.EXE" -n 3 127.0.0.1 >nul
if exist "%MIN_BAK%" rmdir /s /q "%MIN_BAK%"
mkdir "%MIN_BAK%" || goto failed
for %%I in (%ITEMS%) do call :swap "%%I" || goto failed
if not exist "%MIN_APP%\Minutara.exe" goto failed
>"%RESULT%" echo ok %MIN_ACTION% %MIN_TO%
>>"%LOG%" echo [%date% %time%] done
rmdir /s /q "%MIN_SRC%" 2>nul
goto start
:notclosed
>>"%LOG%" echo [%date% %time%] Minutara didn't close; nothing was changed
>"%RESULT%" echo failed %MIN_ACTION% %MIN_TO% Minutara didn't close in time
goto start
:failed
>>"%LOG%" echo [%date% %time%] a file couldn't be moved; putting the previous version back
for %%I in (%ITEMS%) do call :restore "%%I"
>"%RESULT%" echo failed %MIN_ACTION% %MIN_TO% a program file was in use
:start
>>"%LOG%" echo [%date% %time%] starting Minutara
start "" /D "%MIN_APP%" "%MIN_APP%\Minutara.exe"
exit /b 0

:swap
if exist "%MIN_APP%\%~1" call :mv "%MIN_APP%\%~1" "%MIN_BAK%\%~1" || exit /b 1
if exist "%MIN_SRC%\%~1" call :mv "%MIN_SRC%\%~1" "%MIN_APP%\%~1" || exit /b 1
exit /b 0

:restore
if not exist "%MIN_BAK%\%~1" exit /b 0
if exist "%MIN_APP%\%~1" call :mv "%MIN_APP%\%~1" "%MIN_SRC%\%~1"
call :mv "%MIN_BAK%\%~1" "%MIN_APP%\%~1"
exit /b 0

:mv
set /a T=0
:mv_try
move /y "%~1" "%~2" >>"%LOG%" 2>&1 && exit /b 0
set /a T+=1
if %T% GEQ 10 exit /b 1
"%SYS%\PING.EXE" -n 2 127.0.0.1 >nul
goto mv_try
"""


def _launch_helper(script: Path, env: dict) -> None:
    """Start apply.cmd detached, with no window, so it outlives Minutara."""
    base = 0
    if sys.platform == "win32":
        base = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    cmd = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
    # Breaking away from a job keeps the helper alive when Minutara exits; some
    # setups forbid it, so fall back to a plain detached start.
    for flags in (base | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0), base):
        try:
            subprocess.Popen([cmd, "/d", "/c", str(script)], env=env, creationflags=flags,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True, cwd=str(script.parent))
            return
        except OSError as e:
            last = e
    raise UpdateError(f"Couldn't start the update helper: {last}")


class Updater:
    def __init__(self, cfg, busy=lambda: "", quit_app=None, app_root: Path | None = None,
                 can_apply: bool | None = None, launch=_launch_helper):
        self.cfg = cfg
        self.busy = busy
        self.quit_app = quit_app or (lambda: None)
        self.root = Path(app_root or APP_ROOT)
        self.dir = self.root / "updates"
        self.launch = launch
        self.can_apply = (getattr(sys, "frozen", False) and sys.platform == "win32") \
            if can_apply is None else can_apply
        self.lock = threading.Lock()
        self.releases: list[dict] = []
        self.checked_at = ""
        self.error = ""
        self.job = {"state": "idle", "version": "", "done": 0, "total": 0, "message": ""}
        self.state = self._load_state()
        self.last_result = self._read_result()
        self._stop = threading.Event()

    # -- remembered between runs
    def _load_state(self) -> dict:
        try:
            data = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        os.replace(tmp, self.dir / "state.json")

    def _read_result(self) -> dict:
        """What the helper reported after the last swap (read once, at start)."""
        f = self.dir / "last-result.txt"
        pending = self.state.get("pending")
        if not f.exists():
            return self.state.get("last_result") or {}
        try:
            words = f.read_text(encoding="utf-8", errors="replace").split(maxsplit=3)
        except OSError:
            words = []
        f.unlink(missing_ok=True)
        ok = bool(words) and words[0] == "ok"
        res = {"ok": ok, "action": words[1] if len(words) > 1 else "",
               "version": words[2] if len(words) > 2 else "",
               "reason": words[3].strip() if len(words) > 3 and not ok else "",
               "at": datetime.now().isoformat(timespec="seconds"), "shown": False}
        self._tidy_after(ok, pending or {})
        self.state.pop("pending", None)
        self.state["last_result"] = res
        try:
            self._save_state()
        except OSError:
            pass
        (log.info if ok else log.warning)("update helper reported: %s", " ".join(words) or "nothing")
        return res

    def _tidy_after(self, ok: bool, pending: dict) -> None:
        """Keep exactly one previous version to go back to, whatever happened."""
        d = self.dir
        older, rollback = d / "previous-old", d / "rollback"
        if ok:
            self.state["previous"] = pending.get("from", "")
            shutil.rmtree(older, ignore_errors=True)
            shutil.rmtree(rollback, ignore_errors=True)
        else:
            # The helper put the running version back; restore what we set aside.
            if not (d / "previous" / "Minutara.exe").exists():
                shutil.rmtree(d / "previous", ignore_errors=True)
                for keep in (rollback, older):
                    if (keep / "Minutara.exe").exists():
                        os.replace(keep, d / "previous")
                        break
            if pending.get("action") == "undo" and (d / "previous").exists():
                self.state["previous"] = pending.get("to", "")
            shutil.rmtree(older, ignore_errors=True)
            shutil.rmtree(rollback, ignore_errors=True)
        shutil.rmtree(d / "staged", ignore_errors=True)
        shutil.rmtree(d / "download", ignore_errors=True)
        if not (d / "previous" / "Minutara.exe").exists():
            self.state.pop("previous", None)

    # -- what's out there
    def check(self, force: bool = True) -> dict:
        repo = getattr(self.cfg, "update_repo", "") or "nexusforce/minutara"
        if not force and self.checked_at and \
                time.time() - self.state.get("checked", 0) < CHECK_EVERY_S:
            return self.status()
        try:
            r = requests.get(f"{API}/repos/{repo}/releases", params={"per_page": 30},
                             headers={"Accept": "application/vnd.github+json",
                                      "User-Agent": f"Minutara/{VERSION}"}, timeout=20)
        except requests.RequestException as e:
            self.error = f"Couldn't reach GitHub ({e.__class__.__name__}). Check your internet connection."
            log.warning("update check failed: %s", e)
            return self.status()
        if r.status_code != 200:
            self.error = f"GitHub said {r.status_code}" + (
                " (too many checks from this network; try again in an hour)" if r.status_code in (403, 429) else "")
            log.warning("update check: %s", self.error)
            return self.status()
        out = []
        for rel in r.json() if isinstance(r.json(), list) else []:
            if rel.get("draft") or rel.get("prerelease"):
                continue
            ver = parse_version(rel.get("tag_name", ""))
            asset = next((a for a in rel.get("assets") or [] if a.get("name") == ASSET), None)
            if not ver or not asset:
                continue
            out.append({"version": ".".join(map(str, ver)), "tag": rel.get("tag_name"),
                        "name": rel.get("name") or rel.get("tag_name"),
                        "published": rel.get("published_at", ""),
                        "notes": _whats_new(rel.get("body", "")),
                        "url": asset.get("browser_download_url", ""),
                        "size": int(asset.get("size") or 0),
                        "digest": asset.get("digest") or "",
                        "page": rel.get("html_url", "")})
        out.sort(key=lambda x: parse_version(x["version"]), reverse=True)
        with self.lock:
            self.releases, self.error = out, ""
            self.checked_at = datetime.now().isoformat(timespec="seconds")
        self.state["checked"] = time.time()
        try:
            self._save_state()
        except OSError:
            pass
        latest = out[0]["version"] if out else "none"
        log.info("update check: latest release %s (this is %s)", latest, VERSION)
        return self.status()

    def newer(self) -> dict | None:
        cur = parse_version(VERSION)
        if not cur or not self.releases:
            return None
        top = self.releases[0]
        return top if parse_version(top["version"]) > cur else None

    # -- background daily check
    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True, name="updates").start()

    def _loop(self) -> None:
        self._stop.wait(30)
        while not self._stop.is_set():
            if getattr(self.cfg, "update_check", True):
                try:
                    self.check(force=False)
                except Exception as e:
                    log.warning("update check failed: %s", e)
            self._stop.wait(3600)

    # -- installing
    def install(self, version: str) -> dict:
        """Download, check and unpack a release, then swap it in (Minutara restarts)."""
        if not self.can_apply:
            raise UpdateError(self.status()["reason"])
        why = self.busy()
        if why:
            raise UpdateError(f"Minutara is busy ({why}). Try again when it's done.")
        if self.job["state"] in ("downloading", "checking", "installing"):
            raise UpdateError("An update is already under way.")
        if not self.releases:
            self.check()
        rel = next((r for r in self.releases if r["version"] == version), None)
        if not rel:
            raise UpdateError(f"Version {version} isn't on the releases page.")
        self.job = {"state": "downloading", "version": version, "done": 0,
                    "total": rel["size"], "message": ""}
        threading.Thread(target=self._install, args=(rel,), daemon=True, name="update").start()
        return self.status()

    def _install(self, rel: dict) -> None:
        try:
            staged = self._download(rel)
            prev, older = self.dir / "previous", self.dir / "previous-old"
            shutil.rmtree(older, ignore_errors=True)
            if prev.exists():
                os.replace(prev, older)   # kept until the new version is confirmed working
            self._swap(staged, "update", rel["version"])
        except Exception as e:
            log.warning("update to %s failed: %s", rel["version"], e)
            self.job.update(state="failed", message=str(e))

    def _download(self, rel: dict) -> Path:
        dl = self.dir / "download"
        shutil.rmtree(dl, ignore_errors=True)
        dl.mkdir(parents=True, exist_ok=True)
        need = rel["size"] * 3 + 50_000_000
        if shutil.disk_usage(self.root).free < need:
            raise UpdateError(f"Not enough free disk space (about {need // 1_000_000} MB needed).")
        zpath = dl / ASSET
        h = hashlib.sha256()
        log.info("downloading Minutara %s (%d MB)", rel["version"], rel["size"] // 1_000_000)
        with requests.get(rel["url"], stream=True, timeout=60,
                          headers={"User-Agent": f"Minutara/{VERSION}"}) as r:
            if r.status_code != 200:
                raise UpdateError(f"The download failed (GitHub said {r.status_code}).")
            with open(zpath, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
                    h.update(chunk)
                    self.job["done"] += len(chunk)
        self.job["state"] = "checking"
        size = zpath.stat().st_size
        if rel["size"] and size != rel["size"]:
            raise UpdateError(f"The download isn't the expected size ({size} bytes, expected {rel['size']}). Try again.")
        if rel["digest"].startswith("sha256:") and h.hexdigest() != rel["digest"].split(":", 1)[1].lower():
            raise UpdateError("The download doesn't match the file GitHub published (checksum). Nothing was changed.")
        staged = self.dir / "staged"
        shutil.rmtree(staged, ignore_errors=True)
        with zipfile.ZipFile(zpath) as z:
            names = z.namelist()
            if any(n.startswith(("/", "\\")) or ".." in Path(n).parts for n in names):
                raise UpdateError("The download has unexpected paths in it. Nothing was changed.")
            z.extractall(dl / "unpacked")
        inner = dl / "unpacked" / "Minutara"
        if not (inner / "Minutara.exe").exists() or not (inner / "_internal").is_dir():
            raise UpdateError("The download doesn't look like a Minutara release. Nothing was changed.")
        os.replace(inner, staged)
        shutil.rmtree(dl, ignore_errors=True)
        return staged

    def undo(self) -> dict:
        """Swap back the version that was there before the last update."""
        if not self.can_apply:
            raise UpdateError("Updates install in the Windows app.")
        prev = self.state.get("previous")
        if not prev or not (self.dir / "previous" / "Minutara.exe").exists():
            raise UpdateError("There's no previous version kept on this computer.")
        why = self.busy()
        if why:
            raise UpdateError(f"Minutara is busy ({why}). Try again when it's done.")
        src = self.dir / "rollback"
        shutil.rmtree(src, ignore_errors=True)
        os.replace(self.dir / "previous", src)
        self.job = {"state": "installing", "version": prev, "done": 0, "total": 0, "message": ""}
        self._swap(src, "undo", prev)
        return self.status()

    def _swap(self, src: Path, action: str, to: str) -> None:
        self.job.update(state="installing", message="Minutara will close and reopen in a few seconds.")
        script = self.dir / "apply.cmd"
        script.write_text(APPLY_CMD.replace("\n", "\r\n"), encoding="ascii")
        env = dict(os.environ, MIN_APP=str(self.root), MIN_SRC=str(src), MIN_BAK=str(self.dir / "previous"),
                   MIN_UPD=str(self.dir), MIN_PID=str(os.getpid()), MIN_ACTION=action, MIN_TO=to)
        self.state["pending"] = {"action": action, "to": to, "from": VERSION,
                                 "at": datetime.now().isoformat(timespec="seconds")}
        self._save_state()
        log.info("%s to %s: handing over to the update helper; Minutara will restart", action, to)
        self.launch(script, env)
        self.quit_app()

    # -- for the app
    def status(self) -> dict:
        new = self.newer()
        prev = self.state.get("previous") if (self.dir / "previous" / "Minutara.exe").exists() else ""
        return {"current": VERSION, "can_install": self.can_apply,
                "reason": "" if self.can_apply else
                ("On a Mac, download the new version from its release page and replace "
                 "Minutara in Applications." if sys.platform == "darwin" else
                 "Updates install in the Windows app. Running from source, use git pull."),
                "auto_check": bool(getattr(self.cfg, "update_check", True)),
                "checked_at": self.checked_at, "error": self.error,
                "available": new["version"] if new else "", "latest": new,
                "releases": [{k: r[k] for k in ("version", "name", "published", "size", "page")}
                             for r in self.releases],
                "previous": prev, "job": dict(self.job), "last_result": self.last_result,
                "pid": os.getpid()}

    def mark_result_shown(self) -> None:
        if self.last_result:
            self.last_result["shown"] = True
            self.state["last_result"] = self.last_result
            try:
                self._save_state()
            except OSError:
                pass
