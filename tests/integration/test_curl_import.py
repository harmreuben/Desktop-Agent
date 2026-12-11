import pytest

from deskagent.ai.curl_import import parse_curl

FAKE_AQ = "AQ.FAKEkey1234567890abcdefghijklmnopqrstuv"

GEMINI_BASH = f"""curl "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent" \\
  -H 'Content-Type: application/json' \\
  -H 'X-goog-api-key: {FAKE_AQ}' \\
  -X POST \\
  -d '{{
    "contents": [{{"parts": [{{"text": "Explain how AI works in a few words"}}]}}]
  }}'"""


def test_google_ai_studio_example():
    p = parse_curl(GEMINI_BASH)
    assert (p.name, p.provider_type, p.base_url, p.model, p.api_key) == \
        ("Google Gemini", "gemini", None, "gemini-flash-latest", FAKE_AQ)


def test_powershell_and_cmd_continuations():
    ps = GEMINI_BASH.replace("\\\n", "`\n")
    assert parse_curl(ps).api_key == FAKE_AQ
    cmd = (
        'curl "https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent" ^\n'
        '  -H "Content-Type: application/json" ^\n'
        f'  -H "X-goog-api-key: {FAKE_AQ}" ^\n'
        '  -X POST ^\n'
        '  -d "{\\"contents\\":[{\\"parts\\":[{\\"text\\":\\"hi\\"}]}]}"'
    )
    p = parse_curl(cmd)
    assert p.model == "gemini-flash-latest" and p.api_key == FAKE_AQ


def test_gemini_key_in_query_string():
    p = parse_curl(f'curl "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={FAKE_AQ}"')
    assert p.api_key == FAKE_AQ and p.model == "gemini-2.5-flash"


def test_openrouter_example():
    p = parse_curl("""curl https://openrouter.ai/api/v1/chat/completions \\
  -H "Content-Type: application/json" \\
  -H "Authorization: Bearer sk-or-v1-abc123def456ghi789" \\
  -d '{"model": "vendor/model-x", "messages": [{"role": "user", "content": "hi"}]}'""")
    assert (p.name, p.provider_type, p.base_url, p.model, p.api_key) == \
        ("OpenRouter", "openai_compatible", "https://openrouter.ai/api/v1", "vendor/model-x",
         "sk-or-v1-abc123def456ghi789")


def test_openai_and_anthropic_examples():
    o = parse_curl('curl https://api.openai.com/v1/chat/completions -H "Authorization: Bearer sk-proj-abcdef123456" '
                   '-d \'{"model":"gpt-x"}\'')
    assert (o.provider_type, o.base_url, o.model) == ("openai", None, "gpt-x")
    a = parse_curl('curl https://api.anthropic.com/v1/messages -H "x-api-key: sk-ant-api03-abcdef" '
                   '-H "anthropic-version: 2023-06-01" -d \'{"model":"claude-x","max_tokens":10}\'')
    assert (a.provider_type, a.model, a.api_key) == ("anthropic", "claude-x", "sk-ant-api03-abcdef")


def test_ollama_examples():
    cloud = parse_curl('curl https://ollama.com/api/chat -H "Authorization: Bearer 0f3c9b2a7d4e41f8a1" '
                       '-d \'{"model": "gemma4:31b"}\'')
    assert (cloud.name, cloud.base_url, cloud.model) == ("Ollama Cloud", "https://ollama.com/v1", "gemma4:31b")
    local = parse_curl("curl http://localhost:11434/api/chat -d '{\"model\": \"llama3.1\"}'")
    assert (local.name, local.base_url, local.api_key) == ("Ollama (local)", "http://localhost:11434/v1", None)


@pytest.mark.parametrize("placeholder", ["$GEMINI_API_KEY", "${GEMINI_API_KEY}", "$env:GEMINI_API_KEY",
                                         "<YOUR_API_KEY>", "%GEMINI_API_KEY%"])
def test_placeholder_keys_are_not_imported(placeholder):
    p = parse_curl(f'curl "https://generativelanguage.googleapis.com/v1beta/models/m:generateContent" '
                   f'-H "x-goog-api-key: {placeholder}"')
    assert p.api_key is None and p.model == "m"


@pytest.mark.parametrize(("text", "msg"), [("hello", "starts with curl"), ("curl -X POST", "No web address"),
                                           ("curl 'unterminated", "Could not read")])
def test_bad_input(text, msg):
    with pytest.raises(ValueError, match=msg):
        parse_curl(text)
