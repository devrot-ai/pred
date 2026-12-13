"""Repeat the two synthetic faults with a new order on every trial."""

import argparse
import tempfile
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter
from unittest.mock import patch

from aegis.demo import Sandbox


def benchmark(path, trials):
    demo = Sandbox(path)
    times = []
    with patch.object(demo, "pay", wraps=demo.pay) as pay:
        for i in range(trials):
            original = demo.start("database" if i % 2 else "receipt")
            assert original["status"] == ("failed" if i % 2 else "blocked")
            point = len(original["steps"]) - 1
            start = perf_counter()
            replay = demo.replay(original["id"], point, 30)
            times.append((perf_counter() - start) * 1000)
            assert replay["status"] == "ok"
            ledger = demo.inspect(replay["id"])["ledger"]
            assert ledger["refunds"] == 1 and ledger["updated"]
            assert replay["steps"][3]["output"] == ledger["receipt"]
        assert pay.call_count == trials
        print(f"{trials} recoveries, {pay.call_count} payment calls")
    p95 = quantiles(times, n=100, method="inclusive")[94]
    print(
        f"Resume time (local SQLite): median {median(times):.2f} ms, p95 {p95:.2f} ms"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=100)
    args = parser.parse_args()
    if args.trials < 2 or not __debug__:
        parser.error("Use at least two trials and enable Python assertions")
    with tempfile.TemporaryDirectory() as directory:
        benchmark(Path(directory) / "bench.sqlite3", args.trials)
