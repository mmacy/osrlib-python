"""The suite's two tiers, and the time limit that keeps the fast one fast.

A plain `pytest` run is the fast tier: it skips every test marked `slow`. The slow tier holds the tests that
earn their coverage with seconds of work, such as the sweeps that corrupt every field of a save, the fuzzers that
play a session for each example, and the build of the documentation site. `--slow` runs both tiers, and CI and
the release workflow pass it.

`--max-fast-seconds` fails the run when a test in the fast tier takes longer than the limit. CI passes it, so
a new test that is slow arrives marked `slow` or doesn't arrive.
"""

import pytest

SLOW = "slow"


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("osrlib")
    group.addoption("--slow", action="store_true", default=False, help="Also run the tests marked slow.")
    group.addoption(
        "--max-fast-seconds",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Fail the run when a test that isn't marked slow takes longer than this.",
    )


def pytest_configure(config: pytest.Config) -> None:
    limit = config.getoption("--max-fast-seconds")
    # A pytest-xdist worker sends each report to the process that started it, and that process keeps the count.
    if limit is not None and not hasattr(config, "workerinput"):
        config.pluginmanager.register(_FastLimit(limit), "osrlib-fast-limit")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--slow"):
        return
    skip = pytest.mark.skip(reason="the slow tier: pass --slow to run it")
    for item in items:
        if item.get_closest_marker(SLOW) is not None:
            item.add_marker(skip)


class _FastLimit:
    """Collects the fast-tier tests whose call ran past the limit, and fails the run when there are any."""

    def __init__(self, limit: float) -> None:
        self.limit = limit
        self.over: list[tuple[float, str]] = []

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        # A report's keywords hold its markers, and they come through from a worker.
        if report.when == "call" and SLOW not in report.keywords and report.duration > self.limit:
            self.over.append((report.duration, report.nodeid))

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if self.over and exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        if not self.over:
            return
        terminalreporter.section(f"fast tests over {self.limit:g} seconds", red=True, bold=True)
        for seconds, nodeid in sorted(self.over, reverse=True):
            terminalreporter.write_line(f"{seconds:.2f}s {nodeid}")
        terminalreporter.write_line("Make each of these faster, or mark it with @pytest.mark.slow.")
