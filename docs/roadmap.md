# QChain roadmap

## Completed operational milestone: v0.2.3-alpha

The `dev/v0.2` implementation already supplied persistent indexes, fork pools,
reorg transaction recovery, atomic JSON storage, encrypted wallets, and peer
discovery. This milestone completes and tests their operational integration:

- Remove the undeclared networking dependency and share bounded JSON transport.
- Validate transaction/header types, numeric limits, addresses, timestamps, genesis, and proofs.
- Reject a damaged authoritative chain without overwriting it.
- Recover the mempool from its authoritative snapshot despite a missing/stale mirror.
- Preserve nonce dependencies and losing branches across reorganizations and restarts.
- Serialize node state access while permitting peer callbacks during HTTP waits.
- Add block-height lookup, pagination, confirmations, and persistent reorg diagnostics.
- Complete missing CLI inspection commands and meaningful failure exit codes.
- Add wallet metadata, encrypted backup/import, password change, and key-pair validation.
- Exclude generated state/demo wallets from Git and add Docker health checks.
- Exercise real HTTP nodes and run CI for development branches as well as main.

This completes a demonstrable educational v0.2 testnet. It is not a production
cryptocurrency launch or completion of every long-term research idea.

## Next engineering work

| Area | Candidate work | Why it needs its own milestone |
| --- | --- | --- |
| Persistence | Transactional database, schema migrations, crash-injection recovery | Atomic JSON files do not provide a transaction across all node state. |
| Execution | Cancellable background mining, optimistic tip checks | Synchronous mining holds the node's state lock. |
| Networking | Authenticated administration, explicit network identity, peer lifecycle/scoring | Current peers and HTTP API assume a trusted testnet. |
| Scale | Incremental indexes, bounded archive pruning, paginated header/inventory sync | Full-chain validation and JSON rewrites are intentionally simple. |
| Consensus | Versioned protocol upgrades and retarget experiments | New rules need compatibility planning and independent validation. |
| Testing | Process-kill fault injection and longer adversarial network simulations | The current suite covers specified regressions and controlled HTTP integration. |

## Prioritized follow-up after Mission 001

See the [technical audit](technical-audit.md) for the baseline, evidence,
severity, and acceptance criteria. The following sequence is proposed for
maintainer review; it does not mark any additional feature as implemented.

| Mission | Scope | Acceptance focus |
| --- | --- | --- |
| 002 | State durability, exclusive wallet creation, writer ownership (A03/A04/A10) | No silent key replacement; failure/restart invariants; transactional migration plan |
| 003 | Network trust boundary and cancellable mining (A01/A02) | Operator authorization, bounded outbound requests, responsive node |
| 004 | Sync and fork resilience (A06/A07/A08) | Bounded batches/archive, convergence through partitions and restarts |
| 005 | Protocol identity and numeric policy (A05/A09) | Reviewed versioned manifest and migration; deterministic consensus tests |
| 006 | Wallet schema, performance, maintainability (A11/A12/A13) | Strict wallet snapshots, measured indexing performance, modular boundaries and reproducible builds |

Mission 002-A addresses A04: exclusive wallet creation reuses atomic
non-overwriting publication, with regression tests for competing creators and
publication failures. Intentional password/encryption updates remain explicit.
Mission 002-B addresses A10 for supported process entry points and mitigates
A03 with explicit fail-closed persistence handling and restart recovery.
Mission 002-C design: see [transactional storage design](transactional-storage-design.md)
for the proposed SQLite boundary, draft schema, reversible migration and
acceptance gates. This is a design milestone, not a backend switch. Runtime
multi-file transactionality (A03) and A11 (wallet schema/import snapshot
validation) remain open. See the audit for the original finding.

Mission 002-C1 introduces an injectable chain/mempool repository and staged
commit-before-publish transitions. JSON remains the default; the node-wide
unit of work and SQLite implementation follow in C2–C4.
Mission 002-C2 adds the opt-in SQLite full-node snapshot repository and a
chain-only adapter, with version/revision and rollback regression coverage.
C3 provides offline non-destructive import and verified JSON export; runtime
activation is implemented in C4 using explicit JSON/SQLite selection,
complete node checkpoints before network effects or acknowledgment, and
chain-only CLI integration. C5 adds runtime process-kill/restart checks,
two successive fork switches, WAL backup/restore coverage, SQLite Docker
startup and a reproducible snapshot benchmark. See
[operational validation](storage-validation.md). JSON remains the default;
A03 remains open for JSON and until the SQLite validation gates are reviewed.

