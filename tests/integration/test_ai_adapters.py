"""Adapters are tested against fake HTTP servers (httpx.MockTransport):
request shape, reply parsing, and error mapping."""

import json

import httpx
import pytest

from deskagent.ai.adapters import AnthropicClient, GeminiClient, OpenAICompatibleClient
from deskagent.ai.base import ChatMessage, complete_with_retry
from deskagent.ai.factory import client_for, default_client, test_connection
from deskagent.core.cancellation import CancellationToken
from deskagent.core.errors import EnvironmentProblem, OperationCancelled, PermissionDenied, TransientError
from deskagent.database.providers_repository import Provider, ProviderRepository

MSGS = [ChatMessage("system", "be brief"), ChatMessage("user", "hi")]


def transport(handler):
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(wrapped), seen


def openai_reply(text="hello", model="m"):
    return httpx.Response(200, json={"model": model, "choices": [{"message": {"content": text}}],
                                     "usage": {"prompt_tokens": 5, "completion_tokens": 2}})


def test_openai_compatible_request_and_reply_openrouter():
    t, seen = transport(lambda r: openai_reply("hi there", "vendor/model"))
    client = OpenAICompatibleClient("OpenRouter", "vendor/model", "sk-or-key-123456",
                                    "https://openrouter.ai/api/v1/", t)
    reply = client.complete(MSGS)
    req = seen[0]
    assert str(req.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert req.headers["Authorization"] == "Bearer sk-or-key-123456"
    assert req.headers["X-Title"] == "DeskAgent"
    body = json.loads(req.content)
    assert body["model"] == "vendor/model" and body["messages"][0] == {"role": "system", "content": "be brief"}
    assert reply.text == "hi there" and reply.input_tokens == 5 and reply.output_tokens == 2


def test_ollama_cloud_url_and_no_openrouter_header():
    t, seen = transport(lambda r: openai_reply())
    OpenAICompatibleClient("Ollama Cloud", "gemma4:31b", "k", "https://ollama.com/v1", t).complete(MSGS)
    assert str(seen[0].url) == "https://ollama.com/v1/chat/completions"
    assert "X-Title" not in seen[0].headers


def test_local_server_sends_no_auth_header():
    t, seen = transport(lambda r: openai_reply())
    OpenAICompatibleClient("Ollama", "llama3.1", None, "http://localhost:11434/v1", t).complete(MSGS)
    assert "Authorization" not in seen[0].headers


def test_anthropic_shape():
    t, seen = transport(lambda r: httpx.Response(200, json={
        "model": "claude-x", "content": [{"type": "text", "text": "yo"}],
        "usage": {"input_tokens": 3, "output_tokens": 1}}))
    reply = AnthropicClient("Anthropic", "claude-x", "ak-123", t).complete(MSGS)
    body = json.loads(seen[0].content)
    assert seen[0].headers["x-api-key"] == "ak-123"
    assert seen[0].headers["anthropic-version"] == "2023-06-01"
    assert body["system"] == "be brief" and body["messages"] == [{"role": "user", "content": "hi"}]
    assert reply.text == "yo"


def test_gemini_shape():
    t, seen = transport(lambda r: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": "g"}]}}],
        "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 1}}))
    reply = GeminiClient("Gemini", "gemini-x", "gk", t).complete(MSGS)
    assert seen[0].url.path.endswith("/models/gemini-x:generateContent")
    body = json.loads(seen[0].content)
    assert body["systemInstruction"]["parts"][0]["text"] == "be brief"
    assert body["contents"] == [{"role": "user", "parts": [{"text": "hi"}]}]
    assert reply.text == "g" and reply.input_tokens == 4


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, PermissionDenied), (403, PermissionDenied), (402, EnvironmentProblem),
     (404, EnvironmentProblem), (400, EnvironmentProblem), (429, TransientError), (503, TransientError)],
)
def test_http_errors_are_classified(status, error):
    t, _ = transport(lambda r: httpx.Response(status, json={"error": {"message": "nope"}}))
    with pytest.raises(error, match="nope"):
        OpenAICompatibleClient("X", "m", "k", "https://x.example/v1", t).complete(MSGS)


