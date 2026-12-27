"""Portable launch entry. CLI arguments override the double-click defaults."""

import sys

from handrail.cli import main


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["serve", "--open-browser"]))
