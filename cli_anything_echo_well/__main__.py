"""So that `python -m cli_anything_echo_well ...` works like the installed
entry point."""

import sys

from .cli import run

if __name__ == "__main__":
    try:
        sys.exit(run())
    except KeyboardInterrupt:
        sys.exit(130)