def test_network_failure_is_transient():
    def boom(request):
        raise httpx.ConnectError("no route")

    with pytest.raises(TransientError, match="Could not reach"):
        OpenAICompatibleClient("X", "m", "k", "https://x.example/v1", httpx.MockTransport(boom)).complete(MSGS)


def test_missing_model_is_explained():
    with pytest.raises(EnvironmentProblem, match="No model chosen"):
        OpenAICompatibleClient("X", "", "k", "https://x.example/v1")


def test_retry_recovers_from_transient_errors():
    calls = []

    def flaky(request):
        calls.append(1)
        return httpx.Response(503, json={}) if len(calls) < 3 else openai_reply("finally")

    client = OpenAICompatibleClient("X", "m", "k", "https://x.example/v1", httpx.MockTransport(flaky))
    assert complete_with_retry(client, MSGS, backoff=(0.0,)).text == "finally"
    assert len(calls) == 3


def test_retry_does_not_repeat_permanent_errors():
    calls = []

    def denied(request):
        calls.append(1)
        return httpx.Response(401, json={})

    client = OpenAICompatibleClient("X", "m", "k", "https://x.example/v1", httpx.MockTransport(denied))
    with pytest.raises(PermissionDenied):
        complete_with_retry(client, MSGS, backoff=(0.0,))
    assert len(calls) == 1


def test_retry_stops_when_cancelled():
    token = CancellationToken()
    token.cancel("stop")
    with pytest.raises(OperationCancelled):
        complete_with_retry(object(), MSGS, token=token)  # type: ignore[arg-type]


def test_factory_requires_key_for_remote_and_builds_clients():
    remote = Provider(1, "OpenRouter", "openai_compatible", "https://openrouter.ai/api/v1", "m",
                      "provider.1.api_key", True, True, 100)
    with pytest.raises(EnvironmentProblem, match="No API key"):
        client_for(remote, None)
    assert isinstance(client_for(remote, "k"), OpenAICompatibleClient)
    local = Provider(2, "Ollama", "openai_compatible", "http://localhost:11434/v1", "llama", "s", True, False, 1)
    assert isinstance(client_for(local, None), OpenAICompatibleClient)


def test_default_client_uses_saved_provider_and_key(ctx):
    with pytest.raises(EnvironmentProblem, match="No AI provider"):
        default_client(ctx)
    repo = ProviderRepository(ctx.db)
    pid = repo.save(name="Ollama Cloud", provider_type="openai_compatible",
                    base_url="https://ollama.com/v1", default_model="gemma4:31b")
    ctx.secrets.set(repo.get(pid).secret_name, "ollama-key-123")
    t, seen = transport(lambda r: openai_reply("OK", "gemma4:31b"))
    result = test_connection(default_client(ctx, t))
    assert result.ok and "Ollama Cloud" in result.message and "OK" in result.message
    assert seen[0].headers["Authorization"] == "Bearer ollama-key-123"


def test_connection_failure_is_reported_not_raised():
    t, _ = transport(lambda r: httpx.Response(401, json={"error": {"message": "bad key"}}))
    result = test_connection(OpenAICompatibleClient("X", "m", "k", "https://x.example/v1", t))
    assert not result.ok and "bad key" in result.message and "permission" in result.message


CURL = ('curl "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent" '
        "\\\n  -H 'X-goog-api-key: AIzaSyFAKE' -X POST")


@pytest.mark.parametrize("bad", [CURL, "AIza key with spaces", "key\nline", "https://example.com/key", "short"])
def test_pasted_commands_are_not_accepted_as_keys(bad):
    from deskagent.database.providers_repository import validate_api_key

    with pytest.raises(ValueError):
        validate_api_key(bad)


def test_good_keys_pass_validation():
    from deskagent.database.providers_repository import validate_api_key

    assert validate_api_key('  "AIzaSyA1234567890abcdefghij"  ') == "AIzaSyA1234567890abcdefghij"
    assert validate_api_key("sk-or-v1-abc123def456") == "sk-or-v1-abc123def456"


