# Formal specification groundwork

Status: mathematical accounting argument plus a bounded executable model of
selected v0.2 rules. Not a machine-checked proof of QChain's Python runtime,
network consensus, cryptographic assumptions or the proposed v0.3 protocol.
The model is never imported by runtime code.

## Abstract ledger

A state is a finite balance function B: Account -> natural numbers and a
nonce function N: Account -> natural numbers. Accounts may alias: sender,
receiver and miner need not be distinct. A transfer requires positive integer
amount a, nonnegative fee f, valid authorization (abstract Boolean), exact
next sender nonce, valid wire bounds and B(sender) >= a + f.

The update for every account x is

    B'(x) = B(x) - (a+f)*[x=sender] + a*[x=receiver]
    N'(x) = N(x) + [x=sender]

where the indicator is 1 when true and 0 otherwise. In the block abstraction
v0.2 credits coinbase R + sum(fees) before regular transfers, checks the
coinbase wire bound and applies transfers sequentially. An invalid transfer
rejects the entire candidate; it does not publish partially updated state.
The actual implementation additionally validates all wire fields, signature,
addresses, block structure, header, Merkle root, PoW and contextual rules.

## General accounting argument for the abstraction

For any finite account set containing sender and receiver, summing the
transfer update subtracts a+f exactly once and adds a exactly once. The
difference is -f, even for a self-transfer. Sender nonnegativity follows
from the debit precondition; receiver only gains, other accounts are
unchanged. The sender nonce advances exactly one, with all others unchanged.

For an accepted sequence of k regular transfers, induction on k gives a
total balance change of minus the sum of their fees, and each account's
nonce change equals its outgoing transfer count. Adding the first coinbase
credit R + sum(fees) cancels fees and leaves exactly R newly issued units.
With an empty genesis ledger and a constant reward, induction over accepted
blocks gives total supply h*R at height h. A reorganization can replace the
history and roll back balances/nonces; the claim is for one accepted active
history, not monotonic account state across all forks.

These are mathematical arguments about the stated transition system.
A refinement/conformance proof tying the real Python validator, storage
publication and cryptographic verification to that system is still needed.

## Executed finite exploration

`python -m formal.ledger_model` enumerates 36 states (two accounts, balances
0..2, nonces 0..1), 64 possible transfers (amounts 1..2, fees 0..1, candidate
nonces 1..2, both authorization values and all account pairs), and every
sequence of length zero, one or two for each state, miner and reward 1..2.
The artificial maximum wire field is 3; this is not a production parameter.

Local isolated Python 3.13.5 execution reported:

| Domain | Considered | Accepted |
| --- | ---: | ---: |
| Individual transfer | 2,304 | 192 |
| Candidate block | 599,184 | 11,952 |

Every accepted transition was checked for nonnegative balances, correct
balance sum and exact nonce increments. Five independent pytest cases
passed locally, including self-transfer, duplicate nonce rejection,
aggregate coinbase bound and coinbase-first ordering.

The finite model excludes arbitrary-size states, actual signatures,
retargeting, fork graphs, mempool selection, network behavior, storage and
resource failures. Exhaustive enumeration of the stated finite domain is
not an exhaustive test of the protocol or a universal machine proof.

## A v0.2 semantic decision to make explicit before v0.3

Because v0.2 credits the full coinbase first, the miner can use that credit
to fund a transaction later in the same block, including fees that are
accounted for in that coinbase. For example, with zero initial balance,
reward 1, a transfer of 1 and fee 5, the abstract block credits 6, debits
6 and leaves 1 with the receiver. This is consistent with the supply
invariant, but that transfer alone would not pass pre-block admission.
The actual validator's coinbase-first ordering is intentional in this
model; no claim that such a transaction would be selected by the local
mempool/mining path. Changing spendability or credit timing changes
consensus and requires explicit approval; do not silently "fix" the model.

## Proposed next formal gates

- Rocq: define a finite ledger map and prove nonnegativity, nonce progression,
  fee accounting, block supply and replay preservation with integer bounds.
  Add a checked refinement relation or differential tests against Python,
  including aliasing, invalid candidates, genesis and arbitrary precision.
- Maude: abstract nodes, signed-message validity, delayed/reordered/duplicated
  messages, mined candidates, fork choice and crash/checkpoint transitions.
  Safety: no invalid adopted history, no acknowledged partial revision.
  Liveness claims must name assumptions (delivery, scheduling, stable
  network/heavier chain availability); do not claim unconditional convergence.
- Protocol v0.3: pin the manifest, exact canonical bytes and signature domain
  as versioned inputs to the above models; cross-domain replay is a separate
  cryptographic assumption and conformance obligation.

Rocq and Maude executables were not available in the local environment.
No Rocq or Maude theorem/model-check run is claimed. Toolchain setup,
machine-checked proofs, and runtime conformance are separate acceptance
gates, not completed by this model.
