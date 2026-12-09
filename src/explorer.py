"""Paginated views over the node's current, validated chain."""

from flask import jsonify, request
from werkzeug.exceptions import BadRequest


def pagination_query():
    try:
        limit = int(request.args.get("limit", 50))
        offset = int(request.args.get("offset", 0))
    except ValueError as error:
        raise BadRequest("limit and offset must be integers.") from error
    if not 1 <= limit <= 100 or offset < 0:
        raise BadRequest("limit must be 1–100 and offset must be nonnegative.")
    return offset, limit


def pagination_metadata(total, offset, limit, count):
    return {"count": count, "total": total, "limit": limit,
            "offset": offset, "has_more": offset + count < total}


def paginate(items):
    offset, limit = pagination_query()
    page = items[offset:offset + limit]
    return page, pagination_metadata(len(items), offset, limit, len(page))


def with_confirmations(transaction, chain):
    record = dict(transaction)
    height = record.get("block_index")
    record["confirmations"] = len(chain.chain) - height if height is not None else 0
    return record


def register_explorer(app, chain, transaction_index, reorg_history):
    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "height": len(chain.chain) - 1})

    @app.get("/blocks")
    def blocks():
        offset, limit = pagination_query()
        total = len(chain.chain)
        end = max(0, total - offset)
        start = max(0, end - limit)
        page = [
            {"hash": block.hash, **block.to_dict()["header"],
             "transaction_count": len(block.transactions),
             "confirmations": total - block.index}
            for block in reversed(chain.chain[start:end])
        ]
        return jsonify({**pagination_metadata(total, offset, limit, len(page)), "blocks": page})

    @app.get("/blocks/height/<int:height>")
    def block_by_height(height):
        if height >= len(chain.chain):
            return jsonify({"found": False, "error": "Block height not found."}), 404
        return jsonify({
            "found": True, "location": "main_chain",
            "confirmations": len(chain.chain) - height,
            "block": chain.chain[height].to_dict(),
        })

    @app.get("/transactions")
    def transactions():
        offset, limit = pagination_query()
        pending_count = len(chain.mempool)
        pending = []
        for tx in chain.mempool[offset:offset + limit]:
            pending.append({
                "hash": tx.transaction_hash(), "location": "mempool",
                "block_index": None, "block_hash": None, "confirmations": 0,
                "sender": tx.sender_address(), "receiver": tx.receiver,
                "amount": tx.amount, "fee": tx.fee, "nonce": tx.nonce,
                "is_coinbase": False, "transaction": tx.to_dict(),
            })
        confirmed = transaction_index.confirmed_page(max(0, offset - pending_count), limit - len(pending))
        page = pending + [with_confirmations(tx, chain) for tx in confirmed]
        return jsonify({**pagination_metadata(pending_count + transaction_index.count(),
                                              offset, limit, len(page)),
                        "transactions": page})

    @app.get("/reorgs")
    def reorgs():
        page, metadata = paginate(list(reversed(reorg_history)))
        return jsonify({**metadata, "reorgs": page})
