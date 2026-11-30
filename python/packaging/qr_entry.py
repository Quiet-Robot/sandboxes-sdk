"""Entry point for the standalone `qr` binaries (built with PyInstaller)."""

import sys

from quietrobot_sandboxes.cli import main

if __name__ == "__main__":
    sys.exit(main())
