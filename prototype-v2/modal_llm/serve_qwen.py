"""Qwen3.5-4B on a Modal L4 GPU, served by vLLM with an OpenAI-style API.

The prototype calls this endpoint only to classify client replies (see app/llm.py).

Deploy with setup.py in this folder (it also creates the API key). Manual deploy:
    python -m modal deploy modal_llm/serve_qwen.py

Cost control:
- One container at most (max_containers=1).
- The GPU shuts down after 5 idle minutes (scaledown_window). You pay nothing while it is off.
- The first call after a shutdown waits for a cold start (about 1 to 3 minutes).
"""
import modal

MODEL_NAME = "Qwen/Qwen3.5-4B"
SERVED_NAME = "qwen3.5-4b"   # the name app/llm.py sends as "model"
APP_NAME = "renewal-agent-llm"
SERVER_NAME = "QwenServer"
SECRET_NAME = "renewal-agent-llm-key"  # holds VLLM_API_KEY; setup.py creates it
VLLM_PORT = 8000
MINUTES = 60

# Same pinned versions as Modal's own vLLM example.
image = (
    modal.Image.from_registry("nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    .uv_pip_install("vllm==0.21.0", "transformers==5.8.1")
    .env({"HF_XET_HIGH_PERFORMANCE": "1"})
)

# Model weights are downloaded once and kept here, so later cold starts are faster.
hf_cache = modal.Volume.from_name("huggingface-cache", create_if_missing=True)
vllm_cache = modal.Volume.from_name("vllm-cache", create_if_missing=True)

app = modal.App(APP_NAME)


@app.server(
    name=SERVER_NAME,
    image=image,
    gpu="L4",
    secrets=[modal.Secret.from_name(SECRET_NAME)],
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    port=VLLM_PORT,
    max_containers=1,
    target_concurrency=8,
    scaledown_window=5 * MINUTES,
    startup_timeout=20 * MINUTES,  # the first start also downloads about 10 GB of weights
    # Modal's proxy login is off; vLLM checks the API key instead (Authorization: Bearer ...).
    unauthenticated=True,
)
class QwenServer:
    @modal.enter()
    def start(self):
        import os
        import subprocess

        cmd = [
            "vllm", "serve", MODEL_NAME,
            "--served-model-name", SERVED_NAME,
            "--host", "0.0.0.0",
            "--port", str(VLLM_PORT),
            "--api-key", os.environ["VLLM_API_KEY"],
            "--language-model-only",      # text only: skip the vision encoder, save GPU memory
            "--max-model-len", "4096",    # a reply plus the prompt is far below this
            "--reasoning-parser", "qwen3",
            "--enforce-eager",            # faster cold start; speed per call does not matter here
            "--gpu-memory-utilization", "0.90",
        ]
        self.process = subprocess.Popen(cmd)

    @modal.exit()
    def stop(self):
        self.process.terminate()
