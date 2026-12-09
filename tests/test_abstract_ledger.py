"""Reference model regressions. These are not runtime conformance tests."""
from formal.ledger_model import Ledger, Transfer, apply_block, apply_transfer, check_bounded


def test_finite_ledger_invariants():
    counts = check_bounded()
    assert counts['transfer_cases'] == 2304
    assert counts['block_cases'] == 599184
    assert counts['accepted_transfers'] > 0
    assert counts['accepted_blocks'] > 0


def test_self_transfer_only_pays_fee():
    state = Ledger((5, 0), (0, 0))
    assert apply_transfer(state, Transfer(0, 0, 2, 1, 1), 10) == Ledger((4, 0), (1, 0))


def test_repeated_nonce_rejects_complete_candidate():
    state = Ledger((5, 0), (0, 0))
    tx = Transfer(0, 1, 1, 1, 1)
    assert apply_block(state, 1, 1, (tx, tx), 10) is None
    assert state == Ledger((5, 0), (0, 0))


def test_coinbase_first_differs_from_preblock_admission():
    state = Ledger((0, 0), (0, 0))
    tx = Transfer(0, 1, 1, 5, 1)
    assert apply_transfer(state, tx, 10) is None
    assert apply_block(state, 0, 1, (tx,), 10) == Ledger((0, 1), (1, 0))


def test_aggregate_coinbase_bound():
    state = Ledger((10, 0), (0, 0))
    tx = Transfer(0, 1, 1, 2, 1)
    assert apply_block(state, 1, 1, (tx,), 3) == Ledger((7, 4), (1, 0))
    assert apply_block(state, 1, 2, (tx,), 3) is None
