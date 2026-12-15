"""5.0.2: the causes found in task #82 (Nyumba Rentals, 10 hours asked, stopped after 2½ hours with 15 problems)."""

import json

from deskagent.core.task_state import TaskStatus
from deskagent.orchestration.issues import ProblemList, is_test_run, proves_tests_pass, target_of
from tests.integration.test_engine_and_api import home, make_engine  # noqa: F401
from tests.integration.test_screen_mode import plan
from tests.integration.test_tools_and_planner import ScriptedLLM


def done_plan(text="All done."):
    return json.dumps({"goal": "g", "continue_after": False,
                       "steps": [{"description": "Say", "tool": "agent.reply", "arguments": {"text": text}}]})


# ───────────── a timed job may not stop hours early ─────────────
def work_then_done(n: int, text="Done."):
    """A round that does real work (writes a new note) and then says the job is done."""
    return json.dumps({"goal": "g", "continue_after": False, "steps": [
        {"description": "Write a note", "tool": "files.write_text", "arguments": {"path": f"note{n}.md", "content": "x"}},
        {"description": "Say", "tool": "agent.reply", "arguments": {"text": text}}]})


def test_a_timed_job_that_says_done_early_is_sent_back_to_check(ctx, home):  # noqa: F811
    llm = ScriptedLLM(*[work_then_done(n) for n in range(4)], "Summary.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("Work for 1 hour on the sales", "desktop").id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    sent_back = [log for log in ctx.tasks.logs(done.id) if log["event"] == "task.not_done_yet"]
    assert len(sent_back) == 3                       # an hour left: three times (one per half hour, at least 3)
    assert "NOT FINISHED" in llm.calls[1][1].content and "CHECK each one" in llm.calls[1][1].content
    assert "you may finish now" in llm.calls[3][1].content
    assert done.result_summary.startswith("⏱ Ended early:")                     # said plainly at the top


def test_a_long_job_is_sent_back_more_often_with_its_own_stages(ctx, home):  # noqa: F811
    request = ("Work for 6 hours on the shop.\nSTAGES\n1. Setup (20 min): folders.\n2. Database (40 min): tables."
               "\n3. Reports (30 min): CSV.\nEXTRAS: a chart.")
    llm = ScriptedLLM(*[work_then_done(n) for n in range(9)], "Summary.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task(request, "desktop").id)
    sent_back = [log for log in ctx.tasks.logs(done.id) if log["event"] == "task.not_done_yet"]
    assert len(sent_back) == 8                       # six hours left: up to 8 times, not 3
    assert "1. Setup; 2. Database; 3. Reports; EXTRAS" in llm.calls[1][1].content


def test_an_ai_that_does_nothing_more_when_sent_back_is_let_go_and_reported(ctx, home):  # noqa: F811
    llm = ScriptedLLM(*[done_plan()] * 6, "Summary.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("Work for 5 hours on it", "desktop").id)
    sent_back = [log for log in ctx.tasks.logs(done.id) if log["event"] == "task.not_done_yet"]
    assert len(sent_back) == 2 and done.result_summary.startswith("⏱ Ended early")


def test_an_untimed_job_finishes_when_the_ai_says_so(ctx, home):  # noqa: F811
    llm = ScriptedLLM(done_plan(), "Summary.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("Say hello", "desktop").id)
    assert done.status == TaskStatus.COMPLETED
    assert not any(log["event"] == "task.not_done_yet" for log in ctx.tasks.logs(done.id))


# ───────────── test runs are one problem, and only a real pass fixes them ─────────────
def test_every_spelling_of_a_test_run_is_the_same_thing():
    runs = [("code.run", {"project": "nyumba-rentals", "command": ["python", "-m", "unittest", "discover", "-s",
                                                                   "tests"]}),
            ("code.run", {"project": "nyumba-rentals", "command": ["py", "-m", "unittest", "discover", "-t", "."]}),
            ("code.run_tests", {"project": "C:\\Users\\kariu\\Documents\\DeskAgent\\nyumba-rentals"}),
            ("code.run_tests", {"project": "DeskAgent\\nyumba-rentals", "path": "tests/test_money.py"})]
    assert all(is_test_run(tool, args) for tool, args in runs)
    assert {target_of(args, tool) for tool, args in runs} == {"tests=nyumba-rentals"}


def test_other_commands_are_told_apart_by_the_command_not_the_project():
    a = target_of({"project": "shop", "command": ["python", "-m", "shop", "report"]}, "code.run")
    b = target_of({"project": "shop", "command": ["python", "-m", "pip", "install", "x"]}, "code.run")
    assert a != b and a.startswith("command=")


def test_failing_test_runs_merge_and_a_partial_or_allowed_run_fixes_nothing():
    problems = ProblemList()
    discover = {"project": "nyumba-rentals", "command": ["python", "-m", "unittest", "discover", "-s", "tests"]}
    problems.add("Run tests", "code.run", discover, "ImportError: Failed to import test module: test_cli")
    problems.add("Run tests (py)", "code.run", {**discover, "command": ["py", "-m", "unittest", "discover"]},
                 "FAILED (errors=1)")
    problems.add("Run tests", "code.run_tests", {"project": "nyumba-rentals"}, "1 failed")
    assert len(problems.items) == 1 and problems.items[0].attempts == 3
    one_file = {"project": "nyumba-rentals", "command": ["python", "-m", "unittest", "tests/test_cli.py"],
                "allow_failure": True}
    assert not proves_tests_pass("code.run", one_file)
    assert problems.succeeded("code.run", one_file, "Run one test file") == []
    assert problems.succeeded("code.run_tests", {"project": "nyumba-rentals", "require_pass": False}, "x") == []
    fixed = problems.succeeded("code.run_tests", {"project": "nyumba-rentals"}, "Run all the tests")
    assert [p.number for p in fixed] == [1]


def test_the_same_failing_tests_are_not_run_again_until_a_file_changes():
    from types import SimpleNamespace as S

    from deskagent.orchestration.engine import AgentEngine

    failed = {"tests=nyumba-rentals"}
    rerun = S(tool="code.run", arguments={"project": "nyumba-rentals", "command": ["py", "-m", "unittest"]})
    message = AgentEngine._same_failing_rerun(rerun, failed)
    assert message.startswith("NOT RUN") and "__main__.py" in message
    AgentEngine._note_change(S(tool="code.read_file", arguments={"project": "nyumba-rentals"}), failed)
    assert AgentEngine._same_failing_rerun(rerun, failed)          # reading changes nothing
    AgentEngine._note_change(S(tool="desktop.edit_lines", arguments={"path": "x.py"}), failed)
    assert AgentEngine._same_failing_rerun(rerun, failed) == ""    # an edit lets them run again
    other = S(tool="code.run_tests", arguments={"project": "other-project"})
    assert AgentEngine._same_failing_rerun(other, {"tests=nyumba-rentals"}) == ""


# ───────────── the final report ─────────────
def test_the_report_is_told_what_is_still_not_solved():
    from deskagent.ai.planner import summarise

    llm = ScriptedLLM("Not done: the tests still fail.")
    summarise(llm, "Build it", [("Run tests", "FAILED")], unsolved=["#3 Run the tests: ImportError"])
    sent = llm.calls[0][1].content
    assert "STILL NOT SOLVED" in sent and "#3 Run the tests" in sent
    assert "successfully completed" in llm.calls[0][0].content  # the rule that forbids saying so


# ───────────── project folders written the way a person writes them ─────────────
def test_a_project_named_with_the_workspace_folder_is_found(ctx, home, tmp_path):  # noqa: F811
    from deskagent.coding.roots import CodeRoots

    ws = tmp_path / "DeskAgent"
    project = ws / "nyumba-rentals"
    project.mkdir(parents=True)
    roots = CodeRoots(ctx.preferences, ws, tmp_path / "data", home)
    assert roots.project("DeskAgent/nyumba-rentals") == project.resolve()
    assert roots.project("nyumba-rentals") == project.resolve()


def test_excel_cells_are_reached_with_go_to_not_clicked():
    from deskagent.ai import planner

    assert "Ctrl+G" in planner.SCREEN_NOTE and "change what is wrong" in planner.SYSTEM_PROMPT


# ───────────── 6.0: typing carries on after a passing interruption ─────────────
def _stealing_windows(thief_title, thief_process, steal_after=1):
    from tests.integration.test_screen_mode import TypingWindows

    class Stealing(TypingWindows):
        def __init__(self):
            super().__init__()
            self.typed_chunks = 0
            self.stolen = False

        def type_text(self, text, interval=0.02):
            super().type_text(text, interval)
            if self.mode is None and self.windows.get(self.active, {}).get("process") == "notepad.exe":
                self.typed_chunks += 1
                if self.typed_chunks == steal_after and not self.stolen:
                    self.stolen = True
                    self.add_window(thief_title, thief_process)  # comes in front, takes the keyboard

    return Stealing()


def _write_notes(ctx, home, fake, text):  # noqa: F811
    from deskagent.orchestration.engine import AgentEngine
    from deskagent.security.file_access import default_policy

    target = ctx.settings.resolved_workspace_dir / "notes" / "long.txt"
    llm = ScriptedLLM(plan(("Type", "desktop.write_file", {"path": str(target), "content": text,
                                                           "app": "notepad"})), "Done.")
    engine = AgentEngine(ctx, llm_factory=lambda: llm, desktop=fake, home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    done = engine.run_task(ctx.tasks.create_task("type notes", "desktop", on_screen=True).id)
    return done, target


def test_a_notification_taking_the_keyboard_does_not_stop_typing(ctx, home, monkeypatch):  # noqa: F811
    from deskagent.tools import visible_open

    monkeypatch.setattr(visible_open, "FOCUS_SETTLE", 0)
    text = "a line of notes that is longer than one chunk of typing, " * 2
    fake = _stealing_windows("New notification", "ShellExperienceHost.exe")
    done, target = _write_notes(ctx, home, fake, text)
    assert fake.stolen
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert target.read_text() == text


def test_another_app_coming_in_front_is_not_fought_and_is_named(ctx, home, monkeypatch):  # noqa: F811
    from deskagent.tools import visible_open

    monkeypatch.setattr(visible_open, "FOCUS_SETTLE", 0)
    text = "a line of notes that is longer than one chunk of typing, " * 2
    fake = _stealing_windows("Inbox - Gmail - Google Chrome", "chrome.exe")
    done, _target = _write_notes(ctx, home, fake, text)
    steps = ctx.tasks.list_steps(done.id) if hasattr(ctx.tasks, "list_steps") else []
    text_of = " ".join(str(getattr(s, "observation", "") or getattr(s, "error", "") or "") for s in steps)
    assert "chrome.exe" in (text_of + (done.result_summary or "") + (done.error_message or ""))


# ───────────── 6.0: /selftest ─────────────
def test_the_self_test_runs_every_check_and_reports_each_one(ctx, home, monkeypatch):  # noqa: F811
    from deskagent.ai import selftest
    from deskagent.orchestration.engine import AgentEngine
    from deskagent.security.file_access import default_policy
    from tests.integration.test_screen_mode import TypingWindows

    monkeypatch.setattr(selftest, "datetime", type("D", (), {"now": staticmethod(
        lambda: type("N", (), {"strftime": lambda self, f: "101010"})())}))

    def must_not_use_ai():
        raise AssertionError("the self-test needs no AI")
    engine = AgentEngine(ctx, llm_factory=must_not_use_ai, desktop=TypingWindows(), home=home, policy=default_policy(
        home, ctx.settings.resolved_workspace_dir, ctx.settings.resolved_data_dir))
    engine._get_approval = lambda *a, **k: None
    task = ctx.tasks.create_task(selftest.selftest_instruction(), "telegram", on_screen=True)
    done = engine.run_task(task.id)
    summary = done.result_summary or ""
    for description, _tool, _args in selftest.checks("101010"):
        assert description in summary                       # every check ran and is reported on its own line
    assert "✓ Notepad: type a note and save it" in summary
    assert "✓ Notepad: replace that note" in summary
    note = ctx.settings.resolved_workspace_dir / "selftest" / "notepad-101010.txt"
    assert note.read_text() == "DeskAgent self-test: this note was replaced.\n"


# ───────────── 20.0.3: "solved another way" needs a step that shows it ─────────────
def test_a_problem_claimed_fixed_with_no_step_showing_it_stays_not_solved():
    problems = ProblemList()
    checkpoint = problems.add("Save a checkpoint", "code.checkpoint", {"project": "kinyozi"}, "focus moved away")
    readme = problems.add("Write README.md", "desktop.write_file", {"path": "C:/p/README.md"}, "saved text differs")
    problems.succeeded("desktop.edit_lines", {"path": "C:/p/README.md"}, "Fix README.md")   # the same file, another tool
    problems.mark(fixed=[checkpoint.number, readme.number])
    assert readme.fixed and "worked" in readme.how
    assert not checkpoint.fixed and checkpoint.claimed
    assert "no later step shows it" in problems.report()
    problems.succeeded("code.checkpoint", {"project": "kinyozi"}, "Checkpoint")
    assert checkpoint.fixed                                         # a real checkpoint later does fix it


def test_a_success_before_the_failure_is_no_proof():
    problems = ProblemList()
    problems.succeeded("code.checkpoint", {"project": "x"}, "an earlier checkpoint")
    late = problems.add("Checkpoint", "code.checkpoint", {"project": "y"}, "failed")
    problems.mark(fixed=[late.number])
    assert not late.fixed


# ───────────── 20.0.5: one step's internal error does not end the job (tasks #86 and #88) ─────────────
def test_an_internal_error_in_one_step_goes_on_the_fix_later_list_and_the_job_goes_on(ctx, home, monkeypatch):  # noqa: F811
    from deskagent.tools import builtin as file_tools

    calls = {"n": 0}
    original = file_tools.ReadText.run

    def crashing(self, args, tool_ctx):
        calls["n"] += 1
        if calls["n"] == 1:
            int(None)  # what tasks #86 and #88 died of: a window closed while it was being read
        return original(self, args, tool_ctx)

    monkeypatch.setattr(file_tools.ReadText, "run", crashing)
    (home / "Documents").mkdir(exist_ok=True)
    (home / "Documents" / "sales.csv").write_text("a,b\n1,2\n")
    read = {"description": "Read the sales", "tool": "files.read_text", "arguments": {"path": "Documents/sales.csv"}}
    llm = ScriptedLLM(json.dumps({"goal": "g", "continue_after": True, "steps": [read]}),
                      json.dumps({"goal": "g", "continue_after": False, "fixed": [1], "steps": [read]}), "Summary.")
    done = make_engine(ctx, home, llm).run_task(ctx.tasks.create_task("read the sales", "desktop").id)
    assert done.status == TaskStatus.COMPLETED, done.error_message
    assert "internal error" in llm.calls[1][1].content and "TypeError" in llm.calls[1][1].content
    assert calls["n"] == 2
