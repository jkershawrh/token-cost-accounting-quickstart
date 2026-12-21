# Cut AI inference costs: Govern spend with a meter & budget guard
> ✅ Published on [docs.redhat.com/learn/ai-quickstarts](https://www.docs.redhat.com/learn/ai-quickstarts) — part of the **Red Hat AI Quickstart** catalog. Source: `rhpds/showroom` via `ai-quickstart-pub`.

Deploy a cost-meter proxy on Red Hat OpenShift that prices every AI inference request by model and encloses spend within caller budgets — giving IT and finance teams shared, auditable control without touching application code.

## Table of Contents

- [Overview](#overview)
- [Detailed description](#detailed-description)
  - [See it in action](#see-it-in-action)
  - [Architecture diagrams](#architecture-diagrams)
- [Requirements](#requirements)
  - [Minimum hardware requirements](#minimum-hardware-requirements)
  - [Minimum software requirements](#minimum-software-requirements)
  - [Required user permissions](#required-user-permissions)
- [Deploy](#deploy)
  - [Prerequisites](#prerequisites)
  - [Installation](#installation)
  - [Validating the deployment](#validating-the-deployment)
  - [Delete](#delete)
- [Repository structure](#repository-structure)
- [References](#references)
- [Technical details](#technical-details)
- [Tags](#tags)

## Overview

Finance and platform teams need to know, per caller and per model, what AI inference actually costs — and to stop spend before it becomes a budget incident. This quickstart deploys a transparent meter in front of any OpenAI-compatible model endpoint, prices each response's `usage` object from a single YAML rate table, and enforces per-caller budgets either as warnings or as `429` refusals. Finance sees `/spend/{caller}`; platform sees `/metrics`.

## Detailed description

Many organizations route AI traffic through a single gateway but lack a ledger. Model bills arrive as a single aggregate number, with no path back to the team, model, or feature that incurred the cost. Budget reviews become guesswork: was it the new summarizer, a retry loop, or a test harness left running?

This quickstart deploys a cost-meter proxy on Red Hat OpenShift. The proxy is API-compatible with the OpenAI chat-completions contract, so existing applications adopt it by changing only the base URL. It forwards every request to an approved model backend, reads the response's `usage` (`prompt_tokens`, `completion_tokens`), prices the request according to a per-model table declared in `src/pricing.yaml`, and journals the result with caller identity, model, token counts, cost, and timestamp. When caller budgets are configured, the proxy either warns (`X-Spend-Warning`) or refuses (`429 budget exhausted`).

Typical deployment: platform engineers operate the proxy and the rate table; finance or the consuming teams query `/spend/{caller}` and Prometheus metrics to attribute cost, forecast burn-down, and set the right budgets. In a workshop or showroom, the meter makes otherwise-invisible spend visible in one `curl`.

### See it in action

Live validation on `rhgaudi3s2` verified the full meter lifecycle on a real Red Hat OpenShift AI-served model path (`docs/evidence/2026-12-19-live-metering-and-overhead.md`):

* **Interactive demo:** After install, the Gradio frontend is at the `meter-frontend` Route — send a prompt, watch `X-Meter-Cost` and `/spend/{caller}` accumulate, and trigger `X-Spend-Warning` → `429` when the demo budget is crossed. See [Validating the deployment](#validating-the-deployment).
* **API demo (3 min):** `curl` sequence — meter a request, read `/spend/alice`, and observe `/metrics` — is reproducible with the same section.
* **Walkthrough:** [Architecture & workflow](docs/ARCHITECTURE.md) describes the proxy internals.

### Architecture diagrams

![Token costs flow from client applications through the meter proxy to an approved model service and back as priced usage](docs/images/architecture.svg)

*Architecture: client applications → meter proxy (OpenAI-compatible) → approved model service. The proxy consumes `pricing.yaml` for rates and budgets, emits Prometheus metrics, and stores a per-caller ledger. Model backends may be Red Hat OpenShift AI or another approved endpoint (customer choice).*

Diagram source: `docs/ARCHITECTURE.md`'s `flowchart LR` (Caller → Proxy → Backend, pricing → metering → ledger → metrics). Re-export with `npx @mermaid-js/mermaid-cli -i docs/ARCHITECTURE.md -o docs/images/architecture.svg`.

## Requirements

### Minimum hardware requirements

**Application (meter proxy):**

* CPU: 100m request / 1000m limit
* Memory: 128Mi request / 256Mi limit
* No GPU required
* Minimal persistent storage (optional ledger file, < 100 MiB for typical workloads)

**Model backend(s):** bring at least one OpenAI-compatible inference endpoint (e.g., a vLLM, TGI, or Red Hat OpenShift AI-served model). Do not deploy a model as part of this quickstart unless you intentionally want a self-contained demo — the default chart assumes an existing endpoint.

> **Note:** If you bring your own model via MaaS (Model as a Service), GPU is not required on the meter host.

### Minimum software requirements

* Red Hat OpenShift 4.14 or later (tested: 4.16+)
* Red Hat OpenShift AI 2.22 or later, *or* another reachable OpenAI-compatible model endpoint
* `oc` CLI 4.14+ (authenticated to your cluster)
* `helm` CLI 3.12+
* Python 3.11+ on the workstation for local validation (`make test-all`)

### Required user permissions

This quickstart is deployable by **regular project users with standard permissions** — no cluster-admin access required.

Sufficient permissions:

* Create a project/namespace on the target cluster
* Create Deployments, Services, Routes, Secrets, and ConfigMaps inside that namespace
* Deploy Helm charts to that namespace

No `ClusterRole` or cluster-scoped creation is needed by the chart.

## Deploy

### Prerequisites

Before deploying, ensure you have:

* Access to a Red Hat OpenShift cluster (meet [Minimum software requirements](#minimum-software-requirements))
* `oc` and `helm` CLIs installed and `oc` logged in (`oc whoami` succeeds)
* At least one reachable OpenAI-compatible model endpoint and, if private, an API key or token for it
* Network egress from the meter pod to your model endpoint (the meter forwards per-request with `curl`/`urllib`-compatible TLS)

### Installation

1. Clone the repository:

   ```bash
   git clone https://github.com/jkershawrh/token-cost-accounting-quickstart.git
   cd token-cost-accounting-quickstart
   ```

2. Create a new project:

   ```bash
   PROJECT="token-cost-demo"
   oc new-project ${PROJECT}
   ```

3. If your model endpoint is private, create a secret for the upstream credential (the meter injects this at request time and never logs it):

   ```bash
   oc create secret generic meter-backend \
     --from-literal=api-key="YOUR_API_KEY"
   ```

   Skip this step for an unauthenticated endpoint; omit `model.api_key.secretKeyRef` overrides below.

4. Install with Helm. Two common options — pick one:

   **Option A — use an existing model endpoint (recommended):**

   ```bash
   helm install meter ./chart --namespace ${PROJECT} \
     --set model.endpoint=YOUR_MODEL_ENDPOINT \
     --set model.name=YOUR_MODEL_NAME \
     --set model.api_key.secretName=meter-backend \
     --set model.api_key.key=api-key
   ```

   > `model.endpoint` must be the full base URL (e.g., `https://my-model.example.com` or `http://my-model:8080`), **without** a trailing `/v1/chat/completions`.

   **Option B — deploy with Red Hat OpenShift AI (self-contained demo):**

   If you omit all `model.*` overrides, the chart deploys its included LLM on your cluster. **Requires one GPU** in the cluster; the included `model-image` template will provision it from the chart's defaults. Treat this as a lab-only convenience, not the production topology.

5. Wait for rollout:

   ```bash
   oc rollout status deploy/meter -n ${PROJECT} --timeout=180s
   ```

#### Installation — pricing

The chart ships `src/pricing.yaml` as a ConfigMap. Adjust it before install or via `--set-file`:

```bash
helm upgrade meter ./chart --namespace ${PROJECT} \
  --set-file pricing.config="$(pwd)/src/pricing.yaml"
```

See `src/pricing.yaml` for per-model `$ / 1K` rates and optional `budgets:` entries.

#### Testing model access (before deploying)

Verify your endpoint is reachable **before** installing the chart (saves debugging the proxy for an unreachable backend):

```bash
oc run test-model-access --rm -it --restart=Never \
  --image=registry.access.redhat.com/ubi9/ubi-minimal:latest \
  -- /bin/sh -c 'curl -sf --max-time 10 \
    -H "Authorization: Bearer YOUR_API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"model\": \"YOUR_MODEL_NAME\", \"messages\": [{\"role\": \"user\", \"content\": \"Say hello in one word.\"}], \"max_tokens\": 10}" \
    "YOUR_MODEL_ENDPOINT/v1/chat/completions" && echo SUCCESS || echo FAILED'
```

### Validating the deployment

1. Check pods:

   ```bash
   oc get pods -n ${PROJECT}
   # expect: meter-... 2/2 Running
   ```

2. Get the proxy URL (OpenShift Route, edge TLS):

   ```bash
   PROXY_URL="https://$(oc get route meter -n ${PROJECT} -o jsonpath='{.spec.host}')"
   echo "${PROXY_URL}"
   ```

3. Send one priced request and read the ledger:

   ```bash
   curl -sf -H 'X-Meter-Caller: alice' -H 'Content-Type: application/json' \
     -d '{"model":"YOUR_MODEL_NAME","messages":[{"role":"user","content":"Say hello"}],"max_tokens":32}' \
     "${PROXY_URL}/v1/chat/completions" | jq .

   curl -sf -H 'Content-Type: application/json' \
     "${PROXY_URL}/spend/alice" | jq .
   ```

   Expected: a normal OpenAI chat-completions response, plus `X-Meter-Cost` / `X-Meter-Tokens` headers; `/spend/alice` reflects the same cost. See `docs/ARCHITECTURE.md` for the three behaviors (METER/GUARD/REPORT).

4. (Optional) Run the included Helm test, which exercises model connectivity with the same `curl` logic on-cluster:

   ```bash
   helm test meter --namespace ${PROJECT}
   ```

### Delete

Remove the deployment and, optionally, its project:

```bash
helm uninstall meter --namespace ${PROJECT}
oc delete project ${PROJECT}  # if you created it for this demo
```

Manually created `meter-backend` secrets are removed with the project. No cluster-scoped resources remain (the chart creates none).

## Repository structure

```
.
├── chart/                    # Helm chart
│   ├── Chart.yaml            # Chart metadata + appVersion
│   ├── values.yaml           # Model endpoint, pricing, resource defaults
│   └── templates/            # Deployment, Service, Route, ConfigMap, helpers, tests
├── contracts/                # OpenAPI contract(s) for the meter's public surface
│   └── openapi/
├── demo/                     # Optional demo assets
├── docs/
│   ├── images/               # Architecture diagrams & screenshots (keep < 200 KiB each)
│   │   └── architecture.svg  # Re-export via mermaid-cli when diagram changes
│   ├── ARCHITECTURE.md       # Proxy internals (three behaviors, honesty rules)
│   └── evidence/             # Live-validation bundles (validated/ dir for artifacts)
├── src/
│   ├── meter.py              # The proxy — OpenAI-compatible, pricing + journal
│   ├── pricing.yaml          # Rate table (prices & budgets)
│   ├── Containerfile         # UBI-based image (non-root, readOnlyRootFilesystem)
│   └── requirements.txt
└── tests/                    # Five-stage validation matrix (CDD→publication, red/green)
```

## References

* [Red Hat OpenShift AI — Model serving](https://docs.redhat.com/en/documentation/red_hat_openshift_ai_self-managed/latest/html/serving_models_in_red_hat_openshift_ai/index)
* [Red Hat OpenShift AI — MaaS/data plane](https://docs.redhat.com/en/documentation/red_hat_openshift_ai_self-managed/latest/html/serving_models_in_red_hat_openshift_ai/deploying-models-on-nvidi-a-accelerator) (3.6 notes; needs RHCL 1.5.1)
* [OpenAI Chat Completions reference](https://platform.openai.com/docs/api-reference/chat) — the contract the proxy implements
* [llm-d](https://github.com/llm-d) and [Praxis AI Gateway](https://github.com/rh-ai-quickstart/ai-gateway-for-model-access) — related governed-routing work in this org

## Technical details

The proxy's behavior is the contract in `src/pricing.yaml` plus three rules (tested):

* **Meter** — every response's `usage` is priced from the rate table and journaled with caller, model, token counts, cost, timestamp.
* **Guard** — per-caller budgets either warn (`X-Spend-Warning`) or refuse (`429 budget exhausted`); the budget check happens *before* spend, so the crossing request is refused, not its successor.
* **Report** — `GET /spend/{caller}` and `GET /metrics` reflect the same ledger.

Honesty rules (tested and part of the grade): an unknown model is metered at `0` and flagged `unmetered: true` (never silently priced); caller credentials are hashed before keying; the budget check's ordering is fixed per the spec in `docs/ARCHITECTURE.md`.

Evidence-driven quality model: `tests/validation_matrix.yaml` → `tests/claim_registry.yaml` → BDD scenarios → `tests/competency_rubric.yaml`, exercised as red/green per `docs/ARCHITECTURE.md`. See also `docs/track3-*` for the PPE→OCSF preview notes referenced by broader platform docs.

## What this does not claim

The validation follows the same honesty rules the proxy enforces. Each rule is tested and part of the factory's grade:

* This meter does **not** guarantee pricing accuracy: the rate table is yours to declare. Verify against real provider invoices before quoting spend externally.
* The meter's own overhead is **not** claimed as negligible: it is measured live on `rhgaudi3s2` (≈ 13 ms median p95 in the current evidence bundle) and recorded in `docs/evidence/`.
* An unknown model **does not** get silently priced — it is metered as `0`, flagged `unmetered: true`, and surfaced in `/metrics`.
* Caller credentials **do not** leave the pod: the proxy hashes bearer tokens (SHA-256, first 12 hex) before keying spend.

See `tests/claim_registry.yaml` for the full honesty matrix.

## The contract

The meter's environment is the proxy's contract with its operator. Every expected key must be set either in the Helm `values.yaml` or as an environment variable:

| Env var | Meaning |
|---|---|
| `METER_BACKEND_URL` | Upstream model base URL (no trailing `/v1`, e.g. `https://model:8000`) |
| `METER_BACKEND_API_KEY` | Upstream credential, injected per-request, never logged |
| `METER_ALLOWLIST` | Optional comma-separated model allowlist |
| `METER_LEDGER_PATH` | Path for the per-request ledger file (empty = in-memory only) |

Values are never baked into the image; see [Validating the deployment](#validating-the-deployment) for the secret wiring.

## Tags

* **Title:** Cut AI inference costs: Govern spend with a meter & budget guard
* **Description:** Deploy a transparent meter proxy on Red Hat OpenShift AI that prices every inference request and enforces caller budgets
* **Industry:** Cross-industry
* **Product:** Red Hat OpenShift AI
* **Use case:** FinOps — Cost-Aware AI (Governed Model Access)
* **Partner:** N/A

---

### Attribution & maintenance plan

* **Attribution:** This implementation adapts the **cost-aware routing** evidence and pricing discipline from the `praxis-lab` Praxis AI Gateway lab (Red Hat AI Gateway for Model Access, `rh-ai-quickstart/ai-gateway-for-model-access`) and llm-d incubation work on the semantic classifier where noted in `docs/ARCHITECTURE.md`. The proxy design is original to this repo.
* **Maintenance plan:** Owned by the praxis-lab factory contributors under `jkershawrh/praxis-lab`'s maintainers. The chart's `appVersion` tracks the proxy image; model-endpoint compatibility is validated against Red Hat OpenShift AI's pinned service versions in `docs/ARCHITECTURE.md`. Issues and PRs welcome; releases follow `CHANGELOG.md` when present.

> **Status:** `work-in-progress` — not yet submitted to the AI Quickstart Catalog. See `docs/ATTRIBUTION.md` for contributor attributions; `docs/images/architecture.svg` is mermaid-rendered from `docs/ARCHITECTURE.md`.
