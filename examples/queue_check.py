"""Exercise a running local Compose stack with synthetic orders."""

import argparse
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx


def check(port, count):
    key = os.getenv("AEGIS_ACCESS_KEY")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    with httpx.Client(
        base_url=f"http://127.0.0.1:{port}",
        timeout=15,
        trust_env=False,
        headers=headers,
    ) as client:
        health = client.get("/healthz").raise_for_status().json()
        if not health["queued"]:
            raise RuntimeError("Start the server with --queued")

        def submit(_):
            response = client.post(
                "/api/runs", json={"fault": "none"}
            ).raise_for_status()
            return response.json()["id"]

        def verify(rid):
            run = client.get(f"/api/runs/{rid}").raise_for_status().json()
            if (
                run["status"] != "ok"
                or run["ledger"]["refunds"] != 1
                or not run["ledger"]["updated"]
                or run["job"]["attempts"] != 1
            ):
                raise RuntimeError(f"Unexpected job or ledger state for {rid}")
            return run["job"]["worker"]

        with ThreadPoolExecutor(max_workers=5) as pool:
            ids = set(pool.map(submit, range(count)))
            if len(ids) != count:
                raise RuntimeError("Missing job IDs")
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                rows = client.get("/api/runs").raise_for_status().json()
                done = {
                    row["id"]
                    for row in rows
                    if row["status"] not in ("queued", "running")
                }
                if ids <= done:
                    break
                time.sleep(0.5)
            else:
                raise TimeoutError(
                    "Jobs pending after 120 seconds. Check the worker logs."
                )
            distribution = dict(Counter(pool.map(verify, ids)))
            print(f"{count} completed orders with one refund each")
            print("Jobs by worker", distribution)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--count", type=int, default=16)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("Choose a positive count")
    check(args.port, args.count)
