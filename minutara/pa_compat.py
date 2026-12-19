"""
pa_compat.py — the part of PyAudio's interface Minutara uses, on top of the
sounddevice library, for the Mac.

On Windows, Minutara records through PyAudioWPatch, which adds Windows'
"loopback" (recording what the speakers play). That library is Windows-only.
sounddevice ships its own copy of the same PortAudio engine for the Mac, so
this small adapter lets capture.py run unchanged there: same device lists,
same callback streams. The Mac has no loopback device: the other side of a
call comes from the system audio helper instead (capture._TapStream).
"""

from __future__ import annotations

import sounddevice as sd

paInt16 = 8          # PyAudio's constant for 16-bit samples
paContinue = 0       # what a callback returns to keep going
paWASAPI = 13        # Windows' audio system; never present here


class Stream:
    """A callback input stream that behaves like PyAudio's."""

    def __init__(self, rate: int, channels: int, device: int, frames: int, callback):
        def cb(indata, n, _time, status):
            # PyAudio hands bytes and a status number; so do we.
            callback(bytes(indata), n, {}, 1 if status else 0)

        self._s = sd.RawInputStream(samplerate=rate, channels=channels, dtype="int16",
                                    device=device, blocksize=frames, callback=cb)

    def start_stream(self) -> None:
        self._s.start()

    def stop_stream(self) -> None:
        self._s.stop()

    def close(self) -> None:
        self._s.close()

    def is_active(self) -> bool:
        return bool(self._s.active)


def _info(i: int, d) -> dict:
    return {"index": i, "name": str(d["name"]),
            "maxInputChannels": int(d["max_input_channels"]),
            "maxOutputChannels": int(d["max_output_channels"]),
            "defaultSampleRate": float(d["default_samplerate"]),
            "hostApi": int(d["hostapi"]), "isLoopbackDevice": False}


class PyAudio:
    def __init__(self):
        # Look again for devices plugged in since the last time (a headset).
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass

    def get_device_count(self) -> int:
        return len(sd.query_devices())

    def get_device_info_by_index(self, i: int) -> dict:
        return _info(i, sd.query_devices(i))

    def get_default_input_device_info(self) -> dict:
        d = sd.query_devices(kind="input")
        i = d.get("index") if isinstance(d, dict) else None
        if i is None:
            i = next(n for n, x in enumerate(sd.query_devices()) if x["name"] == d["name"])
        return _info(int(i), d)

    def get_host_api_info_by_index(self, i: int) -> dict:
        h = sd.query_hostapis(i)
        return {"index": i, "name": str(h["name"]),
                "defaultInputDevice": h.get("default_input_device", -1),
                "defaultOutputDevice": h.get("default_output_device", -1)}

    def get_host_api_info_by_type(self, _type: int) -> dict:
        raise OSError("WASAPI exists only on Windows")

    def get_loopback_device_info_generator(self):
        return iter(())

    def open(self, format: int = paInt16, channels: int = 1, rate: int = 48000,
             input: bool = True, input_device_index: int | None = None,
             frames_per_buffer: int = 480, stream_callback=None) -> Stream:
        if format != paInt16 or not input or stream_callback is None:
            raise ValueError("only 16-bit callback input streams are supported")
        return Stream(int(rate), int(channels), input_device_index, int(frames_per_buffer),
                      stream_callback)

    def terminate(self) -> None:
        pass
