# Mission 005 — Protocol identity and numeric policy (proposal)

Status: **proposed, not implemented, not approved for activation**.
Baseline: dev/v0.2 at 229ffe2. Findings A05/A09. This document and public
encoding vectors do not modify consensus, wallet addresses, persisted
formats, signatures or node wire behavior. The maintainer must separately
approve the version/activation and migration decisions before implementation.

## 1. Current behavior and threat model

v0.2 derives genesis from initial difficulty and deterministic timestamp,
but loads other consensus parameters from the persisted chain. Two nodes
can share genesis while disagreeing about reward, retarget interval or
difficulty limits. Header synchronization verifies local contextual rules,
which prevents many invalid adoptions but is not an explicit network
compatibility check. Transaction.payload_bytes signs sorted compact JSON
of sender, receiver, amount, fee and nonce with Ed25519; no network domain
is included. An otherwise valid signature can be replayed on another
compatible network with a matching sender balance/nonce. Nonces prevent
repetition in one active history, not cross-network reuse.

A manifest prevents accidental configuration mismatch only if trusted and
enforced; it is not peer authentication or a substitute for full validation.
An attacker can claim any ID. Existing operator/peer restrictions and local
testnet boundary remain necessary.

## 2. Proposed immutable network manifest

Use a versioned canonical manifest with exact fields listed in
[protocol-identity-v3-vector.json](protocol-identity-v3-vector.json).
The sample genesis hash and sender are fictional encoding placeholders, not
a valid genesis or signing key. Each independently created network chooses
a unique 128-bit random instance identifier (32 lowercase hex characters),
shared out of band with the operator-approved manifest. Freeze it on first
initialization; never auto-generate a new instance when loading existing data.

Include protocol version, instance ID, genesis hash, immutable consensus
parameters (initial/min/max difficulty, reward, retarget interval and target,
block transaction cap, future timestamp tolerance and wire integer limit),
and identifiers for exact PoW, retarget, signature, address, Merkle,
transaction encoding and monetary rules. The dynamic next difficulty,
current tip, peers, mempool limit, storage backend and operator credentials
are not network identity. Strictly reject missing/unknown fields and
incorrect types; booleans are not integers. Manifest values are ASCII
strings or exact integers, not floating-point numbers.

Canonical serialization: lexicographically sorted keys, compact JSON
separators, ASCII output, no nonfinite values, exact integer representation,
no duplicate keys. Define:

    network_id = SHA3-256(ASCII("QCHAIN-NETWORK-V1") || 0x00 || canonical(manifest))

Represent the ID as 64 lowercase hex characters. Verify against the pinned
manifest at startup, and compare peer ID before body download. v0.3 nodes
would reject missing/mismatched IDs on network exchanges; v0.2 remains a
separate protocol. Persist manifest/ID atomically with chain authority and
validate the genesis and immutable parameters on replay. Never infer
identity from mutable status or silently reset old state.

## 3. Proposed signature and block domain

For a regular transaction, retain the five canonical payload fields
(sender, receiver, amount, fee, nonce). Proposed exact bytes signed:

    ASCII("QCHAIN-TX-V1") || 0x00 || hex_decode(network_id) || canonical(payload)

Use existing Ed25519 library APIs; do not prehash the message for Ed25519.
The vector's SHA3 digest checks encoding only, not a signature algorithm.
The proposed v0.3 wire transaction adds explicit tx_version=3 and network_id,
both strictly checked before signature verification. The transaction hash
commits the complete versioned wire transaction, including signature; Merkle
roots commit those new transaction encodings. Coinbase remains unsigned
and must carry the same explicit version/network ID; all regular transfers
require a valid signature. Addresses retain their existing key derivation.

A network-domain field must also be committed in every non-genesis block
header so empty/coinbase-only blocks cannot be replayed across networks.
Proposed genesis stays the deterministic empty genesis (existing bytes),
avoiding circular hashing of manifest ID and genesis hash. v0.3 startup
must pin the manifest, not rely on genesis equality. Versioned non-genesis
header hashing includes network_id and block_version=3; headers and bodies
must agree. Exact canonical header encoding and deterministic genesis/block
vectors are implementation acceptance requirements. This changes block and
transaction IDs and signatures; it is **not** a compatible v0.2 patch.

