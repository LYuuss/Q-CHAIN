"""006-B: derived index parity, fork rebuild and bounded explorer pages."""
import pytest

import node
from blockchain import Blockchain
from transaction_index import TransactionIndex
from wallet import Wallet


def history(tmp_path):
    chain = Blockchain(difficulty=1, storage_path=tmp_path / "chain.json")
    alice, bob = Wallet.generate(), Wallet.generate()
    assert chain.mine_pending_transactions(alice.address)
    tx = alice.create_transaction(bob.address, 5, 1)
    assert chain.add_transaction(tx)
    assert chain.mine_pending_transactions(alice.address)
    return chain, alice, bob, tx


def test_incremental_extension_matches_clean_replay(tmp_path, monkeypatch):
    chain, alice, bob, tx = history(tmp_path)
    index = TransactionIndex(tmp_path / "index.json")
    index.rebuild_from_chain(chain.chain[:2])
    original = TransactionIndex._records
    touched = []

    def records(block):
        touched.append(block.index)
        return original(block)

    monkeypatch.setattr(TransactionIndex, "_records", staticmethod(records))
    index.refresh_from_chain(chain.chain)
    assert touched == [2]
    index.refresh_from_chain(chain.chain)
    assert touched == [2]
    rebuilt = TransactionIndex(None)
    rebuilt.rebuild_from_chain(chain.chain)
    assert index.transactions == rebuilt.transactions
    assert index.find_by_address(alice.address) == rebuilt.find_by_address(alice.address)
    assert index.confirmed_page(0, 100) == rebuilt.confirmed_page(0, 100)
    loaded = TransactionIndex(tmp_path / "index.json")
    assert loaded.find_by_address(bob.address) == rebuilt.find_by_address(bob.address)
    assert loaded.confirmed_page(1, 2) == rebuilt.confirmed_page(1, 2)


def test_fork_rebuild_removes_disconnected_records(tmp_path):
    chain, alice, bob, tx = history(tmp_path)
    index = TransactionIndex(None)
    index.rebuild_from_chain(chain.chain)
    fork = Blockchain(difficulty=1, storage_path=tmp_path / "fork.json")
    assert fork.add_external_block(chain.chain[1])[0]
    assert fork.mine_pending_transactions(bob.address)
    assert fork.mine_pending_transactions(bob.address)
    index.refresh_from_chain(fork.chain)
    assert not index.has(tx.transaction_hash())
    expected = TransactionIndex(None)
    expected.rebuild_from_chain(fork.chain)
    assert index.transactions == expected.transactions
    assert index.find_by_address(bob.address) == expected.find_by_address(bob.address)
    assert index.confirmed_page(0, 100) == expected.confirmed_page(0, 100)


def test_self_transfer_indexed_once(tmp_path):
    chain, alice, _, _ = history(tmp_path)
    tx = alice.create_transaction(alice.address, 1, 2)
    assert chain.add_transaction(tx)
    assert chain.mine_pending_transactions(alice.address)
    index = TransactionIndex(None)
    index.rebuild_from_chain(chain.chain)
    assert [row["hash"] for row in index.find_by_address(alice.address)].count(tx.transaction_hash()) == 1


@pytest.mark.parametrize("backend", ["json", "sqlite"])
def test_explorer_page_boundaries_and_pending_order(tmp_path, monkeypatch, backend):
    monkeypatch.setattr(node, "DEFAULT_DIFFICULTY", 1)
    alice, bob = Wallet.generate(), Wallet.generate()
    with node.owned_app(tmp_path, storage_backend=backend) as app:
        client = app.test_client()
        for _ in range(3):
            assert client.post("/mine", json={"miner_address": alice.address}).status_code == 200
        for nonce in (1, 2):
            tx = alice.create_transaction(bob.address, 5, nonce)
            assert client.post("/transactions", json={"transaction": tx.to_dict()}).status_code == 201
        all_rows = client.get("/transactions?limit=100").json["transactions"]
        assert [row["location"] for row in all_rows] == ["mempool", "mempool", "confirmed", "confirmed", "confirmed"]
        for offset in range(7):
            response = client.get(f"/transactions?limit=2&offset={offset}").json
            assert response["transactions"] == all_rows[offset:offset + 2]
            assert response["total"] == 5
        all_blocks = client.get("/blocks?limit=100").json["blocks"]
        for offset in range(6):
            assert client.get(f"/blocks?limit=2&offset={offset}").json["blocks"] == all_blocks[offset:offset + 2]
        assert client.get("/transactions?offset=bad").status_code == 400
        assert client.get("/blocks?limit=101").status_code == 400


def test_corrupt_derived_index_can_rebuild(tmp_path):
    path = tmp_path / "index.json"
    path.write_text('{"transactions":{"bad":{"block_index":null}}}')
    index = TransactionIndex(path)
    chain, *_ = history(tmp_path)
    index.refresh_from_chain(chain.chain)
    assert index.count() == 3
