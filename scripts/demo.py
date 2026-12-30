"""Run the sample campaign against a started OnduAI and print what it found. All companies are fictional."""

import json
import os
import urllib.request
import uuid
from pathlib import Path

env = Path(__file__).resolve().parent.parent / ".env"
saved = dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line and line[0] != "#")
BASE = f"http://127.0.0.1:{os.environ.get('API_PORT') or saved.get('API_PORT') or 8000}/api/v1"
SPACE = uuid.UUID("0d5b9f6e-7a53-4a52-9a53-0a1d00000000")  # the fixed IDs of the sample settings
open_url = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def call(path, body=None, token=None):
    headers = {"Content-Type": "application/json", "Idempotency-Key": uuid.uuid4().hex}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    return open_url(urllib.request.Request(BASE + path, data, headers), timeout=60)


def main():
    token = json.load(call("/auth/demo", {"role": "SALES"}))["accessToken"]
    campaign = json.load(
        call(
            "/campaigns",
            {
                "name": "Demo campaign",
                "objective": "Find companies that need cloud and application work",
                "icpId": str(uuid.uuid5(SPACE, "icp:1")),
                "capabilityVersionId": str(uuid.uuid5(SPACE, "capabilities:1")),
                "scoringConfigId": str(uuid.uuid5(SPACE, "scoring:1")),
            },
            token,
        )
    )
    run = json.load(call(f"/campaigns/{campaign['id']}/execute", {"mode": "FIXTURE"}, token))
    with call(f"/executions/{run['executionId']}/stream", token=token) as stream:
        for line in stream:
            if line.startswith(b"data: "):
                event = json.loads(line[6:])
                print(f"  {event['message']}")
    found = json.load(call(f"/opportunities?campaignId={campaign['id']}&limit=100", token=token))["items"]
    print(f"\n{len(found)} opportunities (fictional companies)")
    for item in sorted(found, key=lambda o: -o["score"]["value"]):
        score = item["score"]
        print(f"  {score['value']:5} {score['tier']:<6} {item['company']['name']}: {item['signal']['title']}")
        print(f"               fits {item['matchedService']['name']}")


if __name__ == "__main__":
    main()
