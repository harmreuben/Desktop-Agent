"""Entry point: ``python -m deskagent <command>``."""

import sys

from deskagent.cli import main

if __name__ == "__main__":
    sys.exit(main())
