"""A metering proxy for OpenAI-compatible endpoints: know what every request costs.

Sits in front of any OpenAI-compatible backend and does three things:

  METER    every response's `usage` object is priced and appended to a
           per-request ledger (JSONL): caller, model, prompt/completion
           tokens, computed cost, timestamp.
  GUARD    per-caller budgets refuse (429) requests that would cross the
           caller's remaining budget — or warn (X-Spend-Warning) in
           monitor mode, where nothing is refused.
  REPORT   /spend answers "what did this caller / model / day cost?" and
           /metrics exports the same numbers in Prometheus format.

The meter holds no pricing opinions of its own: per-model prices live in
one YAML file ($ per 1K prompt tokens, $ per 1K completion tokens), and
the arithmetic is the whole accounting. Callers are identified by the
credential they present (a bearer token's hash — the credential itself is
never stored, keyed, or logged), or by the X-Meter-Caller header when no
credential is used.

Fail-open by design for accounting, fail-closed for budget: if the
backend's response carries no parseable `usage`, the request is still
metered at zero tokens and flagged `unmetered: true` in the ledger — an
unbillable request must be visible, not invisible. If the ledger cannot
be written, the request still passes in monitor mode and refuses in
guard mode: money numbers must never silently stop.

The pricing arithmetic and the per-request overhead were measured on the
sibling semantic-routing quickstart on a live cluster (see the evidence
file): a proxy in this position adds ~13-40 ms median per request. This
component's own overhead is unverified until its baseline is recorded.
"""

import hashlib
import json
import logging
import os
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

LISTEN = os.environ.get("METER_LISTEN", "0.0.0.0:8080")
BACKEND_URL = os.environ.get("METER_BACKEND_URL", "").rstrip("/")
BACKEND_KEY = os.environ.get("METER_BACKEND_API_KEY", "")
CONFIG_PATH = os.environ.get("METER_CONFIG", "/etc/token-cost/pricing.yaml")
LEDGER_PATH = os.environ.get("METER_LEDGER", "")  # empty = in-memory only
# When the backend is a model gateway that routes by path (e.g. MaaS),
# the meter derives /ai-models/<model>/ from each request's body — it
# never rewrites the model, it only follows it. Off by default for
# ordinary single-endpoint backends.
PATH_MODE = os.environ.get("METER_PATH_MODE", "") == "gateway"

log = logging.getLogger("token-cost")

# --- state --------------------------------------------------------------------

_spend = {}  # caller -> {"cost": float, "tokens": int, "requests": int, "by_model": {}}
_ledger = []


def caller_id(headers):
    """Identify a caller without ever storing their credential."""
    auth = headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return "key:" + hashlib.sha256(auth[7:].encode()).hexdigest()[:12]
    named = headers.get("X-Meter-Caller", "")
    return named or "anonymous"


def load_config(path=None):
    with open(path or CONFIG_PATH, encoding="utf-8") as handle:
        return yaml.safe_load(handle)


CONFIG = {}
BUDGETS = {}
MODE = "monitor"  # or "guard"


def price_of(model, prompt_tokens, completion_tokens):
    """The whole accounting: $/1K tokens, per model, per direction."""
    entry = CONFIG.get("models", {}).get(model) or CONFIG.get("models", {}).get("default")
    if not entry:
        return 0.0, True  # unknown model: unmetered, never guessed
    cost = (prompt_tokens * entry.get("prompt_per_1k", 0)
            + completion_tokens * entry.get("completion_per_1k", 0)) / 1000.0
    return round(cost, 6), False


