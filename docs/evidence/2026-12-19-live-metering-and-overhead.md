# Live metering validation and overhead baseline, 2026-12-19

The token-cost meter was deployed into `qs-factory` on `rhgaudi3s2`
(`sha256:71e58352…`), pointed at the MaaS gateway, and exercised against
the real model fleet. This records the live run and the overhead baseline
the benchmark rubric was waiting for.

No credential appears in this file. The meter injects the backend key from
the standing Secret; the client sent no `Authorization` header at all.

## Live multi-model metering — all four behaviors on real models

| Request (caller `carol`) | Status | Tokens | Cost | Behavior proven |
|---|---|---|---|---|
| `qwen3-14b-maas`, 24 max | 200 | 43 | $0.000091 | priced from the rate table |
| `qwen25-3b-maas`, 24 max | 200 | 52 | $0.000018 | second model, own rate |
| `granite-31-8b-cpu-maas`, 24 max | 200 | 119 | $0.000000 | **not in the rate table: counted, priced zero, flagged unmetered — never guessed** |
| `totally-unknown-model` | 404 | 0 | $0.000000 | upstream failure passed through and still visible in the count |

`/spend/carol` and `/metrics` agreed with the per-request headers on the
same accumulated state: 4 requests, 95 metered tokens, $0.000109, per-model
breakdown for the two priced models only.

## One deployment finding: path-mode

The MaaS gateway routes by *path* (`/ai-models/<model>/…`); a bare
`/v1/chat/completions` at the gateway root answers `404 NR` for every
model. A meter must not rewrite the caller's model the way a router does,
so the fix was `METER_PATH_MODE=gateway`: the meter **derives the per-model
path from each request's body** and forwards the body untouched. Unit-tested
(`test_path_mode_follows_the_model_never_rewrites_it`).

## Overhead baseline — paired direct-vs-metered, 30 pairs

Same client (`maas-api` pod), same prompt per pair, same credential on both
paths, both verified `200` before timing:

| | p50 | p95 | mean |
|---|---|---|---|
| direct to gateway | 380.5 ms | 666.9 ms | 428.5 ms |
| through the meter | 405.3 ms | 794.4 ms | 462.4 ms |
| **meter-added (delta)** | **−6.8 ms** | +379 ms | **+33.8 ms** |

**The honest reading: the meter adds no measurable latency.** The median
delta is *negative* — inside the backend's own ±hundreds-of-ms variance —
and the mean is +34 ms against a noise floor far larger than the effect.
The claim is "below the resolution of the paired method at this backend's
variance", not a precise number. The router's earlier baseline (~40 ms
median, classifier working) is the comparable figure for a component whose
upstream call is *not* a cache hit.

A measurement trap that produced a wrong first number: the direct baseline
initially used the client pod's ServiceAccount token and measured 28 ms
responses — those were **auth rejections, not completions**. The MaaS
subject tightening (2026-12-19) correctly refuses that identity now, which
is the tightening working as intended, but it silently corrupted the
benchmark. Both paths must be verified `200` before timing anything.

## What this establishes

- The meter works end to end against a real gateway and real models,
  across multiple models, in one deployment.
- The honesty rules held on live infrastructure: unmetered-not-invisible
  (granite), failure-visibility (the 404), single-source accumulation
  (headers = /spend = /metrics).
- The overhead claim in the registry can be promoted from unverified to
  verified with the "below noise floor" framing and this file as evidence.

## What this does not establish

- Invoice accuracy: still declared rates, still unverified against a real
  invoice.
- Guard mode under real load: the 40-request budget-line test is against a
  mock; the live run was monitor mode only.
- Persistence: `METER_LEDGER` was unset, so the ledger was process-local;
  the JSONL append path is unit-shaped but not live-exercised.
