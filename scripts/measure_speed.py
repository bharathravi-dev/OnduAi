"""How fast the started app answers. Reads only. Compare with the targets in the design: 95% of calls under 200 ms."""

import json
import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from demo import BASE, call, open_url

CALLS, PEOPLE = 400, 10


def main():
    token = json.load(call("/auth/demo", {"role": "SALES"}))["accessToken"]
    best = json.load(call("/opportunities?sort=score&limit=1", token=token))["items"]
    paths = ["/campaigns", "/leads", "/signals", "/opportunities?sort=score", "/executions", "/analytics", "/watchlists"]
    if best:
        paths += [f"/opportunities/{best[0]['id']}", f"/companies/{best[0]['company']['id']}"]

    def one(path):
        started = time.perf_counter()
        with open_url(urllib.request.Request(BASE + path, headers={"Authorization": f"Bearer {token}"})) as reply:
            reply.read()
        return (time.perf_counter() - started) * 1000

    totals = []
    print(f"{CALLS} calls each, {PEOPLE} at the same time")
    with ThreadPoolExecutor(PEOPLE) as pool:
        for path in paths:
            times = list(pool.map(one, [path] * CALLS))
            totals += times
            p95 = statistics.quantiles(times, n=20)[-1]
            print(f"  {path.split('?')[0][:24]:24} middle {statistics.median(times):5.0f} ms   95% under {p95:5.0f} ms")
    print(f"  {'all':24} middle {statistics.median(totals):5.0f} ms   95% under {statistics.quantiles(totals, n=20)[-1]:5.0f} ms")


if __name__ == "__main__":
    main()
