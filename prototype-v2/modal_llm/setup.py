"""One-step setup for the Qwen3.5-4B endpoint on Modal.

Run from the prototype-v2 folder with the Python that has the `modal` package (pip install modal):

    python modal_llm\\setup.py          create the key, deploy, write .env
    python modal_llm\\setup.py test     send one test reply to the endpoint
    python modal_llm\\setup.py stop     stop the deployed app (no more GPU cost)

What `setup` does:
1. Creates .env from .env.example if it is missing.
2. Makes a random API key and saves it in .env as MODAL_LLM_API_KEY (only once).
3. Stores the same key in a Modal Secret, so the server checks it.
4. Deploys serve_qwen.py.
5. Writes the endpoint URL to .env as MODAL_LLM_URL and sets LLM_PROVIDER=modal.

The key is never printed.
"""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ENV = ROOT / ".env"
sys.path.insert(0, str(HERE))
import serve_qwen as sq  # noqa: E402  (names only; nothing is deployed on import)


# ---------------------------------------------------------------- .env helpers

def read_env():
    values = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip()
    return values


def set_env(key, value):
    """Set KEY=value in .env: replace the line if it exists, else append it."""
    lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    for i, line in enumerate(lines):
        if line.split("=", 1)[0].strip() == key and not line.lstrip().startswith("#"):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def modal_cli(*args):
    subprocess.run([sys.executable, "-m", "modal", *args], check=True, cwd=ROOT)


# ---------------------------------------------------------------- commands

def setup():
    if not ENV.exists():
        example = ROOT / ".env.example"
        ENV.write_text(example.read_text(encoding="utf-8") if example.exists() else "", encoding="utf-8")
        print("Created .env from .env.example")

    if not read_env().get("MODAL_LLM_API_KEY"):
        set_env("MODAL_LLM_API_KEY", secrets.token_urlsafe(32))
        print("Made a new API key and saved it in .env")

    # The key goes to Modal through a temporary file, so it never shows on a command line.
    with tempfile.TemporaryDirectory() as tmp:
        dotenv = Path(tmp) / "secret.env"
        dotenv.write_text(f"VLLM_API_KEY={read_env()['MODAL_LLM_API_KEY']}\n", encoding="utf-8")
        modal_cli("secret", "create", sq.SECRET_NAME, "--from-dotenv", str(dotenv), "--force")
    print(f"Saved the key in the Modal Secret '{sq.SECRET_NAME}'")

    print("Deploying (the first time builds the image, this can take 5 to 10 minutes) ...")
    modal_cli("deploy", str(HERE / "serve_qwen.py"))

    import modal
    url = modal.Server.from_name(sq.APP_NAME, sq.SERVER_NAME).get_url()
    if not url:
        sys.exit("Deployed, but Modal returned no URL. Open https://modal.com/apps and copy the "
                 "endpoint URL into .env as MODAL_LLM_URL, then set LLM_PROVIDER=modal.")
    set_env("MODAL_LLM_URL", url.rstrip("/"))
    set_env("MODAL_LLM_MODEL", sq.SERVED_NAME)
    set_env("LLM_PROVIDER", "modal")
    print(f"Endpoint: {url}")
    print("Wrote MODAL_LLM_URL, MODAL_LLM_MODEL and LLM_PROVIDER=modal to .env")
    print("Next: run  python modal_llm\\setup.py test  then restart the prototype.")


def test():
    env = read_env()
    url, key = env.get("MODAL_LLM_URL"), env.get("MODAL_LLM_API_KEY")
    if not url or not key:
        sys.exit("MODAL_LLM_URL or MODAL_LLM_API_KEY is missing in .env. Run setup first.")
    body = json.dumps({
        "model": env.get("MODAL_LLM_MODEL") or sq.SERVED_NAME,
        "temperature": 0,
        "max_tokens": 60,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [{"role": "user", "content":
                      "Reply with one word, the intent of: 'Ok boleh renew, tapi tukar alamat'"}],
    }).encode()
    req = urllib.request.Request(f"{url}/v1/chat/completions", data=body, method="POST", headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    print("Calling the endpoint. A cold start can take 1 to 3 minutes (longer the first time) ...")
    start = time.time()
    while True:
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.load(resp)
            break
        except urllib.error.HTTPError as e:
            # Modal answers 502/503/504 while the GPU container is still starting.
            if e.code not in (502, 503, 504) or time.time() - start > 900:
                sys.exit(f"HTTP {e.code}: {e.read()[:300]!r}")
        except urllib.error.URLError as e:
            if time.time() - start > 900:
                sys.exit(f"Endpoint not reachable: {e}")
        print(f"  still starting ({time.time() - start:.0f} s) ...")
        time.sleep(15)
    print(f"OK in {time.time() - start:.0f} s. Model answer: {data['choices'][0]['message']['content']!r}")


def stop():
    modal_cli("app", "stop", sq.APP_NAME)
    print("Stopped. Run setup again to deploy it again.")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "setup"
    {"setup": setup, "test": test, "stop": stop}.get(command, lambda: sys.exit(__doc__))()
