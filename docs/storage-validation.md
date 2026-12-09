# Mission 002-C5 — Operational validation

Baseline: dev/v0.2 at ee1f223 (C4). This slice adds executable validation,
not a protocol or default-backend change. Run the tests on isolated temporary
state only. QChain remains a trusted local educational testnet.

## Acceptance checks

- Actual node process death before/after a complete SQL commit for mining
  and fork adoption, with directory ownership and restart verification.
  The child pauses at an injected commit boundary; the parent kills it only
  after the marker. Before commit the previous revision must survive;
  after commit the complete candidate must survive even without a response.
- A -> B -> A fork switching in both backends with the same signed transactions
  and blocks, restart, pending ordering, balances, nonces and confirmations.
- SQLite backup API recovery with an older reader pinning WAL pages: backup
  the latest committed state through a separate connection, integrity/FK
  checks, reopen and replay in a separate directory.
- Refuse a non-WAL DB without resetting or falling back to JSON.
- Existing C2–C4 coverage remains required (unknown schemas, stale revisions,
  invalid/corrupt state, interrupted import, reorg SQL failure and callbacks).
- CI exercises real HTTP smoke in both backends and Docker startup in both
  variants, including a SQLite restart and peer persistence.

```bash
python -m pytest
python -m pytest tests/test_sqlite_operational.py -q
python scripts/smoke_testnet.py
python scripts/smoke_testnet.py --storage-backend sqlite
python scripts/benchmark_storage.py --heights 10 50 100 --repeats 3
```

## Benchmark methodology

The script generates a low-difficulty coinbase-only chain with an extended
retarget interval in a disposable directory. It compares identical chain
snapshots with JSON and the SQLite chain adapter, excludes first initialization
and mining, and reports median commit/load wall time and closed-file bytes.
Each height/backend uses its own directory. The workload is not a throughput
or full node benchmark; full SQLite snapshot replacement performs additional
storage validation and stores archive metadata. Filesystem, OS cache and
runner variability affect results. No absolute performance threshold is set.
CI prints measurements on Python 3.12; inspect the actual run log. Do not
infer a speedup or claim a measurement that has not been executed.

## Recovery guidance and remaining decisions

Stop the owner before copying an entire state directory. Never copy just the
main SQLite file while WAL writes may exist. For online SQLite-level backup,
use the SQLite backup API with a fresh source connection and new destination;
application-level operator coordination and verification remain necessary.
The test exercises the backup API, not a new supported backup CLI. Validate
integrity, foreign keys and consensus replay in the restored copy before use.
Wallets require independent backup. Export the latest committed revision via
C3 before reverting to JSON.

JSON retains its multi-file risk; SQLite provides local transaction boundaries,
not atomic distributed requests, exactly-once delivery or power-loss guarantees
on arbitrary filesystems. No backend switch, irreversible migration or release
is authorized by this milestone. Review CI and benchmark evidence before
deciding whether SQLite should become the default.
