"""Run Scrapling shadow-pilot tests. Usage: python scraper/shadow/tests/run_tests.py

Fixture and isolation tests that do not need a Scrapling runtime always run.
Parser / adaptive tests are skipped (not deleted) when Scrapling is not installed.
This runner is optional and local-only; no scheduled Actions job installs Scrapling
just to keep these tests.
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from testing_support import OptionalScraplingSkip  # noqa: E402
from test_shadow_guard import (  # noqa: E402
    test_committed_baseline_and_log,
    test_observation_refuses_to_overwrite_baseline,
    test_runtime_does_not_touch_catalog,
    test_shadow_workflow_isolation,
    test_static_scan_no_production_writes,
)


def _load_scrapling_tests():
    try:
        from test_adaptive import test_adaptive_drift_and_decoy
        from test_shadow_cic import test_cic_titles_from_fixture
        from test_shadow_hkgbc import test_hkgbc_rejects_badges_and_keeps_titles
        from test_shadow_hkie_cpd import test_hkie_card_scope_pairs
    except ImportError as exc:
        return None, exc
    return [
        test_cic_titles_from_fixture,
        test_hkie_card_scope_pairs,
        test_hkgbc_rejects_badges_and_keeps_titles,
        test_adaptive_drift_and_decoy,
    ], None


def main() -> int:
    skipped = 0
    tests, err = _load_scrapling_tests()
    if tests is None:
        print("SKIPPED Scrapling-runtime fixture tests (optional dependency not installed):", err)
        skipped = 4
    else:
        for fn in tests:
            fn()

    test_static_scan_no_production_writes()
    try:
        test_runtime_does_not_touch_catalog()
    except OptionalScraplingSkip as exc:
        print(f"SKIPPED test_runtime_does_not_touch_catalog: {exc}")
        skipped += 1
    test_shadow_workflow_isolation()
    test_observation_refuses_to_overwrite_baseline()
    test_committed_baseline_and_log()
    if skipped:
        print(f"Scrapling shadow tests passed ({skipped} Scrapling-runtime tests skipped)")
    else:
        print("All Scrapling shadow tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
