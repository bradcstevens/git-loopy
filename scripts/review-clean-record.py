#!/usr/bin/env python3
"""Compatibility entry point for the receipt helper bundled with next."""

from pathlib import Path
from runpy import run_path


_helper = Path(__file__).resolve().parents[1] / "skills/setup-git-loopy-skills/scripts/review-clean-record.py"
_api = run_path(str(_helper))
record = _api["record"]
valid_head = _api["valid_head"]
matching_record = _api["matching_record"]
main = _api["main"]


if __name__ == "__main__":
    raise SystemExit(main())
