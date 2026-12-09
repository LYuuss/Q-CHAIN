# Mission 004 — Synchronization and fork resilience

## 004-A: bounded header exchange

New nodes advertise header_batch_version=1 in /status. GET /headers/batch
accepts a pinned tip hash, a locator (up to 32 ordered local block hashes)
or an offset, and a limit of 1–256 headers. The first page identifies the
common ancestor; subsequent pages continue by offset. Every page is tied
to the same remote tip; a changed tip returns 409 and the candidate is not
adopted. The legacy /headers response is retained up to 10,000 entries.

The client builds a recent/exponential locator including genesis. It checks
page metadata, height, linkage, PoW, contextual retarget and timestamp rules
before downloading bodies. It recomputes candidate work rather than treating
advertised work as proof, reuses proof-valid archived blocks, verifies each
body against its header, and still performs full consensus validation and
strictly-heavier fork choice against the current local state at adoption.
A captured local prefix remains detached while peer I/O releases the lock.

One sync considers at most 4,096 new headers per candidate, 4,224 outbound
calls and a 120-second cooperative network budget (per-call socket timeout
capped to remaining budget). A verified prefix that is already heavier can
be adopted, and a subsequent sync can continue from it. Deep forks whose
first bounded prefix is not heavier require a future incremental staging
protocol. The deadline is not a hard interruption of a slow streaming
response, DNS or CPU validation. Legacy peers use the bounded full-header
fallback; malformed or oversized pages do not trigger body downloads.

This is backward-compatible for existing short legacy chains and additive
for new nodes. No consensus or signature changes. A01/A06/A08 remain open
for hard end-to-end budgets, very deep forks and adversarial network
convergence. Archive retention is 004-B.


## 004-B: auxiliary retention and concurrent sync

Fork pools retain at most their configured runtime membership caps (100
orphans, 200 side-branch blocks). Evict available leaves, never a parent
of a retained member of the same pool. If a single branch exceeds the cap,
its new tip may not be retained; explicit sync can recover it. Legacy JSON
startup trims oversized pool membership and removes active/duplicate
membership. SQLite continues to reject oversized persisted pools at startup.
JSON still parses the existing file before trimming; this is not a streaming
or byte-size bound. Cross-pool missing ancestry and arbitrarily deep forks
remain possible.

Archive pruning is deliberately opt-in: after a verified backup, choose
`--archive-extra-limit 512` (0–10,000). Active blocks, both pools and
retained reorg event endpoints are protected. Keep at most that many
unreferenced blocks, preferring higher index then hash for deterministic
retention. A pruned archived block may return 404 until fetched again;
its payload is no longer locally recoverable. The default retains the
archive. The cap applies at local checkpoints, not transient writes,
filesystem bytes or the active chain; retained diagnostics protect their
endpoints, not every historical ancestor. SQLite commits pruning with
the complete snapshot; JSON keeps its per-file crash limitation.

Tests exercise leaf retention, opt-in archive caps across restart,
legacy startup trimming, and a concurrent local tip change while a
remote header request is outstanding. Final fork choice uses current
validated work. Long partition/parallel sync simulations, stronger
cross-pool retention and eventual propagation policies remain follow-up.
