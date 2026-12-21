# Token Costs — Architecture

Client traffic enters an OpenAI-compatible proxy. The proxy forwards to an approved backend, reads the response `usage`, prices it from a single table, and emits a ledger + metrics. Unknown models are never guessed (`0` / `unmetered: true`).

```mermaid
flowchart LR
    Caller([Caller<br/>X-Meter-Caller<br/>or Bearer token]) --> Proxy

    subgraph Proxy["Meter Proxy"]
        Pricing[/"pricing.yaml<br/>$/1K prompt, $/1K completion"/]
        Ledger[(Ledger<br/>caller, model, tokens, cost)]
        Guard{{"Per-caller budget<br/>warn or 429"}}
    end

    Proxy --> Backend([Approved Backend<br/>OpenShift AI / vLLM / MaaS])

    Backend -- "usage: prompt_tokens,<br/>completion_tokens" --> Proxy
    Proxy --> Metrics[/"Prometheus /metrics<br/>+ GET /spend/{caller}"/]

    classDef caller fill:#EEF2FF,stroke:#4F46E5;
    classDef proxy fill:#1E1B4B,stroke:#1E2761,color:#fff;
    class Caller caller;
    class Proxy proxy
```

Re-export the image committed at `docs/images/architecture.svg`:

```bash
npx --yes @mermaid-js/mermaid-cli -i docs/ARCHITECTURE.md -o docs/images/architecture.svg
# or extract the block above to /tmp/mermaid.mmd and render:
# npx @mermaid-js/mermaid-cli -i /tmp/mermaid.mmd -o docs/images/architecture.svg
```

No secret store is required to render — `mermaid-cli` is sufficient. See `docs/images/README.md` for re-export hygiene.

## Honesty rules (the contract this diagram encodes)

Every rule is tested:

* Unknown model → `cost 0` + `unmetered: true` (never silently priced) — `tests/unit/test_meter.py`
* Caller bearer → SHA-256 hashed (first 12 hex) before keying spend — never logged
* Budget check happens **before** spend — the crossing request is refused, not its successor
