"""Run focused proof from the repository root using one pytest session per selector."""
from pathlib import Path
import re
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SELECTOR = re.compile(r"tests/(?:[A-Za-z0-9_-]+/)*test_[A-Za-z0-9_]+\.py(?:::[A-Za-z0-9_]+(?:\[[A-Za-z0-9_.:-]+\])?)*")


def selectors(value):
    items = value.split(" ")
    if len(value) > 1024 or len(items) != len(set(items)):
        raise ValueError("Expected distinct selectors in at most 1024 characters")
    for item in items:
        if not SELECTOR.fullmatch(item):
            raise ValueError("Expected a test file or node under tests/")
        path = Path(item.split("::")[0])
        if not path.is_file() or path.resolve() != Path.cwd() / path:
            raise ValueError("Missing or linked test file")
    return items


class Witness:
    passed = False

    def pytest_runtest_logreport(self, report):
        if report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
            self.passed = True


def prove(item):
    witness = Witness()
    result = pytest.main(["-q", "--", item], plugins=[witness])
    if result != pytest.ExitCode.OK or not witness.passed:
        sys.exit(f"Proof failed or no test passed for {item}")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--one":
        prove(selectors(sys.argv[2])[0])
    elif len(sys.argv) == 2:
        for item in selectors(sys.argv[1]):
            subprocess.run([sys.executable, __file__, "--one", item], check=True)
    else:
        sys.exit("Pass a single string containing space-separated selectors")