003-A adds opt-in operator authentication and exact peer-origin allowlisting,
with direct no-redirect/no-proxy transport. See [network security](network-security.md).
003-B adds bounded detached mining, cancellation and stale-tip revalidation.
Aggregate network request budgets remain pending.
004-A adds pinned locator-based header batches, contextual pre-download
validation, bounded sync rounds and cached body reuse. See
[sync resilience](sync-resilience.md). 004-B adds parent-aware pool caps,
opt-in auxiliary archive pruning and concurrent tip-change regression tests.
Very deep forks, cross-pool ancestry and adversarial convergence remain open.
Mission 005 delivers the [protocol identity and numeric policy proposal](protocol-identity-proposal.md)
with deterministic encoding vectors. Activation, signed domain changes,
monetary policy and migration require separate maintainer approval; A05/A09
remain open. Independent Mission 006 work can proceed on v0.2.
006-A adds strict versioned keystore validation and snapshot-safe import/backup
(A11); intentional concurrent wallet updates remain an operator concern.
006-B adds incremental confirmed indexing, indexed address lookup and bounded
explorer pagination. See [performance notes](performance.md). Full validation
and snapshot writes remain measured follow-up work.
006-C adds [build reproducibility controls](build-reproducibility.md): tested
Python dependency constraints, immutable CI action revisions, a digest-pinned
CI Docker base, and dependency consistency checks. Further decomposition,
artifact-level locking and independent vulnerability review remain open.

A01/A02 block deployment to an untrusted network. Until then, keep the
trusted local testnet boundary. Each mission may be split into small PRs
against the development branch; protocol changes require separate approval.
The maintainer controls the stable release and merge to main. Authorized
agents may merge their own approved-scope PRs into dev/v0.2 under AGENTS.md's
CI and review gate.

## Research tracks

Post-quantum signatures (ML-DSA, SLH-DSA, or hybrid schemes), useful Proof of Work,
verifiable computation, compute purchasing in QCOIN, and STARK-based privacy are
separate research tracks. None is implemented in this milestone. Each requires
a threat model, protocol design, reference implementation, and evaluation before
being described as a QChain capability.

## Stabilization and next protocol gate

See [v0.2 release readiness](v0.2-release-readiness.md) for the post-006
baseline, validated CI evidence, residual risks and maintainer release gate.
The proposed v0.3 protocol remains separate from the current release: approve
its exact network/encoding, monetary and activation specification before any
incompatible change. Formal models can be developed independently of runtime
activation. Cryptographic research is a terminal study milestone, not an
authorization to integrate post-quantum signatures, useful work or ZK proofs.

Formal groundwork: see [the abstract ledger and bounded verification](../formal/README.md).
The [cryptographic feasibility study](cryptographic-research.md) records the
three terminal research tracks and explicit non-implementation boundary.
The proposed v0.3 consensus changes still require separate approval.

### v0.3 — isolated network preparation

The maintainer selected the isolated-network option A. Work is separated
onto `dev/v0.3`, from the completed v0.2 research baseline. See the
[review-draft protocol specification](protocol-v03-spec.md) and its
[public codec vectors](protocol-v03-codec-vectors.json) for exact schema,
domain-separated bytes and integer-millisecond headers. The inactive
reference codec and tests do not alter v0.2 behavior or activate a network.
Runtime ledger/header, storage, handshake and integration milestones remain
gated on protocol review and end-to-end testing. Post-quantum signatures,
useful work and zero-knowledge proofs remain research only.

Mission 008 implements the [isolated v0.3 snapshot repository](protocol-v03-storage.md):
explicit genesis-only initialization, pinned manifest and ID, full JSON
or SQLite snapshots, revision ownership, fail-closed persistence and
restart/restore tests. The legacy backend selector and import/export
refuse reserved v0.3 files on this development branch. This is a new
storage schema, not an automatic migration. Contextual ledger replay,
header/retarget validation and runtime integration remain open.
