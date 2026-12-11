import httpx
import pytest

from deskagent.ai.discovery import detect_provider, list_models, suggest_model
from deskagent.core.errors import EnvironmentProblem, PermissionDenied


@pytest.mark.parametrize(("key", "preset"), [
    ("sk-or-v1-abc123", "OpenRouter"),
    ("sk-ant-api03-abc", "Anthropic Claude"),
    ("AIzaSyA1234567890", "Google Gemini"),
    ("sk-proj-abc123", "OpenAI"),
    ("0f3c9b2a7d.e41f", None),   # e.g. Ollama Cloud: no recognisable prefix
])
def test_detect_provider(key, preset):
    assert detect_provider(key) == preset


def test_suggest_prefers_fast_stable_chat_models():
    gemini = ["gemini-2.5-pro", "gemini-flash-latest", "gemini-2.5-flash", "gemini-2.5-flash-preview-x",
              "text-embedding-004", "gemini-2.5-flash-image"]
    assert suggest_model(gemini) == "gemini-flash-latest"
    assert suggest_model(["gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-preview-x"]) == "gemini-2.5-flash"
    assert suggest_model(["gpt-x", "gpt-x-mini", "whisper-1"]) == "gpt-x-mini"
    assert suggest_model(["gemma4:31b", "qwen3.5:122b"]) == "gemma4:31b"
    assert suggest_model(["text-embedding-3"]) is None


def mock(routes):
    seen = []

    def handler(request):
        seen.append(request)
        key = (request.url.host, request.url.path)
        status, body = routes.get(key, (404, {"error": "not here"}))
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler), seen


def test_gemini_models_filtered_to_generate_content():
    t, seen = mock({("generativelanguage.googleapis.com", "/v1beta/models"): (200, {"models": [
        {"name": "models/gemini-flash-latest", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent", "countTokens"]},
    ]})})
    models = list_models("gemini", None, "AIzaKEY", "Gemini", t)
    assert models == ["gemini-flash-latest", "gemini-2.5-pro"]  # newest first
    assert seen[0].headers["x-goog-api-key"] == "AIzaKEY"


def test_openrouter_models():
    t, seen = mock({("openrouter.ai", "/api/v1/models"): (200, {"data": [{"id": "a/b"}, {"id": "c/d-mini"}]})})
    assert list_models("openai_compatible", "https://openrouter.ai/api/v1", "sk-or-1", "OpenRouter", t) == \
        ["a/b", "c/d-mini"]
    assert seen[0].headers["Authorization"] == "Bearer sk-or-1"


def test_ollama_cloud_falls_back_to_native_list():
    t, seen = mock({("ollama.com", "/api/tags"): (200, {"models": [{"name": "gemma4:31b"}, {"name": "qwen3.5:122b"}]})})
    assert list_models("openai_compatible", "https://ollama.com/v1", "olk", "Ollama Cloud", t) == \
        ["gemma4:31b", "qwen3.5:122b"]
    assert [r.url.path for r in seen] == ["/v1/models", "/api/tags"]


def test_anthropic_models():
    t, seen = mock({("api.anthropic.com", "/v1/models"): (200, {"data": [{"id": "claude-x-haiku"}]})})
    assert list_models("anthropic", None, "sk-ant-1", "Anthropic", t) == ["claude-x-haiku"]
    assert seen[0].headers["anthropic-version"] == "2023-06-01"


def test_rejected_key_and_empty_list():
    t, _ = mock({("generativelanguage.googleapis.com", "/v1beta/models"): (400, {"error": {"message": "API key not valid"}})})
    with pytest.raises(EnvironmentProblem, match="API key not valid"):
        list_models("gemini", None, "AIzaBAD", "Gemini", t)
    t, _ = mock({("api.openai.com", "/v1/models"): (401, {"error": {"message": "bad"}})})
    with pytest.raises(PermissionDenied):
        list_models("openai", None, "sk-1", "OpenAI", t)
    t, _ = mock({("api.openai.com", "/v1/models"): (200, {"data": [{"id": "whisper-1"}]})})
    with pytest.raises(EnvironmentProblem, match="no chat models"):
        list_models("openai", None, "sk-1", "OpenAI", t)


def test_other_hosts_do_not_get_ollama_fallback():
    t, seen = mock({})
    with pytest.raises(EnvironmentProblem):
        list_models("openai_compatible", "https://other.example/v1", "k", "Other", t)
    assert len(seen) == 1


def test_newest_versions_are_suggested_and_listed_first():
    from deskagent.ai.discovery import newest_first

    models = ["gemini-2.5-flash-lite", "gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-3.5-flash"]
    assert suggest_model(models) == "gemini-3.5-flash"
    assert suggest_model(["gemini-2.5-flash-lite", "gemini-3.5-flash-lite"]) == "gemini-3.5-flash-lite"
    assert newest_first(models)[:2] == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
