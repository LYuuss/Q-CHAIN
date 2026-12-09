"""Mission 004-B: parent-aware retention and convergence on current state."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

import node
from archive_policy import prune_archive, trim_pool
from block import Block
from blockchain import Blockchain
from transaction import Transaction
from wallet import Wallet


@pytest.fixture(autouse=True)
def low_difficulty(monkeypatch):
    monkeypatch.setattr(node, "DEFAULT_DIFFICULTY", 1)


def test_leaf_eviction_retains_parent_of_live_descendant():
    pool = {"parent": SimpleNamespace(previous_hash="missing"),
            "child": SimpleNamespace(previous_hash="parent"),
            "other": SimpleNamespace(previous_hash="missing2")}
    assert trim_pool(pool, 2) == ["child"]
    assert set(pool) == {"parent", "other"}
    pool["new_child"] = SimpleNamespace(previous_hash="parent")
    assert trim_pool(pool, 2) == ["other"]
    assert set(pool) == {"parent", "new_child"}


def test_archive_keeps_active_pools_and_reorg_endpoints():
    archive = {key: SimpleNamespace(index=i) for i, key in enumerate(
        ["active", "orphan", "side", "old_tip", "new_tip", "extra1", "extra2"])}
    assert prune_archive(archive, ["active"], ["orphan"], ["side"],
                         [{"old_tip": "old_tip", "new_tip": "new_tip"}], 1) == ["extra1"]
    assert set(archive) == {"active", "orphan", "side", "old_tip", "new_tip", "extra2"}


def orphan(i, address):
    coinbase = Transaction.create_coinbase(address, 50, i)
    block = Block(i, f"{i:064x}", [coinbase.to_dict()], 1, timestamp=float(i))
    block.mine()
    return block


@pytest.mark.parametrize("backend", ["json", "sqlite"])
def test_opt_in_archive_cap_survives_restart(tmp_path, monkeypatch, backend):
    monkeypatch.setattr(node, "MAX_ORPHAN_BLOCKS", 2)
    miner = Wallet.generate()
    blocks = [orphan(i, miner.address) for i in range(2, 9)]
    directory = tmp_path / "node"
    with node.owned_app(directory, storage_backend=backend, archive_extra_limit=1) as app:
        client = app.test_client()
        for block in blocks:
            assert client.post("/blocks", json={"block": block.to_dict()}).status_code == 202
            assert client.get("/status").json["block_store_size"] <= 4
        assert client.get("/orphans").json["size"] == 2
        assert client.get(f"/blocks/{blocks[0].hash}").status_code == 404
    with node.owned_app(directory, storage_backend=backend, archive_extra_limit=1) as app:
        client = app.test_client()
        assert client.get("/status").json["block_store_size"] == 4
        assert client.get("/orphans").json["size"] == 2
        assert client.get("/status").json["valid"]


def test_legacy_startup_trims_pool_but_preserves_archive_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(node, "MAX_ORPHAN_BLOCKS", 5)
    miner = Wallet.generate()
    blocks = [orphan(i, miner.address) for i in range(2, 7)]
    with node.owned_app(tmp_path) as app:
        for block in blocks:
            assert app.test_client().post("/blocks", json={"block": block.to_dict()}).status_code == 202
    monkeypatch.setattr(node, "MAX_ORPHAN_BLOCKS", 2)
    with node.owned_app(tmp_path) as app:
        client = app.test_client()
        assert client.get("/orphans").json["size"] == 2
        assert client.get("/status").json["block_store_size"] == 6


@pytest.mark.parametrize("backend", ["json", "sqlite"])
def test_sync_rechecks_live_work_after_concurrent_tip_change(tmp_path, monkeypatch, backend):
    remote = node.create_app(tmp_path / "remote", "http://source:5000").test_client()
    remote_miner, local_miner = Wallet.generate(), Wallet.generate()
    for _ in range(2):
        assert remote.post("/mine", json={"miner_address": remote_miner.address}).status_code == 200
    with node.owned_app(tmp_path / "local", storage_backend=backend) as app:
        client = app.test_client()
        entered, resume = Event(), Event()
        assert client.post("/peers", json={"peer": "http://source:5000"}).status_code == 201
        monkeypatch.setattr(node, "post_json", lambda *a, **k: {})
        def fetch(url, **kwargs):
            parsed = urlsplit(url)
            if parsed.path == "/headers/batch":
                entered.set()
                assert resume.wait(timeout=10)
            response = remote.get(parsed.path + ("?" + parsed.query if parsed.query else ""))
            assert response.status_code == 200
            return response.json
        monkeypatch.setattr(node, "fetch_json", fetch)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(lambda: app.test_client().post("/sync"))
            try:
                assert entered.wait(timeout=10)
                for _ in range(3):
                    assert client.post("/mine", json={"miner_address": local_miner.address}).status_code == 200
                tip = client.get("/status").json["latest_hash"]
            finally:
                resume.set()
            result = future.result(timeout=10).json
        assert not result["adopted_new_chain"]
        assert result["downloaded_block_count"] == 0
        assert client.get("/status").json["latest_hash"] == tip
        assert client.get(f"/balances/{local_miner.address}").json["balance"] == 150
