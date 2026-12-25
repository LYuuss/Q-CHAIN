"""Opt-in, isolated v0.3 snapshot storage, independent of the legacy runtime.

Only a cooperating local operator may use this experimental repository.
The caller must validate contextual consensus before committing; the storage
checks domain, encoding, proof, and referential integrity, not ledger state.
"""
import os
import sqlite3
from contextlib import closing, contextmanager
from copy import deepcopy
from pathlib import Path

from protocol_v3 import (
    NetworkManifest, canonical, decode_json_text, transaction_hash,
    verify_block_envelope, verify_genesis, verify_transaction,
)
from state_lock import state_directory_lock
from storage_utils import StatePersistenceError, atomic_write_json
from validation import MAX_INTEGER, MAX_MEMPOOL_TRANSACTIONS, is_hex, is_integer

JSON_NAME = "snapshot-v3.json"
SQLITE_NAME = "snapshot-v3.db"
LOCK_NAME = ".qchain-state.lock"
V3_RESERVED_NAMES = frozenset((JSON_NAME, SQLITE_NAME, SQLITE_NAME+"-wal",
                               SQLITE_NAME+"-shm", SQLITE_NAME+"-journal"))
STORAGE_VERSION = 1
SQLITE_APPLICATION_ID = 0x51433353  # QC3S, distinct from legacy SQLite schema.
STATE_FIELDS = frozenset(("chain", "mempool", "archive", "orphans",
                          "side_branches", "peers", "reorgs"))
RECORD_FIELDS = frozenset(("storage_version", "manifest", "network_id", "revision", "state"))
EVENT_INTEGERS = frozenset(("old_height", "new_height", "common_ancestor_height",
                            "disconnected_block_count", "connected_block_count",
                            "recovered_transaction_count", "rejected_transaction_count",
                            "timestamp_ms"))
EVENT_FIELDS = EVENT_INTEGERS | {"old_tip", "new_tip", "reason", "revision"}
SQLITE_SCHEMA = (
    "CREATE TABLE snapshot (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
    "revision INTEGER NOT NULL CHECK(revision>=0), payload TEXT NOT NULL)"
)


def _check(condition, detail):
    if not condition:
        raise ValueError(detail)


def _exact(value, fields):
    _check(type(value) is dict and set(value) == fields, "Invalid snapshot fields.")


def _state_for_genesis(genesis):
    state = {key: [] for key in STATE_FIELDS}
    state["chain"] = [deepcopy(genesis)]
    return state


