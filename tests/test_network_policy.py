"""Mission 003-A: trusted-network controls and transport boundaries."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

import node
import qchain
from http_client import HttpJsonError, fetch_json, post_json
from wallet import Wallet

TOKEN = "test-token-" + "x" * 32


@pytest.fixture(autouse=True)
def easy(monkeypatch):
    monkeypatch.setattr(node, "DEFAULT_DIFFICULTY", 1)


@pytest.mark.parametrize("backend", ["json", "sqlite"])
def test_operator_auth_does_not_gate_peer_protocol(tmp_path, backend):
    client = node.create_app(tmp_path, storage_backend=backend, admin_token=TOKEN).test_client()
    miner = Wallet.generate()
    auth = {"Authorization": "Bearer " + TOKEN}
    for path in ("/mine", "/peers", "/peers/discover", "/sync"):
        assert client.post(path, json={}).status_code == 401
        assert client.post(path, json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/status").status_code == 200
    assert client.post("/mine", json={"miner_address": miner.address}, headers=auth).status_code == 200
    tx = miner.create_transaction(Wallet.generate().address, 5, 1)
    assert client.post("/transactions", json={"transaction": tx.to_dict()}).status_code == 201
    assert client.post("/blocks", json={}).status_code == 400
    assert client.post("/peers", json={"peer": "http://node2:5000"}, headers=auth).status_code == 201
    assert TOKEN not in client.get("/status").get_data(as_text=True)


@pytest.mark.parametrize("backend", ["json", "sqlite"])
def test_allowlist_registration_discovery_restart(tmp_path, monkeypatch, backend):
    policy = ["http://NODE2:5000/", "http://node3:5000"]
    client = node.create_app(tmp_path, storage_backend=backend, allowed_peers=policy).test_client()
    assert client.post("/peers", json={"peer": "http://other:5000"}).status_code == 403
    assert client.post("/peers", json={"peer": "http://node2:5000"}).status_code == 201
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        return {"peers": ["http://node3:5000", "http://other:5000"]}

    monkeypatch.setattr(node, "fetch_json", fetch)
    result = client.post("/peers/discover").json
    assert result["discovered_count"] == 1
    assert result["peers"] == ["http://node2:5000", "http://node3:5000"]
    assert calls == ["http://node2:5000/peers"]
    restarted = node.create_app(tmp_path, storage_backend=backend,
                                allowed_peers=["http://node3:5000"]).test_client()
    assert restarted.get("/peers").json["peers"] == ["http://node3:5000"]


def test_invalid_configuration_before_state_creation(tmp_path):
    with pytest.raises(ValueError, match="token"):
        node.create_app(tmp_path, admin_token="")
    with pytest.raises(ValueError, match="allowlist"):
        node.create_app(tmp_path, allowed_peers=["http://node2/private"])
    assert not list(tmp_path.iterdir())


def test_deny_all_peers(tmp_path):
    client = node.create_app(tmp_path, allowed_peers=[]).test_client()
    assert client.post("/peers", json={"peer": "http://node2:5000"}).status_code == 403
    assert client.post("/peers/discover").json["count"] == 0


def test_cli_token_only_on_operator_calls(monkeypatch):
    monkeypatch.setenv("QCHAIN_ADMIN_TOKEN", TOKEN)
    calls = []
    monkeypatch.setattr(qchain, "post_json", lambda *a, **k: calls.append((a, k)) or {})
    qchain.operator_post("http://127.0.0.1:5001/sync", {})
    assert calls[0][1]["admin_token"] == TOKEN
    monkeypatch.delenv("QCHAIN_ADMIN_TOKEN")
    qchain.operator_post("http://127.0.0.1:5001/sync", {})
    assert "admin_token" not in calls[1][1]


def test_transport_does_not_follow_redirect_or_use_environment_proxy(monkeypatch):
    # Both endpoints are local and disposable; no external endpoint is probed.
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request()

        def handle_request(self):
            seen.append((self.path, self.headers.get("Authorization")))
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/target")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "")
    try:
        assert fetch_json(base + "/target") == {}
        with pytest.raises(HttpJsonError) as error:
            post_json(base + "/redirect", {}, admin_token=TOKEN)
        assert error.value.status_code == 302
        assert seen == [("/target", None), ("/redirect", "Bearer " + TOKEN)]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
