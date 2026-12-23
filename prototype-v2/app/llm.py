"""Intent classifier: an LLM first, keyword fallback if no LLM is set up or the call fails.

Two LLM providers (pick one with LLM_PROVIDER in .env; blank = Modal if MODAL_LLM_URL is set,
else OpenRouter if OPENROUTER_API_KEY is set):
- modal: Qwen3.5-4B on our own Modal GPU (see modal_llm/serve_qwen.py). JSON output is forced
  by a schema and "thinking" is off, so each call returns only a short JSON object.
- openrouter: a free OpenRouter model (about 50 calls a day).

The LLM is used only here. Email bodies are templates. Set LLM_DISABLED=1 to force the keyword
fallback (the tests do this).
"""
import json
import os
import re
import threading
import time

import httpx

LABELS = ["renewal_agreement", "renewal_decline", "special_case_change", "special_case_query",
          "renewal_defer", "auto_reply"]

SYSTEM_PROMPT = """You classify client replies to a renewal notice for a solar PV insurance policy (SolarPro), sent by a Malaysian insurance agency.
Replies can be in English, Malay, Chinese, or a mix.

Labels:
- renewal_agreement: the client clearly agrees to renew, with no change request and no question.
- renewal_decline: the client clearly does not want to renew (for example the panels were removed, the house was sold, or they no longer want cover).
- special_case_change: the client asks to change something in the policy (address, plan upgrade or downgrade, system capacity, added panels, inverter or battery, named insured, sum insured, insurer), even if they also agree to renew.
- special_case_query: the client asks a question the agent must not answer (premium, claims, coverage, exclusions, payment), or the reply is unclear.
- renewal_defer: the client has not decided yet and asks for more time, or says they will reply or decide later, with no change request and no question.
- auto_reply: an automatic message, not written by the client as an answer (out-of-office, on leave, mailbox full, "this inbox is not monitored").

Give a confidence from 0 to 1. Use a low confidence when the reply is short or unclear.
Return ONLY a JSON object, no other text:
{"intent": "<label>", "confidence": <number>, "reason": "<one short sentence>"}"""


# JSON schema for vLLM structured output: the model can only produce a valid answer.
RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": LABELS},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"type": "string"},
    },
    "required": ["intent", "confidence", "reason"],
    "additionalProperties": False,
}


def _env(name):
    return os.getenv(name, "").strip()


def provider():
    """'modal', 'openrouter', or None (keyword fallback)."""
    if _env("LLM_DISABLED").lower() in ("1", "true", "yes"):
        return None
    choice = _env("LLM_PROVIDER").lower()
    modal_ready = bool(_env("MODAL_LLM_URL") and _env("MODAL_LLM_API_KEY"))
    if choice == "modal" or (not choice and modal_ready):
        return "modal" if modal_ready else None
    if choice in ("", "openrouter") and _env("OPENROUTER_API_KEY"):
        return "openrouter"
    return None


def mode():
    return provider() or "keyword-fallback"


def model_name():
    if provider() == "modal":
        return _env("MODAL_LLM_MODEL") or "qwen3.5-4b"
    return _env("OPENROUTER_MODEL") or "openrouter/free"


def llm_enabled():
    return provider() is not None


def classify(text):
    """Return {intent, confidence, reason, source}."""
    which = provider()
    if which:
        try:
            return _modal(text) if which == "modal" else _openrouter(text)
        except Exception as e:  # cold start timeout, rate limit, model down, bad output
            result = _keywords(text)
            result["reason"] += f" ({which} LLM failed: {str(e)[:120]})"
            return result
    return _keywords(text)


def _messages(text):
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f'Client reply:\n"""\n{text}\n"""'}]


COLD_START_CODES = (502, 503, 504)  # Modal answers these while the GPU container starts
RETRY_WAIT = 10                     # seconds between tries during a cold start


def _modal(text, sleep=time.sleep):
    """Qwen3.5-4B on Modal (vLLM, OpenAI-style API).

    After the GPU scaled to zero, Modal answers 503 until the new container is ready (1 to 3
    minutes). We retry until MODAL_LLM_TIMEOUT seconds have passed, then give up.
    """
    deadline = time.monotonic() + float(_env("MODAL_LLM_TIMEOUT") or 300)
    while True:
        try:
            resp = httpx.post(
                f"{_env('MODAL_LLM_URL').rstrip('/')}/v1/chat/completions",
                headers={"Authorization": f"Bearer {_env('MODAL_LLM_API_KEY')}"},
                json={
                    "model": model_name(),
                    "temperature": 0,
                    "max_tokens": 150,
                    "messages": _messages(text),
                    "chat_template_kwargs": {"enable_thinking": False},  # no hidden reasoning tokens
                    "response_format": {"type": "json_schema",
                                        "json_schema": {"name": "intent_result", "schema": RESULT_SCHEMA}},
                },
                timeout=120,
            )
            if resp.status_code not in COLD_START_CODES:
                break
            problem = f"HTTP {resp.status_code}"
        except httpx.TransportError as e:  # connection refused or timed out while starting
            problem = repr(e)
        if time.monotonic() + RETRY_WAIT > deadline:
            raise TimeoutError(f"Modal endpoint not ready in time ({problem})")
        sleep(RETRY_WAIT)
    resp.raise_for_status()
    return _parse(resp.json(), f"modal/{model_name()}")


def warm_up():
    """Wake the Modal GPU in the background when the prototype starts, so the first reply is fast."""
    if provider() != "modal":
        return

    def ping():
        # Any request makes Modal start a container. Keep asking until it is ready (max 10 min).
        for _ in range(60):
            try:
                if httpx.get(f"{_env('MODAL_LLM_URL').rstrip('/')}/health", timeout=20).status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(RETRY_WAIT)

    threading.Thread(target=ping, daemon=True).start()


