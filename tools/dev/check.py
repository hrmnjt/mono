"""`mono dev check`: what a pull request is held to, run here.

The lint, the format check, every test, `sh -n install.sh`, and shellcheck where there
is one. It ends by saying plainly what was skipped and how to run it, and fails when
anything failed. The tests run on invented data only, so all of its output is safe to
paste.
"""

import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from tools.dev import checkout

NO_SHELLCHECK = (
    "shellcheck is not installed, so install.sh was only read by sh. With it installed: "
    "shellcheck --shell=sh install.sh"
)


def ran(*asked: str) -> bool:
    """Run one check in the checkout, its output going straight to the terminal."""
    print(f"\n$ {' '.join(asked)}", flush=True)
    return subprocess.run(asked, cwd=checkout.ROOT, check=False).returncode == 0


def tests() -> tuple[bool, str, Counter]:
    """Every test: whether they passed, the count in words, and why any were skipped."""
    with tempfile.TemporaryDirectory(prefix="mono-check-") as folder:
        results = Path(folder) / "tests.xml"
        passed = ran(sys.executable, "-m", "pytest", f"--junitxml={results}")
        try:
            suite = ElementTree.parse(results).getroot().find("testsuite")
        except (OSError, ElementTree.ParseError):
            suite = None
    if suite is None:
        return False, "the tests did not run", Counter()
    skipped = Counter(
        (case.find("skipped").get("message") or "no reason was given").strip()
        for case in suite.iter("testcase")
        if case.find("skipped") is not None
    )
    count = {name: int(suite.get(name, 0)) for name in ("tests", "failures", "errors", "skipped")}
    bad = count["failures"] + count["errors"]
    good = count["tests"] - bad - count["skipped"]
    return passed, f"{good} passed, {bad} failed, {count['skipped']} skipped", skipped


def main() -> int:
    python = sys.executable
    done = {
        "lint": ran(python, "-m", "ruff", "check", "."),
        "format": ran(python, "-m", "ruff", "format", "--check", "."),
    }
    done["tests"], counted, skipped = tests()
    done["sh -n install.sh"] = ran("sh", "-n", "install.sh")
    if shutil.which("shellcheck"):
        done["shellcheck"] = ran("shellcheck", "--shell=sh", "install.sh")
    else:
        skipped[NO_SHELLCHECK] += 1

    print("\nmono dev check")
    for name, passed in done.items():
        print(
            f"  {'ok    ' if passed else 'FAILED'}  {name}"
            + (f": {counted}" if name == "tests" else "")
        )
    if skipped:
        print("\nSkipped, so not checked here. A pull request runs all of it:")
        for reason, times in skipped.items():
            print(f"  {times} x  {reason}")
    failed = [name for name, passed in done.items() if not passed]
    print(f"\n{'FAILED: ' + ', '.join(failed) if failed else 'Everything that ran passed.'}")
    return 1 if failed else 0
