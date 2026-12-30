"""Write the API description that the dashboard's types are generated from."""

import json
from pathlib import Path

from app.config import Settings
from app.main import create_app

TARGET = Path(__file__).resolve().parents[2] / "frontend" / "openapi.json"


def document() -> str:
    app = create_app(Settings(database_url="postgresql+psycopg://x:x@localhost/x", fixture_auth_secret="x" * 32))
    return json.dumps(app.api_doc, indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    TARGET.write_text(document())
