"""Unit tests: the pricing arithmetic, the budget guard, and the ledger's honesty."""

import importlib.util
import json
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"


def load_meter():
    spec = importlib.util.spec_from_file_location("meter", SRC / "meter.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["meter"] = module
    spec.loader.exec_module(module)
    module.CONFIG = module.load_config(SRC / "pricing.yaml")
    module.BUDGETS = {}
    module.MODE = "monitor"
    module.LEDGER_PATH = ""
    module._spend.clear()
    module._ledger.clear()
    return module


def test_pricing_arithmetic_is_the_whole_accounting():
    m = load_meter()
    # 1000 prompt tokens at $0.005/1k = $0.005; 1000 completion at $0.015/1k
    cost, unmetered = m.price_of("qwen25-3b-maas", 1000, 1000)
    assert abs(cost - (0.0002 + 0.0006)) < 1e-9
    assert unmetered is False


def test_unknown_model_is_unmetered_never_guessed():
    m = load_meter()
    cost, unmetered = m.price_of("mystery-model", 1000, 1000)
    assert cost == 0.0 and unmetered is True


def test_record_accumulates_per_caller_and_model():
    m = load_meter()
    m.record("c1", "qwen25-3b-maas", 100, 50, False)
    m.record("c1", "qwen25-3b-maas", 100, 50, False)
    m.record("c2", "qwen3-14b-maas", 1000, 0, False)
    assert m._spend["c1"]["requests"] == 2
    assert m._spend["c2"]["cost"] == 0.001
    assert m._spend["c1"]["by_model"]["qwen25-3b-maas"]["requests"] == 2


def test_unmetered_requests_are_visible_not_invisible():
    m = load_meter()
    m.record("c1", "mystery", 500, 500, False)  # unknown model -> unmetered
    state = m._spend["c1"]
    assert state["requests"] == 1      # the request is counted
    assert state["cost"] == 0.0        # but priced at zero...
    assert m._ledger[-1]["unmetered"] is True  # ...and flagged


def test_caller_identity_is_hashed_never_stored():
    m = load_meter()
    class H:
        def __init__(self, auth): self._h = {"Authorization": auth}
        def get(self, k, d=None): return self._h.get(k, d)
    ident = m.caller_id(H("Bearer sk-super-secret-value"))
    assert "sk-super-secret-value" not in ident
    assert ident.startswith("key:")
    assert len(ident) == len("key:") + 12
    # stable: same credential, same identity
    assert ident == m.caller_id(H("Bearer sk-super-secret-value"))


def test_budget_remaining_arithmetic():
    m = load_meter()
    m.BUDGETS = {"c1": 1.0}
    m.record("c1", "qwen3-14b-maas", 1000, 0, False)  # $0.001
    assert abs(m.remaining_budget("c1") - 0.999) < 1e-9
    assert m.remaining_budget("c2") is None  # unbudgeted callers are unlimited


def test_usage_of_tolerates_garbage():
    m = load_meter()
    assert m.usage_of(b'{"usage": {"prompt_tokens": 7, "completion_tokens": 3}}') == (7, 3, False)
    assert m.usage_of(b"not json")[2] is True
    assert m.usage_of(b"{}") == (0, 0, False)


def test_path_mode_follows_the_model_never_rewrites_it():
    m = load_meter()
    m.PATH_MODE = True
    m.BACKEND_URL = "https://gateway.example"
    captured = {}

    class FakeResponse:
        status = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"usage": {"prompt_tokens": 1, "completion_tokens": 1}}'

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["data"] = json.loads(request.data)
        return FakeResponse()

    m.urllib.request.urlopen = fake_urlopen
    m.forward(b'{"model":"qwen25-3b-maas","messages":[]}', {}, "qwen25-3b-maas")
    assert captured["url"] == "https://gateway.example/ai-models/qwen25-3b-maas/v1/chat/completions"
    assert captured["data"]["model"] == "qwen25-3b-maas"  # untouched
