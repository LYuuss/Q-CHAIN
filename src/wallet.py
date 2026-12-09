import base64
import binascii
import json
import os
from datetime import datetime, timezone

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from crypto_provider import CryptoProvider
from transaction import Transaction

from pathlib import Path
from typing import Any

from storage_utils import atomic_write_json
from validation import is_hex, is_integer

KDF_ITERATIONS = 390_000
MAX_WALLET_BYTES = 64 * 1024

def save_wallet_json(
    wallet_path: str | Path, data: dict[str, Any], *, overwrite: bool = False
) -> None:
    atomic_write_json(wallet_path, data, overwrite=overwrite)


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate wallet JSON field.")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("Nonfinite wallet JSON value.")


def load_wallet_json(wallet_path: str | Path) -> dict[str, Any]:
    """Read one bounded, strictly parsed JSON object; schema checked by Wallet."""
    try:
        with Path(wallet_path).open("rb") as source:
            raw = source.read(MAX_WALLET_BYTES + 1)
        if len(raw) > MAX_WALLET_BYTES:
            raise ValueError("Wallet file exceeds the size limit.")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields,
                          parse_constant=_invalid_constant)
        if not isinstance(data, dict) or not data:
            raise ValueError("Expected a nonempty wallet JSON object.")
        return data
    except (OSError, ValueError, UnicodeError, RecursionError) as error:
        # Never include raw JSON, token or key values in diagnostics.
        raise ValueError("Wallet file is missing, unreadable or invalid.") from error