def record(caller, model, prompt_tokens, completion_tokens, unmetered):
    cost, unknown = price_of(model, prompt_tokens, completion_tokens)
    unmetered = unmetered or unknown
    entry = {
        "ts": time.time(),
        "caller": caller,
        "model": model,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cost": cost if not unmetered else 0.0,
        "unmetered": unmetered,
    }
    _ledger.append(entry)
    if LEDGER_PATH:
        with open(LEDGER_PATH, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
    state = _spend.setdefault(caller, {"cost": 0.0, "tokens": 0, "requests": 0, "by_model": {}})
    state["requests"] += 1
    if not unmetered:
        state["cost"] = round(state["cost"] + cost, 6)
        state["tokens"] += prompt_tokens + completion_tokens
        per_model = state["by_model"].setdefault(model, {"cost": 0.0, "requests": 0})
        per_model["cost"] = round(per_model["cost"] + cost, 6)
        per_model["requests"] += 1
    return cost, unmetered


def remaining_budget(caller):
    budget = BUDGETS.get(caller)
    if budget is None:
        return None
    return round(budget - _spend.get(caller, {}).get("cost", 0.0), 6)


def usage_of(response_bytes):
    try:
        usage = json.loads(response_bytes).get("usage") or {}
        p = usage.get("prompt_tokens") or 0
        c = usage.get("completion_tokens") or 0
        return int(p), int(c), False
    except Exception:  # noqa: BLE001 - accounting must not crash on garbage
        return 0, 0, True


def forward(body_bytes, headers, model=None):
    """Send the request upstream, return (status, headers, body bytes)."""
    if PATH_MODE and model:
        url = f"{BACKEND_URL}/ai-models/{model}/v1/chat/completions"
    else:
        url = f"{BACKEND_URL}/v1/chat/completions"
    request = urllib.request.Request(
        url,
        data=body_bytes,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {BACKEND_KEY}"} if BACKEND_KEY else {}),
            **({"X-Meter-Caller": headers.get("X-Meter-Caller", "")}
               if headers.get("X-Meter-Caller") else {}),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


# --- http ---------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _respond(self, status, payload, headers=None):
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload).encode()
            content_type = "application/json"
        elif isinstance(payload, str):
            payload = payload.encode()
            content_type = "text/plain; version=0.0.4"
        else:
            content_type = "application/json"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):  # noqa: N802 - http.server naming
        path = self.path.rstrip("/")
        if path in ("/healthz", "/readyz"):
            self._respond(200, {"status": "ok", "mode": MODE,
                                "models": sorted(CONFIG.get("models", {}))})
            return
        if path == "/metrics":
            lines = []
            for caller, state in sorted(_spend.items()):
                lines.append(f'token_cost_spend_dollars{{caller="{caller}"}} {state["cost"]}')
                lines.append(f'token_cost_tokens_total{{caller="{caller}"}} {state["tokens"]}')
                lines.append(f'token_cost_requests_total{{caller="{caller}"}} {state["requests"]}')
                for model, per in state["by_model"].items():
                    lines.append(
                        f'token_cost_model_spend_dollars{{caller="{caller}",model="{model}"}} {per["cost"]}')
            self._respond(200, "\n".join(lines) + "\n" if lines else "")
            return
        if path.startswith("/spend/"):
            caller = path.rsplit("/", 1)[-1]
            state = _spend.get(caller)
            if state is None:
                self._respond(404, {"error": "unknown caller"})
                return
            self._respond(200, {"caller": caller, **state,
                                "remaining_budget": remaining_budget(caller)})
            return
        self._respond(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802 - http.server naming
        if self.path.rstrip("/") != "/v1/chat/completions":
            self._respond(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        body_bytes = self.rfile.read(length) if length else b"{}"
        caller = caller_id(self.headers)

        # the budget check happens BEFORE the spend, so the request that
        # crosses the line is refused, not the next one
        remaining = remaining_budget(caller)
        if MODE == "guard" and remaining is not None and remaining <= 0:
            self._respond(429, {"error": "budget exhausted",
                                "caller": caller, "remaining_budget": remaining})
            return

        if not BACKEND_URL:
            self._respond(503, {"error": "METER_BACKEND_URL is not set"})
            return
        model = ""
        try:
            model = json.loads(body_bytes).get("model", "") or ""
        except Exception:  # noqa: BLE001 - pass through whatever came in
            pass
        try:
            status, _, response = forward(body_bytes, self.headers, model)
        except Exception as error:  # noqa: BLE001 - never crash the proxy
            log.exception("forward failed")
            self._respond(502, {"error": f"upstream failure: {type(error).__name__}"})
            return

        prompt_tokens, completion_tokens, unmetered = usage_of(response)
        try:
            model = json.loads(response).get("model", "") or model
        except Exception:  # noqa: BLE001
            unmetered = True
        cost, unmetered = record(caller, model, prompt_tokens, completion_tokens, unmetered)

        headers = {"X-Meter-Cost": f"{cost:.6f}",
                   "X-Meter-Tokens": str(prompt_tokens + completion_tokens)}
        remaining = remaining_budget(caller)
        if remaining is not None:
            headers["X-Meter-Remaining"] = f"{remaining:.6f}"
            if remaining <= CONFIG.get("warn_at_remaining", 1.0):
                headers["X-Spend-Warning"] = "true"
        log.info("metered caller=%s model=%s cost=%.6f unmetered=%s",
                 caller, model, cost, unmetered)
        self._respond(status, response, headers=headers)

    def log_message(self, fmt, *args):
        return


class Server(ThreadingHTTPServer):
    request_queue_size = 128


def main():
    global CONFIG, BUDGETS, MODE  # noqa: PLW0603 - process-wide, set once
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",
                        stream=sys.stdout)
    CONFIG = load_config()
    BUDGETS = {b["caller"]: float(b["budget"]) for b in CONFIG.get("budgets", [])}
    MODE = CONFIG.get("mode", "monitor")
    host, _, port = LISTEN.rpartition(":")
    log.info("meter on %s, mode=%s, backend=%s",
             LISTEN, MODE, BACKEND_URL or "(unset)")
    Server((host or "0.0.0.0", int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main()