def _validate_state(manifest, state):
    _exact(state, STATE_FIELDS)
    _check(all(type(value) is list for value in state.values()), "State fields must be lists.")
    chain = state["chain"]
    _check(chain and verify_genesis(manifest, chain[0]), "Invalid pinned genesis.")
    _check(len(chain) - 1 <= MAX_INTEGER, "Active height exceeds protocol bound.")

    active, archived, confirmed = {}, {}, set()
    for height, block in enumerate(chain):
        if height:
            _check(verify_block_envelope(manifest, block), "Invalid active block envelope.")
            _check(block["header"]["index"] == height
                   and block["header"]["previous_hash"] == chain[height - 1]["hash"],
                   "Noncontiguous active chain.")
        digest = block["hash"]
        _check(digest not in active, "Duplicate active block.")
        active[digest] = block
        for tx in block["transactions"]:
            tx_id = transaction_hash(manifest, tx)
            _check(tx_id not in confirmed, "Duplicate confirmed transaction.")
            confirmed.add(tx_id)

    for block in state["archive"]:
        _check(verify_genesis(manifest, block) or verify_block_envelope(manifest, block),
               "Invalid archived block envelope.")
        digest = block["hash"]
        _check(digest not in archived, "Duplicate archive block.")
        _check(digest not in active or active[digest] == block, "Conflicting archive block.")
        archived[digest] = block

    _check(len(state["mempool"]) <= MAX_MEMPOOL_TRANSACTIONS, "Mempool exceeds limit.")
    seen = set()
    for tx in state["mempool"]:
        _check(verify_transaction(manifest, tx) and tx["sender"] != "COINBASE",
               "Invalid pending transaction.")
        tx_id = transaction_hash(manifest, tx)
        _check(tx_id not in confirmed and tx_id not in seen, "Duplicate or confirmed pending transaction.")
        seen.add(tx_id)

    seen = set(active)
    for pool, cap in (("orphans", 100), ("side_branches", 200)):
        _check(len(state[pool]) <= cap, "Fork pool exceeds limit.")
        for digest in state[pool]:
            _check(is_hex(digest, 64) and digest in archived and digest not in seen,
                   "Invalid or overlapping fork pool member.")
            seen.add(digest)

    peers = state["peers"]
    _check(len(peers) <= 32 and all(type(peer) is str and peer for peer in peers)
           and len(peers) == len(set(peers)), "Invalid peer list.")

    _check(len(state["reorgs"]) <= 100, "Reorg history exceeds limit.")
    known = set(active) | set(archived)
    for event in state["reorgs"]:
        _check(type(event) is dict and set(event) <= EVENT_FIELDS, "Invalid reorg record.")
        _check(all(is_integer(event[key]) for key in EVENT_INTEGERS & event.keys()),
               "Invalid reorg integer.")
        if "reason" in event:
            _check(type(event["reason"]) is str and bool(event["reason"]), "Invalid reorg reason.")
        _check(all(is_hex(event.get(key), 64) and event[key] in known
                   for key in ("old_tip", "new_tip")), "Unknown reorg tip.")
        if "revision" in event and event["revision"] is not None:
            _check(is_integer(event["revision"]), "Invalid reorg revision.")


def _record(manifest, revision, state):
    return {"storage_version": STORAGE_VERSION, "manifest": manifest.to_dict(),
            "network_id": manifest.network_id, "revision": revision, "state": deepcopy(state)}


def _validate_record(manifest, record):
    _exact(record, RECORD_FIELDS)
    _check(type(record["storage_version"]) is int and record["storage_version"] == STORAGE_VERSION,
           "Unsupported v0.3 storage version.")
    # Check identity before performing proof or ledger work, even at genesis.
    stored = NetworkManifest.from_dict(record["manifest"])
    _check(stored == manifest and record["network_id"] == stored.network_id,
           "Pinned manifest or network identity mismatch.")
    _check(is_integer(record["revision"]), "Invalid storage revision.")
    _validate_state(manifest, record["state"])


def _serialize(record):
    # Local state can be larger than one wire message. Enforce the strict
    # grammar also on direct Python callers, including auxiliary metadata.
    encoded = canonical(record).decode("ascii")
    _check(decode_json_text(encoded) == record, "Noncanonical snapshot value.")
    return encoded


def _file_names(backend):
    if backend == "json":
        return JSON_NAME, set()
    if backend == "sqlite":
        return SQLITE_NAME, {SQLITE_NAME + "-wal", SQLITE_NAME + "-shm"}
    raise ValueError("Unknown v0.3 storage backend.")



def refuse_v3_directory(directory):
    """Guard legacy runtime/migration entry points on this development branch."""
    directory = Path(directory).expanduser().resolve()
    for location in (directory, *directory.parents):
        if any((location / name).exists() or (location / name).is_symlink()
               for name in V3_RESERVED_NAMES):
            raise StatePersistenceError("v0.3 state is present; legacy operations require a separate directory.")
        if location.is_dir() and any(location.glob("." + JSON_NAME + ".*.tmp")):
            raise StatePersistenceError("Incomplete v0.3 publication; inspect the directory first.")


