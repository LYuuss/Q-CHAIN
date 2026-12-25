"""Public vectors and negative tests of the isolated v0.3 wire codec."""
import hashlib
import json
import unittest
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

from block import Block
from crypto_provider import CryptoProvider
from protocol_v3 import (
    NetworkManifest, canonical, coinbase_amount, decode_json, header_hash,
    merkle_root, plausible_work, signing_message, transaction_hash,
    verify_block_envelope, verify_genesis, verify_transaction,
)
from validation import MAX_INTEGER, MAX_JSON_BYTES


def sha3(data):
    return hashlib.sha3_256(data).hexdigest()


class ProtocolV3Tests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "docs" / "protocol-v03-codec-vectors.json"
        self.vector = json.loads(path.read_text(encoding="utf-8"))
        self.manifest = NetworkManifest.from_dict(self.vector["manifest"])
        self.other = replace(self.manifest, network_instance="0"*31+"2")
        self.tx = self.vector["transaction"]
        self.first = self.vector["first_block"]
        self.second = self.vector["second_block"]

    def test_exact_manifest_and_domain_vectors(self):
        raw = self.vector["manifest"]
        independently_encoded = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        self.assertEqual(self.manifest.network_id, sha3(b"QCHAIN-NETWORK-V1\x00" + independently_encoded))
        self.assertEqual(self.manifest.network_id, self.vector["network_id"])
        self.assertEqual(self.other.network_id, self.vector["other_network_id"])
        self.assertNotEqual(self.other.network_id, self.manifest.network_id)
        self.assertEqual(NetworkManifest.from_json(canonical(raw)), self.manifest)
        self.assertEqual(NetworkManifest.from_dict(dict(reversed(list(raw.items())))), self.manifest)

    def test_manifest_is_immutable_and_detached(self):
        source = self.vector["manifest"]
        source["mining_reward"] = 51
        self.assertEqual(self.manifest.mining_reward, 50)
        self.manifest.to_dict()["mining_reward"] = 123
        with self.assertRaises(FrozenInstanceError):
            self.manifest.mining_reward = 51
        self.assertNotEqual(replace(self.manifest, mining_reward=51).network_id, self.manifest.network_id)

    def test_manifest_rejects_bad_schema_and_types(self):
        raw = self.manifest.to_dict()
        for change in (
            {"network_instance": "AB"*16}, {"network_instance": "0"*31},
            {"genesis_hash": "0"*63}, {"manifest_version": True}, {"protocol_version": 3.0},
            {"mining_reward": False}, {"mining_reward": MAX_INTEGER+1}, {"mining_reward": 0},
            {"initial_difficulty": 0}, {"initial_difficulty": 2, "max_difficulty": 1},
            {"min_difficulty": 2}, {"max_difficulty": 9}, {"target_block_time_seconds": 0},
            {"difficulty_adjustment_interval": 1}, {"max_wire_integer": MAX_INTEGER-1},
            {"max_block_transactions": 1001}, {"max_future_block_seconds": 121},
            {"retarget": "legacy"}, {"signature": "unknown"}, {"unknown": 1},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                NetworkManifest.from_dict({**raw, **change})
        for key in raw:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                NetworkManifest.from_dict({k: v for k, v in raw.items() if k != key})

    def test_json_rejects_duplicate_keys_and_invalid_values(self):
        for encoded in (b'{"x":1,"x":1}', b'{"a":{"x":1,"x":2}}', b'{"x":NaN}',
                        b'{"x":Infinity}', b'{"x":1e999}', b'{"x":1e-999}', b'{"x":-0.0}', b'{"x":0e0}', b'\xff', b'{"x":}', b" "*(MAX_JSON_BYTES+1),
                        b"["*5000 + b"]"*5000):
            with self.subTest(size=len(encoded)), self.assertRaises(ValueError):
                decode_json(encoded)
        quoted = {"x": "["*50 + '\\"' + "{"*50}
        self.assertEqual(decode_json(canonical(quoted)), quoted)
        self.assertEqual(decode_json(b"["*16 + b"0" + b"]"*16), json.loads("["*16+"0"+"]"*16))
        raw = canonical(self.manifest.to_dict())
        duplicate = raw[:-1]+b',"protocol_version":3}'
        with self.assertRaises(ValueError):
            NetworkManifest.from_json(duplicate)

    def test_legacy_genesis_matches_runtime(self):
        genesis = self.vector["genesis"]
        block = Block(0, "0", [], 1, timestamp=0.0)
        block.mine()
        self.assertEqual(block.to_dict(), genesis)
        self.assertTrue(verify_genesis(self.manifest, genesis))
        self.assertTrue(verify_genesis(self.other, genesis))
        for change in ({"timestamp": 0}, {"timestamp": -0.0}, {"index": False},
                       {"nonce": True}, {"network_id": self.manifest.network_id}):
            candidate = {**genesis, "header": {**genesis["header"], **change}}
            self.assertFalse(verify_genesis(self.manifest, candidate))
        self.assertFalse(verify_genesis(replace(self.manifest, genesis_hash="0"*64), genesis))

    def test_public_transaction_signature_and_hash(self):
        payload = self.vector["signing_payload"]
        expected = b"QCHAIN-TX-V1\x00" + bytes.fromhex(self.vector["network_id"]) + canonical(payload)
        self.assertEqual(signing_message(self.manifest, payload), expected)
        self.assertEqual(sha3(expected), self.vector["signing_preimage_sha3_256"])
        self.assertTrue(verify_transaction(self.manifest, self.tx))
        self.assertEqual(transaction_hash(self.manifest, self.tx), self.vector["transaction_hash"])
        self.assertEqual(transaction_hash(self.manifest, self.tx), sha3(canonical(self.tx)))

    def test_cross_network_signature_replay_and_relabel_fail(self):
        self.assertFalse(verify_transaction(self.other, self.tx))
        relabel = {**self.tx, "network_id": self.other.network_id}
        self.assertFalse(verify_transaction(self.other, relabel))
        different_policy = replace(self.manifest, mining_reward=51)
        self.assertFalse(verify_transaction(different_policy, {**self.tx, "network_id": different_policy.network_id}))

    def test_fresh_signature_uses_existing_crypto_provider(self):
        private, public = CryptoProvider.generate_keypair()
        payload = {**self.vector["signing_payload"], "sender": public}
        signed = {**payload, "signature": CryptoProvider.sign(private, signing_message(self.other, payload)),
                  "tx_version": 3, "network_id": self.other.network_id}
        self.assertTrue(verify_transaction(self.other, signed))
        self.assertFalse(verify_transaction(self.manifest, {**signed, "network_id": self.manifest.network_id}))

    def test_transaction_rejects_malformed_and_tampered_fields(self):
        for change in ({"tx_version": 2}, {"tx_version": 3.0}, {"tx_version": True},
                       {"network_id": "0"*64}, {"amount": 0}, {"amount": True},
                       {"amount": MAX_INTEGER+1}, {"amount": 6}, {"fee": -1},
                       {"nonce": 0}, {"nonce": 1.0}, {"receiver": "AB"*20},
                       {"signature": None}, {"signature": "0"*128}, {"extra": 0}):
            with self.subTest(change=change):
                self.assertFalse(verify_transaction(self.manifest, {**self.tx, **change}))
        for key in self.tx:
            self.assertFalse(verify_transaction(self.manifest, {k: v for k,v in self.tx.items() if k != key}))

    def test_legacy_transaction_cannot_be_accepted_or_relabeled(self):
        private, public = CryptoProvider.generate_keypair()
        payload = {**self.vector["signing_payload"], "sender": public}
        legacy = {**payload, "signature": CryptoProvider.sign(private, canonical(payload))}
        self.assertFalse(verify_transaction(self.manifest, legacy))
        self.assertFalse(verify_transaction(self.manifest, {**legacy, "tx_version": 3, "network_id": self.manifest.network_id}))

    def test_merkle_duplicate_last_and_empty(self):
        wires = [self.first["transactions"][0], self.tx, self.second["transactions"][0]]
        a, b, c = (sha3(canonical(tx)) for tx in wires)
        expected = sha3((sha3((a+b).encode()) + sha3((c+c).encode())).encode())
        self.assertEqual(merkle_root(self.manifest, wires), expected)
        self.assertEqual(merkle_root(self.manifest, []), sha3(b""))
        with self.assertRaises(ValueError):
            merkle_root(self.manifest, wires * 334)

    def test_block_vectors_and_hash_domain(self):
        for block in (self.first, self.second):
            expected = sha3(b"QCHAIN-BLOCK-V1\x00" + canonical(block["header"]))
            self.assertEqual(header_hash(self.manifest, block["header"]), expected)
            self.assertEqual(block["hash"], expected)
            self.assertTrue(verify_block_envelope(self.manifest, block))
            self.assertFalse(verify_block_envelope(self.other, block))

    def test_relabel_coinbase_only_block_changes_hash(self):
        changed = deepcopy(self.first)
        changed["header"]["network_id"] = self.other.network_id
        changed["transactions"][0]["network_id"] = self.other.network_id
        changed["header"]["merkle_root"] = merkle_root(self.other, changed["transactions"])
        self.assertNotEqual(header_hash(self.other, changed["header"]), changed["hash"])
        self.assertFalse(verify_block_envelope(self.other, changed))

    def test_non_genesis_header_schema_and_integer_timestamps(self):
        header = self.first["header"]
        for change in ({"timestamp_ms": 10000.0}, {"timestamp_ms": -1}, {"timestamp_ms": True},
                       {"timestamp_ms": MAX_INTEGER+1}, {"timestamp": 10}, {"index": 0},
                       {"nonce": False}, {"block_version": 3.0}, {"difficulty": 0},
                       {"difficulty": 9}, {"previous_hash": "0"}, {"merkle_root": "x"*64},
                       {"network_id": self.other.network_id}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                header_hash(self.manifest, {**header, **change})
        for key in header:
            with self.assertRaises(ValueError):
                header_hash(self.manifest, {k: v for k,v in header.items() if k != key})

    def _mine_envelope(self, transactions):
        header = {**self.second["header"], "nonce": 0,
                  "merkle_root": merkle_root(self.manifest, transactions)}
        while True:
            digest = header_hash(self.manifest, header)
            if digest.startswith("0"):
                return dict(header=header, transactions=transactions, hash=digest)
            header["nonce"] += 1

    def test_valid_proof_does_not_excuse_invalid_coinbase_or_signature(self):
        coinbase = self.second["transactions"][0]
        for wires in ([{**coinbase, "amount": 50}, self.tx],
                      [{**coinbase, "nonce": 1}, self.tx],
                      [coinbase, coinbase], [self.tx, coinbase], [self.tx], [],
                      [coinbase, {**self.tx, "signature": "0"*128}]):
            self.assertFalse(verify_block_envelope(self.manifest, self._mine_envelope(wires)))
        self.assertFalse(verify_block_envelope(self.manifest, {**self.second, "hash": "0"*64}))

    def test_envelope_is_not_contextual_ledger_validation(self):
        # This is intentionally a valid envelope with an unestablished sender
        # and a nonce gap. The real chain validator must reject its state
        # transition; authentic signatures and proof do not establish balances.
        private, public = CryptoProvider.generate_keypair()
        payload = {**self.vector["signing_payload"], "sender": public, "nonce": 99}
        tx = {**payload, "signature": CryptoProvider.sign(private, signing_message(self.manifest, payload)),
              "tx_version": 3, "network_id": self.manifest.network_id}
        self.assertTrue(verify_block_envelope(self.manifest, self._mine_envelope([self.second["transactions"][0], tx])))

    def test_hash_and_merkle_mismatch_fails(self):
        changed = deepcopy(self.first)
        changed["transactions"][0]["receiver"] = "ee"*20
        self.assertFalse(verify_block_envelope(self.manifest, changed))
        changed = deepcopy(self.first)
        changed["header"]["nonce"] += 1
        self.assertFalse(verify_block_envelope(self.manifest, changed))

    def test_fee_and_work_bounds(self):
        self.assertEqual(coinbase_amount(self.manifest, [MAX_INTEGER-50]), MAX_INTEGER)
        for fees in ([MAX_INTEGER-49], [MAX_INTEGER-51, 2], [-1], [True], [1.0]):
            with self.assertRaises(ValueError):
                coinbase_amount(self.manifest, fees)
        height = MAX_INTEGER
        upper = (height+1) * 16**self.manifest.max_difficulty
        self.assertGreater(upper, MAX_INTEGER)
        self.assertTrue(plausible_work(self.manifest, height, upper))
        self.assertFalse(plausible_work(self.manifest, height, upper+1))
        self.assertFalse(plausible_work(self.manifest, True, 1))
        self.assertFalse(plausible_work(self.manifest, 1, True))
        self.assertFalse(plausible_work(self.manifest, 1, -1))


if __name__ == "__main__":
    unittest.main()
