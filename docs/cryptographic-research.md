# Cryptographic research boundary — literature and feasibility study

Status: research only. No library installation, new signature scheme,
useful-work consensus, proof system, privacy feature, protocol activation
or economic change is authorized by this study. QChain remains an
educational trusted local testnet. These are three independent research
tracks, not interchangeable security properties.

The next protocol foundation is the reviewed, separately approved network
identity and domain separation proposal (see protocol-identity-proposal.md).
Versioning and precise monetary/state rules are prerequisites; do not combine
a consensus upgrade with experimental cryptography.

## 1. Post-quantum signatures

Ed25519 is a classical elliptic-curve signature scheme. A sufficiently
capable fault-tolerant quantum computer running Shor's algorithm would
threaten its discrete-log security. This is a future threat model, not a
claim that existing quantum computers can forge QChain signatures.

NIST published FIPS 204 (ML-DSA, module-lattice signatures) and FIPS 205
(SLH-DSA, stateless hash-based signatures) on 2024-08-13. Both are signature
standards; ML-KEM is a key encapsulation standard, not a signature replacement.
ML-DSA is the initial candidate to evaluate for per-transfer signing;
SLH-DSA offers a distinct hash-based assumption but substantially larger
signatures in the parameter set below. No particular scheme or security
category is selected for deployment.

| Scheme/parameter set | Raw public key (B) | Raw signature (B) | Total (B) |
| --- | ---: | ---: | ---: |
| Ed25519 | 32 | 64 | 96 |
| ML-DSA-44 | 1,312 | 2,420 | 3,732 |
| ML-DSA-65 | 1,952 | 3,309 | 5,261 |
| SLH-DSA-SHA2-128s | 32 | 7,856 | 7,888 |

Sizes from RFC 8032, RFC 10073 and RFC 9909; different security categories
must not be treated as identical. They exclude encodings, metadata and
private-key storage. Not measured performance.

QChain v0.2 encodes sender keys and signatures as hex with fixed 64/128
character validation, has a 1,000-transaction block cap (including
coinbase), a 2 MiB incoming JSON limit and a 16 MiB response limit.
ML-DSA-44 key/signature fields alone would consume 7,464 ASCII hex bytes per
regular transfer, or 7,456,536 bytes for 999 transfers, before the remainder
of the block. The current request limit would reject such a maximal block.
Even a pure ML-DSA switch requires a new typed/versioned encoding,
byte-aware admission/transport policy and storage/wallet bounds. A hybrid
classical/PQ design would be a separate protocol proposal with both
signatures required and the same domain-bound payload; accepting either
signature would allow downgrade to the weaker one. Review composition and
key binding rather than assuming any hybrid is secure.

Research questions: vetted implementation/API and test vectors, key and
signature encoding, deterministic address derivation including algorithm
identifier, migration or new accounts, key protection, downgrade resistance,
sign/verify cost, invalid-input cost, block-size and propagation impact.
Benchmark isolated synthetic keys and transactions on the same hardware,
with distributions of latency, memory and serialized bytes. Do not invent
primitives or use real funds. PQ signatures alone do not make a whole
blockchain post-quantum secure: review hash strength, address truncation,
proof systems, and quantum mining assumptions separately.

References:
- NIST FIPS 204, https://csrc.nist.gov/pubs/fips/204/final
- NIST FIPS 205, https://csrc.nist.gov/pubs/fips/205/final
- RFC 8032, https://www.rfc-editor.org/rfc/rfc8032.html
- RFC 10073, https://www.rfc-editor.org/rfc/rfc10073.html
- RFC 9909, https://www.rfc-editor.org/rfc/rfc9909.html

## 2. Useful Proof of Work (PoUW)

Current QChain uses a SHA3-256 nonce search with d leading zero hex digits;
under a uniform independent hash model the per-trial success probability
is 16^(-d), and expected trials are 16^d. This motivates current cumulative
work accounting, not an actual measurement of energy expenditure.

PoUW asks whether the search can also solve a useful computational problem
while preserving the unpredictability, cost, verification and adversarial
properties needed for block production and fork choice. The existence of
a useful computation with a fast verifier is not sufficient. A miner must
not cheaply choose easy instances, reuse precomputed solutions, amortize
multiple proofs unexpectedly, bias task selection or acquire disproportionate
chain-selection weight from a different difficulty distribution.