def _openrouter(text):
    resp = httpx.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY'].strip()}",
            "X-Title": "FYP Renewal Agent Prototype",
        },
        json={
            "model": model_name(),
            "temperature": 0,
            "messages": _messages(text),
        },
        timeout=60,
    )
    resp.raise_for_status()
    return _parse(resp.json(), None)


def _parse(data, source):
    """Turn a chat-completions response into {intent, confidence, reason, source}."""
    content = data["choices"][0]["message"].get("content") or ""
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise ValueError(f"no JSON in reply: {content[:80]!r}")
    parsed = json.loads(match.group(0))
    intent = parsed.get("intent")
    if intent not in LABELS:
        raise ValueError(f"unknown label {intent!r}")
    confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0))))
    return {
        "intent": intent,
        "confidence": round(confidence, 2),
        "reason": str(parsed.get("reason", ""))[:300],
        "source": source or data.get("model", model_name()),
    }


# Rule-based fallback so the demo still runs offline, and the baseline for the evaluation.
# English, Malay and Chinese terms for each label in SYSTEM_PROMPT (Chinese added 2026-12-22).
# Plain words match whole words only (so "ya" does not match "saya"); phrases match as text.
_CHANGE = ["change", "update", "tukar", "alamat", "address", "upgrade", "downgrade", "naik taraf",
           "add panel", "more panels", "extra panel", "added", "tambah", "capacity", "kapasiti",
           "new inverter", "new battery", "pindah", "moved", "named insured", "sum insured",
           "switch to", "kemas kini", "nak ubah", "turunkan", "inverter baru", "bateri baru",
           "更改", "更新", "改成", "改为", "换成", "地址", "升级", "降级", "添加", "增加", "加进",
           "调高", "调低", "搬家", "新电池", "新逆变器"]
_DECLINE = ["not renew", "don't renew", "do not renew", "won't renew", "will not renew", "tak nak",
            "taknak", "tak mahu", "tidak mahu", "tak perlu", "tidak perlu", "cancel", "batal",
            "decline", "no thanks", "not interested", "sold", "dah jual", "removed", "dah buang",
            "stop", "no longer need", "not continue", "lapse", "tak payah", "tidak akan",
            "tak sambung", "tidak sambung", "hentikan", "tamatkan",
            "不续", "不用续", "不要续", "不需要", "取消", "不打算", "卖掉", "卖了", "拆掉", "拆了", "停止"]
_QUERY = ["?", "how much", "berapa", "claim", "tuntutan", "premium", "cover", "coverage",
          "exclusion", "why", "kenapa", "bila", "payment", "bayar", "adakah", "macam mana",
          "bagaimana", "mengapa", "ansuran",
          "？", "多少", "吗", "为什么", "怎么", "保费", "理赔", "索赔", "付款"]
_AGREE = ["yes", "ok", "okay", "proceed", "setuju", "renew", "ya", "boleh", "go ahead", "agree",
          "confirm", "sambung", "teruskan", "please renew", "sure", "continue", "perbaharui",
          "bersetuju", "同意", "确认", "续保", "好的", "可以", "没问题", "继续", "续一年"]

_AUTO = ["out of office", "auto-reply", "automatic reply", "autoreply", "on leave", "not monitored",
         "自动回复", "休假", "balasan automatik", "annual leave", "mailbox is full", "do not reply",
         "bercuti", "luar pejabat", "peti mel penuh", "jangan balas",
         "自动答复", "年假", "不在办公室", "邮箱已满", "请勿回复"]
_DEFER = ["later", "next week", "more time", "think about it", "nanti", "fikir dulu", "考虑", "晚点",
          "let you know", "get back to you", "not sure", "not decided", "belum pasti", "belum putus",
          "beri masa", "bagi masa", "minggu depan", "bincang",
          "迟些", "再决定", "再回复", "还没决定", "商量", "下个星期", "下星期"]

_CJK = r"[\u4e00-\u9fff]"


def _units(text):
    """Reply length: words, plus one per Chinese character (Chinese has no spaces)."""
    words = [w for w in re.sub(_CJK, " ", text).split() if any(c.isalnum() for c in w)]
    return len(words) + len(re.findall(_CJK, text))


def staff_check(text):
    """Why a confident agreement or decline must still go to staff: (reason, category), or None.

    The model's own confidence did not catch "收到" or an insurer switch (report Section 5.3),
    so these two rules do not use it.
    """
    if _units(text) <= (3 if re.search(_CJK, text) else 2):
        return "Reply is too short to act on without a check", "low_confidence"
    t = " " + text.lower() + " "
    word = next((w for w in _CHANGE if _hit(w, t)), None)
    if word:
        return f"Reply mentions a possible change ('{word}')", "change_request"
    return None


def _hit(word, t):
    if re.fullmatch(r"[a-z]+", word):
        return re.search(rf"\b{word}\b", t) is not None
    return word in t


def _keywords(text):
    t = " " + text.lower() + " "
    for words, label in [(_AUTO, "auto_reply"), (_CHANGE, "special_case_change"), (_DECLINE, "renewal_decline"),
                         (_QUERY, "special_case_query"), (_DEFER, "renewal_defer"),
                         (_AGREE, "renewal_agreement")]:
        hits = [w for w in words if _hit(w, t)]
        if hits:
            conf = 0.8 if _units(text) > 3 else 0.6
            return {"intent": label, "confidence": conf,
                    "reason": f"keyword match: {hits[0].strip()!r}", "source": "keyword-fallback"}
    return {"intent": "special_case_query", "confidence": 0.3,
            "reason": "no keyword matched", "source": "keyword-fallback"}
