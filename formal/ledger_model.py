"""Finite executable abstraction of v0.2 account transitions.

Signatures, block structure, proof of work and address derivation are assumed
valid unless represented explicitly. This is not a replacement validator.
"""
from dataclasses import dataclass
from itertools import product
import json


@dataclass(frozen=True)
class Ledger:
    balances: tuple[int, ...]
    nonces: tuple[int, ...]


@dataclass(frozen=True)
class Transfer:
    sender: int
    receiver: int
    amount: int
    fee: int
    nonce: int
    authorized: bool = True


def apply_transfer(state: Ledger, tx: Transfer, maximum: int) -> Ledger | None:
    size = len(state.balances)
    if not (tx.authorized and 0 <= tx.sender < size and 0 <= tx.receiver < size
            and 1 <= tx.amount <= maximum and 0 <= tx.fee <= maximum
            and 1 <= tx.nonce <= maximum
            and tx.nonce == state.nonces[tx.sender] + 1
            and state.balances[tx.sender] >= tx.amount + tx.fee):
        return None
    balances, nonces = list(state.balances), list(state.nonces)
    balances[tx.sender] -= tx.amount + tx.fee
    balances[tx.receiver] += tx.amount  # also handles self-transfers
    nonces[tx.sender] = tx.nonce
    return Ledger(tuple(balances), tuple(nonces))


def apply_block(state: Ledger, miner: int, reward: int,
                transfers: tuple[Transfer, ...], maximum: int) -> Ledger | None:
    # v0.2 credits coinbase before applying regular transfers.
    if not (0 <= miner < len(state.balances) and 1 <= reward <= maximum):
        return None
    if any(not 0 <= tx.fee <= maximum for tx in transfers):
        return None
    coinbase = reward + sum(tx.fee for tx in transfers)
    if coinbase > maximum:
        return None
    balances = list(state.balances)
    balances[miner] += coinbase
    candidate = Ledger(tuple(balances), state.nonces)
    for tx in transfers:
        candidate = apply_transfer(candidate, tx, maximum)
        if candidate is None:
            return None
    return candidate


def check_bounded() -> dict[str, int]:
    """Exhaustive enumeration over explicit small domains; not an unbounded proof."""
    maximum = 3  # artificial wire-field bound, not a change to QChain
    states = [Ledger(b, n) for b in product(range(3), repeat=2)
              for n in product(range(2), repeat=2)]
    transfers = [Transfer(s, r, a, f, n, authorized)
                 for s, r, a, f, n, authorized in product(
                     range(2), range(2), (1, 2), (0, 1), (1, 2), (False, True))]
    counts = dict(transfer_cases=0, accepted_transfers=0, block_cases=0, accepted_blocks=0)
    for state in states:
        for tx in transfers:
            counts["transfer_cases"] += 1
            result = apply_transfer(state, tx, maximum)
            if result is not None:
                counts["accepted_transfers"] += 1
                assert min(result.balances) >= 0
                assert sum(result.balances) == sum(state.balances) - tx.fee
                assert result.nonces == tuple(
                    n + (i == tx.sender) for i, n in enumerate(state.nonces))
        # Exhaustive sequences of length 0, 1 or 2, including repeated nonces,
        # authorization failure, self-transfers and miner/account aliasing.
        for size in range(3):
            for sequence in product(transfers, repeat=size):
                for miner in range(2):
                    for reward in (1, 2):
                        counts["block_cases"] += 1
                        result = apply_block(state, miner, reward, sequence, maximum)
                        if result is not None:
                            counts["accepted_blocks"] += 1
                            assert min(result.balances) >= 0
                            assert sum(result.balances) == sum(state.balances) + reward
                            assert result.nonces == tuple(
                                n + sum(tx.sender == i for tx in sequence)
                                for i, n in enumerate(state.nonces))
    return counts


if __name__ == "__main__":
    print(json.dumps(check_bounded(), indent=2))
