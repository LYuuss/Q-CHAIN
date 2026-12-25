# QChain v0.3 — isolated-network protocol specification (review draft)

**Status:** Option A (separate network) selected by the maintainer; this PR
supplies a reviewable, inactive codec and exact encoding vectors. It does
not activate v0.3 networking, persistence, wallet signing, ledger transition
rules or header synchronization. The new choices below (notably integer
milliseconds and a separate block-hash domain) require protocol review
before runtime integration. The v0.2 chain and wallet formats remain intact.

Base: dev/v0.2 at `c1f36453f59e0cde9551107f6fb502ce3a3660d6`.
This specification refines Mission 005's [original proposal](protocol-identity-proposal.md).
The original vector remains historical; the [new public vectors](protocol-v03-codec-vectors.json)
are the reference for this draft. Neither is a mainnet genesis or an
operational network configuration.

## 1. Isolation and threat model

A network is deliberately created once with a fresh 128-bit random instance
identifier. Each operator receives the same trusted manifest out of band.
The manifest's ID is immutable. No trusted data is inferred from an
unverified peer's claimed identity. Peers still require full proof, header
and ledger validation; a matching ID is not authentication.

v0.2 and v0.3 are incompatible for all non-genesis blocks and transactions.
A new v0.3 network starts empty with no copied balances, mempool, indexes,
archives or peer lists. No implicit upgrade, reinitialization, wallet
replacement, address change or automatic migration is permitted.
The operator first backs up v0.2, keeps its old runtime and data untouched
and explicitly selects new storage paths, ports, Docker volumes and
manifest. QCOIN remains an educational testnet unit with no financial value.

The codec's purpose is to make transaction replay across distinct manifest
domains fail, including a relabeled legacy transaction, and commit network
identity in non-genesis block proof of work. It does not stop replay within a
network; contextual nonce/balance rules do that. It does not authenticate
peers or prevent an attacker from doing new work on another network.

## 2. Canonical encoding and strict decoding

All hash/signature preimages are canonical ASCII JSON where specified:
ascending lexicographic keys, compact separators (comma and colon, no
whitespace), ASCII escaping, lowercase hexadecimal strings, and ordinary
base-10 exact integers without exponent or fractional parts. Reject unknown
and missing object fields, duplicate keys at any depth, nonfinite values,
booleans in integer fields, invalid types, and out-of-range integers.
Transport JSON need not be byte-for-byte canonical: decode then validate
then canonicalize. Before decoding, bound the message to 2 MiB of UTF-8 bytes
and at most 16 nested object/array levels. The only floating-point token
accepted by the reference decoder is the literal `0.0`, used solely by the
legacy genesis timestamp. Field validators reject floats elsewhere. This
avoids rounding or underflow of nonzero values into genesis zero.

A schema-specific validator is mandatory after decoding; decoding alone is
not validation. All sizes in this draft refer to explicit JSON bytes;
application ingress/egress must enforce message budgets, including batch
responses, independently of transaction-count limits.

## 3. Immutable manifest (schema version 1)

The exact fields and initial example values are pinned in the public vector.
The manifest rejects any identifier not in this specification.

| Field(s) | Constraint |
| --- | --- |
| manifest_version, protocol_version | Exact integers 1, 3 respectively |
| network_instance | 32 lowercase hexadecimal characters; random for a real deployment |
| genesis_hash | 64 lowercase hexadecimal characters, satisfying initial difficulty prefix and verified against genesis |
| min_difficulty, initial_difficulty, max_difficulty | Integers: 1 <= min <= initial <= max <= 8 |
| mining_reward, target_block_time_seconds | Positive exact integers <= 2^63-1 |
| difficulty_adjustment_interval | Exact integer in [2, 2^63-1] |
| max_block_transactions | Fixed integer 1000, includes coinbase |
| max_future_block_seconds | Fixed integer 120 |
| max_wire_integer | Fixed integer 2^63-1 |
| pow | sha3-256-leading-hex-zero-v1 |
| retarget | qchain-v03-ms-v1 |
| signature | ed25519-domain-v1 |
| address | sha3-256-public-hex-prefix40-v1 |
| merkle | sha3-256-duplicate-last-v1 |
| transaction_encoding | sorted-json-utf8-v1 (ASCII subset) |
| block_header_encoding | sorted-json-ms-domain-v1 |
| amount_policy | bounded-wire-arbitrary-precision-state-v1 |

Define (all prefixes ASCII, zero is one NUL byte):

```text
network_id = lowercase_hex(SHA3-256("QCHAIN-NETWORK-V1" || 0x00 || canonical(manifest)))
```

