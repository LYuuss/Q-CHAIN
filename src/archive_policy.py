"""Bound auxiliary fork membership without evicting parents of retained blocks."""
from heapq import heapify, heappop, heappush


def trim_pool(pool, limit):
    """Remove oldest available leaves until within limit; preserve ancestry.

    The dict's insertion order determines tie-breaking. For legacy JSON
    restarts the serialized order is deterministic, not arrival chronology.
    """
    if len(pool) <= limit:
        return []
    order = {key: i for i, key in enumerate(pool)}
    child_count = dict.fromkeys(pool, 0)
    for block in pool.values():
        if block.previous_hash in child_count:
            child_count[block.previous_hash] += 1
    leaves = [(order[key], key) for key, count in child_count.items() if count == 0]
    heapify(leaves)
    removed = []
    while len(pool) > limit:
        if not leaves:
            raise ValueError("Cycle in fork pool.")
        _, key = heappop(leaves)
        parent = pool.pop(key).previous_hash
        removed.append(key)
        if parent in pool:
            child_count[parent] -= 1
            if child_count[parent] == 0:
                heappush(leaves, (order[parent], parent))
    return removed


def prune_archive(archive, active, orphans, sides, reorgs, extra_limit):
    """Preserve active/pool blocks and retained reorg endpoints, bound the rest."""
    protected = set(active) | set(orphans) | set(sides)
    for event in reorgs:
        for field in ("old_tip", "new_tip"):
            value = event.get(field)
            if isinstance(value, str):
                protected.add(value)
    extras = sorted((key for key in archive if key not in protected),
                    key=lambda key: (archive[key].index, key), reverse=True)
    removed = extras[extra_limit:]
    for key in removed:
        del archive[key]
    return removed
