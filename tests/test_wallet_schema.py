"""Mission 006-A: strict keystore schema and snapshot-safe import/backup."""
import json
from argparse import Namespace

import pytest

import qchain
from wallet import Wallet, load_wallet_json, validate_wallet_snapshot, MAX_WALLET_BYTES


@pytest.fixture
def encrypted(tmp_path):
    path = tmp_path / "source.json"
    wallet = Wallet.generate()
    wallet.save(str(path), "password")
    return path, wallet, load_wallet_json(path)


@pytest.mark.parametrize("changes", [
    {"version": True}, {"version": 3}, {"encrypted": 1}, {"encrypted": False},
    {"address": "0" * 40}, {"public_key": "bad"}, {"salt": "bad"},
    {"kdf": "unsupported"}, {"kdf_iterations": False},
    {"private_key_encrypted": 123}, {"private_key_encrypted": "not-base64"},
    {"private_key": "00" * 32}, {"created_at": "not-a-date"},
])
def test_malformed_encrypted_schema_rejected_before_unlock(encrypted, monkeypatch, changes):
    path, _, data = encrypted
    data.update(changes)
    path.write_text(json.dumps(data))
    monkeypatch.setattr(Wallet, "_derive_encryption_key",
                        lambda *a, **k: pytest.fail("KDF ran for invalid schema"))
    with pytest.raises(ValueError):
        Wallet.load_metadata(str(path))
    with pytest.raises(ValueError):
        Wallet.load(str(path), "password")


@pytest.mark.parametrize("missing", ["address", "public_key", "salt", "kdf", "private_key_encrypted"])
def test_missing_encrypted_fields_rejected(encrypted, missing):
    path, _, data = encrypted
    del data[missing]
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        Wallet.load(str(path), "password")


def test_legacy_and_implicit_iteration_compatibility(encrypted, tmp_path):
    path, wallet, data = encrypted
    del data["kdf_iterations"]
    path.write_text(json.dumps(data))
    assert Wallet.load(str(path), "password").address == wallet.address
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"public_key": wallet.public_key, "private_key": wallet.private_key}))
    assert Wallet.load(str(legacy)).address == wallet.address
    assert Wallet.load_metadata(str(legacy))["version"] == 1


@pytest.mark.parametrize("raw", [
    b'{"version":1,"version":2}', b'{"value":NaN}', b'\xff', b'[]',
    b' ' * (MAX_WALLET_BYTES + 1),
])
def test_strict_wallet_json_reader(tmp_path, raw):
    path = tmp_path / "invalid.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="missing, unreadable or invalid"):
        load_wallet_json(path)
    assert path.read_bytes() == raw


def test_import_publishes_exact_validated_snapshot_after_source_replacement(encrypted, tmp_path, monkeypatch):
    source, original, data = encrypted
    replacement = Wallet.generate()
    monkeypatch.setattr(qchain, "WALLETS_DIR", tmp_path / "wallets")

    def replace_during_prompt(*args, **kwargs):
        replacement.save(str(source), "password", overwrite=True)
        return "password"

    monkeypatch.setattr(qchain, "prompt_password", replace_during_prompt)
    qchain.command_wallet_import(Namespace(source=source, name="restored"))
    destination = qchain.wallet_path("restored")
    assert load_wallet_json(destination) == data
    assert Wallet.load(str(destination), "password").address == original.address
    assert Wallet.load(str(source), "password").address == replacement.address


def test_backup_uses_one_structurally_validated_snapshot(encrypted, tmp_path, monkeypatch):
    source, _, data = encrypted
    monkeypatch.setattr(qchain, "wallet_path", lambda name: source)
    reads = []
    real_load = qchain.load_wallet_json

    def read_once(path):
        reads.append(path)
        assert len(reads) == 1
        return real_load(path)

    monkeypatch.setattr(qchain, "load_wallet_json", read_once)
    destination = tmp_path / "backup.json"
    qchain.command_wallet_backup(Namespace(name="alice", destination=destination))
    assert reads == [source]
    assert load_wallet_json(destination) == data


def test_invalid_or_plaintext_snapshot_never_published(encrypted, tmp_path, monkeypatch):
    source, wallet, data = encrypted
    monkeypatch.setattr(qchain, "WALLETS_DIR", tmp_path / "wallets")
    data["private_key"] = wallet.private_key
    source.write_text(json.dumps(data))
    monkeypatch.setattr(qchain, "prompt_password", lambda *a: pytest.fail("invalid schema prompted for password"))
    with pytest.raises(ValueError):
        qchain.command_wallet_import(Namespace(source=source, name="restored"))
    assert not qchain.wallet_path("restored").exists()
    monkeypatch.setattr(qchain, "wallet_path", lambda name: source)
    destination = tmp_path / "backup.json"
    with pytest.raises(ValueError):
        qchain.command_wallet_backup(Namespace(name="alice", destination=destination))
    assert not destination.exists()
