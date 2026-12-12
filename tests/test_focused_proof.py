"""Bootstrap the proof runner without relying on format implementation code."""
from pathlib import Path
import subprocess
import sys


RUNNER = Path(__file__).resolve().parents[1] / "tools/focused_proof.py"


def test_runner_requires_a_real_pass_for_each_selector(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_sample.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('n', [1, 2])\n"
        "def test_yes(n): assert n == 1\n"
        "def test_no(): assert False\n"
        "def test_skip(): pytest.skip()\n"
    )
    good = "tests/test_sample.py::test_yes[1]"
    for selection in [good, good + " tests/test_sample.py::test_skip",
                      good + " tests/test_sample.py::test_no", "tests/test_sample.py::test_missing",
                      "", "--help", "../test_sample.py", good + " " + good]:
        result = subprocess.run([sys.executable, RUNNER, selection], cwd=tmp_path,
                                capture_output=True, text=True)
        assert (result.returncode == 0) == (selection == good), result.stdout + result.stderr
