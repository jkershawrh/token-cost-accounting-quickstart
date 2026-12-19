"""Contract test stub — implement against contracts/openapi/token-cost-accounting-quickstart.yaml."""

from pathlib import Path

import yaml

CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "contracts" / "openapi" / "token-cost-accounting-quickstart.yaml"
)


def test_openapi_loads():
    with open(CONTRACT) as handle:
        contract = yaml.safe_load(handle)
    assert contract["openapi"].startswith("3.")


def test_contract_declares_metering_headers_and_guard():
    with open(CONTRACT) as handle:
        contract = yaml.safe_load(handle)
    responses = contract["paths"]["/v1/chat/completions"]["post"]["responses"]
    headers = responses["200"]["headers"]
    assert "X-Meter-Cost" in headers and "X-Meter-Remaining" in headers
    assert "429" in responses and "budget" in responses["429"]["description"].lower()
