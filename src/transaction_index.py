"""Derived confirmed transaction index; active chain is always authoritative."""
from pathlib import Path
from typing import Any

from block import Block
from transaction import Transaction
from storage_utils import write_state_json, read_json_or_default


class TransactionIndex:
    def __init__(self, storage_path: str | Path | None):
        self.storage_path = Path(storage_path) if storage_path is not None else None
        self._reset()
        if self.storage_path is not None:
            self.load()

    def _reset(self):
        self.transactions: dict[str, dict[str, Any]] = {}
        self._ordered: list[str] = []
        self._addresses: dict[str, list[str]] = {}
        self._height = -1
        self._tip_hash = None

    def _add_record(self, tx_hash, record):
        if tx_hash in self.transactions:
            raise ValueError("Duplicate confirmed transaction in index.")
        self.transactions[tx_hash] = record
        self._ordered.append(tx_hash)
        for address in {record["sender"], record["receiver"]} - {None}:
            self._addresses.setdefault(address, []).append(tx_hash)

    def load(self) -> None:
        if self.storage_path is None:
            return
        self._reset()
        if not self.storage_path.exists():
            self.save()
            return
        data = read_json_or_default(self.storage_path, default={"transactions": {}})
        try:
            records = data["transactions"]
            if not isinstance(records, dict):
                raise ValueError("Invalid index records.")
            for key, record in sorted(records.items(), key=lambda item: (
                    item[1]["block_index"], item[1]["position"])):
                if key != record["hash"]:
                    raise ValueError("Invalid transaction index key.")
                self._add_record(key, record)
        except (ValueError, KeyError, TypeError, AttributeError):
            # A derived cache is never authoritative. Node startup rebuilds
            # from the validated chain regardless of the persisted cache.
            self._reset()
        # A legacy index has no trusted tip marker, even if its rows parsed.

    def save(self) -> None:
        if self.storage_path is not None:
            write_state_json(self.storage_path, {"transactions": dict(sorted(self.transactions.items()))})

    @staticmethod
    def _records(block):
        for position, tx_data in enumerate(block.transactions):
            transaction = Transaction.from_dict(tx_data)
            tx_hash = transaction.transaction_hash()
            yield tx_hash, {
                "hash": tx_hash, "location": "confirmed",
                "block_hash": block.hash, "block_index": block.index,
                "position": position, "sender": transaction.sender_address(),
                "receiver": transaction.receiver, "amount": transaction.amount,
                "fee": transaction.fee, "nonce": transaction.nonce,
                "is_coinbase": transaction.is_coinbase(),
                "transaction": transaction.to_dict(),
            }

    def append_block(self, block: Block, save: bool = True) -> None:
        if (block.index != self._height + 1
                or block.previous_hash != (self._tip_hash if self._height >= 0 else "0")
                or (self._height < 0 and self.transactions)):
            raise ValueError("Index append requires a validated contiguous extension.")
        records = list(self._records(block))
        keys = [key for key, _ in records]
        if len(set(keys)) != len(keys) or any(key in self.transactions for key in keys):
            raise ValueError("Duplicate confirmed transaction in index.")
        for key, record in records:
            self._add_record(key, record)
        self._height, self._tip_hash = block.index, block.hash
        if save:
            self.save()

    def rebuild_from_chain(self, chain: list[Block], save: bool = True) -> None:
        self._reset()
        for block in chain:
            self.append_block(block, save=False)
        if save:
            self.save()

    def refresh_from_chain(self, chain: list[Block], save: bool = True) -> None:
        """Append only a proven extension of the indexed prefix; rebuild forks."""
        if not (0 <= self._height < len(chain) and chain[self._height].hash == self._tip_hash):
            self.rebuild_from_chain(chain, save=save)
            return
        if self._height == len(chain) - 1:
            return
        for block in chain[self._height + 1:]:
            self.append_block(block, save=False)
        if save:
            self.save()

    def get(self, tx_hash: str) -> dict[str, Any] | None:
        return self.transactions.get(tx_hash)

    def has(self, tx_hash: str) -> bool:
        return tx_hash in self.transactions

    def count(self) -> int:
        return len(self.transactions)

    def find_by_address(self, address: str) -> list[dict[str, Any]]:
        return [self.transactions[key] for key in self._addresses.get(address, ())]

    def confirmed_page(self, offset: int, limit: int) -> list[dict[str, Any]]:
        """Newest first, matching explorer ordering by height and position."""
        end = max(0, len(self._ordered) - offset)
        start = max(0, end - limit)
        return [self.transactions[key] for key in reversed(self._ordered[start:end])]
