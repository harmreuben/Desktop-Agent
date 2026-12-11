import sys

import pytest

from deskagent.coding.runner import check_command, run_command, shorten
from deskagent.core.cancellation import CancellationToken
from deskagent.core.errors import PermissionDenied


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    return p


@pytest.mark.parametrize("argv", [
    ["bash", "-c", "ls"], ["cmd", "/c", "dir"], ["powershell", "Get-ChildItem"], ["rm", "-rf", "."],
    ["python", "-c", "print(1)"], ["python", "-cprint(1)"], ["node", "-e", "1"], ["node", "--eval", "1"],
    ["python", "-m", "shutil"], ["git", "push"], ["git", "reset", "--hard"], ["git", "clean", "-fd"],
    ["git", "-c", "core.pager=x", "log"], ["git", "checkout", "main"], ["git", "branch", "-D", "x"],
    ["git", "commit", "--amend"], ["git", "remote", "add", "o", "u"], ["npm", "publish"],
    ["npm", "install", "-g", "x"], ["npx", "rimraf", "/"], ["pip", "install", "--user", "x"],
    ["python", "../outside.py"], ["python", "/etc/passwd"], ["git", "stash", "drop"],
])
def test_refused(argv, project):
    with pytest.raises(PermissionDenied):
        check_command(argv, project)


def test_pip_install_needs_project_venv(project):
    with pytest.raises(PermissionDenied, match="virtual environment"):
        check_command(["pip", "install", "requests"], project)


@pytest.mark.parametrize("argv", [["python", "app.py"], ["python", "-m", "pytest", "-q"], ["pytest"],
                                  ["git", "status"], ["git", "checkout", "-b", "feature"], ["pip", "list"]])
def test_allowed(argv, project):
    final = check_command(argv, project)
    assert final and final[-1] == argv[-1] or argv == ["pytest"]


def test_one_string_is_split_not_shelled(project):
    (project / "a.py").write_text("print('hi && bye')\n", encoding="utf-8")
    result = run_command(["python a.py"], project)
    assert result.ok and "hi && bye" in result.output


def test_runs_in_project_and_redacts(project):
    (project / "s.py").write_text("import os\nprint(os.getcwd())\nprint('key sk-abcdefghijklmnopqrstuvwx')\n",
                                  encoding="utf-8")
    result = run_command(["python", "s.py"], project, redact=lambda t: t.replace("sk-abcdefghijklmnopqrstuvwx", "***"))
    assert result.ok and str(project.resolve()) in result.output.replace("\\\\", "\\") or project.name in result.output
    assert "sk-abc" not in result.output and "***" in result.output


def test_failure_exit_code(project):
    (project / "bad.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    result = run_command(["python", "bad.py"], project)
    assert result.exit_code == 3 and not result.ok and "exit code 3" in result.describe()


def test_timeout_kills_the_process(project):
    (project / "slow.py").write_text("import time\nprint('start', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
    result = run_command(["python", "slow.py"], project, timeout=1)
    assert result.timed_out and result.exit_code is None and result.seconds < 20


def test_cancel_stops_the_process(project):
    (project / "slow.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    token = CancellationToken()
    token.cancel("stop")
    result = run_command(["python", "slow.py"], project, token=token)
    assert result.cancelled and not result.ok


def test_shorten_keeps_start_and_end():
    text = "A" * 5000 + "B" * 20000
    short = shorten(text)
    assert short.startswith("A") and short.endswith("B") and "characters cut" in short and len(short) < 11000


def test_env_has_no_deskagent_settings(project, monkeypatch):
    monkeypatch.setenv("DESKAGENT_SECRET_THING", "x")
    (project / "e.py").write_text("import os\nprint(sorted(k for k in os.environ if k.startswith('DESKAGENT')))\n",
                                  encoding="utf-8")
    assert "[]" in run_command(["python", "e.py"], project).output


@pytest.mark.skipif(sys.platform == "win32", reason="posix path check")
def test_python_resolves_to_real_interpreter(project):
    assert check_command(["python", "x.py"], project)[0] == sys.executable


@pytest.mark.parametrize("arg", ["/etc/passwd", "C:/Windows/system.ini", "C:\\Windows\\x.py", "sub/../../x.py"])
def test_paths_outside_project_refused_on_every_os(arg, project):
    with pytest.raises(PermissionDenied):
        check_command(["python", arg], project)


@pytest.mark.parametrize("arg", ["app/main.py", "tests\\test_x.py", "tests/test_x.py::test_one", "app.main:app"])
def test_paths_inside_project_allowed(arg, project):
    assert check_command(["python", arg], project)[-1] == arg


def test_node_count_formats():
    from deskagent.coding.testing import parse_node_counts

    assert parse_node_counts("✔ greet (3.2ms)\nℹ tests 1\nℹ pass 1\nℹ fail 0\n") == (1, 0)  # Node 22+
    assert parse_node_counts("# tests 3\n# pass 2\n# fail 1\n") == (2, 1)  # older Node
    assert parse_node_counts("Tests:       1 failed, 4 passed, 5 total") == (4, 1)  # Jest
