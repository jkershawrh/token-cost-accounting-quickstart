# Know What Every Request Costs

Every AI bill is a surprise exactly once. After that you want the boring
thing: a meter in front of your models that prices every request as it
happens, tells each caller what they've spent, and — if you want — refuses
the request that crosses the budget.

```
caller ──POST /v1/chat/completions──▶ meter ──▶ your OpenAI-compatible backend
                                         │
                                         ├─ prices the response's `usage` object
                                         ├─ appends a per-request ledger entry
                                         ├─ answers spend: /spend/{caller}, /metrics
                                         └─ guard mode: 429 when the budget is gone
```

## The three behaviors

| Behavior | Rule |
|---|---|
| **METER** | every response's `usage` is priced from one YAML file ($/1K prompt, $/1K completion tokens) and journaled: caller, model, tokens, cost, timestamp |
| **GUARD** | per-caller budgets refuse (429) the request that crosses the remaining budget — or just warn (`X-Spend-Warning`) in monitor mode |
| **REPORT** | `/spend/{caller}` and `/metrics` answer what any caller, model, or period has cost |

Honesty rules, tested:

- **An unknown model is metered at zero and flagged `unmetered: true`** — an
  unbillable request is visible, never invisible, and never guessed.
- **Caller credentials are hashed** (SHA-256, first 12 hex) — the meter keys
  spend by identity without ever storing the credential.
- **The budget check runs before the spend**: the request that crosses the
  line is the one refused, not the next one.

## Run it

```sh
python3 -m pip install pyyaml pytest
make test-all                                  # the five-stage matrix
METER_BACKEND_URL=http://localhost:8000 \
METER_CONFIG=src/pricing.yaml \
python3 src/meter.py
curl -s localhost:8080/v1/chat/completions \
  -H 'X-Meter-Caller: alice' -H 'Content-Type: application/json' \
  -d '{"model":"qwen3-14b-maas","messages":[{"role":"user","content":"hi"}]}'
curl -s localhost:8080/spend/alice
```

## The contract

| Env var | Meaning |
|---|---|
| `METER_LISTEN` | listen address, default `0.0.0.0:8080` |
| `METER_BACKEND_URL` | the OpenAI-compatible endpoint being metered |
| `METER_BACKEND_API_KEY` | upstream credential, injected at request time, never stored or logged |
| `METER_CONFIG` | path to pricing.yaml (prices, budgets, mode) |
| `METER_LEDGER` | append the JSONL ledger here (empty = in memory) |

## What this does not claim

- **Pricing accuracy is your YAML.** The meter's arithmetic is exact; the
  prices are whatever you declare. Verify them against a real invoice
  before quoting spend as fact.
- **This meter's own overhead is unverified.** A sibling proxy (the
  semantic-routing quickstart) measured ~13–40 ms median added latency on a
  live cluster; this component's baseline must be recorded the same way
  before any performance claim.
- **Not a billing system**: process-local state, no persistence beyond the
  ledger file, no multi-replica aggregation, no invoice generation.

## Evidence

- [validation matrix](tests/validation_matrix.yaml)
- [claim registry](tests/claim_registry.yaml)
- [benchmark rubric](tests/benchmark_rubric.yaml) — waiting for this
  component's overhead baseline

Provenance: the metering pattern was built and live-validated in the
semantic-routing quickstart on a real cluster (58 prompt tokens, 32
completion tokens, per-label counters — measured, not estimated). This
quickstart generalizes it into a standalone component.

Licensed under the [Apache License 2.0](LICENSE).
