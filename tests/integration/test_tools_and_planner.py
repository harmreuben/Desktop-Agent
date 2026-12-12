import json

import pytest

from deskagent.ai.base import LLMResponse
from deskagent.ai.planner import Planner, extract_json
from deskagent.core.errors import PermissionDenied, VerificationFailed
from deskagent.security.file_access import FileAccessPolicy, default_policy, resolve_user_path
from deskagent.tools.base import ToolContext, ToolRegistry
from deskagent.tools.builtin import default_registry


class ScriptedLLM:
    """Returns pre-written replies in order and records what it was sent."""

    provider_name = "Fake"
    model = "fake-1"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, messages, **kwargs):
        self.calls.append(messages)
        text = self.replies.pop(0) if self.replies else '{"goal":"x","steps":[{"description":"d","tool":"agent.reply","arguments":{"text":"ok"}}]}'
        return LLMResponse(text=text, model=self.model, latency_ms=1)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / "Documents").mkdir(parents=True)
    (h / "AppData" / "Local").mkdir(parents=True)
    (h / "Documents" / "sales.csv").write_text("item,amount\nA,10\nB,32\n", encoding="utf-8")
    (h / "Documents" / "report.xlsx").write_bytes(b"PK")
    (h / "AppData" / "Local" / "secret.txt").write_text("cookie", encoding="utf-8")
    return h


@pytest.fixture
def tctx(home, tmp_path):
    ws = home / "Documents" / "DeskAgent"
    return ToolContext(policy=default_policy(home, ws, tmp_path / "data"), workspace=ws, home=home)


def run(tool_name, args, tctx):
    tool = default_registry().get(tool_name)
    parsed = tool.parse_args(args)
    result = tool.run(parsed, tctx)
    return result, tool.verify(parsed, result, tctx)

# ───────────── file access ─────────────


def test_relative_paths_start_at_home(home):
    assert resolve_user_path("Documents", home) == (home / "Documents").resolve()


def test_policy_blocks_escape_and_protected_folders(home, tmp_path):
    policy = default_policy(home, home / "Documents" / "DeskAgent", tmp_path / "data")
    policy.check_read(home / "Documents" / "sales.csv")
    with pytest.raises(PermissionDenied, match="protected"):
        policy.check_read(resolve_user_path("Documents/../AppData/Local/secret.txt", home))
    with pytest.raises(PermissionDenied):
        policy.check_read(tmp_path / "elsewhere.txt")
    with pytest.raises(PermissionDenied):
        policy.check_write(home / "Documents" / "sales.csv")  # outside workspace

# ───────────── tools ─────────────


def test_list_dir(tctx):
    result, ok = run("files.list_dir", {"path": "Documents"}, tctx)
    assert ok and "sales.csv" in result.observation and result.data["total"] == 2


def test_list_dir_missing_folder(tctx):
    result, ok = run("files.list_dir", {"path": "Nope"}, tctx)
    assert not result.ok and not ok


def test_read_text_and_refusals(tctx):
    result, ok = run("files.read_text", {"path": "Documents/sales.csv"}, tctx)
    assert ok and "B,32" in result.observation
    result, ok = run("files.read_text", {"path": "Documents/report.xlsx"}, tctx)
    assert not ok and "not a plain-text file" in result.observation
    with pytest.raises(PermissionDenied):
        run("files.read_text", {"path": "AppData/Local/secret.txt"}, tctx)


def test_write_text_creates_verifies_and_never_overwrites(tctx):
    result, ok = run("files.write_text", {"path": "reports/total.md", "content": "Total: 42"}, tctx)
    assert ok and (tctx.workspace / "reports" / "total.md").read_text(encoding="utf-8") == "Total: 42"
    result, ok = run("files.write_text", {"path": "reports/total.md", "content": "other"}, tctx)
    assert not ok and "already exists" in result.observation
    assert (tctx.workspace / "reports" / "total.md").read_text(encoding="utf-8") == "Total: 42"


def test_write_text_refuses_scripts_and_outside_workspace(tctx, home):
    result, ok = run("files.write_text", {"path": "run.ps1", "content": "x"}, tctx)
    assert not ok and "Only text files" in result.observation
    with pytest.raises(PermissionDenied):
        run("files.write_text", {"path": str(home / "Documents" / "x.txt"), "content": "x"}, tctx)


