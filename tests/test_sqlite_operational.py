"""C5: kill the node at commit boundaries, replay forks and restore WAL state."""
import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

import node
from blockchain import Blockchain
from sqlite_repository import SQLiteStateRepository
from state_lock import StateDirectoryBusyError, state_directory_lock
from storage_utils import StatePersistenceError
from wallet import Wallet


@pytest.fixture(autouse=True)
def easy_mining(monkeypatch):
    monkeypatch.setattr(node, "DEFAULT_DIFFICULTY", 1)


def post_block(client, block):
    return client.post("/blocks", json={"block": block.to_dict()})


def branch_history(tmp_path):
    alice, bob, miner = Wallet.generate(), Wallet.generate(), Wallet.generate()
    a = Blockchain(difficulty=1, storage_path=tmp_path / "a.json")
    b = Blockchain(difficulty=1, storage_path=tmp_path / "b.json")
    assert a.mine_pending_transactions(alice.address)
    assert b.add_external_block(a.latest_block())[0]
    txs = [alice.create_transaction(bob.address, 5, nonce, fee=1) for nonce in (1, 2)]
    for tx in txs:
        assert a.add_transaction(tx)
    assert a.mine_pending_transactions(miner.address)
    assert b.mine_pending_transactions(bob.address)
    assert b.mine_pending_transactions(bob.address)
    assert a.mine_pending_transactions(miner.address)
    assert a.mine_pending_transactions(miner.address)
    return a, b, alice, bob, txs


def test_two_fork_switches_preserve_order_and_index_across_backends(tmp_path):
    a, b, alice, bob, txs = branch_history(tmp_path)
    final = []
    for backend in ("json", "sqlite"):
        directory = tmp_path / backend
        with node.owned_app(directory, storage_backend=backend) as app:
            client = app.test_client()
            for block in a.chain[1:3]:
                assert post_block(client, block).status_code == 201
            assert client.get(f"/balances/{alice.address}").json["confirmed_nonce"] == 2
            assert post_block(client, b.chain[2]).status_code == 202
            assert post_block(client, b.chain[3]).status_code == 202
        with node.owned_app(directory, storage_backend=backend) as app:
            client = app.test_client()
            assert client.get("/status").json["latest_hash"] == b.latest_block().hash
            assert client.get(f"/balances/{alice.address}").json["confirmed_nonce"] == 0
            assert [tx["hash"] for tx in client.get("/mempool").json["transactions"]] == [
                tx.transaction_hash() for tx in txs]
            assert post_block(client, a.chain[3]).status_code == 202
            assert post_block(client, a.chain[4]).status_code == 202
        with node.owned_app(directory, storage_backend=backend) as app:
            client = app.test_client()
            status = client.get("/status").json
            assert status["latest_hash"] == a.latest_block().hash
            assert status["cumulative_work"] == a.calculate_cumulative_work()
            assert client.get("/mempool").json["size"] == 0
            assert client.get(f"/balances/{bob.address}").json["balance"] == 10
            assert client.get(f"/balances/{alice.address}").json["confirmed_nonce"] == 2
            records = client.get("/transactions?limit=100").json["transactions"]
            for tx in txs:
                matches = [record for record in records if record["hash"] == tx.transaction_hash()]
                assert len(matches) == 1
                assert matches[0]["confirmations"] == 3
            events = client.get("/reorgs").json["reorgs"]
            assert [(e["old_tip"], e["new_tip"]) for e in events] == [
                (b.chain[3].hash, a.chain[4].hash), (a.chain[2].hash, b.chain[3].hash)]
            final.append((client.get("/chain").json["chain"], status["cumulative_work"],
                          client.get(f"/balances/{alice.address}").json,
                          client.get(f"/balances/{bob.address}").json))
        if backend == "sqlite":
            revision, snapshot = SQLiteStateRepository(directory / "state.db").load_node()
            assert snapshot.reorgs[-1]["revision"] == revision
            assert set(snapshot.side_branches) == {block.hash for block in b.chain[2:]}
    assert final[0] == final[1]


# The child holds the real node ownership lock. Fault injection happens inside
# the runtime's checkpoint path, not in a separate synthetic SQL transaction.
CHILD = """
import json, sys, time
from pathlib import Path
from dataclasses import asdict
sys.path.insert(0, sys.argv[1])
import node
from sqlite_repository import SQLiteStateRepository
node.DEFAULT_DIFFICULTY = 1
directory, phase, request_file, marker = Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5])
def pause(snapshot, revision):
    marker.with_suffix(".json").write_text(json.dumps([revision, asdict(snapshot)]))
    marker.touch()
    time.sleep(120)
with node.owned_app(directory, storage_backend="sqlite") as app:
    if phase == "before":
        original = SQLiteStateRepository._write_snapshot
        def write(self, connection, rows, snapshot, revision):
            original(self, connection, rows, snapshot, revision)
            pause(snapshot, revision)
        SQLiteStateRepository._write_snapshot = write
    else:
        original = SQLiteStateRepository.commit_node
        def commit(self, snapshot, **kwargs):
            revision = original(self, snapshot, **kwargs)
            pause(snapshot, revision)
            return revision
        SQLiteStateRepository.commit_node = commit
    def forbidden(*args, **kwargs):
        marker.with_suffix(".broadcast").touch()
        raise AssertionError("network effect before fault boundary")
    node.post_json = forbidden
    endpoint, payload = json.loads(request_file.read_text())
    app.test_client().post(endpoint, json=payload)
"""


