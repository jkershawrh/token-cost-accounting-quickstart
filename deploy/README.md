# deploy/ — committed manifests from the live-validated deployment

These manifests are the sanitized form of the deployment that was live-validated
on the OpenShift lab cluster. They contain no image digests, no secret values,
and no hardcoded lab namespace.

## Prerequisites

- Build the image from this repo (`docker build -t token-cost-meter .`) and push
  it to a registry your cluster can pull from.
- **Pin by digest for any real deployment** — the digest used in live validation
  is recorded in `docs/evidence/2026-12-19-live-metering-and-overhead.md`
  (`sha256:71e58352…`).
- An upstream credential Secret named `maas-api-key` with key `MAAS_API_KEY`
  (see the env/secret contract below).
- The `openshift-service-ca.crt` ConfigMap (OpenShift service CA bundle) must
  exist in the target namespace.

## Env / secret contract (from the main README)

| Env var | Meaning |
|---|---|
| `METER_LISTEN` | listen address, default `0.0.0.0:8080` |
| `METER_BACKEND_URL` | the OpenAI-compatible endpoint being metered |
| `METER_BACKEND_API_KEY` | upstream credential, injected at request time, never stored or logged |
| `METER_CONFIG` | path to pricing.yaml (prices, budgets, mode) |
| `METER_LEDGER` | append the JSONL ledger here (empty = in memory) |

The `MaaS` gateway URL baked into `deployment.yaml` is lab-specific — point it
at your own upstream endpoint.

## Apply

```sh
oc apply -k deploy/ -n <your-namespace>
# or, to have kustomize set the namespace:
# uncomment `namespace:` in kustomization.yaml, then:
# oc apply -k deploy/
```

## Live-validation evidence

See `docs/evidence/2026-12-19-live-metering-and-overhead.md` for the full
validation record, including the image digest used.