The previous proposal used legacy retarget naming and lacked an explicit header
encoding field. The new identifier and field commit to the new millisecond
format; changing either produces a different network ID. No field may be
silently defaulted at startup.

Genesis is the one exception to domain-tagged blocks. It retains the v0.2
six-field header (index 0, previous_hash "0", empty Merkle root, initial
difficulty, timestamp literal 0.0 and first successful nonce found starting
at zero) and empty body. The hash is SHA3-256 of the legacy canonical
header without a prefix. A separately initialized network may have the same
genesis. The operator validates and pins the deterministic genesis in the
manifest before publication. The codec verifies the pinned hash, PoW and
exact genesis shape, not the minimality of the nonce; deterministic creation
and verification against the approved genesis are initialization gates.
Never perform an unbounded genesis search on behalf of an untrusted peer.
The supplied fixture uses difficulty 1; high difficulties can be expensive
to initialize and must be planned offline.

## 4. Transactions

Exact signed payload keys: sender (64 lowercase hex characters, public
Ed25519 key), receiver (40 lowercase hex characters), amount (positive
integer), fee (nonnegative integer), nonce (positive integer); integers are
at most max_wire_integer. With the existing Ed25519 provider, sign:

```text
message = "QCHAIN-TX-V1" || 0x00 || hex_decode(network_id) || canonical(payload)
```

Do not hash this message before signing. The fixture's signing-preimage
SHA3-256 is only a comparison digest. Wire keys are the five payload keys
plus signature (128 lowercase hex characters), tx_version (integer 3),
and network_id (exact local ID). Require both domain fields before any
signature verification. A legacy signature cannot be converted into a v0.3
signature without signing again.

Coinbase uses the same wire keys with sender "COINBASE", signature null,
fee 0, nonce equal to block index, and amount equal to the exact reward plus
the sum of regular fees. It is unsigned and legal only as the first and sole
coinbase of a non-genesis block. Coinbase alone is not a valid mempool entry.

Addresses remain the first 40 lowercase hex characters of SHA3-256 over
the ASCII public-key hex string. Transaction ID is lowercase hex of
SHA3-256(canonical(complete wire transaction)); no field may be removed.
Merkle leaves are transaction IDs; pair parents are SHA3-256 of the ASCII
concatenation of the two lowercase hex hashes. Duplicate the last hash at
odd layers. A single leaf is its own root. The empty root is SHA3-256 of
zero bytes.

## 5. Headers, PoW and time

Every non-genesis header has exactly these keys:

| Key | Representation |
| --- | --- |
| index | Positive integer <= max_wire_integer |
| previous_hash, merkle_root | 64 lowercase hex characters |
| difficulty | Integer within the manifest bounds |
| timestamp_ms | Nonnegative integer Unix milliseconds <= max_wire_integer |
| nonce | Nonnegative integer <= max_wire_integer |
| block_version | Exact integer 3 |
| network_id | Exact local manifest ID |

The hash is lowercase hex of:

```text
SHA3-256("QCHAIN-BLOCK-V1" || 0x00 || canonical(header))
```

Proof of work requires the hash to begin with difficulty hexadecimal zeroes.
A full block has exactly header, hash, transactions. The advertised hash and
Merkle root must equal recomputed values. A header received via header sync
must match the subsequent body header exactly. No legacy non-genesis header
is accepted, even when it has a valid legacy proof.

Integer milliseconds are a new representation choice. They avoid
cross-language floating-point JSON and rounding differences in hash
preimages. Measure local current time by integer Unix milliseconds; choose
candidate time at least the parent's time, interpreting genesis time as 0.
Reject timestamps below parent or greater than local current time plus
1000 * max_future_block_seconds. No peers supply trusted wall-clock time.

Retain the v0.2 retarget schedule and thresholds with exact arithmetic:

- At index 0 use initial difficulty. For non-genesis index i, use parent
  difficulty unless i > interval and (i-1) is divisible by interval.
- At a retarget, let start = timestamp_ms[i-interval], end =
  timestamp_ms[i-1], expected = (interval-1) * target_block_time_seconds * 1000.
  If end-start <= 0 or 2*(end-start) < expected, increase difficulty by 1.
  If end-start > 2*expected, decrease it by 1. Otherwise keep it.
  Clamp to manifest min/max.
- The strict inequalities mean exact half and exact double do not change
  difficulty. Use exact integers throughout, including intermediate products.

