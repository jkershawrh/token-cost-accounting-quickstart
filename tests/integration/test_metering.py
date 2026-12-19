"""End-to-end: the meter in front of a mock backend, one full accounting cycle."""

import importlib.util
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    m = load("meter_e2e", SRC / "meter.py")

    # a mock backend that reports deterministic usage
    class MockBackend(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            body = json.dumps({
                "model": "qwen3-14b-maas",
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            return

    backend = ThreadingHTTPServer(("127.0.0.1", 0), MockBackend)
    threading.Thread(target=backend.serve_forever, daemon=True).start()

    m.CONFIG = m.load_config(SRC / "pricing.yaml")
    m.CONFIG["mode"] = "guard"
    m.BUDGETS = {"big spender": 0.01}   # $0.00025/request -> 40 requests fit
    m.MODE = "guard"
    m.LEDGER_PATH = ""
    m._spend.clear()
    m._ledger.clear()
    m.BACKEND_URL = f"http://127.0.0.1:{backend.server_address[1]}"

    server = m.Server(("127.0.0.1", 0), m.Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield m, port
    server.shutdown()
    backend.shutdown()


def send(port, payload, caller=None):
    headers = {"Content-Type": "application/json"}
    if caller:
        headers["X-Meter-Caller"] = caller
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, dict(response.headers), json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), json.loads(error.read())


def test_metering_headers_and_spend(stack):
    m, port = stack
    status, headers, body = send(port, {"model": "x", "messages": [{"role": "user", "content": "hi"}]},
                                 caller="alice")
    assert status == 200
    assert headers["X-Meter-Tokens"] == "150"
    assert abs(float(headers["X-Meter-Cost"]) - 0.00025) < 1e-9

    with urllib.request.urlopen(f"http://127.0.0.1:{port}/spend/alice", timeout=5) as r:
        state = json.loads(r.read())
    assert state["requests"] == 1
    assert abs(state["cost"] - 0.00025) < 1e-9
    assert state["remaining_budget"] is None  # unbudgeted: unlimited


def test_guard_refuses_over_budget(stack):
    m, port = stack
    for _ in range(40):
        status, _, _ = send(port, {"model": "x", "messages": [{"role": "user", "content": "hi"}]},
                            caller="big spender")
        assert status == 200
    # 40 requests * 0.00025 = 0.01 = the budget; the request that would
    # cross it is refused, not the next one after that
    status, headers, body = send(port, {"model": "x", "messages": [{"role": "user", "content": "hi"}]},
                                 caller="big spender")
    assert status == 429
    assert body["error"] == "budget exhausted"
    assert body["caller"] == "big spender"


def test_metrics_export(stack):
    m, port = stack
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as r:
        text = r.read().decode()
    assert 'token_cost_spend_dollars{caller="alice"}' in text
    assert 'token_cost_model_spend_dollars{caller="alice",model="qwen3-14b-maas"}' in text
