"""Mission 003-B: bounded detached mining and stale-work rejection."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

import node
from block import Block
from blockchain import Blockchain
from wallet import Wallet


@pytest.fixture(autouse=True)
def low_difficulty(monkeypatch):
    monkeypatch.setattr(node, "DEFAULT_DIFFICULTY", 1)


@pytest.mark.parametrize("backend", ["json", "sqlite"])
@pytest.mark.parametrize("outcome", ["cancel", "stale", "success"])
def test_detached_mining_allows_reads_and_mutations(tmp_path, monkeypatch, backend, outcome):
    miner, other = Wallet.generate(), Wallet.generate()
    fork = Blockchain(difficulty=1, storage_path=tmp_path / "fork.json")
    assert fork.mine_pending_transactions(other.address)
    entered, resume = Event(), Event()
    original = Block.mine_bounded

    def delayed(self, *, cancelled, deadline):
        entered.set()
        assert resume.wait(timeout=10)
        return original(self, cancelled=cancelled, deadline=deadline)

    monkeypatch.setattr(Block, "mine_bounded", delayed)
    with node.owned_app(tmp_path / "node", storage_backend=backend) as app:
        def submit():
            return app.test_client().post("/mine", json={"miner_address": miner.address})
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(submit)
            try:
                assert entered.wait(timeout=10)
                client = app.test_client()
                assert client.get("/health").json["height"] == 0
                if outcome == "cancel":
                    assert client.post("/mine/cancel").status_code == 202
                elif outcome == "stale":
                    assert client.post("/blocks", json={"block": fork.latest_block().to_dict()}).status_code == 201
                else:
                    # An unrelated peer mutation is allowed while computing.
                    assert client.post("/peers", json={"peer": "http://node2:5000"}).status_code == 201
                    monkeypatch.setattr(node, "post_json", lambda *a, **k: {})
            finally:
                resume.set()
            result = future.result(timeout=10)
        assert result.status_code == (200 if outcome == "success" else 409)
        assert app.test_client().get("/health").json["height"] == (0 if outcome == "cancel" else 1)
        assert app.test_client().post("/mine/cancel").status_code == 404
    with node.owned_app(tmp_path / "node", storage_backend=backend) as app:
        client = app.test_client()
        assert client.get("/health").json["height"] == (0 if outcome == "cancel" else 1)
        assert client.get(f"/balances/{miner.address}").json["balance"] == (50 if outcome == "success" else 0)


def test_bounded_nonce_search_stops_before_hashing(monkeypatch):
    block = Block(1, "a" * 64, [], 1, timestamp=1)
    monkeypatch.setattr(block, "compute_hash", lambda: pytest.fail("hashed after cancellation/deadline"))
    assert not block.mine_bounded(cancelled=lambda: True, deadline=float("inf"))
    assert not block.mine_bounded(cancelled=lambda: False, deadline=0)


def test_cancel_is_operator_protected(tmp_path):
    token = "x" * 32
    client = node.create_app(tmp_path, admin_token=token).test_client()
    assert client.post("/mine/cancel").status_code == 401
    assert client.post("/mine/cancel", headers={"Authorization": "Bearer " + token}).status_code == 404


def test_new_pending_transaction_survives_detached_mining(tmp_path, monkeypatch):
    miner, receiver = Wallet.generate(), Wallet.generate()
    with node.owned_app(tmp_path, storage_backend="sqlite") as app:
        client = app.test_client()
        assert client.post("/mine", json={"miner_address": miner.address}).status_code == 200
        tx = miner.create_transaction(receiver.address, 7, 1)
        entered, resume = Event(), Event()
        original = Block.mine_bounded
        def delayed(self, **kwargs):
            entered.set()
            assert resume.wait(timeout=10)
            return original(self, **kwargs)
        monkeypatch.setattr(Block, "mine_bounded", delayed)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(lambda: app.test_client().post("/mine", json={"miner_address": miner.address}))
            try:
                assert entered.wait(timeout=10)
                assert client.post("/transactions", json={"transaction": tx.to_dict()}).status_code == 201
            finally:
                resume.set()
            assert future.result(timeout=10).status_code == 200
        assert client.get("/mempool").json["transactions"][0]["hash"] == tx.transaction_hash()
    with node.owned_app(tmp_path, storage_backend="sqlite") as app:
        assert app.test_client().get("/mempool").json["size"] == 1
