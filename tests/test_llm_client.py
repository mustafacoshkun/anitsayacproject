import json

import pytest

from anitsayac.extract import llm_client
from anitsayac.extract.llm_client import (
    ExtractionFailedError,
    LocalLLMClient,
    NonLocalEndpointError,
    is_local_endpoint,
)


@pytest.mark.parametrize(
    "url,ok",
    [
        ("http://localhost:8080/v1", True),
        ("http://127.0.0.1:8080/v1", True),
        ("http://192.168.0.15:8000/v1", True),
        ("https://api.openai.com/v1", False),
        ("https://example-cloud.ai/v1", False),
        ("http://8.8.8.8/v1", False),
    ],
)
def test_is_local_endpoint(url, ok):
    assert is_local_endpoint(url) is ok


def test_cloud_endpoint_refused_when_local_only():
    with pytest.raises(NonLocalEndpointError):
        LocalLLMClient("https://api.openai.com/v1", "x")


def test_extract_sends_json_schema_and_returns_output(monkeypatch, cases, smoke_output):
    sent = {}

    def fake_post(self, path, payload):
        sent.update(payload)
        return {"choices": [{"message": {"content": json.dumps(smoke_output)}}], "usage": {"total_tokens": 1}}

    monkeypatch.setattr(LocalLLMClient, "_post", fake_post)
    client = LocalLLMClient("http://localhost:8080/v1", "test-model")
    resp = client.extract(cases["syn-001"]["text"], "extract_v1")
    assert sent["temperature"] == 0
    assert sent["response_format"]["type"] == "json_schema"
    assert "A.K." in sent["messages"][1]["content"]
    assert resp.output == smoke_output and resp.attempts == 1


def test_extract_retries_at_most_twice(monkeypatch):
    calls = []

    def bad_post(self, path, payload):
        calls.append(1)
        return {"choices": [{"message": {"content": "not json"}}]}

    monkeypatch.setattr(LocalLLMClient, "_post", bad_post)
    with pytest.raises(ExtractionFailedError):
        LocalLLMClient("http://localhost:8080/v1", "m").extract("metin", "extract_v1")
    assert len(calls) == 1 + llm_client.MAX_RETRIES


def test_extra_data_after_json_is_ignored(monkeypatch):
    from anitsayac.extract.llm_client import LocalLLMClient

    client = LocalLLMClient("http://127.0.0.1:8080/v1", "m")
    resp = {"choices": [{"message": {"content": '{"a": 1}\n{"b": 2}'}}]}
    monkeypatch.setattr(client, "_post", lambda path, payload: resp)
    monkeypatch.setattr("anitsayac.extract.llm_client.load_system_prompt", lambda v: "")
    assert client.extract("metin", "extract_v3").output == {"a": 1}
