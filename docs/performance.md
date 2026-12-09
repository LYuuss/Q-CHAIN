# Mission 006-B — Incremental derived indexes

The active chain remains authoritative. TransactionIndex now tracks the last
indexed height/hash, chronological transaction hashes and per-address hash
lists. A validated extension appends only new blocks; any prefix mismatch
rebuilds the index from the complete chain. Node startup always replays the
chain, never trusts the persisted cache as a consensus source. Existing
tx_index.json representation and explorer response ordering are unchanged.

Confirmed duplicate lookup uses the index. Block and transaction explorer
pagination selects only the requested window before serialization, including
the pending/confirmed boundary. Address lookup retrieves matching indexed
records in chronological order; self-transfers appear once. Address history
still materializes matching records before its existing pagination. Additional
memory for the derived hash lists is a deliberate trade-off.

Run:

```bash
python scripts/benchmark_index.py --heights 100 500 1000 --repeats 5
```

The benchmark uses synthetic low-difficulty coinbase blocks, in-memory indexes,
identical snapshots and equality assertions. It compares a full rebuild
against appending one block, and a sparse address scan against indexed lookup.
Mining, disk persistence, HTTP and consensus verification are excluded.
CI prints wall-time medians on Python 3.12. No throughput or end-to-end speedup
claim follows from this microbenchmark; inspect actual logs.

JSON still rewrites the complete derived index when saving. SQLite's full
node snapshots still replace tables transactionally; status continues full
validation, including timestamp rules. Incremental durable writes and
larger end-to-end latency/memory benchmarks are follow-up work. Regression
tests verify extension/reorg parity, restart, duplicate handling, malformed
cache recovery and explorer page ordering. The existing SQLite index-failure
injection now targets the incremental append path without weakening its
quarantine and rollback assertions.
