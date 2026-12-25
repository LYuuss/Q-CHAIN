# QChain v0.3 — isolated snapshot storage (Mission 008)

**Status:** opt-in experimental repository and tests. The active node,
wallet, miner, explorer and peer protocol are not switched to v0.3.
This is the storage foundation of
[the isolated-network specification](protocol-v03-spec.md), not a
migration from v0.2 or a claim that the v0.3 ledger is validated.

## Storage authority and identity

Use an explicitly chosen absolute local directory, an explicit backend and
a validated `NetworkManifest`. Initialization requires a new or empty
directory and the approved pinned genesis. Reopening requires existing
authoritative state. Neither path guesses a network, generates a manifest,
imports wallets or moves history.

Both backends persist one complete record with exact keys:

| Field | Role |
| --- | --- |
| storage_version | Exact integer 1 (storage schema, not protocol version) |
| manifest | All immutable v0.3 consensus/encoding parameters |
| network_id | Recomputed and compared with the configured manifest |
| revision | Exact nonnegative storage generation, 0 at creation |
| state | Full detached snapshot, defined below |

The exact state keys are `chain`, `mempool`, `archive`, `orphans`,
`side_branches`, `peers`, and `reorgs`, all lists. Creation writes only the
pinned genesis and empty other lists. Balances, nonces, and derived
indexes are not stored as authority. Future runtime code must replay
the ledger and rebuild them before admitting API or peer operations.

On every read and before publishing a candidate, the repository checks
manifest equality, recomputed network ID, schema version, revision,
genesis, active parent/index continuity, non-genesis proof/envelope,
duplicate confirmed transaction IDs, pending signature/domain and
duplicates, archive consistency, fork pool membership/caps, peer list
shape and reorg references. The reorg log accepts the existing count/height,
reason and revision fields plus integer `timestamp_ms`, not legacy float
timestamps. Peer origins are retained as strings; the future runtime must
normalize and authorize them before any I/O. No storage check substitutes
for contextual time/retarget validation, balances, nonce progression,
mempool policy or complete fork validation.

## Backends and trade-offs

| Backend | Authority | Publication |
| --- | --- | --- |
| JSON | `snapshot-v3.json` | Same-directory temporary file, fsync, exclusive initial hard-link, atomic replacement for later commits, directory fsync on POSIX |
| SQLite | `snapshot-v3.db`, optional WAL/SHM sidecars | Exclusive initial file reservation, WAL, FULL synchronous mode, one transaction for schema/initial record or subsequent update |

SQLite deliberately uses a single snapshot row (`snapshot(singleton,
revision,payload)`) with application ID `0x51433353` ("QC3S"), schema
version 1 and exact schema check. It is not the normalized v0.2 database
layout. Payload is canonical JSON; revision must match the redundant
row column. The SQLite backup API preserves committed state even if
the database uses WAL. This choice keeps manifest and complete node
state in the same transactional unit, while remaining simple enough
to review independently. Full-snapshot serialization and proof checks
are deliberately O(history); benchmark scaling and an incremental
v0.3 schema before larger deployments. A normalized schema is not
silently migrated or reused.

Both backends employ the existing OS-backed cooperative writer
lease (`.qchain-state.lock`) throughout each context-manager session.
The lock file is never removed automatically. The returned state is a
detached copy; commit requires the exact loaded revision, revalidates
the candidate and compares the entire last loaded logical record with
disk. SQLite's comparison and publication share a write transaction.
JSON comparison and atomic publication rely on exclusive cooperative
ownership. Uncooperative filesystem races, hostile administrators,
networked filesystems with unsuitable locking, and tamper-proof
storage are outside the trusted-local-testnet threat model.

Wire JSON continues to use its 2 MiB limit. Full local snapshots can
exceed a single HTTP message; the separate strict text decoder keeps
duplicate-key, float-token and nesting checks but intentionally does
not apply the HTTP byte cap. No network receiver should call this
unbounded local-text decoder.

## Library entry points

`src/protocol_v3_storage.py`:

- `initialize_v3_store(directory, backend, manifest, genesis)`: explicit
  creation; fails before creating a lock when preflight rejects old,
  nonempty, mixed or invalid genesis state.
