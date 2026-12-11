"""Entry point of DeskAgent.exe (the desktop app, no console window)."""

import sys

from deskagent.cli import main

if __name__ == "__main__":
    sys.exit(main(["app"] if len(sys.argv) == 1 else sys.argv[1:]))