Ball, Rosen, Sabin and Vasudevan (2017) study useful-work constructions
based on fine-grained computational problems. Their 2018 follow-up
addresses stronger work assumptions, including amortized hardness.
Ofelimos (Fitzi et al., CRYPTO 2022) is a concrete useful-work blockchain
design using combinatorial optimization, with security claims under its
specified model. These papers are not proofs that substituting an arbitrary
optimization or ML job into QChain preserves Nakamoto-style security.

Recommended first research experiment, outside consensus: define a
deterministic small optimization task and compare solver effort, quality
and cheap result checking on synthetic inputs. A feasible solution is not
necessarily globally optimal, and result checking alone proves neither
the actual work expended nor the required mining distribution. Keep the
existing hash PoW as the sole consensus work measure in any such experiment.

A future consensus proposal must define instance generation tied to fresh
unbiased challenges, difficulty calibration, reusable-work resistance,
verification cost/DoS limits, work metric and fork choice, network model,
and a security argument with adversarial and heterogeneous-hardware tests.
No compute market, reward schedule or PoUW replacement is selected.

References:
- Ball et al., Proofs of Useful Work, IACR 2017/203,
  https://opencryptology.org/2017/203
- Ball et al., Proofs of Work from Worst-Case Assumptions, IACR 2018/559,
  https://opencryptology.org/2018/559
- Fitzi et al., Ofelimos: Combinatorial Optimization via Proof-of-Useful-Work,
  CRYPTO 2022, https://www.research.ed.ac.uk/en/publications/ofelimos-combinatorial-optimization-viaproof-of-useful-work/

## 3. Zero-knowledge proofs

A zero-knowledge proof/argument can show a precisely specified relation
holds without revealing the private witness, beyond what follows from
the public statement. Completeness, soundness (or computational argument
soundness), and zero knowledge are separate properties. A proof of valid
computation need not be zero knowledge; zero knowledge does not imply
network anonymity, cheap proving or post-quantum security.

For QChain, begin with a small mathematical statement, not private payments:
public inputs could include the network/domain, a commitment to initial
state and a commitment to final state; the witness could include a bounded
transfer sequence and opening data. The relation must check authorization,
range constraints, nonnegative balances, nonce progression, commitment
consistency and conservation. A public commitment alone does not ensure
the underlying state is available or valid. Arithmetic in a proof field
requires explicit ranges to rule out modular wraparound. Include statement
version/domain, canonical encoding and negative tests.

Privacy would require a distinct design, including commitments, membership
proofs, spend authorization, anti-double-spend nullifiers (or an equivalent
mechanism), value conservation, key management, replay protection, encrypted
data delivery and metadata threat model. Zcash's shielded pools illustrate
the separation of note commitments and spent-note nullifiers; importing
that idea does not automatically make QChain private.

Study a conventional SNARK baseline and a transparent STARK-style argument
separately. Ben-Sasson et al. (2018) motivate scalable, transparent,
post-quantum computational integrity; the security of a concrete proof
system depends on its assumptions, parameters, hash/Fiat-Shamir construction
and implementation. A transparent setup is not by itself a proof of
quantum resistance. Pairing-based SNARKs commonly require classical
discrete-log assumptions; not all SNARKs share those assumptions.

Evaluate candidate libraries only in isolated research: relation/circuit
correctness, proof size, proving and verification time, memory, soundness
parameters, setup assumptions, malformed-proof rejection, data availability
and block verification budgets. Existing account balances are public;
never advertise confidentiality without an actual verified privacy design.

References:
- Ben-Sasson et al., Scalable, transparent, and post-quantum secure
  computational integrity, IACR 2018/046,
  https://opencryptology.org/2018/046
- Zcash, Addresses and Value Pools,
  https://zcash.readthedocs.io/en/master/rtd_pages/addresses.html
- Zcash protocol specification, https://zips.z.cash/protocol/protocol.pdf
  (bibliographic reference; this study uses the explanatory documentation,
  not a full verification of the protocol PDF).

## Research exit gate

This study identifies literature, comparison criteria and concrete impacts
on the existing implementation. It does not report cryptographic
benchmarks, cryptographic correctness proofs, a secure PoUW replacement or
a ZK implementation. No experiment should be turned into consensus without
its own reviewed specification, reproducible vectors/benchmarks, explicit
maintainer approval, and independent security review. Stop at this research
boundary.
