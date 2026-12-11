"""Entry point of deskagent-cli.exe (commands such as doctor, ask, backup, telegram run)."""

import sys

from deskagent.cli import main

if __name__ == "__main__":
    sys.exit(main())
