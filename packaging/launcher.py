"""Entry point used by PyInstaller."""

import sys

from tunnel_bee.app import main

if __name__ == "__main__":
    sys.exit(main())
