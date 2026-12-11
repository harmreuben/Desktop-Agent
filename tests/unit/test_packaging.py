"""Code paths that only run inside the installed (frozen) DeskAgent.exe."""

import sys
from pathlib import Path

import pytest

from deskagent.app import startup
from deskagent.coding import runner
from deskagent.core.errors import EnvironmentProblem


def test_startup_launcher_runs_the_exe_when_installed(tmp_path, monkeypatch):
    exe = tmp_path / "Programs" / "DeskAgent" / "DeskAgent.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    launcher = startup.enable(tmp_path / "Startup")
    text = launcher.read_text(encoding="utf-8")
    assert f'start "" "{exe}"' in text and "-m deskagent" not in text


def test_installer_shortcut_counts_as_enabled_and_is_removed(tmp_path):
    folder = tmp_path / "Startup"
    folder.mkdir()
    (folder / startup.INSTALLER_LINK).write_bytes(b"lnk")
    assert startup.is_enabled(folder)
    startup.disable(folder)
    assert not startup.is_enabled(folder)


def test_installed_app_uses_the_pcs_python(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(runner.shutil, "which", lambda name: {"py": r"C:\Windows\py.exe"}.get(name))
    assert runner.base_python() == r"C:\Windows\py.exe"
    monkeypatch.setattr(runner.shutil, "which",
                        lambda name: r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\python.exe")
    with pytest.raises(EnvironmentProblem, match="need Python"):
        runner.base_python()


def test_protected_process_names_include_the_installed_app():
    from deskagent.computer.protection import PROTECTED_PROCESSES

    assert {"deskagent.exe", "deskagent-cli.exe", "telegram.exe"} <= PROTECTED_PROCESSES


def test_build_files_exist():
    root = Path(__file__).resolve().parents[2]
    for rel in ("packaging/deskagent.spec", "packaging/deskagent.iss", "packaging/deskagent.ico",
                "packaging/deskagent_app.py", "packaging/deskagent_cli.py", "scripts/build_release.ps1"):
        assert (root / rel).is_file(), rel
    spec = (root / "packaging/deskagent.spec").read_text(encoding="utf-8")
    assert "deskagent.database.migrations" in spec  # the bug found in the trial build


def test_version_info_script_runs_like_the_build_runs_it(tmp_path):
    """build_release.ps1 runs it by path from the project folder; Python then does not see the project."""
    import subprocess

    root = Path(__file__).resolve().parents[2]
    script = root / "packaging" / "make_version_info.py"
    env = {k: v for k, v in __import__("os").environ.items() if k != "PYTHONPATH"}
    result = subprocess.run([sys.executable, "-I", str(script)], cwd=tmp_path, capture_output=True, text=True,
                            env=env, timeout=60)
    assert result.returncode == 0, result.stderr
    from deskagent import __version__

    written = (root / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    assert f"'{__version__}'" in written
    (root / "packaging" / "version_info.txt").unlink()
