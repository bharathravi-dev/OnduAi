"""The dashboard's types come from a saved copy of the API description. The copy must not fall behind."""

import runpy
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "export_openapi.py"


def test_the_saved_api_description_is_current():
    script = runpy.run_path(str(SCRIPT))
    assert script["TARGET"].read_text() == script["document"](), "Run `make types`"
