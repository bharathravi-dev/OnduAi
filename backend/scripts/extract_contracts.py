"""Copy the agent schemas and prompts out of AGENT_SPEC.md, then generate Pydantic models.

Run from backend/: uv run python scripts/extract_contracts.py
The specification is the source of truth, so never edit the generated files by hand.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
SPEC = BACKEND.parent / "AGENT_SPEC.md"
SCHEMAS = BACKEND / "app/schemas/json"
PROMPTS = BACKEND / "app/prompts/v1"
GENERATED = BACKEND / "app/schemas/generated"


def main() -> None:
    text = SPEC.read_text(encoding="utf-8")
    for folder in (SCHEMAS, PROMPTS, GENERATED):
        folder.mkdir(parents=True, exist_ok=True)
    common = re.search(r"### 5\.0 .*?```text\n(.*?)```", text, re.S)
    if not common:
        sys.exit("Common prompt not found")
    (PROMPTS / "common.txt").write_text(common.group(1), encoding="utf-8")

    sections = re.findall(r"^### (AG-\d{3}) — (.+?)\n(.*?)(?=^### |^## )", text, re.S | re.M)
    if len(sections) != 15:
        sys.exit(f"Expected 15 agents, found {len(sections)}")
    agents = []
    for code, name, body in sections:
        prompt = re.search(r"```text\n(.*?)```", body, re.S).group(1)
        schema = json.loads(re.search(r"```json\n(.*?)```", body, re.S).group(1))
        tools_line = re.search(r"\*\*Maximum tool allowlist:\*\* (.+)", body).group(1)
        tools = re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", tools_line)
        priority = re.search(r"\*\*Priority:\*\* (P\d)", body).group(1)
        (PROMPTS / f"{code}.txt").write_text(prompt, encoding="utf-8")
        path = SCHEMAS / f"{code}.v1.json"
        path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
        agents.append({"code": code, "name": name, "priority": priority, "maxTools": tools})
        subprocess.run(
            [
                sys.executable,
                "-m",
                "datamodel_code_generator",
                "--input",
                str(path),
                "--output",
                str(GENERATED / f"{code.lower().replace('-', '')}.py"),
                "--input-file-type",
                "jsonschema",
                "--output-model-type",
                "pydantic_v2.BaseModel",
                "--class-name",
                "AgentContract",
                "--target-python-version",
                "3.12",
                "--use-standard-collections",
                "--use-union-operator",
                "--snake-case-field",
                "--allow-population-by-field-name",
                "--disable-timestamp",
                "--use-annotated",
                "--formatters",
                "builtin",
            ],
            check=True,
        )
    (GENERATED / "__init__.py").write_text("", encoding="utf-8")
    (BACKEND / "app/agents/agents.json").write_text(json.dumps(agents, indent=2) + "\n", encoding="utf-8")
    print(f"Extracted {len(agents)} agents")


if __name__ == "__main__":
    main()
