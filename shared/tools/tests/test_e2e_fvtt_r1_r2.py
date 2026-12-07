"""Opaque-box 4-tier E2E test entrypoint for `mods/fvtt-world-importer/` R1/R2/R3.

Usage:
  python shared/tools/tests/test_e2e_fvtt_r1_r2.py --smoke -v
  python shared/tools/tests/test_e2e_fvtt_r1_r2.py --tier 1 -v
  python shared/tools/tests/test_e2e_fvtt_r1_r2.py --tier 1 2 3 4 -v
  python -m unittest discover -s shared/tools/tests -p "test_e2e_fvtt_r1_r2.py"
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import unittest

TESTS_DIR = Path(__file__).resolve().parent
TOOLS_DIR = TESTS_DIR.parent
for p in (str(TESTS_DIR), str(TOOLS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from e2e_fvtt_r1_r2.tier0_smoke import Tier0R1R2SmokeTests  # noqa: E402
from e2e_fvtt_r1_r2.tier1_features import Tier1R1R2FeatureTests  # noqa: E402
from e2e_fvtt_r1_r2.tier2_boundaries import Tier2R1R2BoundaryTests  # noqa: E402
from e2e_fvtt_r1_r2.tier3_combinations import Tier3R1R2CombinationTests  # noqa: E402
from e2e_fvtt_r1_r2.tier4_workloads import Tier4R1R2WorkloadTests  # noqa: E402


_TIER_CLASSES: dict[int, type[unittest.TestCase]] = {
    0: Tier0R1R2SmokeTests,
    1: Tier1R1R2FeatureTests,
    2: Tier2R1R2BoundaryTests,
    3: Tier3R1R2CombinationTests,
    4: Tier4R1R2WorkloadTests,
}


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str) -> unittest.TestSuite:
    """Custom unittest loader supporting `FUVTT_E2E_R1_R2_TIERS` (or `FUVTT_E2E_TIERS`)."""
    raw_env = os.environ.get("FUVTT_E2E_R1_R2_TIERS", "").strip()
    if not raw_env:
        raw_env = os.environ.get("FUVTT_E2E_TIERS", "").strip()
    if raw_env:
        selected = sorted({int(x.strip()) for x in raw_env.split(",") if x.strip()})
    else:
        selected = [0, 1, 2, 3, 4]

    suite = unittest.TestSuite()
    for tier_num in selected:
        cls = _TIER_CLASSES.get(tier_num)
        if cls is not None:
            suite.addTests(loader.loadTestsFromTestCase(cls))
    return suite


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--smoke", action="store_true", help="Run Tier 0 R1/R2 harness & probe smoke checks only.")
    parser.add_argument(
        "--tier",
        nargs="+",
        type=int,
        action="append",
        default=[],
        help="Select E2E tier(s) 1..4 to execute (always includes Tier 0 smoke).",
    )
    known, remaining = parser.parse_known_args(argv)

    if known.smoke:
        selected = [0]
    elif known.tier:
        tiers = {t for group in known.tier for t in group}
        selected = sorted({0} | tiers)
    else:
        selected = [0, 1, 2, 3, 4]

    os.environ["FUVTT_E2E_R1_R2_TIERS"] = ",".join(str(t) for t in selected)
    program = unittest.main(
        module=__name__,
        argv=[sys.argv[0], *remaining],
        exit=False,
    )
    return 0 if program.result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(_main())
