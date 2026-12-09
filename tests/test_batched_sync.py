"""Mission 004-A: pinned header batches and pre-download contextual validation."""
from urllib.parse import urlsplit

import pytest

import node
from block import Block
from blockchain import Blockchain
from header_sync import build_locator, validate_suffix
from wallet import Wallet


@pytest.fixture(autouse=True)
def small_batches(monkeypatch):
    monkeypatch.setattr(node, "DEFAULT_DIFFICULTY", 1)
    monkeypatch.setattr(node, "HEADER_BATCH_SIZE", 2)
    monkeypatch.setattr(node, "MAX_SYNC_HEADERS", 4)


def remote_chain(directory, count):
    client = node.create_app(directory, "http://source:5000").test_client()
    miner = Wallet.generate()
    for _ in range(count):
        assert client.post("/mine", json={"miner_address": miner.address}).status_code == 200
    return client


def test_pinned_page_locator_and_limits(tmp_path):
    source = remote_chain(tmp_path, 3)
    headers = source.get("/headers").json["headers"]
    tip = headers[-1]["hash"]
    locator = headers[1]["hash"] + "," + headers[0]["hash"]
    page = source.get("/headers/batch", query_string={"locator": locator, "tip": tip, "limit": 1}).json
    assert page["anchor"] == {"index": 1, "hash": headers[1]["hash"]}
    assert page["headers"] == headers[2:3]
    assert page["next_offset"] == 3
    assert source.get("/headers/batch", query_string={"tip": tip, "offset": 3, "limit": 2}).json["headers"] == headers[3:]
    assert source.get("/headers/batch", query_string={"tip": tip, "offset": 0, "limit": 3}).status_code == 400
    assert source.get("/headers/batch", query_string={"tip": tip, "offset": -1}).status_code == 400
    assert source.get("/headers/batch", query_string={"tip": tip, "locator": "bad"}).status_code == 400
    assert source.get("/headers/batch", query_string={"tip": tip, "locator": "f" * 64}).status_code == 409
    assert source.post("/mine", json={"miner_address": Wallet.generate().address}).status_code == 200
    assert source.get("/headers/batch", query_string={"tip": tip, "offset": 3}).status_code == 409


@pytest.mark.parametrize("backend", ["json", "sqlite"])
def test_multi_batch_sync_progresses_in_bounded_rounds(tmp_path, monkeypatch, backend):
    source = remote_chain(tmp_path / "source", 7)
    client = node.create_app(tmp_path / "local", storage_backend=backend).test_client()
    calls = []

    def fetch(url, **kwargs):
        parsed = urlsplit(url)
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        calls.append(parsed.path)
        response = source.get(path)
        assert response.status_code == 200
        return response.json

    monkeypatch.setattr(node, "fetch_json", fetch)
    assert client.post("/peers", json={"peer": "http://source:5000"}).status_code == 201
    first = client.post("/sync").json
    assert first["adopted_new_chain"] and first["downloaded_block_count"] == 4
    assert client.get("/status").json["height"] == 4
    second = client.post("/sync").json
    assert second["adopted_new_chain"] and second["downloaded_block_count"] == 3
    assert client.get("/status").json["latest_hash"] == source.get("/status").json["latest_hash"]
    assert calls.count("/headers/batch") == 4
    assert "/headers" not in calls
    assert client.post("/sync").json["downloaded_block_count"] == 0


@pytest.mark.parametrize("kind", ["wrong_difficulty", "changed_tip"])
def test_invalid_or_changed_headers_never_download_bodies(tmp_path, monkeypatch, kind):
    source = remote_chain(tmp_path / "source", 3)
    client = node.create_app(tmp_path / "local").test_client()
    def fetch(url, **kwargs):
        parsed = urlsplit(url)
        if parsed.path == "/status":
            return source.get("/status").json
        assert parsed.path == "/headers/batch", "body downloaded before validating headers"
        result = source.get(parsed.path + "?" + parsed.query).json
        if kind == "changed_tip":
            result["tip_hash"] = "f" * 64
        else:
            first = result["headers"][0]
            block = Block(first["index"], first["previous_hash"], [], 2, timestamp=first["timestamp"])
            block.mine()
            result["headers"][0] = {**block.to_dict()["header"], "hash": block.hash}
        return result

    monkeypatch.setattr(node, "fetch_json", fetch)
    client.post("/peers", json={"peer": "http://source:5000"})
    result = client.post("/sync").json
    assert not result["adopted_new_chain"]
    assert result["downloaded_block_count"] == 0
    assert client.get("/status").json["height"] == 0


def test_contextual_header_timestamp_rejected(tmp_path):
    chain = Blockchain(difficulty=1, storage_path=tmp_path / "chain.json")
    assert chain.mine_pending_transactions(Wallet.generate().address)
    bad = Block(2, chain.latest_block().hash, [], 1, timestamp=1)
    bad.mine()
    with pytest.raises(ValueError, match="timestamp"):
        validate_suffix(chain.chain, [{**bad.to_dict()["header"], "hash": bad.hash}],
                        chain._calculate_expected_difficulty_for_index, limit=2)
    assert build_locator(chain.chain) == [chain.latest_block().hash, chain.chain[0].hash]