## 4. Numeric policy options

Today individual wire fields are bounded by 2^63-1, but Python balances,
supply, cumulative work and fee sums use arbitrary precision. Mining reward
plus selected fees can exceed the valid coinbase amount; the candidate then
fails validation. A peer status work value above the wire-field bound can
also be rejected even when legitimate. Do not silently narrow Python state
to SQLite INTEGER or floating point.

Recommended initial policy (requires approval): keep existing positive
integer amount/nonce and nonnegative fee field bounds, use exact arbitrary
precision for ledger balances, total supply and work, and explicitly require
reward + selected fees <= MAX_WIRE_INTEGER for valid coinbase. Mempool
selection skips a transaction if adding its fee exceeds the remaining fee
budget; continue checking nonce dependencies and valid balance transitions.
A high-fee transaction may remain pending until policy changes or it is
removed; no replacement/expiry rule is implied. This selection improvement
can be reviewed independently as a non-consensus policy fix. Validate
peer work as a nonnegative exact integer bounded by (height+1) times maximum
per-block work, not the unrelated per-field limit. Full recomputed work
still decides fork choice. Preserve arbitrary precision across JSON/SQLite.

Alternative: explicitly cap aggregate monetary supply and/or individual
balances. That requires an issuance schedule and a terminal reward/fee
policy, including zero/maximum reward cases, possible historical invalidity
and cross-language serialization rules. No cap or economic change is
selected here. Obtain a separate monetary specification first.

Boundary tests required: max individual amount/fee/nonce and one beyond;
reward+fees equal limit versus one above; competing dependent pending
transactions that cannot fit together; balance and cumulative work above
the wire bound, exact persistence/replay; bool and float rejection; invalid
coinbase reward; valid high-fee transaction must not permanently block
other mineable transfers.

## 5. Migration and activation choices

A. **Recommended for the educational testnet:** new isolated v0.3 network,
new data directories and manifest, retain v0.2 history and encrypted wallets
untouched. No balances or pending transactions carried automatically.
Generate new signed transfers for the new domain. Backup/export v0.2 first;
never silently select a new protocol because an old file exists.

B. In-place activation at a fixed height with dual legacy/new verification.
Requires consensus activation rules, all peers coordinated, historical
verification by height, domain transition, mempool replay policy, rollback
semantics and independent review. More complex and not approved.

C. Diagnostic manifest only on v0.2, with no domain enforcement; useful
for compatibility warnings, but does not solve replay. Can be done
separately if maintaining current network continuity is prioritized.

No automatic reset, user data migration, address change, fork activation or
release. Approval is required for A/B/C choice, exact manifest schema and
domain/header encoding, numeric policy and activation procedure.

## 6. Implementation and review gates

1. Maintainer approval of the preceding decisions.
2. Strict immutable manifest parser/persistence and deterministic vectors
   in both storage backends; refusal of unknown/missing configuration.
3. Versioned transaction/block encoding and domain-separated signatures,
   using existing crypto APIs. Test same signed transaction under two
   manifests: only its own domain verifies. Test cross-network headers,
   coinbase-only block replay, malformed versions and mismatched parameters.
4. Handshake enforcement on status/sync and peer propagation; never trust
   a claimed ID as proof. Verify legacy interoperability or explicit rejection
   according to chosen activation policy.
5. Numeric boundary tests, migration/recovery on isolated copies, full
   consensus replay and CI/HTTP/Docker coverage. Independent protocol and
   security review before release.

The two draft vector tests only pin canonical encoding and parameter/instance
separation. No active v0.2 code calls them. Findings A05/A09 remain open
until an approved version is implemented and validated. Mission 006
(wallet schema, performance and maintainability) does not depend on activating
this proposal and may proceed without changing protocol.
