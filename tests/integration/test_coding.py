"""Coding engine end to end: templates, Git checkpoints, tests, dev servers and an agent fixing a bug."""

import json
import shutil
import socket

import pytest

from deskagent.coding import git, templates
from deskagent.coding.servers import DevServers, http_check
from deskagent.coding.testing import run_tests
from deskagent.core.errors import PermissionDenied
from deskagent.core.task_state import TaskStatus
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401  (fixture)
from tests.integration.test_tools_and_planner import ScriptedLLM

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="Git is not installed")
needs_node = pytest.mark.skipif(shutil.which("node") is None or shutil.which("npm") is None,
                                reason="Node.js is not installed")


def plan(*steps, more=False):
    return json.dumps({"goal": "g", "continue_after": more, "steps": [
        {"description": d, "tool": t, "arguments": a, "verification": "checked"} for d, t, a in steps]})


@pytest.mark.parametrize("kind", ["python", "fastapi"])
def test_python_templates_start_green(tmp_path, kind):
    project, files = templates.create(tmp_path, f"demo-{kind}", kind)
    assert ".gitignore" in files
    report = run_tests(project)
    assert report.all_passed and report.passed >= 1, report.command.output


@needs_node
def test_node_template_starts_green(tmp_path):
    project, _ = templates.create(tmp_path, "demo-node", "node")
    report = run_tests(project)
    assert report.all_passed, report.command.output


def test_template_names_and_existing_folders(tmp_path):
    with pytest.raises(PermissionDenied):
        templates.create(tmp_path, "../evil", "python")
    templates.create(tmp_path, "once", "static")
    with pytest.raises(PermissionDenied, match="not empty"):
        templates.create(tmp_path, "once", "static")


def test_failing_tests_are_counted(tmp_path):
    project, _ = templates.create(tmp_path, "red", "python")
    (project / "tests" / "test_bad.py").write_text("def test_bad():\n    assert 1 == 2\n", encoding="utf-8")
    report = run_tests(project)
    assert report.ran and report.passed == 1 and report.failed == 1 and not report.all_passed
    assert "1 failed" in report.headline()


@needs_git
def test_checkpoint_skips_secrets_and_venv(tmp_path):
    project, _ = templates.create(tmp_path, "g", "empty")
    (project / ".gitignore").unlink()
    (project / ".env").write_text("KEY=secret\n")
    (project / ".venv").mkdir()
    (project / ".venv" / "x").write_text("x")
    (project / "app.py").write_text("print(1)\n")
    commit = git.checkpoint(project, "first")
    assert commit and git.commit_exists(project, commit)
    tracked = git.git(project, "ls-files").splitlines()
    assert "app.py" in tracked and ".env" not in tracked and not any(t.startswith(".venv") for t in tracked)
    assert git.checkpoint(project, "nothing new") is None
    message = git.git(project, "log", "-1", "--pretty=%B")
    assert message.startswith("DeskAgent: first") and "Co-Authored" not in message and "Claude" not in message


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_dev_server_start_check_stop(tmp_path):
    project, _ = templates.create(tmp_path, "site", "static")
    servers = DevServers(tmp_path / "logs")
    port = _free_port()
    server = servers.start("site", project, ["python", "-m", "http.server", str(port), "--bind", "127.0.0.1"])
    try:
        ok, answer = http_check(f"http://127.0.0.1:{port}/", expect_text="<h1>site</h1>", wait_seconds=20)
        assert ok, answer
    finally:
        servers.stop_all()
    assert not server.running


def test_http_check_is_local_only():
    with pytest.raises(PermissionDenied):
        http_check("https://example.com/")
    with pytest.raises(PermissionDenied):
        http_check("http://192.168.1.1/")


