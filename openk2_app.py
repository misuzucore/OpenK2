"""Entry point for OpenK2 standalone desktop application."""

import os
import sys

from openk2.gui import run_app


def main() -> int:
    if getattr(sys, "frozen", False):
        base_dir = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))
    return run_app(base_dir=base_dir)


if __name__ == "__main__":
    raise SystemExit(main())
