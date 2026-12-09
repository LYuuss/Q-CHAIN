"""Bounded header exchange helpers; consensus rules are supplied by Blockchain."""
import time

from block import BlockHeader
from validation import MAX_FUTURE_BLOCK_SECONDS, is_hex, validate_header

HEADER_BATCH_SIZE = 256
MAX_LOCATOR_HASHES = 32
MAX_SYNC_HEADERS = 4096  # new headers per sync, not total chain length
MAX_LEGACY_HEADERS = 10000
SYNC_TIMEOUT_SECONDS = 120
MAX_SYNC_REQUESTS = MAX_SYNC_HEADERS + 128


def build_locator(blocks):
    """Recent heights first, then exponentially spaced ancestors and genesis."""
    if not blocks:
        raise ValueError("Missing local chain.")
    index = len(blocks) - 1
    step = 1
    result = []
    while index > 0 and len(result) < MAX_LOCATOR_HASHES - 1:
        result.append(blocks[index].hash)
        if len(result) >= 10:
            step *= 2
        index = max(0, index - step)
    result.append(blocks[0].hash)
    return result


def validate_suffix(prefix, headers, expected_difficulty, *, limit):
    """Validate proof and consensus header context without requesting bodies."""
    if not isinstance(headers, list) or len(headers) > limit:
        raise ValueError("Invalid or oversized header list.")
    context = list(prefix)
    parent_hash = prefix[-1].hash if prefix else "0"
    now = time.time()
    for header in headers:
        try:
            validate_header(header)
            if not is_hex(header.get("hash"), 64):
                raise ValueError("Invalid header hash format.")
            candidate = BlockHeader(**{key: header[key] for key in
                ("index", "previous_hash", "merkle_root", "difficulty", "timestamp", "nonce")})
            if candidate.index != len(context) or candidate.previous_hash != parent_hash:
                raise ValueError("Broken header index or link.")
            if candidate.compute_hash() != header["hash"] or not header["hash"].startswith("0" * candidate.difficulty):
                raise ValueError("Invalid header hash or proof of work.")
            if candidate.timestamp > now + MAX_FUTURE_BLOCK_SECONDS:
                raise ValueError("Header timestamp is too far in the future.")
            if context and candidate.timestamp < context[-1].timestamp:
                raise ValueError("Header timestamp precedes parent.")
            if candidate.difficulty != expected_difficulty(candidate.index, context):
                raise ValueError("Unexpected contextual header difficulty.")
        except (KeyError, TypeError, OverflowError) as error:
            raise ValueError("Malformed header.") from error
        context.append(candidate)
        parent_hash = header["hash"]
    return context