def validate_wallet_snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Validate metadata and keystore schema without unlocking encrypted keys."""
    if not isinstance(data, dict):
        raise ValueError("Wallet must be an object.")
    version = data.get("version", 1)
    encrypted = data.get("encrypted", False)
    if type(version) is not int or version not in (1, 2):
        raise ValueError("Unsupported wallet version.")
    if type(encrypted) is not bool or encrypted != (version == 2):
        raise ValueError("Wallet encryption flag does not match version.")
    common = {"version", "encrypted", "address", "public_key", "created_at"}
    allowed = common | ({"private_key_encrypted", "salt", "kdf", "kdf_iterations"}
                        if encrypted else {"private_key"})
    if set(data) - allowed:
        raise ValueError("Unsupported or mixed wallet fields.")
    public_key = data.get("public_key")
    if not is_hex(public_key, 64):
        raise ValueError("Invalid wallet public key.")
    address = Transaction.address_from_public_key(public_key)
    if ("address" in data or encrypted) and data.get("address") != address:
        raise ValueError("Wallet address does not match the public key.")
    if "created_at" in data:
        value = data["created_at"]
        if not isinstance(value, str) or len(value) > 80:
            raise ValueError("Invalid wallet creation timestamp.")
        try:
            if datetime.fromisoformat(value).tzinfo is None:
                raise ValueError("Missing timezone.")
        except ValueError as error:
            raise ValueError("Invalid wallet creation timestamp.") from error
    if encrypted:
        if data.get("kdf") != "PBKDF2HMAC-SHA256" or not is_integer(
                data.get("kdf_iterations", KDF_ITERATIONS), 100_000, 2_000_000):
            raise ValueError("Unsupported wallet KDF or iteration count.")
        if not is_hex(data.get("salt"), 32):
            raise ValueError("Invalid wallet encryption salt.")
        token = data.get("private_key_encrypted")
        if not isinstance(token, str) or not token.isascii() or not 1 <= len(token) <= 4096:
            raise ValueError("Invalid wallet ciphertext format.")
        try:
            decoded = base64.b64decode(token, altchars=b"-_", validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("Invalid wallet ciphertext format.") from error
        if (len(decoded) < 73 or decoded[0] != 0x80 or (len(decoded) - 57) % 16
                or base64.urlsafe_b64encode(decoded).decode("ascii") != token):
            raise ValueError("Invalid wallet ciphertext format.")
    elif not is_hex(data.get("private_key"), 64):
        raise ValueError("Invalid legacy wallet private key format.")
    return {"address": address, "public_key": public_key,
            "encrypted": encrypted, "version": version}


class Wallet:
    def __init__(self, private_key: str, public_key: str):
        if not is_hex(private_key, 64) or not is_hex(public_key, 64):
            raise ValueError("Invalid wallet key format.")
        if CryptoProvider.public_key_from_private(private_key) != public_key:
            raise ValueError("Wallet private and public keys do not match.")
        self.private_key = private_key
        self.public_key = public_key
        self.address = Transaction.address_from_public_key(public_key)

    @staticmethod
    def generate() -> "Wallet":
        private_key, public_key = CryptoProvider.generate_keypair()
        return Wallet(private_key, public_key)

    @staticmethod
    def _derive_encryption_key(
        password: str,
        salt_hex: str,
        iterations: int = KDF_ITERATIONS,
    ) -> bytes:
        salt = bytes.fromhex(salt_hex)

        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=iterations,
        )

        return base64.urlsafe_b64encode(
            kdf.derive(password.encode("utf-8"))
        )

    @staticmethod
    def _encrypt_private_key(private_key: str, password: str) -> dict[str, Any]:
        salt_hex = os.urandom(16).hex()
        key = Wallet._derive_encryption_key(password, salt_hex)
        fernet = Fernet(key)

        encrypted_private_key = fernet.encrypt(
            private_key.encode("utf-8")
        ).decode("utf-8")

        return {
            "private_key_encrypted": encrypted_private_key,
            "salt": salt_hex,
            "kdf": "PBKDF2HMAC-SHA256",
            "kdf_iterations": KDF_ITERATIONS,
        }

    @staticmethod
    def _decrypt_private_key(data: dict[str, Any], password: str) -> str:
        salt_hex = data["salt"]
        iterations = data.get("kdf_iterations", KDF_ITERATIONS)
        if data.get("kdf") != "PBKDF2HMAC-SHA256" or not is_integer(iterations, 100_000, 2_000_000):
            raise ValueError("Unsupported wallet KDF or iteration count.")
        if not is_hex(salt_hex, 32):
            raise ValueError("Invalid wallet encryption salt.")

        key = Wallet._derive_encryption_key(
            password=password,
            salt_hex=salt_hex,
            iterations=iterations,
        )

        fernet = Fernet(key)

        try:
            return fernet.decrypt(
                data["private_key_encrypted"].encode("utf-8")
            ).decode("utf-8")
        except InvalidToken as error:
            raise ValueError("Invalid wallet password.") from error

    @staticmethod
    def load_metadata(path: str) -> dict[str, Any]:
        return validate_wallet_snapshot(load_wallet_json(path))

    @staticmethod
    def is_encrypted(path: str) -> bool:
        return Wallet.load_metadata(path)["encrypted"]

    @staticmethod
    def load_snapshot(data: dict[str, Any], password: str | None = None) -> "Wallet":
        """Unlock exactly the parsed snapshot that an importer will publish."""
        metadata = validate_wallet_snapshot(data)
        if metadata["encrypted"]:
            if password is None:
                raise ValueError("Password required to unlock encrypted wallet.")
            private_key = Wallet._decrypt_private_key(data, password)
        else:
            private_key = data["private_key"]
        wallet = Wallet(private_key=private_key, public_key=metadata["public_key"])
        if wallet.address != metadata["address"]:
            raise ValueError("Wallet file is corrupted: address does not match keys.")
        return wallet

    @staticmethod
    def load(path: str, password: str | None = None) -> "Wallet":
        return Wallet.load_snapshot(load_wallet_json(path), password=password)

    def save(self, path: str, password: str, *, overwrite: bool = False) -> None:
        """Publish a new keystore exclusively; replacement requires explicit opt-in."""
        if not password:
            raise ValueError("Password cannot be empty.")

        encryption_data = self._encrypt_private_key(
            private_key=self.private_key,
            password=password,
        )

        data = {
            "version": 2,
            "encrypted": True,
            "address": self.address,
            "public_key": self.public_key,
            **encryption_data,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        save_wallet_json(path, data, overwrite=overwrite)

    @staticmethod
    def load_or_create(path: str, password: str) -> "Wallet":
        if os.path.exists(path):
            return Wallet.load(path, password=password)

        wallet = Wallet.generate()
        # A concurrent creator may win after exists(); never replace its key.
        # Propagate FileExistsError so callers must retry the normal load flow.
        wallet.save(path, password=password, overwrite=False)
        return wallet

    def create_transaction(
        self,
        receiver_address: str,
        amount: int,
        nonce: int,
        fee: int = 1,
    ) -> Transaction:
        transaction = Transaction(
            sender=self.public_key,
            receiver=receiver_address,
            amount=amount,
            nonce=nonce,
            fee=fee,
        )

        transaction.sign(self.private_key)
        return transaction
