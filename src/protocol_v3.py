"""Experimental v0.3 wire codec; not connected to the active node or wallet.

Only checks encoding, signatures and stateless block constraints. A full
validator must also check parent, height, time, retarget, balances and nonces.
"""
import hashlib
import json
from dataclasses import asdict, dataclass, fields

from crypto_provider import CryptoProvider
from validation import MAX_BLOCK_TRANSACTIONS, MAX_FUTURE_BLOCK_SECONDS, MAX_INTEGER, MAX_JSON_BYTES, is_hex, is_integer


def canonical(value):
    """Canonical ASCII JSON for already validated protocol objects."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def _digest(data):
    return hashlib.sha3_256(data).hexdigest()


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Nonfinite JSON value: {value}")


def _legacy_genesis_float(value):
    # The sole allowed float token is the legacy genesis timestamp. In
    # particular, avoid rounding/underflow silently converting another value.
    _require(value == "0.0", "Only the legacy genesis float token 0.0 is allowed.")
    return 0.0


def _check_json_depth(text):
    # Bound nesting before Python's parser touches attacker-controlled input.
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            _require(depth <= 16, "JSON nesting exceeds 16 levels.")
        elif char in "]}":
            depth -= 1
            _require(depth >= 0, "Invalid JSON nesting.")


def decode_json(data):
    """Bounded UTF-8 input; reject duplicate keys at every nesting level."""
    if type(data) is not bytes or len(data) > MAX_JSON_BYTES:
        raise ValueError("Invalid protocol JSON bytes or size.")
    try:
        return decode_json_text(data.decode("utf-8"))
    except UnicodeError as exc:
        raise ValueError("Invalid protocol JSON.") from exc


def decode_json_text(text):
    """Strict syntax for trusted local snapshots, without a network byte cap.

    Network callers MUST use decode_json instead: full chain snapshots can
    exceed one HTTP message's size, but network input must remain bounded.
    """
    _require(type(text) is str, "Expected JSON text.")
    try:
        _check_json_depth(text)
        return json.loads(text, object_pairs_hook=_unique_pairs,
                          parse_constant=_invalid_constant, parse_float=_legacy_genesis_float)
    except RecursionError as exc:
        raise ValueError("Invalid protocol JSON.") from exc


def _exact(value, keys):
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError("Missing or unexpected protocol fields.")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True, slots=True)
class NetworkManifest:
    manifest_version: int
    protocol_version: int
    network_instance: str
    genesis_hash: str
    initial_difficulty: int
    mining_reward: int
    target_block_time_seconds: int
    difficulty_adjustment_interval: int
    min_difficulty: int
    max_difficulty: int
    max_block_transactions: int
    max_future_block_seconds: int
    max_wire_integer: int
    pow: str
    retarget: str
    signature: str
    address: str
    merkle: str
    transaction_encoding: str
    block_header_encoding: str
    amount_policy: str

    def __post_init__(self):
        constants = {
            "manifest_version": 1,
            "protocol_version": 3,
            "max_block_transactions": MAX_BLOCK_TRANSACTIONS,
            "max_future_block_seconds": MAX_FUTURE_BLOCK_SECONDS,
            "max_wire_integer": MAX_INTEGER,
            "pow": "sha3-256-leading-hex-zero-v1",
            "retarget": "qchain-v03-ms-v1",
            "signature": "ed25519-domain-v1",
            "address": "sha3-256-public-hex-prefix40-v1",
            "merkle": "sha3-256-duplicate-last-v1",
            "transaction_encoding": "sorted-json-utf8-v1",
            "block_header_encoding": "sorted-json-ms-domain-v1",
            "amount_policy": "bounded-wire-arbitrary-precision-state-v1",
        }
        for key, expected in constants.items():
            value = getattr(self, key)
            _require(type(value) is type(expected) and value == expected,
                     f"Unsupported manifest field: {key}")
        _require(is_hex(self.network_instance, 32), "Invalid network instance.")
        _require(is_hex(self.genesis_hash, 64), "Invalid genesis hash.")
        _require(is_integer(self.min_difficulty, 1, 8)
                 and is_integer(self.max_difficulty, self.min_difficulty, 8)
                 and is_integer(self.initial_difficulty, self.min_difficulty, self.max_difficulty),
                 "Invalid difficulty range.")
        _require(self.genesis_hash.startswith("0" * self.initial_difficulty),
                 "Pinned genesis hash lacks the required difficulty prefix.")
        for key, minimum in (("mining_reward", 1), ("target_block_time_seconds", 1),
                             ("difficulty_adjustment_interval", 2)):
            _require(is_integer(getattr(self, key), minimum), f"Invalid {key}.")

    @classmethod
    def from_dict(cls, data):
        _exact(data, (field.name for field in fields(cls)))
        return cls(**data)

    @classmethod
    def from_json(cls, data):
        return cls.from_dict(decode_json(data))

    def to_dict(self):
        return asdict(self)

    @property
    def network_id(self):
        return _digest(b"QCHAIN-NETWORK-V1\x00" + canonical(self.to_dict()))


PAYLOAD_FIELDS = frozenset(("sender", "receiver", "amount", "fee", "nonce"))
TRANSACTION_FIELDS = PAYLOAD_FIELDS | {"signature", "tx_version", "network_id"}
HEADER_FIELDS = frozenset(("index", "previous_hash", "merkle_root", "difficulty",
                           "timestamp_ms", "nonce", "block_version", "network_id"))
GENESIS_FIELDS = frozenset(("index", "previous_hash", "merkle_root", "difficulty",
                            "timestamp", "nonce"))
BLOCK_FIELDS = frozenset(("header", "hash", "transactions"))


def _payload_fields(manifest, payload, *, coinbase=False):
    _exact(payload, PAYLOAD_FIELDS)
    _require(is_hex(payload["receiver"], 40), "Invalid receiver.")
    _require(is_integer(payload["amount"], 1, manifest.max_wire_integer)
             and is_integer(payload["nonce"], 1, manifest.max_wire_integer)
             and is_integer(payload["fee"], 0, manifest.max_wire_integer),
             "Invalid transaction integer.")
    if coinbase:
        _require(payload["sender"] == "COINBASE" and payload["fee"] == 0,
                 "Invalid coinbase payload.")
    else:
        _require(is_hex(payload["sender"], 64), "Invalid sender.")


def _domain(manifest, value, version_field):
    _require(type(value[version_field]) is int and value[version_field] == 3,
             "Unexpected protocol version.")
    _require(value["network_id"] == manifest.network_id, "Wrong network domain.")


def signing_message(manifest, payload):
    """The exact un-prehashed message passed to Ed25519."""
    _payload_fields(manifest, payload)
    return b"QCHAIN-TX-V1\x00" + bytes.fromhex(manifest.network_id) + canonical(payload)


def _transaction_payload(manifest, wire):
    _exact(wire, TRANSACTION_FIELDS)
    _domain(manifest, wire, "tx_version")
    payload = {field: wire[field] for field in PAYLOAD_FIELDS}
    coinbase = payload["sender"] == "COINBASE"
    _payload_fields(manifest, payload, coinbase=coinbase)
    if coinbase:
        _require(wire["signature"] is None, "Coinbase must be unsigned.")
    else:
        _require(is_hex(wire["signature"], 128), "Invalid signature encoding.")
    return payload


def transaction_hash(manifest, wire):
    """Hash a well-formed transaction, without asserting signature validity."""
    _transaction_payload(manifest, wire)
    return _digest(canonical(wire))


def verify_transaction(manifest, wire):
    """An unsigned coinbase still requires block-context validation."""
    try:
        payload = _transaction_payload(manifest, wire)
        if payload["sender"] == "COINBASE":
            return True
        return CryptoProvider.verify(payload["sender"], signing_message(manifest, payload),
                                     wire["signature"])
    except (ValueError, TypeError):
        return False


def merkle_root(manifest, transactions):
    _require(type(transactions) is list and len(transactions) <= manifest.max_block_transactions,
             "Invalid transaction list.")
    layer = [transaction_hash(manifest, tx) for tx in transactions]
    if not layer:
        return _digest(b"")
    while len(layer) > 1:
        if len(layer) % 2:
            layer.append(layer[-1])
        layer = [_digest((layer[i] + layer[i + 1]).encode("ascii"))
                 for i in range(0, len(layer), 2)]
    return layer[0]


def header_hash(manifest, header):
    """Check a non-genesis header, then hash its versioned domain."""
    _exact(header, HEADER_FIELDS)
    _domain(manifest, header, "block_version")
    _require(is_integer(header["index"], 1, manifest.max_wire_integer)
             and is_integer(header["nonce"], 0, manifest.max_wire_integer)
             and is_integer(header["timestamp_ms"], 0, manifest.max_wire_integer),
             "Invalid header integer.")
    _require(is_integer(header["difficulty"], manifest.min_difficulty, manifest.max_difficulty),
             "Difficulty outside manifest bounds.")
    _require(is_hex(header["previous_hash"], 64) and is_hex(header["merkle_root"], 64),
             "Invalid header hashes.")
    return _digest(b"QCHAIN-BLOCK-V1\x00" + canonical(header))


def verify_genesis(manifest, block):
    """Validate the pinned legacy genesis, without searching for its nonce."""
    try:
        _exact(block, BLOCK_FIELDS)
        header = block["header"]
        _exact(header, GENESIS_FIELDS)
        _require(is_integer(header["nonce"], 0, manifest.max_wire_integer), "Invalid genesis nonce.")
        expected = {"index": 0, "previous_hash": "0", "merkle_root": _digest(b""),
                    "difficulty": manifest.initial_difficulty, "timestamp": 0.0,
                    "nonce": header["nonce"]}
        _require(canonical(header) == canonical(expected) and block["transactions"] == [],
                 "Invalid legacy genesis.")
        return (block["hash"] == manifest.genesis_hash == _digest(canonical(expected))
                and block["hash"].startswith("0" * manifest.initial_difficulty))
    except (ValueError, TypeError, RecursionError, OverflowError):
        return False


def coinbase_amount(manifest, fees):
    total = manifest.mining_reward
    for fee in fees:
        _require(is_integer(fee, 0, manifest.max_wire_integer), "Invalid fee.")
        total += fee
        _require(total <= manifest.max_wire_integer, "Reward plus fees exceeds wire bound.")
    return total


def plausible_work(manifest, height, work):
    """An upper bound only; accepted histories must recompute total work."""
    return (is_integer(height, 0, manifest.max_wire_integer)
            and type(work) is int and 0 <= work <= (height + 1) * 16 ** manifest.max_difficulty)


def verify_block_envelope(manifest, block):
    """Check proof, committed bytes, signatures and coinbase, not ledger state."""
    try:
        _exact(block, BLOCK_FIELDS)
        header, transactions = block["header"], block["transactions"]
        digest = header_hash(manifest, header)
        if block["hash"] != digest or not digest.startswith("0" * header["difficulty"]):
            return False
        if not transactions or merkle_root(manifest, transactions) != header["merkle_root"]:
            return False
        first, rest = transactions[0], transactions[1:]
        if first["sender"] != "COINBASE" or any(tx["sender"] == "COINBASE" for tx in rest):
            return False
        if first["nonce"] != header["index"] or first["amount"] != coinbase_amount(
                manifest, (tx["fee"] for tx in rest)):
            return False
        return all(verify_transaction(manifest, tx) for tx in transactions)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return False
