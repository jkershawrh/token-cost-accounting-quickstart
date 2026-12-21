"""Gradio journey UI for the cost-meter quickstart.

Thin frontend — the meter does the work: every submit goes through the
proxy, so spend accumulates where the grade watches it.
"""

import os

import gradio as gr
import requests

METER = os.environ.get("METER_URL", "http://meter:8080")
DEFAULT_MODEL = os.environ.get("METER_MODEL", "qwen3-14b-maas")

CSS = """
.gradio-container { max-width: 960px !important; }
footer { display: none !important; }
"""

def ask(caller: str, model: str, prompt: str):
    if not prompt.strip():
        return "Enter a prompt.", "", ""
    headers = {"X-Meter-Caller": caller.strip() or "alice", "Content-Type": "application/json"}
    try:
        r = requests.post(f"{METER}/v1/chat/completions",
                          headers=headers,
                          json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 256},
                          timeout=60)
        r.raise_for_status()
        body = r.json()
        answer = body["choices"][0]["message"]["content"] if body.get("choices") else body
        # headers are case-insensitive — requests normalizes to lower
        cost = r.headers.get("X-Meter-Cost", "?")
        tokens = r.headers.get("X-Meter-Tokens", "?")
        remaining = r.headers.get("X-Meter-Remaining", "—")
        warn = r.headers.get("X-Spend-Warning", "")
        meta = f"cost: ${cost} · tokens: {tokens} · remaining: {remaining}" + (" · ⚠️ budget warning" if warn else "")
        spend_q = requests.get(f"{METER}/spend/{headers['X-Meter-Caller']}", timeout=10).json()
        ledger = f"{spend_q.get('cost', 0):.6f} total · {spend_q.get('tokens', 0)} tokens · {spend_q.get('requests', 0)} requests"
        if spend_q.get("by_model"):
            ledger += "\n" + "\n".join(f"  {m}: ${v['cost']:.6f} ({v['requests']} reqs)" for m, v in spend_q["by_model"].items())
        return str(answer), meta, ledger
    except Exception as e:
        return f"Error: {e}", "", ""

with gr.Blocks(css=CSS, title="Cost Meter — know what every request costs") as demo:
    gr.Markdown("# 💸 Cost Meter — know what every request costs\nUse the meter, watch spend accumulate, and see budgets enforced — all through one OpenAI-compatible proxy.")
    with gr.Row():
        caller = gr.Textbox(label="Caller", value="alice", scale=1)
        model = gr.Textbox(label="Model", value=DEFAULT_MODEL, scale=2)
    prompt = gr.Textbox(label="Prompt", lines=4, placeholder="Say hello in one word…")
    btn = gr.Button("Send through meter", variant="primary")
    answer = gr.Markdown(label="Response")
    meta = gr.Textbox(label="This request", interactive=False)
    ledger = gr.Textbox(label="Ledger — /spend/{caller}", lines=4, interactive=False)
    gr.Markdown("_Unknown models are metered at `0` / `unmetered: true` — never guessed. Credentials are hashed before keying._")
    btn.click(ask, [caller, model, prompt], [answer, meta, ledger])
    prompt.submit(ask, [caller, model, prompt], [answer, meta, ledger])

if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0", server_port=7860)
