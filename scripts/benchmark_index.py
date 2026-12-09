#!/usr/bin/env python3
"""Compare in-memory derived index refresh and sparse address lookup."""
import argparse
import json
import platform
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from block import Block
from transaction import Transaction
from transaction_index import TransactionIndex


def build_blocks(height):
    genesis = Block(0, "0", [], 1, timestamp=0.0)
    genesis.mine()
    blocks = [genesis]
    for i in range(1, height + 1):
        tx = Transaction.create_coinbase(f"{i:040x}", 50, i)
        block = Block(i, blocks[-1].hash, [tx.to_dict()], 1, timestamp=float(i * 10))
        block.mine()
        blocks.append(block)
    return blocks


def measure(height, repeats):
    blocks = build_blocks(height)
    target = f"{height:040x}"
    rebuild, append, scan, lookup = [], [], [], []
    for _ in range(repeats):
        incremental = TransactionIndex(None)
        incremental.rebuild_from_chain(blocks[:-1])
        start = perf_counter()
        incremental.refresh_from_chain(blocks)
        append.append((perf_counter() - start) * 1000)
        full = TransactionIndex(None)
        start = perf_counter()
        full.rebuild_from_chain(blocks)
        rebuild.append((perf_counter() - start) * 1000)
        assert incremental.transactions == full.transactions
        start = perf_counter()
        scanned = [row for row in full.transactions.values()
                   if target in (row["sender"], row["receiver"])]
        scan.append((perf_counter() - start) * 1000)
        start = perf_counter()
        found = incremental.find_by_address(target)
        lookup.append((perf_counter() - start) * 1000)
        assert found == scanned
    return {"height": height, "full_rebuild_median_ms": round(median(rebuild), 6),
            "append_median_ms": round(median(append), 6),
            "address_scan_median_ms": round(median(scan), 6),
            "address_index_median_ms": round(median(lookup), 6)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--heights", nargs="+", type=int, default=[100, 500, 1000])
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if any(not 1 <= h <= 5000 for h in args.heights) or not 1 <= args.repeats <= 20:
        parser.error("heights must be 1..5000 and repeats 1..20")
    print(json.dumps({"python": platform.python_version(), "repeats": args.repeats,
                      "workload": "memory-only coinbase index; no persistence or mining timed",
                      "results": [measure(h, args.repeats) for h in args.heights]}, indent=2))
