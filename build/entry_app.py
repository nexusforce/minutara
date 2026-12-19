"""Minutara.exe — double-click to open the app.

Built without a console window. With no arguments it starts the engine and
opens the app window; with arguments it runs that command (its output goes
to minutara.log, since there's no console — use minutara-cli.exe for a terminal).
"""

import multiprocessing
import sys

from minutara.main import main

# A library's helper process (multiprocessing's resource tracker) starts this
# same program again with its own arguments; let it run instead of the app.
multiprocessing.freeze_support()

# Finder may add a "-psn_…" process argument on older macOS; it isn't a command.
sys.argv = [a for a in sys.argv if not a.startswith("-psn_")]
if len(sys.argv) == 1:
    sys.argv += ["serve", "--open"]
main()
