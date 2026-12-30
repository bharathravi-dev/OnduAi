import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_every_case_of_the_specification_names_tests_that_exist():
    listed = (ROOT / "docs/test-cases.md").read_text(encoding="utf-8")
    cases = dict(re.findall(r"^\| (TC-\d{3}) \|.*?\| ([^|]+) \|$", listed, re.M))
    assert sorted(cases) == [f"TC-{n:03}" for n in range(1, 26)]
    known = set()
    for file in (ROOT / "backend/tests").rglob("test_*.py"):
        known |= set(re.findall(r"^def (test_\w+)", file.read_text(encoding="utf-8"), re.M))
    for case, tests in cases.items():
        named = re.findall(r"`([^`]+)`", tests)
        assert named, case
        for name in named:
            assert name in known or (ROOT / name).is_file(), f"{case}: {name}"
