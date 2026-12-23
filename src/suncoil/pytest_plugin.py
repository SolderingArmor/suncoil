"""Pytest fixture ``chain``: a new local chain for each test.

Pytest finds it by itself once ``suncoil[client]`` is installed::

    def test_deposit(chain: LocalChain) -> None:
        bank = chain.load("bank.py")

``pytest --attack`` also attacks the programs while their tests run.
``pytest --attack --attack-known attacks.txt`` fails if a change works that is
not in this file; the first run writes it."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from .client import LocalChain
    from .client.attacks import Report

REPORT: pytest.StashKey[Report] = pytest.StashKey()


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("suncoil")
    group.addoption("--attack", action="store_true",
                    help="also try forged and damaged versions of each transaction of the tests")
    group.addoption("--attack-known", type=Path, metavar="FILE",
                    help="what may work, one per line, after you have read it; written if it does not exist")


@pytest.fixture
def chain(request: pytest.FixtureRequest) -> LocalChain:
    """A new, empty ``LocalChain``."""
    from .client import LocalChain

    new = LocalChain()
    if request.config.getoption("--attack"):
        from .client.attacks import Attacker, Report

        report = request.config.stash.setdefault(key=REPORT, default=Report())
        new.attacker = Attacker(chain=new, report=report)
    return new


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Problems, and what is not known, make the run fail."""
    report = session.config.stash.get(key=REPORT, default=None)
    if report is None or exitstatus != 0:
        return
    file: Path | None = session.config.getoption("--attack-known")
    if file is not None and file.exists():
        report.known = set(file.read_text(encoding="utf-8").splitlines())
    elif file is not None:
        file.write_text(data="".join(f"{line}\n" for line in sorted(report.worked)), encoding="utf-8")
    if report.problems or report.new:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter, config: pytest.Config) -> None:
    report = config.stash.get(key=REPORT, default=None)
    if report is None:
        return
    terminalreporter.section("attacks")
    for line in report.lines():
        terminalreporter.write_line(line)
