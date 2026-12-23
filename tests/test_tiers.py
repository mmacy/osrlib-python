"""The fast and slow tiers that `tests/conftest.py` sets up."""

from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

CONFTEST = Path(__file__).with_name("conftest.py").read_text(encoding="utf-8")

SUITE = """
import time

import pytest


def test_quick():
    pass


@pytest.mark.slow
def test_marked():
    time.sleep(0.05)
"""


@pytest.fixture
def suite(pytester: pytest.Pytester) -> pytest.Pytester:
    pytester.makeconftest(CONFTEST)
    pytester.makeini("[pytest]\nmarkers = slow: takes seconds to run\n")
    pytester.makepyfile(SUITE)
    return pytester


def test_a_plain_run_skips_the_slow_tier(suite: pytest.Pytester):
    suite.runpytest().assert_outcomes(passed=1, skipped=1)


def test_slow_runs_both_tiers(suite: pytest.Pytester):
    suite.runpytest("--slow").assert_outcomes(passed=2)


def test_a_slow_test_may_run_past_the_limit(suite: pytest.Pytester):
    result = suite.runpytest("--slow", "--max-fast-seconds=0.01")
    result.assert_outcomes(passed=2)
    assert result.ret == pytest.ExitCode.OK


def test_a_fast_test_past_the_limit_fails_the_run(suite: pytest.Pytester):
    suite.makepyfile(test_long="import time\n\n\ndef test_unmarked():\n    time.sleep(0.05)\n")
    result = suite.runpytest("--slow", "--max-fast-seconds=0.01")
    result.assert_outcomes(passed=3)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        ["*fast tests over 0.01 seconds*", "*test_long.py::test_unmarked", "*pytest.mark.slow*"]
    )