def _inspect(directory, backend, *, creating, locked=False):
    """Refuse ambiguity, legacy files, symlinks and incomplete publication."""
    filename, sidecars = _file_names(backend)
    _check(not directory.is_symlink(), "State directory must not be a symlink.")
    if not directory.exists():
        _check(creating and not locked, "Missing authoritative v0.3 directory.")
        return
    _check(directory.is_dir(), "State path is not a directory.")
    entries = {entry.name: entry for entry in directory.iterdir()}
    _check(all(not entry.is_symlink() and entry.is_file() and entry.stat().st_nlink == 1
               for entry in entries.values()), "Unexpected, linked, or non-regular state file.")
    if creating:
        allowed = {LOCK_NAME} if locked else set()
        _check(set(entries) <= allowed, "Initialization requires an empty directory.")
    else:
        _check(filename in entries, "Missing authoritative v0.3 snapshot or incorrect backend.")
        _check(set(entries) <= {filename, LOCK_NAME} | sidecars,
               "Unexpected, legacy, or mixed-backend state files.")


def _connect(path):
    connection = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True,
                                 isolation_level=None, timeout=5)
    try:
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA synchronous=FULL")
        return connection
    except BaseException:
        connection.close()
        raise


def _sqlite_schema(connection):
    _check(connection.execute("PRAGMA application_id").fetchone()[0] == SQLITE_APPLICATION_ID,
           "Not a v0.3 snapshot database.")
    _check(connection.execute("PRAGMA user_version").fetchone()[0] == STORAGE_VERSION,
           "Unsupported SQLite snapshot schema.")
    _check(connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal",
           "SQLite WAL mode is required.")
    objects = connection.execute(
        "SELECT name, type, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ).fetchall()
    _check(objects == [("snapshot", "table", SQLITE_SCHEMA)], "Unexpected SQLite schema objects.")


class V3Store:
    """A single-writer lease; instantiate only via the context managers.

    A failed or uncertain write poisons the lease. Reopen from disk rather
    than exposing state that may not be the durable revision.
    """

    def __init__(self, directory, backend, manifest):
        self._directory = directory
        self._backend = backend
        self._manifest = manifest
        self._path = directory / _file_names(backend)[0]
        self._current = None
        self._closed = False
        self._quarantined = False

    def _healthy(self):
        if self._closed or self._quarantined or self._current is None:
            raise StatePersistenceError("v0.3 store is closed or quarantined; reopen from disk.")

    @property
    def revision(self):
        self._healthy()
        return self._current["revision"]

    @property
    def snapshot(self):
        self._healthy()
        return deepcopy(self._current["state"])

    def _read_json(self):
        record = decode_json_text(self._path.read_text(encoding="utf-8"))
        _validate_record(self._manifest, record)
        return record

    def _read_sql(self, connection):
        _sqlite_schema(connection)
        rows = connection.execute("SELECT singleton, revision, payload FROM snapshot").fetchall()
        _check(len(rows) == 1 and rows[0][0] == 1, "Missing or ambiguous authoritative SQLite row.")
        _, revision, payload = rows[0]
        record = decode_json_text(payload)
        _validate_record(self._manifest, record)
        _check(type(revision) is int and revision == record["revision"], "SQLite revision mismatch.")
        return record

    def _read(self):
        if self._backend == "json":
            return self._read_json()
        with closing(_connect(self._path)) as connection:
            connection.execute("BEGIN")
            record = self._read_sql(connection)
            connection.execute("COMMIT")
            return record

    def _initialize(self, record):
        _validate_record(self._manifest, record)
        payload = _serialize(record)
        if self._backend == "json":
            atomic_write_json(self._path, record, overwrite=False, strict_directory_sync=True)
        else:
            # Never open an existing database in create mode.
            fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            with closing(_connect(self._path)) as connection:
                _check(connection.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal",
                       "Could not enable SQLite WAL.")
                connection.execute("BEGIN IMMEDIATE")
                try:
                    connection.execute(f"PRAGMA application_id={SQLITE_APPLICATION_ID}")
                    connection.execute(f"PRAGMA user_version={STORAGE_VERSION}")
                    connection.execute(SQLITE_SCHEMA)
                    connection.execute("INSERT INTO snapshot VALUES (1, 0, ?)", (payload,))
                    connection.execute("COMMIT")
                except BaseException:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
            if os.name == "posix":
                directory_fd = os.open(self._directory, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        self._current = deepcopy(record)

    def _write_sql(self, connection, payload, revision):
        connection.execute("UPDATE snapshot SET revision=?, payload=? WHERE singleton=1",
                           (revision, payload))

    def commit(self, state, *, expected_revision):
        """Publish the complete detached snapshot, or quarantine on write failure."""
        self._healthy()
        if type(expected_revision) is not int or expected_revision != self.revision:
            raise StatePersistenceError("Missing or stale v0.3 revision.")
        if self.revision >= MAX_INTEGER:
            raise StatePersistenceError("v0.3 revision space exhausted.")
        try:
            candidate = _record(self._manifest, self.revision + 1, state)
            _validate_record(self._manifest, candidate)
            payload = _serialize(candidate)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
            raise StatePersistenceError(f"Invalid v0.3 candidate: {error}") from error

        # The lease pins the entire previous snapshot, not only its revision.
        # The SQLite read-and-update occurs under the same write transaction.
        try:
            _inspect(self._directory, self._backend, creating=False, locked=True)
            if self._backend == "json":
                _check(self._read_json() == self._current, "Authoritative snapshot changed.")
                atomic_write_json(self._path, candidate, strict_directory_sync=True)
            else:
                with closing(_connect(self._path)) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    try:
                        _check(self._read_sql(connection) == self._current, "Authoritative snapshot changed.")
                        self._write_sql(connection, payload, candidate["revision"])
                        connection.execute("COMMIT")
                    except BaseException:
                        if connection.in_transaction:
                            connection.execute("ROLLBACK")
                        raise
        except BaseException as error:
            self._quarantined = True
            if isinstance(error, (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError)):
                raise StatePersistenceError(f"v0.3 commit failed; reopen after inspection: {error}") from error
            raise
        self._current = candidate
        return candidate["revision"]


@contextmanager
def _owned_store(directory, backend, manifest, *, creating, genesis=None):
    if type(manifest) is not NetworkManifest:
        raise TypeError("An explicit validated manifest is required.")
    requested = Path(directory).expanduser()
    if not requested.is_absolute():
        raise ValueError("An explicit absolute v0.3 state directory is required.")
    # Reject the final symlink before canonicalizing ancestors.
    if requested.is_symlink():
        raise StatePersistenceError("State directory must not be a symlink.")
    directory = requested.resolve()
    try:
        # Never create node state within another protocol's authority folder.
        legacy = ("chain.json", "state.db", "state.db-wal", "state.db-shm", "state.db-journal")
        for parent in directory.parents:
            _check(not any((parent / name).exists() or (parent / name).is_symlink()
                           for name in V3_RESERVED_NAMES | set(legacy)),
                   "Choose a directory outside an existing chain authority.")
        _inspect(directory, backend, creating=creating)
        record = _record(manifest, 0, _state_for_genesis(genesis)) if creating else None
        if creating:
            _validate_record(manifest, record)
            _serialize(record)
            if not directory.exists():
                directory.mkdir(parents=True, exist_ok=False)
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
        raise StatePersistenceError(f"v0.3 state preflight failed: {error}") from error

    # No lock file is created in rejected legacy or mixed directories.
    with state_directory_lock(directory):
        store = V3Store(directory, backend, manifest)
        try:
            _inspect(directory, backend, creating=creating, locked=True)
            if creating:
                store._initialize(record)
            else:
                store._current = store._read()
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
            store._closed = True
            raise StatePersistenceError(f"v0.3 state open failed; inspect storage: {error}") from error
        try:
            yield store
        finally:
            store._closed = True


def initialize_v3_store(directory, backend, manifest, genesis):
    """Explicit genesis-only creation; refuses every nonempty directory."""
    return _owned_store(directory, backend, manifest, creating=True, genesis=genesis)


def open_v3_store(directory, backend, manifest):
    """Reopen an existing snapshot; never initialize or migrate on read."""
    return _owned_store(directory, backend, manifest, creating=False)