@needs_git
def test_agent_fixes_a_bug_end_to_end(ctx, home):  # noqa: F811
    """Round 1 builds a project with a bug and sees the failing test; round 2 fixes it, proves it, commits."""
    buggy = "def add(a, b):\n    return a - b\n"
    test = "from calc.ops import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    llm = ScriptedLLM(
        plan(("Create the project", "code.create_project", {"name": "calc", "template": "python"}),
             ("Write add()", "code.write_file", {"project": "calc", "path": "calc/ops.py", "content": buggy}),
             ("Write its test", "code.write_file", {"project": "calc", "path": "tests/test_ops.py",
                                                    "content": test}),
             ("Run the tests", "code.run_tests", {"project": "calc"}), more=True),
        plan(("Read the code", "code.read_file", {"project": "calc", "path": "calc/ops.py"}), more=True),
        plan(("Fix the subtraction", "code.edit_file", {"project": "calc", "path": "calc/ops.py",
                                                        "old_text": "return a - b", "new_text": "return a + b"}),
             ("Prove every test passes", "code.run_tests", {"project": "calc", "require_pass": True}),
             ("Checkpoint", "code.checkpoint", {"project": "calc", "message": "Add add() with a passing test"})),
        "Created calc, fixed add() and all 2 tests pass. Checkpoint saved.")
    task = ctx.tasks.create_task("Make a calc project with add() and a test, and make it pass", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    assert done.status == TaskStatus.COMPLETED, done.error_message

    round_two = llm.calls[1][1].content
    assert "1 failed" in round_two and "assert -1 == 5" in round_two  # the agent saw the real failure
    project = ctx.settings.resolved_workspace_dir / "projects" / "calc"
    assert (project / "calc" / "ops.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert run_tests(project).all_passed
    head = git.git(project, "rev-parse", "HEAD")
    assert ctx.tasks.latest_verified_checkpoint(task.id)["git_commit"] == head
    assert "Add add() with a passing test" in git.log(project)
    backups = list((ctx.settings.resolved_workspace_dir / ".backups" / "code" / "calc").iterdir())
    assert any(b.name.endswith("calc__ops.py") for b in backups)
    recorded = {r["path"] for r in ctx.tasks.files(task.id)}
    assert str((project / "calc" / "ops.py").resolve()) in recorded or any("ops.py" in r for r in recorded)


def test_require_pass_fails_the_step_on_red_tests(ctx, home):  # noqa: F811
    llm = ScriptedLLM(
        plan(("Create", "code.create_project", {"name": "red", "template": "python"}),
             ("Break a test", "code.write_file", {"project": "red", "path": "tests/test_x.py",
                                                  "content": "def test_x():\n    assert False\n"}),
             ("Verify", "code.run_tests", {"project": "red", "require_pass": True})))
    task = ctx.tasks.create_task("make red", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    # 3.0: the project was made, so the task finishes, but the red tests are reported as not solved
    assert done.status == TaskStatus.COMPLETED and "not solved" in done.result_summary
    assert "Not solved:" in done.result_summary and "1 failed" in done.result_summary


def test_review_mode_cannot_edit_code(ctx, home):  # noqa: F811
    engine = make_engine(ctx, home, ScriptedLLM())
    names = engine.registry.read_only().names()
    assert "code.read_file" in names and "code.git_diff" in names
    assert not {"code.edit_file", "code.write_file", "code.run", "code.checkpoint"} & set(names)


def test_report_lists_the_tests_that_ran(tmp_path):
    project, _ = templates.create(tmp_path, "names", "python")
    report = run_tests(project)
    assert report.tests == ("PASSED tests/test_main.py::test_greet",)
    assert "Tests that ran:" in report.headline() and "test_greet" in report.headline()


def test_calc_run_mistakes_are_caught(ctx, home):  # noqa: F811
    """The real Phase 7 run: a test written outside tests/ and a starter file replaced unread."""
    llm = ScriptedLLM(
        plan(("Create", "code.create_project", {"name": "calc", "template": "python"}),
             ("Test in the wrong folder", "code.write_file", {"project": "calc", "path": "calc/test_main.py",
                                                              "content": "def test_add():\n    assert 1\n"}),
             more=True),
        plan(("Replace main.py unread", "code.write_file", {"project": "calc", "path": "calc/main.py",
                                                            "content": "x = 1\n", "overwrite": True})))
    task = ctx.tasks.create_task("calc", "desktop")
    done = make_engine(ctx, home, llm).run_task(task.id)
    round_two = llm.calls[1][1].content
    assert "will NOT run" in round_two and "tests/" in round_two
    assert done.status == TaskStatus.COMPLETED and "has not been read" in done.result_summary
    assert "Not solved:" in done.result_summary
    project = ctx.settings.resolved_workspace_dir / "projects" / "calc"
    assert "def greet" in (project / "calc" / "main.py").read_text()  # untouched


def test_overwrite_allowed_after_reading(ctx, home):  # noqa: F811
    llm = ScriptedLLM(
        plan(("Create", "code.create_project", {"name": "calc", "template": "python"}),
             ("Read", "code.read_file", {"project": "calc", "path": "calc/main.py"}),
             ("Replace", "code.write_file", {"project": "calc", "path": "calc/main.py", "overwrite": True,
                                             "content": "def greet(name):\n    return f'Hello, {name}!'\n"})),
        "Done.")
    task = ctx.tasks.create_task("calc", "desktop")
    assert make_engine(ctx, home, llm).run_task(task.id).status == TaskStatus.COMPLETED


# ───────────── 1.8.6: pytest is not installed on the PC (task #64) ─────────────

def _without_pytest(project):
    """A project folder where `python -m pytest` says what a PC without pytest says."""
    (project / "pytest.py").write_text("import sys\nsys.stderr.write('python.exe: No module named pytest\\n')\n"
                                        "sys.exit(1)\n", encoding="utf-8")


def test_tests_run_with_unittest_when_pytest_is_missing(tmp_path):
    project, _ = templates.create(tmp_path, "nopytest", "empty")
    _without_pytest(project)
    (project / "tests").mkdir(exist_ok=True)
    (project / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (project / "tests" / "test_calc.py").write_text(
        "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n\n"
        "    def test_add_zero(self):\n        self.assertEqual(add(0, 0), 0)\n", encoding="utf-8")
    report = run_tests(project)
    assert report.framework == "unittest" and report.ran and report.passed == 2 and report.all_passed
    assert any("test_add" in t and t.startswith("PASSED") for t in report.tests)


def test_unittest_failures_are_counted_and_a_single_file_can_be_run(tmp_path):
    project, _ = templates.create(tmp_path, "nopytest2", "empty")
    _without_pytest(project)
    (project / "tests").mkdir(exist_ok=True)
    (project / "tests" / "test_bad.py").write_text(
        "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n\n"
        "    def test_bad(self):\n        self.assertEqual(1, 2)\n", encoding="utf-8")
    report = run_tests(project)
    assert report.passed == 1 and report.failed == 1 and not report.all_passed
    one = run_tests(project, path="tests/test_bad.py")
    assert one.framework == "unittest" and one.failed == 1


def test_pytest_style_tests_without_pytest_say_what_to_do(tmp_path):
    project, _ = templates.create(tmp_path, "nopytest3", "empty")
    _without_pytest(project)
    (project / "tests").mkdir(exist_ok=True)
    (project / "tests" / "test_x.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    report = run_tests(project)
    assert report.passed == 0 and not report.all_passed
    assert "pytest is not installed" in report.headline() and "unittest" in report.headline()
