"""Module execution entrypoint: python -m citeprobe."""

from __future__ import annotations

import sys

from citeprobe.cli import main

if __name__ == "__main__":
    sys.exit(main())