@pytest.mark.parametrize("operation", ["mine", "reorg"])
@pytest.mark.parametrize("phase", ["before", "after"])
def test_node_process_death_at_commit_boundary(tmp_path, operation, phase):
    from dataclasses import asdict

    a, b, alice, bob, txs = branch_history(tmp_path)
    directory = tmp_path / "node"
    with node.owned_app(directory, storage_backend="sqlite") as app:
        client = app.test_client()
        assert post_block(client, a.chain[1]).status_code == 201
        if operation == "mine":
            for tx in txs:
                assert client.post("/transactions", json={"transaction": tx.to_dict()}).status_code == 201
            # The next mine would broadcast; the child must stop before that.
            assert client.post("/peers", json={"peer": "http://node2:5000"}).status_code == 201
            request = ["/mine", {"miner_address": bob.address}]
        else:
            assert post_block(client, a.chain[2]).status_code == 201
            assert post_block(client, b.chain[2]).status_code == 202
            request = ["/blocks", {"block": b.chain[3].to_dict()}]
    repo = SQLiteStateRepository(directory / "state.db")
    before = repo.load_node()
    request_file = tmp_path / "request.json"
    request_file.write_text(json.dumps(request))
    marker = tmp_path / "ready"
    src = Path(node.__file__).resolve().parent
    child = subprocess.Popen([sys.executable, "-c", CHILD, str(src), str(directory),
                              phase, str(request_file), str(marker)])
    try:
        deadline = time.monotonic() + 20
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marker.exists(), "child did not reach the selected commit boundary"
        with pytest.raises(StateDirectoryBusyError):
            with state_directory_lock(directory):
                pytest.fail("second writer acquired the live node directory")
        assert not marker.with_suffix(".broadcast").exists()
        expected_revision, expected = json.loads(marker.with_suffix(".json").read_text())
        assert expected_revision == before[0] + 1
        if phase == "before":
            assert repo.load_node() == before
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)

    revision, recovered = repo.load_node()
    if phase == "before":
        assert (revision, recovered) == before
    else:
        assert revision == expected_revision
        assert asdict(recovered) == expected
        if operation == "mine":
            assert not recovered.chain["mempool"]
            assert len(recovered.chain["chain"]) == 3
        else:
            assert recovered.chain["chain"][-1]["hash"] == b.latest_block().hash
            assert recovered.side_branches == [a.chain[2].hash]
            assert recovered.chain["mempool"] == [tx.to_dict() for tx in txs]
            assert recovered.reorgs[-1]["revision"] == revision
    with node.owned_app(directory, storage_backend="sqlite") as app:
        client = app.test_client()
        assert client.get("/health").status_code == 200
        assert client.get("/status").json["latest_hash"] == recovered.chain["chain"][-1]["hash"]
    assert repo.load_node() == (revision, recovered)


def test_backup_api_restores_latest_revision_with_uncheckpointed_wal(tmp_path):
    directory = tmp_path / "node"
    with node.owned_app(directory, storage_backend="sqlite") as app:
        client = app.test_client()
        repo = SQLiteStateRepository(directory / "state.db")
        miner = Wallet.generate()
        # A long-lived read transaction pins an older WAL snapshot.
        with closing(sqlite3.connect(repo.path, isolation_level=None)) as reader:
            reader.execute("BEGIN")
            assert reader.execute("SELECT revision FROM chain_meta").fetchone() == (0,)
            assert client.post("/mine", json={"miner_address": miner.address}).status_code == 200
            assert reader.execute("SELECT revision FROM chain_meta").fetchone() == (0,)
            assert Path(str(repo.path) + "-wal").stat().st_size > 32
            expected = repo.load_node()
            restored = tmp_path / "restored"
            restored.mkdir()
            destination = restored / "state.db"
            # Open a fresh source connection, not the pinned old reader.
            with closing(sqlite3.connect(repo.path)) as source, closing(sqlite3.connect(destination)) as target:
                source.backup(target)
                assert target.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
                assert target.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                assert target.execute("PRAGMA foreign_key_check").fetchall() == []
            reader.execute("ROLLBACK")
    assert SQLiteStateRepository(destination).load_node() == expected
    with node.owned_app(restored, storage_backend="sqlite") as app:
        assert app.test_client().get(f"/balances/{miner.address}").json["balance"] == 50


def test_non_wal_database_rejected_without_fallback(tmp_path):
    with node.owned_app(tmp_path, storage_backend="sqlite"):
        pass
    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
    before = path.read_bytes()
    with pytest.raises(StatePersistenceError, match="WAL"):
        with node.owned_app(tmp_path, storage_backend="sqlite"):
            pytest.fail("unexpected startup")
    assert path.read_bytes() == before
    assert not (tmp_path / "chain.json").exists()