def test_verify_detects_tampering(tctx):
    tool = default_registry().get("files.write_text")
    args = tool.parse_args({"path": "a.txt", "content": "original"})
    result = tool.run(args, tctx)
    (tctx.workspace / "a.txt").write_text("changed", encoding="utf-8")
    assert not tool.verify(args, result, tctx)


def test_system_info(tctx):
    result, ok = run("system.info", {}, tctx)
    assert ok and "python" in result.data


def test_unknown_arguments_rejected():
    problems = default_registry().validate_call("files.list_dir", {"path": "x", "rm": True})
    assert problems and "rm" in problems[0]


def test_registry_rejects_duplicates_and_bad_risk():
    reg = default_registry()
    with pytest.raises(ValueError):
        reg.register(reg.get("agent.reply"))
    assert {e["name"] for e in reg.catalog()} == {
        "agent.reply", "agent.confirm", "system.info", "files.list_dir", "files.read_text", "files.write_text"}
    assert ToolRegistry().names() == []

# ───────────── planner ─────────────


GOOD = json.dumps({"goal": "list docs", "steps": [
    {"description": "List Documents", "tool": "files.list_dir", "arguments": {"path": "Documents"},
     "verification": "folder listed"}]})


@pytest.mark.parametrize("wrapped", [GOOD, f"Sure! Here is the plan:\n```json\n{GOOD}\n```\nDone.",
                                     f"{GOOD}\n\nLet me know!"])
def test_extract_json_variants(wrapped):
    assert extract_json(wrapped)["goal"] == "list docs"


def test_extract_json_errors():
    with pytest.raises(ValueError, match="no JSON"):
        extract_json("I cannot help")
    with pytest.raises(ValueError, match="malformed"):
        extract_json('{"goal": ')


def _planner(llm, home):
    return Planner(llm, default_registry(), home, home / "Documents" / "DeskAgent")


def test_plan_first_try(home):
    llm = ScriptedLLM(GOOD)
    plan = _planner(llm, home).make_plan("what is in my documents?")
    assert plan.steps[0].tool == "files.list_dir" and len(llm.calls) == 1
    system = llm.calls[0][0].content
    assert "files.write_text" in system and str(home) in system and "untrusted_data" in system


def test_plan_is_repaired(home):
    bad = json.dumps({"goal": "x", "steps": [{"description": "d", "tool": "excel.open", "arguments": {}}]})
    llm = ScriptedLLM(bad, GOOD)
    plan = _planner(llm, home).make_plan("open excel")
    assert plan.goal == "list docs" and len(llm.calls) == 2
    assert "unknown tool 'excel.open'" in llm.calls[1][-1].content


def test_plan_bad_arguments_are_repaired(home):
    bad = json.dumps({"goal": "x", "steps": [{"description": "d", "tool": "files.list_dir", "arguments": {}}]})
    llm = ScriptedLLM(bad, GOOD)
    _planner(llm, home).make_plan("list")
    assert "path" in llm.calls[1][-1].content


def test_planner_gives_up_after_repairs(home):
    llm = ScriptedLLM("nonsense", "still nonsense", "nope", "no")
    with pytest.raises(VerificationFailed, match="could not produce a valid plan"):
        _planner(llm, home).make_plan("x")
    assert len(llm.calls) == 4  # the first reply and three corrections


def test_policy_object_resolves_roots(tmp_path):
    p = FileAccessPolicy(read_roots=[tmp_path / "a" / ".."], write_roots=[])
    assert p.read_roots == [tmp_path.resolve()]


def test_ai_sees_nested_argument_shapes_and_word_sections_are_forgiving():
    import json

    from deskagent.tools.base import Tool
    from deskagent.tools.office import WordCreateArgs, register_office_tools

    registry = register_office_tools(default_registry(), live_excel=False)
    for name in ("word.create", "excel.create", "excel.create_report", "excel.query"):
        text = json.dumps(registry.get(name).catalog_entry())
        assert "$ref" not in text and "$defs" not in text, name
    assert "paragraphs" in json.dumps(registry.get("word.create").catalog_entry())
    args = WordCreateArgs(output="x.docx", title="Cities", sections=[
        {"type": "paragraph", "content": "Kenya's cities."}, {"title": "Biggest", "items": ["Nairobi", "Mombasa"]},
        "A plain paragraph."])
    assert [s.heading for s in args.sections] == [None, "Biggest", None]
    assert args.sections[1].bullets == ["Nairobi", "Mombasa"] and args.sections[2].paragraphs == ["A plain paragraph."]
    assert issubclass(type(registry.get("word.create")), Tool)