Header context (parent/index continuity, local time, retarget calculation) is
**not** checked by the inactive codec; it must be implemented and tested
separately before node activation. Work per block (including genesis) is
16^difficulty. Only a strictly greater recomputed cumulative work selects
a valid competing chain.

## 6. Monetary policy

Preserve positive wire amount and nonce, nonnegative fee and fixed per-block
reward. Preserve the v0.2 coinbase-first order and existing balance/nonce
transition rules; use arbitrary-precision exact integers for aggregate
balances, supply, sums and work, not floating point or SQLite INTEGER.
No supply cap, halving, reward reduction or other economic design change is
introduced. A valid block must satisfy reward + sum(fees) <= max_wire_integer.
When choosing a candidate, skip an otherwise valid pending transfer if its
fee would overflow the remaining coinbase budget; continue checking nonce
dependencies and balance transitions. No transaction replacement/expiry is
implied.

A peer height must be an exact nonnegative wire integer. Reported cumulative
work must be a nonnegative exact integer no greater than
(height+1)*16^max_difficulty, including genesis. This is only a cheap plausibility
filter; the validated chain's recomputed work controls fork choice.

The codec verifies the coinbase amount, nonce, placement, transaction field
and signature constraints, not balances or transaction nonce progression.
For example a valid envelope can contain a signed transfer from an
unfunded account: the contextual ledger must reject it atomically.

## 7. Persistence, handshake and activation gates (runtime not implemented)

1. **Startup/storage:** use an explicitly configured manifest and isolated
   empty data directory for initialization, and retain the manifest and ID
   atomically in the authoritative JSON chain snapshot or SQLite transaction.
   On subsequent startup compare the pinned manifest and recomputed identity
   with the configured manifest before full chain replay, validating the
   genesis and immutable parameters. Reject legacy/nonmatching/missing
   metadata in existing directories, ambiguous backends, corruption and
   unexpected files; do not overwrite or reset. Integrate with existing
   writer ownership and quarantine policies. Test crash/restart, backup
   restoration and deliberate cross-domain data swaps in both backends.
   The [isolated snapshot repository](protocol-v03-storage.md) implements
   the storage boundary and its standalone tests; full contextual replay
   and runtime startup integration remain open.
2. **Runtime consensus:** introduce versioned transaction/header types into
   the actual validator, mining and wallet paths, no fallback to v0.2.
   Serialize and reload exact objects, validate header/body and all context,
   re-evaluate mempool on reorganizations. Make miner selection fee-budget
   aware and preserve arbitrary precision. Add independent tests for equal
   and neighboring retarget thresholds, replay, invalid fees, nonce gaps,
   timestamp limits, fork choice and rollback/restart. Verify original
   ledgers remain byte-identical.
3. **Wire:** version/network ID in every peer consensus exchange, not just
   status. Reject missing or mismatched domain before expensive processing
   or downloading bodies, and validate domain again on each returned object.
   Cover status, header download, block/transaction propagation, peer
   discovery and synchronization in both directions. A claimed ID is not
   authentication. Keep the existing trusted-local deployment and bounded
   HTTP transport; ensure the strict JSON checks run before expensive work.
4. **Activation:** explicit operators, new paths, distinct Docker volumes,
   backup and verified v0.2 export, no automatic transfer of the old chain
   or wallets. Review all affected CLI and offline migration entry points.
   Exercise same-network convergence and two deliberately incompatible
   networks using real HTTP and Docker with both backends. Require
   full Python 3.11/3.12 CI, independent protocol/security review, and
   maintainer release approval. Until then do not advertise v0.3 as running.

## 8. Evidence and limits

`src/protocol_v3.py` is an isolated codec, used by its tests and the
standalone v0.3 snapshot repository (not by active consensus).
It provides immutable manifest validation, strict JSON decoding, domain
separated signing bytes, transaction IDs, Merkle roots, header hashes,
pinned genesis and stateless envelope verification, fee/work bounds.

`tests/test_protocol_v3.py` checks the public vector and malformed variants,
Ed25519 cross-network and legacy-signature rejection, relabeling of a
coinbase-only block, legacy genesis compatibility, fee/work boundaries
and fresh signatures. Public fixtures include no private key. The signed
public vector was generated once with an ephemeral test key using the
existing provider; verification and hashes are deterministic. Do not use
fixture keys or network IDs for real deployments.

This is not a complete protocol validator, formal proof, network activation,
security audit or claim of post-quantum security. The existing bounded
ledger model remains applicable only to its documented abstraction.
Future refinements require concrete implementation conformance and formal
verification of contextual transitions. The three cryptographic research
tracks remain research-only.
