"""Proposed protocol vectors only: these are not active v0.2 consensus tests."""
import hashlib
import json
from pathlib import Path


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def proposed_network_id(manifest):
    return hashlib.sha3_256(b"QCHAIN-NETWORK-V1\x00" + canonical(manifest)).hexdigest()


def vector():
    path = Path(__file__).resolve().parents[1] / "docs" / "protocol-identity-v3-vector.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_proposed_manifest_and_signing_preimage_vectors():
    data = vector()
    network_id = proposed_network_id(data["manifest"])
    assert network_id == data["network_id"]
    message = b"QCHAIN-TX-V1\x00" + bytes.fromhex(network_id) + canonical(data["payload"])
    assert hashlib.sha3_256(message).hexdigest() == data["signing_preimage_sha3_256"]


def test_proposed_network_id_separates_instances_and_parameters():
    data = vector()
    manifest = data["manifest"]
    assert proposed_network_id(dict(reversed(list(manifest.items())))) == data["network_id"]
    for change in ({"network_instance": "00" * 16},
                   {"mining_reward": 51},
                   {"difficulty_adjustment_interval": 6},
                   {"protocol_version": 4}):
        assert proposed_network_id({**manifest, **change}) != data["network_id"]
