"""Provider choice and the Modal (Qwen3.5-4B) call, with the network replaced by a fake."""
import json

import httpx
import pytest

from app import llm, workflow


@pytest.fixture
def env(monkeypatch):
    for name in ("LLM_DISABLED", "LLM_PROVIDER", "MODAL_LLM_URL", "MODAL_LLM_API_KEY",
                 "MODAL_LLM_MODEL", "MODAL_LLM_TIMEOUT", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def set_env(**values):
        for k, v in values.items():
            monkeypatch.setenv(k, v)
    return set_env


MODAL = {"MODAL_LLM_URL": "https://example--renewal.modal.run/", "MODAL_LLM_API_KEY": "test-key"}


def test_no_config_means_keyword_fallback(env):
    assert llm.provider() is None and llm.mode() == "keyword-fallback"
    assert llm.classify("yes please renew")["source"] == "keyword-fallback"


def test_modal_is_picked_when_its_url_and_key_are_set(env):
    env(**MODAL, OPENROUTER_API_KEY="or-key")
    assert llm.provider() == "modal"
    assert llm.model_name() == "qwen3.5-4b"


def test_provider_setting_wins_and_disabled_wins_over_all(env):
    env(**MODAL, OPENROUTER_API_KEY="or-key", LLM_PROVIDER="openrouter")
    assert llm.provider() == "openrouter"
    env(LLM_DISABLED="1")
    assert llm.provider() is None


def test_modal_selected_but_not_configured_falls_back(env):
    env(LLM_PROVIDER="modal", OPENROUTER_API_KEY="or-key")
    assert llm.provider() is None


def fake_reply(content):
    return httpx.Response(200, json={"model": "qwen3.5-4b", "choices": [{"message": {"content": content}}]},
                          request=httpx.Request("POST", "https://x"))


def test_modal_request_shape_and_result(env, monkeypatch):
    env(**MODAL)
    seen = {}

    def fake_post(url, headers, json, timeout):
        seen.update(url=url, headers=headers, body=json, timeout=timeout)
        return fake_reply('{"intent": "special_case_change", "confidence": 0.91, "reason": "Address change."}')
    monkeypatch.setattr(httpx, "post", fake_post)

    result = llm.classify("Ok boleh renew, tapi tukar alamat")
    assert result == {"intent": "special_case_change", "confidence": 0.91,
                      "reason": "Address change.", "source": "modal/qwen3.5-4b"}
    assert seen["url"] == "https://example--renewal.modal.run/v1/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer test-key"
    body = seen["body"]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["json_schema"]["schema"]["properties"]["intent"]["enum"] == llm.LABELS
    assert body["temperature"] == 0 and body["max_tokens"] <= 200
    assert seen["timeout"] >= 120  # long enough for a cold start


@pytest.mark.parametrize("content", ["not json at all", '{"intent": "maybe", "confidence": 1, "reason": ""}'])
def test_bad_model_output_falls_back_to_keywords(env, monkeypatch, content):
    env(**MODAL)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: fake_reply(content))
    result = llm.classify("Tak nak renew, panel dah buang")
    assert result["source"] == "keyword-fallback"
    assert "modal LLM failed" in result["reason"]


@pytest.mark.parametrize("text, intent", [
    ("我同意续保，谢谢。", "renewal_agreement"),
    ("不需要这份保险了。", "renewal_decline"),
    ("请把地址改成新家的。", "special_case_change"),
    ("今年要付多少？", "special_case_query"),
])
def test_chinese_keywords_can_pass_the_threshold(env, monkeypatch, text, intent):
    monkeypatch.setenv("LLM_DISABLED", "1")
    result = llm.classify(text)
    assert result["intent"] == intent and result["confidence"] == 0.8


def test_endpoint_down_falls_back_to_keywords(env, monkeypatch):
    env(**MODAL, MODAL_LLM_TIMEOUT="5")  # shorter than one retry wait: no real sleeping

    def down(*a, **k):
        raise httpx.ConnectError("no route")
    monkeypatch.setattr(httpx, "post", down)
    assert llm.classify("yes renew")["source"] == "keyword-fallback"


def test_cold_start_503_is_retried_until_ready(env, monkeypatch):
    env(**MODAL)
    answers = [httpx.Response(503, request=httpx.Request("POST", "https://x")),
               httpx.Response(503, request=httpx.Request("POST", "https://x")),
               fake_reply('{"intent": "renewal_agreement", "confidence": 0.9, "reason": "Agrees."}')]
    monkeypatch.setattr(httpx, "post", lambda *a, **k: answers.pop(0))
    waits = []
    result = llm._modal("yes renew", sleep=waits.append)
    assert result["intent"] == "renewal_agreement" and waits == [llm.RETRY_WAIT] * 2


def test_cold_start_gives_up_after_the_timeout(env, monkeypatch):
    env(**MODAL, MODAL_LLM_TIMEOUT="5")  # shorter than one retry wait
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(
        503, request=httpx.Request("POST", "https://x")))
    result = llm.classify("yes renew")
    assert result["source"] == "keyword-fallback" and "not ready in time" in result["reason"]


def test_warm_up_does_nothing_without_modal(env):
    llm.warm_up()  # the conftest blocks httpx.get, so any call would fail the test


def test_simulate_replies_cap_follows_the_provider(env, monkeypatch, fresh):
    env(**MODAL)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: fake_reply(
        json.dumps({"intent": "renewal_agreement", "confidence": 0.9, "reason": "ok"})))
    out = workflow.simulate_replies(500)
    assert out["cap"] == workflow.MODAL_CAP
    assert "Modal" in out["note"]
