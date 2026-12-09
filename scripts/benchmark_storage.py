#!/usr/bin/env python3
"""Measure isolated chain snapshot persistence, not mining/network throughput."""
import argparse
import json
import platform
import sqlite3
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from blockchain import Blockchain
from sqlite_repository import SQLiteChainRepository
from state_repository import JsonChainRepository


def measure(repository, snapshot, repeats):
    repository.commit(snapshot)  # initialization excluded
    writes, reads = [], []
    for _ in range(repeats):
        start = perf_counter()
        repository.commit(snapshot)
        writes.append((perf_counter() - start) * 1000)
        start = perf_counter()
        loaded = repository.load()
        reads.append((perf_counter() - start) * 1000)
        if loaded != snapshot:
            raise RuntimeError("Snapshot round-trip mismatch.")
    return {"commit_median_ms": round(median(writes), 3),
            "load_median_ms": round(median(reads), 3)}


def run(heights, repeats):
    results = []
    with TemporaryDirectory(prefix="qchain-storage-benchmark-") as directory:
        root = Path(directory)
        seed = Blockchain(difficulty=1, storage_path=root / "seed.json")
        # Synthetic parameters only; no retarget during the bounded workload.
        seed.difficulty_adjustment_interval = max(heights) + 1
        for height in sorted(set(heights)):
            with redirect_stdout(StringIO()):
                while len(seed.chain) - 1 < height:
                    if not seed.mine_pending_transactions("1" * 40):
                        raise RuntimeError("Synthetic mining failed.")
            snapshot = seed.snapshot()
            for backend in ("json", "sqlite"):
                target = root / f"{backend}-{height}"
                target.mkdir()
                repository = (JsonChainRepository(target / "chain.json") if backend == "json"
                              else SQLiteChainRepository(target / "state.db"))
                result = measure(repository, snapshot, repeats)
                results.append({"height": height, "backend": backend, **result,
                                "closed_files_bytes": sum(p.stat().st_size for p in target.iterdir()
                                                          if p.is_file())})
    return {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "platform": platform.platform(), "repeats": repeats,
            "workload": "coinbase-only chain snapshot; no mining or network timed",
            "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--heights", nargs="+", type=int, default=[10, 50, 100])
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if any(not 1 <= h <= 200 for h in args.heights) or not 1 <= args.repeats <= 20:
        parser.error("heights must be 1..200 and repeats 1..20")
    print(json.dumps(run(args.heights, args.repeats), indent=2))
