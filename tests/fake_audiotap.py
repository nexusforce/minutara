"""Stands in for minutara-audiotap (build/audiotap/main.swift) in the tests:
the same output (one JSON line, then 16-bit mono samples in real time) and
the same way of stopping (end of stdin). FAKE_TAP picks what it does:
tone (a 1 kHz tone), silent (no permission), fail (can't create the tap),
hang (never answers)."""
import json
import os
import sys
import threading
import time

import numpy as np

mode = os.environ.get("FAKE_TAP", "tone")

# Meeting detection: the apps "using the microphone" are read from a JSON file.
if "--mic-users" in sys.argv or "--watch-mic" in sys.argv:
    src = os.environ.get("FAKE_MIC_FILE", "")

    def current():
        try:
            with open(src) as f:
                return json.dumps(json.load(f), sort_keys=True)
        except (OSError, ValueError):
            return "[]"

    if "--mic-users" in sys.argv:
        print(current(), flush=True)
        sys.exit(0)
    threading.Thread(target=lambda: (sys.stdin.buffer.read(), os._exit(0)), daemon=True).start()
    last = None
    while True:
        now = current()
        if now != last:
            print(now, flush=True)
            last = now
        time.sleep(0.1)
if mode == "fail":
    sys.stderr.write("couldn't create the system audio tap (-4)\n")
    sys.exit(3)
if mode == "hang":
    time.sleep(60)
    sys.exit(0)

RATE = 48000
out = sys.stdout.buffer
out.write((json.dumps({"rate": RATE, "channels": 1, "format": "s16le",
                       "source": "MacBook Pro Speakers"}) + "\n").encode())
out.flush()
if "--check" in sys.argv:
    sys.exit(0)

stop = threading.Event()
threading.Thread(target=lambda: (sys.stdin.buffer.read(), stop.set()), daemon=True).start()
block = RATE // 100   # 10 ms, like a Core Audio cycle
t = np.arange(block) / RATE
chunk = (0.3 * np.sin(2 * np.pi * 1000 * t) * 32767).astype(np.int16)
if mode == "silent":
    chunk[:] = 0
start, n = time.monotonic(), 0
while not stop.is_set():
    try:
        out.write(chunk.tobytes())
        out.flush()
    except (BrokenPipeError, OSError):
        break
    n += 1
    time.sleep(max(0.0, start + n * block / RATE - time.monotonic()))
