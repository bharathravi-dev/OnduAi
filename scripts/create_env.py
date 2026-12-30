"""Create .env from .env.example with random secrets.

In an existing .env nothing is changed. Only a secret that a newer version needs is added at the end.
"""

import os
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET = re.compile(r"^([A-Z_]+(?:SECRET|PASSWORD))=$")

lines = []
for line in (ROOT / ".env.example").read_text().splitlines():
    if SECRET.match(line):
        line += secrets.token_hex(24)
    lines.append(line)

try:
    descriptor = os.open(ROOT / ".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    text = (ROOT / ".env").read_text()
    have = {line.split("=", 1)[0].strip() for line in text.splitlines() if "=" in line}
    new = [line for line in lines if re.match(r"^[A-Z_]+(SECRET|PASSWORD)=", line) and line.split("=", 1)[0] not in have]
    if new:
        with (ROOT / ".env").open("a") as file:
            file.write(("" if text.endswith("\n") or not text else "\n") + "\n".join(new) + "\n")
    names = ", ".join(line.split("=", 1)[0] for line in new)
    print(f".env already exists; added {names}" if new else ".env already exists; nothing changed")
else:
    with os.fdopen(descriptor, "w") as file:
        file.write("\n".join(lines) + "\n")
    print("Created .env")
