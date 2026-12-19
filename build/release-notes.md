## Install on Windows

1. Download **Minutara-windows.zip** below.
2. Right-click the zip → **Properties** → tick **Unblock** → OK. (Optional, but it saves a Windows warning.)
3. Extract it somewhere permanent, such as `C:\Minutara` or a USB stick.
4. Double-click **Minutara.exe**.

The first time, Windows may say "Windows protected your PC" because the app isn't code-signed. Click **More info → Run anyway**. Windows Firewall will also ask once: allow it on **Private** networks, so your phone can reach the remote.

Your settings, notes and recordings are stored next to Minutara.exe, and a readable copy of every meeting is kept in its `Meeting notes` folder. **Does your Minutara have “Check for updates” in Settings → About?** Then update from inside the app: Settings → About → Check for updates (and Undo last update if something's wrong). Otherwise, to update by hand: quit Minutara, delete `Minutara.exe`, `minutara-cli.exe` and the `_internal` folder, then extract the zip into the folder that contains your Minutara folder. Your data stays.

**Coming from Scribe** (this app's earlier name, up to 1.0.21): rename your `Scribe` folder to `Minutara`, delete `Scribe.exe`, `scribe-cli.exe` and `_internal` inside it, then extract this zip next to it. Your meetings and settings carry over; re-pin Minutara.exe to the taskbar.

Runs on 64-bit Windows 10/11, including ARM laptops (through Windows' built-in x64 emulation). The first transcription downloads the speech model (~500 MB for `small.en`).

Something not working? Run `minutara-cli.exe doctor` in the folder: it checks every part Minutara needs and says which one failed.

## Install on a Mac (early version)

Apple Silicon (M1 or later), macOS 13 or newer (14.2 or newer to record the other side of calls).

1. Download **Minutara-macos.zip** below and double-click it to unzip.
2. Drag **Minutara** into **Applications** and open it.
3. macOS can't check it for malicious software (it isn't notarized yet): click **Done**, then **System Settings → Privacy & Security → Open Anyway**. Once only.
4. Allow the microphone, and on macOS 14.2 or later **system audio recording**, when the first recording asks. (Missed it? System Settings → Privacy & Security → Screen & System Audio Recording → turn Minutara on under System Audio Recording Only.)

On macOS 14.2 or later Minutara records both sides of a call: your microphone, and what your Mac plays (any app, speakers or headphones). It notices meetings (Zoom, Teams, Webex, FaceTime) and offers to record, shows the floating recorder over your call, and updates itself from Settings → About, with Undo (keep it in Applications; macOS may ask for its permissions again after an update). On macOS 13 to 14.1 it records the microphone only; update there by replacing Minutara in Applications. Your data stays in `~/Library/Application Support/Minutara`.