- `open_v3_store(directory, backend, manifest)`: load an existing
  matching snapshot; never initializes on missing files.
- Inside the context, `store.snapshot` returns a detached snapshot,
  `store.revision` reads the pinned revision and
  `store.commit(candidate, expected_revision=...)` durably publishes a
  completely validated storage candidate. All access after closing or
  quarantine is refused.

Example API shape (not a CLI command or an instruction to create a network
from the repository's public vector):

```python
from protocol_v3_storage import initialize_v3_store, open_v3_store

# manifest and genesis come from operator-approved network configuration.
# directory is a new absolute path, separate from every v0.2 directory.
with initialize_v3_store(directory, "sqlite", manifest, genesis) as store:
    assert store.revision == 0

with open_v3_store(directory, "sqlite", manifest) as store:
    candidate = store.snapshot
    # A future runtime performs contextual consensus validation here.
    revision = store.commit(candidate, expected_revision=store.revision)
```

The snapshot API is only for cooperating local owners. The future runtime
must validate all state transitions before commit and expose them only
after successful persistence. Do not treat successful storage validation
or a valid block envelope as proof of valid account balances.

## Failure and recovery

- Initialization refuses all existing entries; no overwrite, implicit
  reset or migration. A failed initialization may leave a lock or
  incomplete authority requiring operator inspection.
- Nonmatching identity, legacy files, unknown/missing authority, mixed
  backends, unexpected entries, symlinks, hardlinks and invalid schema
  require inspection instead of repair by guessing.
- Invalid candidates or stale revisions fail before writing. A failed
  or uncertain persistence operation quarantines the writer; no more
  snapshot reads or writes on that lease. Reopen after checking disk.
- A JSON process killed before publication may leave an abandoned
  temporary file. The prior authority is preserved. The next open
  refuses the unexpected file; inspect and remove only the known
  abandoned temporary file while the owner is stopped before reopening.
  Do not remove the lock or authority file.
- A SQLite process killed before COMMIT recovers the prior transaction
  through SQLite WAL recovery. A process killed after a successful durable
  commit can legitimately reopen at the new revision. Never infer outcome
  solely from whether an acknowledgment reached a caller.
- For a stopped JSON owner, copy the complete authoritative snapshot
  to a new isolated backup directory. For SQLite use the SQLite backup
  API rather than copying the database file independently of live WAL.
  Restore into a different isolated directory (new filename as prescribed),
  pin the same trusted manifest, then replay/validate before use.
  A restored snapshot from another manifest is rejected even when the
  genesis is the same. Backup content is not a trusted external manifest.

The legacy node/chain backend selector and legacy import/export on this
development branch refuse reserved v0.3 files, including sidecars and
abandoned JSON publication files. Legacy database imports also reject
reserved v0.3 filenames as destinations. Historical v0.2 binaries do not
know these names, and low-level direct legacy repository callers and wallet
CLI entry points still need explicit path separation. Keep distinct
directories, executables, ports and volumes. Full activation gates are not
complete until all entry points and contextual replay are integrated.

## Local validation

The isolated tests use real temporary directories, real SQLite and the
public v0.3 vectors; no live data or third-party systems. They cover:

- Full snapshot roundtrip, detached data, revision, archive/pending state,
  backend isolation and matching manifest on reopen.
- Cross-network and parameter mismatches, missing metadata, corrupted or
  duplicate JSON, unexpected file/link/sidecar, SQLite schema/revision,
  invalid candidates, stale writer and existing-directory refusal.
- JSON failure injection before and after publication, real SQLite SQL
  failure after update (transaction rollback), process death before JSON
  publication and SQLite commit, quarantine, and verified reopening.
- Backup restoration, cross-network swap, same-revision external mutation
  and strict local decoder versus the wire-size limit.
- Legacy backend guard; the legacy migration test requires the usual
  full development dependencies and is exercised by repository CI.

The storage repository is not a complete network, audit, contextual
consensus proof or performance milestone. The next milestone integrates
the contextual v0.3 ledger and header/retarget validation (including
complete replay) before any HTTP or wallet integration. The post-quantum,
Useful Proof of Work and zero-knowledge research boundary is unchanged.
