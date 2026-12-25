"""Isolated v0.3 storage: real files, SQLite transactions and restart gates."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from protocol_v3 import NetworkManifest, canonical, decode_json, decode_json_text
from protocol_v3_storage import (
    JSON_NAME, SQLITE_NAME, SQLITE_APPLICATION_ID, initialize_v3_store, open_v3_store,
)
from state_lock import StateDirectoryBusyError
from runtime_storage import require_backend
from storage_utils import StatePersistenceError, atomic_write_json

BACKENDS = ("json", "sqlite")


class V3StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        vector = Path(__file__).resolve().parents[1] / "docs" / "protocol-v03-codec-vectors.json"
        self.vector = json.loads(vector.read_text(encoding="utf-8"))
        self.manifest = NetworkManifest.from_dict(self.vector["manifest"])
        self.other = replace(self.manifest, network_instance="0"*31+"2")
        self.genesis = self.vector["genesis"]
        self.first = self.vector["first_block"]
        self.second = self.vector["second_block"]

    def path(self, folder, backend):
        return folder / (JSON_NAME if backend == "json" else SQLITE_NAME)

    def create(self, path, backend):
        return initialize_v3_store(path, backend, self.manifest, self.genesis)

    def open(self, path, backend, manifest=None):
        return open_v3_store(path, backend, manifest if manifest is not None else self.manifest)

    def _record(self, path, backend):
        file = self.path(path, backend)
        if backend == "json":
            return json.loads(file.read_text())
        with closing(sqlite3.connect(file)) as connection:
            return json.loads(connection.execute("SELECT payload FROM snapshot").fetchone()[0])

    def _overwrite(self, path, backend, record):
        file = self.path(path, backend)
        if backend == "json":
            file.write_text(canonical(record).decode("ascii"))
        else:
            with closing(sqlite3.connect(file)) as connection, connection:
                connection.execute("UPDATE snapshot SET payload=? WHERE singleton=1",
                                   (canonical(record).decode("ascii"),))

    def test_roundtrip_full_snapshot_and_manifest(self):
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                path = self.root / backend
                with self.create(path, backend) as store:
                    self.assertEqual(store.revision, 0)
                    self.assertEqual(store.snapshot["chain"], [self.genesis])
                    candidate = store.snapshot
                    candidate["chain"].append(self.first)
                    candidate["mempool"] = [self.vector["transaction"]]
                    candidate["archive"] = [self.second]
                    candidate["side_branches"] = [self.second["hash"]]
                    candidate["peers"] = ["http://node2:5000"]
                    candidate["reorgs"] = [{"old_tip": self.second["hash"],
                                           "new_tip": self.first["hash"], "timestamp_ms": 20000}]
                    self.assertEqual(store.commit(candidate, expected_revision=0), 1)
                    self.assertEqual(store.snapshot, candidate)
                    candidate["chain"].clear()
                    self.assertEqual(len(store.snapshot["chain"]), 2)
                with self.assertRaises(StatePersistenceError):
                    _ = store.snapshot
                raw = self._record(path, backend)
                self.assertEqual(raw["manifest"], self.manifest.to_dict())
                self.assertEqual(raw["network_id"], self.manifest.network_id)
                with self.open(path, backend) as reopened:
                    self.assertEqual(reopened.revision, 1)
                    self.assertEqual(reopened.snapshot, raw["state"])
                    candidate = reopened.snapshot
                    candidate["chain"].append(self.second)
                    candidate["mempool"].clear()
                    candidate["side_branches"].clear()
                    self.assertEqual(reopened.commit(candidate, expected_revision=1), 2)
                with self.open(path, backend) as resumed:
                    self.assertEqual(resumed.revision, 2)
                    self.assertEqual(resumed.snapshot["chain"][-1], self.second)
                if backend == "sqlite":
                    with closing(sqlite3.connect(self.path(path, backend))) as conn:
                        self.assertEqual(conn.execute("PRAGMA application_id").fetchone(), (SQLITE_APPLICATION_ID,))
                        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_missing_open_does_not_create_directory(self):
        for backend in BACKENDS:
            folder = self.root / backend
            with self.assertRaises(StatePersistenceError), self.open(folder, backend):
                self.fail("unexpected initialization")
            self.assertFalse(folder.exists())

    def test_legacy_and_mixed_directories_untouched(self):
        for backend in BACKENDS:
            for legacy in ("chain.json", "state.db", "wallets", "unknown.txt"):
                with self.subTest(backend=backend, legacy=legacy):
                    folder = self.root / f"{backend}-{legacy}"
                    folder.mkdir()
                    foreign = folder / legacy
                    foreign.write_bytes(b"old state")
                    for action in (self.create, self.open):
                        with self.assertRaises(StatePersistenceError), action(folder, backend):
                            self.fail("unexpected open")
                        self.assertEqual({p.name for p in folder.iterdir()}, {legacy})
                        self.assertEqual(foreign.read_bytes(), b"old state")

    def test_initialization_refuses_nested_authority_directory(self):
        for backend in BACKENDS:
            old = self.root / ("old-"+backend)
            old.mkdir()
            (old / "chain.json").write_text("legacy authority")
            nested = old / "nested" / "new"
            with self.assertRaises(StatePersistenceError), self.create(nested, backend):
                self.fail("created v0.3 beneath legacy authority")
            self.assertFalse((old / "nested").exists())

    def test_invalid_genesis_leaves_no_directory(self):
        bad = deepcopy(self.genesis)
        bad["hash"] = "0"*64
        for backend in BACKENDS:
            path = self.root / backend
            with self.assertRaises(StatePersistenceError), initialize_v3_store(
                    path, backend, self.manifest, bad):
                self.fail("unexpected initialization")
            self.assertFalse(path.exists())

    def test_reinitialize_and_wrong_backend_fail(self):
        for backend in BACKENDS:
            path = self.root / backend
            with self.create(path, backend):
                pass
            before = self._record(path, backend)
            with self.assertRaises(StatePersistenceError), self.create(path, backend):
                self.fail("overwrote existing state")
            with self.assertRaises(StatePersistenceError), self.open(path, "sqlite" if backend == "json" else "json"):
                self.fail("wrong backend")
            self.assertEqual(self._record(path, backend), before)

    def test_same_genesis_different_network_refused(self):
        for backend in BACKENDS:
            path = self.root / backend
            with self.create(path, backend):
                pass
            before = self.path(path, backend).read_bytes()
            for wrong in (self.other, replace(self.manifest, mining_reward=51)):
                with self.assertRaisesRegex(StatePersistenceError, "identity mismatch"), self.open(path, backend, wrong):
                    self.fail("cross-network open")
            self.assertEqual(self.path(path, backend).read_bytes(), before)

    def test_missing_metadata_and_wrong_id_never_reset(self):
        for backend in BACKENDS:
            for kind in ("missing", "id", "parameter", "storage_version", "bool_revision"):
                with self.subTest(backend=backend, kind=kind):
                    path = self.root / f"{backend}-{kind}"
                    with self.create(path, backend):
                        pass
                    raw = self._record(path, backend)
                    if kind == "missing":
                        del raw["manifest"]
                    elif kind == "id":
                        raw["network_id"] = self.other.network_id
                    elif kind == "parameter":
                        raw["manifest"]["mining_reward"] = 51
                    elif kind == "storage_version":
                        raw["storage_version"] = True
                    else:
                        raw["revision"] = False
                    self._overwrite(path, backend, raw)
                    before = self.path(path, backend).read_bytes()
                    with self.assertRaises(StatePersistenceError), self.open(path, backend):
                        self.fail("unexpected recovery")
                    self.assertEqual(self.path(path, backend).read_bytes(), before)

    def test_corrupt_storage_and_duplicate_keys_refused(self):
        for backend in BACKENDS:
            folder = self.root / backend
            folder.mkdir()
            self.path(folder, backend).write_bytes(b"corrupt")
            before = self.path(folder, backend).read_bytes()
            with self.assertRaises(StatePersistenceError), self.open(folder, backend):
                self.fail("unexpected recovery")
            self.assertEqual(self.path(folder, backend).read_bytes(), before)
        folder = self.root / "duplicate"
        with self.create(folder, "json"):
            pass
        file = self.path(folder, "json")
        raw = canonical(self._record(folder, "json"))
        file.write_bytes(raw[:-1] + b',"revision":0}')
        before = file.read_bytes()
        with self.assertRaises(StatePersistenceError), self.open(folder, "json"):
            self.fail("duplicate key accepted")
        self.assertEqual(file.read_bytes(), before)

    def test_sqlite_schema_and_revision_gates(self):
        for kind in ("application_id", "user_version", "row_revision", "unexpected_table"):
            path = self.root / kind
            with self.create(path, "sqlite"):
                pass
            file = self.path(path, "sqlite")
            with closing(sqlite3.connect(file)) as conn, conn:
                command = {"application_id": "PRAGMA application_id=0",
                           "user_version": "PRAGMA user_version=9",
                           "row_revision": "UPDATE snapshot SET revision=1",
                           "unexpected_table": "CREATE TABLE extra (x INTEGER)"}[kind]
                conn.execute(command)
            before = file.read_bytes()
            with self.assertRaises(StatePersistenceError), self.open(path, "sqlite"):
                self.fail("schema mismatch accepted")
            self.assertEqual(file.read_bytes(), before)

    def test_links_and_unexpected_sidecars_are_refused(self):
        for backend in BACKENDS:
            path = self.root / backend
            with self.create(path, backend):
                pass
            extra = path / "unexpected"
            extra.write_text("foreign")
            with self.assertRaises(StatePersistenceError), self.open(path, backend):
                self.fail("unexpected file accepted")
            extra.unlink()
            if os.name == "posix":
                alias = self.root / (backend + "-alias")
                alias.symlink_to(path, target_is_directory=True)
                with self.assertRaises(StatePersistenceError), self.open(alias, backend):
                    self.fail("directory symlink accepted")
                hardlink = self.root / (backend + "-hardlink")
                os.link(self.path(path, backend), hardlink)
                with self.assertRaises(StatePersistenceError), self.open(path, backend):
                    self.fail("hardlinked authority accepted")
                hardlink.unlink()
        dirpath = self.root / "incomplete"
        dirpath.mkdir()
        (dirpath / (SQLITE_NAME+"-wal")).touch()
        with self.assertRaises(StatePersistenceError), self.open(dirpath, "sqlite"):
            self.fail("sidecar-only accepted")

    def test_invalid_candidate_does_not_change_revision(self):
        for backend in BACKENDS:
            path = self.root / backend
            with self.create(path, backend) as store:
                for kind in ("foreign_block", "broken_link", "coinbase_pending",
                             "duplicate_pending", "unknown_pool", "bad_reorg"):
                    candidate = store.snapshot
                    if kind == "foreign_block":
                        candidate["chain"].append(deepcopy(self.first))
                        candidate["chain"][1]["header"]["network_id"] = self.other.network_id
                    elif kind == "broken_link":
                        candidate["chain"].append(self.second)
                    elif kind == "coinbase_pending":
                        candidate["mempool"] = [self.first["transactions"][0]]
                    elif kind == "duplicate_pending":
                        candidate["mempool"] = [self.vector["transaction"]]*2
                    elif kind == "unknown_pool":
                        candidate["orphans"] = [self.first["hash"]]
                    else:
                        candidate["reorgs"] = [{"old_tip": self.genesis["hash"],
                                               "new_tip": self.genesis["hash"], "timestamp_ms": 0.0}]
                    with self.subTest(backend=backend, kind=kind), self.assertRaises(StatePersistenceError):
                        store.commit(candidate, expected_revision=0)
                    self.assertEqual(store.revision, 0)
                    self.assertEqual(store.snapshot["chain"], [self.genesis])
                with self.assertRaisesRegex(StatePersistenceError, "stale"):
                    store.commit(store.snapshot, expected_revision=True)
                self.assertEqual(store.commit(store.snapshot, expected_revision=0), 1)

    def test_single_writer_and_stale_lease(self):
        for backend in BACKENDS:
            path = self.root / backend
            with self.create(path, backend) as store:
                with self.assertRaises(StateDirectoryBusyError), self.open(path, backend):
                    self.fail("second writer opened")
                self.assertEqual(store.commit(store.snapshot, expected_revision=0), 1)
                with self.assertRaises(StatePersistenceError):
                    store.commit(store.snapshot, expected_revision=0)

    def test_json_uncertain_publish_quarantines_and_reopens_new_revision(self):
        path = self.root / "json"
        with self.create(path, "json") as store:
            candidate = store.snapshot
            candidate["chain"].append(self.first)

            def fail_after_publish(*args, **kwargs):
                atomic_write_json(*args, **kwargs)
                raise OSError("injected post-publication error")

            with patch("protocol_v3_storage.atomic_write_json", side_effect=fail_after_publish):
                with self.assertRaises(StatePersistenceError):
                    store.commit(candidate, expected_revision=0)
            with self.assertRaisesRegex(StatePersistenceError, "quarantined"):
                _ = store.snapshot
            with self.assertRaises(StatePersistenceError):
                store.commit(candidate, expected_revision=0)
        with self.open(path, "json") as recovered:
            self.assertEqual(recovered.revision, 1)
            self.assertEqual(recovered.snapshot["chain"][-1], self.first)

    def test_json_prepublication_failure_keeps_previous_revision(self):
        path = self.root / "json"
        with self.create(path, "json") as store:
            with patch("protocol_v3_storage.atomic_write_json", side_effect=OSError("injected")):
                with self.assertRaises(StatePersistenceError):
                    store.commit(store.snapshot, expected_revision=0)
            with self.assertRaises(StatePersistenceError):
                _ = store.revision
        with self.open(path, "json") as recovered:
            self.assertEqual(recovered.revision, 0)

    def test_sqlite_failure_rolls_back_whole_snapshot(self):
        path = self.root / "sqlite"
        with self.create(path, "sqlite") as store:
            candidate = store.snapshot
            candidate["chain"].append(self.first)
            original = store._write_sql

            def fail_after_update(connection, payload, revision):
                original(connection, payload, revision)
                connection.execute("INSERT INTO snapshot VALUES (1, 0, 'bad')")

            with patch.object(store, "_write_sql", side_effect=fail_after_update):
                with self.assertRaises(StatePersistenceError):
                    store.commit(candidate, expected_revision=0)
            with self.assertRaises(StatePersistenceError):
                _ = store.snapshot
        with self.open(path, "sqlite") as recovered:
            self.assertEqual(recovered.revision, 0)
            self.assertEqual(recovered.snapshot["chain"], [self.genesis])

    def test_external_same_revision_tampering_quarantines_writer(self):
        for backend in BACKENDS:
            path = self.root / backend
            with self.create(path, backend) as store:
                raw = self._record(path, backend)
                raw["state"]["peers"] = ["http://other:5000"]
                self._overwrite(path, backend, raw)
                candidate = store.snapshot
                with self.assertRaisesRegex(StatePersistenceError, "snapshot changed"):
                    store.commit(candidate, expected_revision=0)
                with self.assertRaises(StatePersistenceError):
                    _ = store.snapshot
            with self.open(path, backend) as recovered:
                self.assertEqual(recovered.revision, 0)
                self.assertEqual(recovered.snapshot["peers"], ["http://other:5000"])

    def test_backup_restore_and_cross_network_swap(self):
        for backend in BACKENDS:
            src, dst = self.root / (backend+"-src"), self.root / (backend+"-dst")
            with self.create(src, backend) as store:
                candidate = store.snapshot
                candidate["chain"].append(self.first)
                store.commit(candidate, expected_revision=0)
            dst.mkdir()
            if backend == "json":
                shutil.copyfile(self.path(src, backend), self.path(dst, backend))
            else:
                with closing(sqlite3.connect(self.path(src, backend))) as source:
                    with closing(sqlite3.connect(self.path(dst, backend))) as dest:
                        source.backup(dest)
            with self.open(dst, backend) as recovered:
                self.assertEqual(recovered.revision, 1)
                self.assertEqual(recovered.snapshot, candidate)
            with self.assertRaises(StatePersistenceError), self.open(dst, backend, self.other):
                self.fail("restored a foreign network")

    def test_legacy_backend_guard_refuses_v3_directory(self):
        for backend in BACKENDS:
            path = self.root / backend
            with self.create(path, backend):
                pass
            for legacy in BACKENDS:
                with self.assertRaisesRegex(StatePersistenceError, "v0.3 state"):
                    require_backend(path, legacy)
                with self.assertRaisesRegex(StatePersistenceError, "v0.3 state"):
                    require_backend(path / "nested", legacy)
            self.assertFalse((path / "chain.json").exists())
            self.assertFalse((path / "state.db").exists())
        empty = self.root / "legacy"
        empty.mkdir()
        self.assertEqual(require_backend(empty, "json"), empty / "state.db")

    def test_disk_decoder_retains_strict_grammar_without_wire_size_cap(self):
        text = '{"payload":"' + "x" * (2 * 1024 * 1024) + '"}'
        with self.assertRaises(ValueError):
            decode_json(text.encode("ascii"))
        self.assertEqual(len(decode_json_text(text)["payload"]), 2 * 1024 * 1024)
        with self.assertRaises(ValueError):
            decode_json_text('{"manifest":{},"manifest":{}}')

    def test_json_process_death_before_publish_preserves_authority(self):
        path = self.root / "json-death"
        with self.create(path, "json"):
            pass
        before = self.path(path, "json").read_bytes()
        manifest_file = self.root / "manifest-json.json"
        manifest_file.write_bytes(canonical(self.manifest.to_dict()))
        ready = self.root / "json-ready"
        src = Path(__file__).resolve().parents[1] / "src"
        code = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from protocol_v3 import NetworkManifest
from protocol_v3_storage import open_v3_store
import storage_utils
manifest = NetworkManifest.from_json(Path(sys.argv[2]).read_bytes())
with open_v3_store(Path(sys.argv[3]), "json", manifest) as store:
    def pause(source, target):
        Path(sys.argv[4]).touch()
        time.sleep(60)
    storage_utils.os.replace = pause
    candidate = store.snapshot
    candidate["peers"] = ["http://node2:5000"]
    store.commit(candidate, expected_revision=0)
"""
        process = subprocess.Popen([sys.executable, "-c", code, str(src), str(manifest_file),
                                    str(path), str(ready)])
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.exists(), "child did not reach atomic publication")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
        self.assertEqual(self.path(path, "json").read_bytes(), before)
        # A killed writer can leave a temporary file. Fail closed, then model
        # explicit operator inspection/removal of just that known abandoned file.
        with self.assertRaises(StatePersistenceError), self.open(path, "json"):
            self.fail("unexpected recovery")
        abandoned = list(path.glob("." + JSON_NAME + ".*.tmp"))
        self.assertEqual(len(abandoned), 1)
        abandoned[0].unlink()
        with self.open(path, "json") as recovered:
            self.assertEqual(recovered.revision, 0)
            self.assertEqual(recovered.snapshot["peers"], [])

    def test_sqlite_process_death_before_commit_recovers_previous_state(self):
        path = self.root / "death"
        with self.create(path, "sqlite"):
            pass
        manifest_file = self.root / "manifest.json"
        manifest_file.write_bytes(canonical(self.manifest.to_dict()))
        ready = self.root / "ready"
        src = Path(__file__).resolve().parents[1] / "src"
        code = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from protocol_v3 import NetworkManifest
from protocol_v3_storage import open_v3_store
manifest = NetworkManifest.from_json(Path(sys.argv[2]).read_bytes())
with open_v3_store(Path(sys.argv[3]), "sqlite", manifest) as store:
    original = store._write_sql
    def pause(connection, payload, revision):
        original(connection, payload, revision)
        Path(sys.argv[4]).touch()
        time.sleep(60)
    store._write_sql = pause
    candidate = store.snapshot
    candidate["peers"] = ["http://node2:5000"]
    store.commit(candidate, expected_revision=0)
"""
        process = subprocess.Popen([sys.executable, "-c", code, str(src), str(manifest_file),
                                    str(path), str(ready)])
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.exists(), "child did not reach uncommitted SQL update")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
        with self.open(path, "sqlite") as recovered:
            self.assertEqual(recovered.revision, 0)
            self.assertEqual(recovered.snapshot["peers"], [])


if __name__ == "__main__":
    unittest.main()