def test_already_saved_bad_key_gives_clear_error_not_network_error():
    with pytest.raises(EnvironmentProblem, match="whole command pasted"):
        GeminiClient("Gemini", "gemini-flash-latest", CURL)


# ───────────── backup model and replacement hints ─────────────

RETIRED = ("Gemini: model or address not found (404): This model models/gemini-2.5-flash-lite is no longer "
           "available to new users. Please update your code to use models/gemini-3.5-flash-lite for the "
           "latest features and improvements.")


def test_replacement_model_is_read_from_error():
    from deskagent.ai.factory import suggested_replacement

    assert suggested_replacement(RETIRED) == "gemini-3.5-flash-lite"
    assert suggested_replacement("model not found") is None


def test_connection_failure_carries_suggestion():
    t, _ = transport(lambda r: httpx.Response(404, json={"error": {"message": RETIRED.split("(404): ")[1]}}))
    result = test_connection(GeminiClient("Gemini", "gemini-2.5-flash-lite", "AIzaKEY123", t))
    assert not result.ok and result.suggested_model == "gemini-3.5-flash-lite"


def _gemini_provider(fallback):
    return Provider(1, "Gemini", "gemini", None, "main-model", "provider.1.api_key", True, True, 100, fallback)


def test_backup_model_answers_when_main_is_busy():
    def handler(request):
        if "main-model" in request.url.path:
            return httpx.Response(503, json={"error": {"message": "high demand"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

    client = client_for(_gemini_provider("backup-model"), "AIzaKEY123", httpx.MockTransport(handler))
    reply = client.complete(MSGS)
    assert reply.text == "OK" and reply.model == "backup-model"
    result = test_connection(client)
    assert result.ok and "backup model" in result.message


def test_backup_not_used_for_key_problems():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(403, json={"error": {"message": "bad key"}})

    client = client_for(_gemini_provider("backup-model"), "AIzaKEY123", httpx.MockTransport(handler))
    with pytest.raises(PermissionDenied):
        client.complete(MSGS)
    assert len(calls) == 1  # a rejected key is not retried on another model


def test_no_backup_gives_plain_client():
    assert isinstance(client_for(_gemini_provider(None), "AIzaKEY123"), GeminiClient)


def test_backup_saved_and_same_as_main_ignored(db):
    repo = ProviderRepository(db)
    pid = repo.save(name="G", provider_type="gemini", base_url=None, default_model="a", fallback_model=" b ")
    assert repo.get(pid).fallback_model == "b"
    repo.save(provider_id=pid, name="G", provider_type="gemini", base_url=None, default_model="a",
              fallback_model="a")
    assert repo.get(pid).fallback_model is None


def test_chain_of_services_and_usage_meter(ctx):
    import httpx

    from deskagent.ai.base import ChatMessage
    from deskagent.ai.factory import default_client, usage_lines, usage_today
    from deskagent.database.providers_repository import ProviderRepository

    repo = ProviderRepository(ctx.db)
    ids = []
    for name, kind, url, default in (("Gemini", "gemini", "", True),
                                     ("Groq", "openai_compatible", "https://api.groq.com/openai/v1", False),
                                     ("OpenRouter", "openai_compatible", "https://openrouter.ai/api/v1", False)):
        pid = repo.save(provider_id=None, name=name, provider_type=kind, base_url=url, default_model="m",
                        is_enabled=True, is_default=default)
        ctx.secrets.set(repo.get(pid).secret_name, f"key-{name}-1234567890")
        ids.append(pid)
    ctx.preferences.set("ai.backup_chain", [ids[1], ids[2]], "test")

    def answer(request):
        if "generativelanguage" in str(request.url) or "groq" in str(request.url):
            return httpx.Response(429, json={"error": {"message": "quota"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK from OpenRouter"}}],
                                         "model": "m", "usage": {"prompt_tokens": 7, "completion_tokens": 3}})

    llm = default_client(ctx, transport=httpx.MockTransport(answer))
    assert llm.complete([ChatMessage("user", "hi")], max_tokens=5, timeout=5).text == "OK from OpenRouter"
    today = usage_today(ctx)
    assert today["Gemini"]["busy"] >= 1 and today["Groq"]["busy"] >= 1
    assert today["OpenRouter"]["requests"] == 1 and today["OpenRouter"]["tokens"] == 10
    assert any("hit its limit" in line for line in usage_lines(ctx))


def test_quick_model_writes_the_summary(ctx, tmp_path):
    from deskagent.orchestration.engine import AgentEngine
    from tests.integration.test_engine_and_api import ScriptedLLM, plan

    main = ScriptedLLM(plan(("Look", "system.info", {})))
    quick = ScriptedLLM("Short summary from the quick model.")
    engine = AgentEngine(ctx, lambda: main, home=tmp_path)
    engine.quick_factory = lambda: quick
    done = engine.run_task(ctx.tasks.create_task("hello", "desktop").id)
    assert done.result_summary.startswith("Short summary from the quick model")


def test_missing_key_is_said_plainly_and_the_chain_moves_on(ctx):
    import httpx

    from deskagent.ai.base import ChatMessage
    from deskagent.ai.factory import default_client
    from deskagent.core.errors import EnvironmentProblem, TransientError
    from deskagent.database.providers_repository import ProviderRepository

    repo = ProviderRepository(ctx.db)
    main = repo.save(provider_id=None, name="Gemini", provider_type="gemini", base_url="", default_model="g",
                     is_enabled=True, is_default=True)          # no key saved
    calls = []
    transport = httpx.MockTransport(lambda r: (calls.append(r), httpx.Response(503, json={}))[1])
    with pytest.raises(EnvironmentProblem, match="No API key saved for Gemini"):
        default_client(ctx, transport=transport).complete([ChatMessage("user", "hi")], max_tokens=5, timeout=5)
    assert not calls  # nothing was sent without a key

    ctx.secrets.set(repo.get(main).secret_name, "k-main-1234567890")
    with pytest.raises(TransientError, match="add a backup AI service"):
        default_client(ctx, transport=transport).complete([ChatMessage("user", "hi")], max_tokens=5, timeout=5)

    spare = repo.save(provider_id=None, name="Groq", provider_type="openai_compatible",
                      base_url="https://api.groq.com/openai/v1", default_model="l", is_enabled=True, is_default=False)
    ctx.secrets.set(repo.get(spare).secret_name, "k-spare-1234567890")
    ctx.preferences.set("ai.backup_chain", [spare], "test")
    ctx.secrets.delete(repo.get(main).secret_name)             # the main key is gone again: Groq answers
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]}))
    assert default_client(ctx, transport=ok).complete([ChatMessage("user", "x")], max_tokens=5,
                                                      timeout=5).text == "hi"


def test_rejected_key_moves_to_the_next_service(ctx):
    import httpx

    from deskagent.ai.base import ChatMessage
    from deskagent.ai.factory import default_client
    from deskagent.database.providers_repository import ProviderRepository

    repo = ProviderRepository(ctx.db)
    main = repo.save(provider_id=None, name="Gemini", provider_type="gemini", base_url="", default_model="g",
                     is_enabled=True, is_default=True)
    spare = repo.save(provider_id=None, name="Groq", provider_type="openai_compatible",
                      base_url="https://api.groq.com/openai/v1", default_model="l", is_enabled=True, is_default=False)
    for pid in (main, spare):
        ctx.secrets.set(repo.get(pid).secret_name, f"k-{pid}-1234567890")
    ctx.preferences.set("ai.backup_chain", [spare], "test")

    def answer(request):
        if "generativelanguage" in str(request.url):
            return httpx.Response(401, json={"error": {"message": "Missing Authentication header"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "from Groq"}}]})

    reply = default_client(ctx, transport=httpx.MockTransport(answer)).complete(
        [ChatMessage("user", "hi")], max_tokens=5, timeout=5)
    assert reply.text == "from Groq"
