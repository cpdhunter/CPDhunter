"""Deterministic helpers for scraper tests.

Production fetch.clean() still uses the real Asia/Hong_Kong date when
`today` is omitted. Tests pass an explicit reference date so fixtures do
not expire merely because calendar time advances.
"""
from __future__ import annotations

import datetime as dt
import sys


# Fixed Asia/Hong_Kong reference date for clean() windows in tests.
# 2026-11-01 keeps existing November 2026 fixture events inside the keep
# window (CIPHE 2026-11-11, TQM 2026-11-13, HKIE 2026-11-16, OSHC 2026-11-17)
# and still leaves mid-2027 TQM rows outside the 180-day horizon.
REFERENCE_TODAY = dt.date(2026, 11, 1)


def clean(e, src, rejects, today=REFERENCE_TODAY):
    from fetch import clean as production_clean

    return production_clean(e, src, rejects, today=today)


class OptionalScraplingSkip(Exception):
    """Script-style runners treat this as an explicit optional-dependency SKIP."""


def skip_if_no_scrapling(*, module_level: bool = False):
    """Skip the current test or module when the optional Scrapling runtime is absent.

    Reports an explicit SKIP instead of a ModuleNotFoundError.
    """
    try:
        import scrapling  # noqa: F401
        return
    except ImportError as exc:
        reason = f"optional Scrapling dependency not installed: {exc}"
        if "pytest" in sys.modules:
            import pytest

            pytest.skip(reason, allow_module_level=module_level)
        print(f"SKIPPED ({reason})")
        if module_level:
            raise SystemExit(0)
        raise OptionalScraplingSkip(reason)
