import platform

from deskagent.cli import main


def _env(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"DESKAGENT_DATA_DIR={tmp_path / 'data'}\n"
                   f"DESKAGENT_WORKSPACE_DIR={tmp_path / 'workspace'}\n", encoding="utf-8")
    return str(env)


def test_version(capsys):
    assert main(["version"]) == 0
    from deskagent import __version__

    assert f"DeskAgent {__version__}" in capsys.readouterr().out


def test_init_then_doctor(tmp_path, capsys):
    env = _env(tmp_path)
    assert main(["--env-file", env, "init"]) == 0
    assert (tmp_path / "data" / "deskagent.db").exists()
    assert (tmp_path / "data" / "logs" / "deskagent.log").exists()
    code = main(["--env-file", env, "doctor"])
    out = capsys.readouterr().out
    assert "all 17 tables" in out
    assert "Foreign keys on" in out
    if platform.system() == "Windows":
        assert code == 0, out  # on Windows every check must pass


def test_doctor_before_init_reports_pending_migrations(tmp_path, capsys):
    code = main(["--env-file", _env(tmp_path), "doctor"])
    assert code == 1
    assert "migration(s) pending" in capsys.readouterr().out


def test_retention_command(tmp_path, capsys):
    env = _env(tmp_path)
    main(["--env-file", env, "init"])
    assert main(["--env-file", env, "retention"]) == 0
    assert "task_logs" in capsys.readouterr().out


def test_test_ai_and_ask_without_provider_explain_the_problem(tmp_path, capsys):
    env = _env(tmp_path)
    main(["--env-file", env, "init"])
    assert main(["--env-file", env, "test-ai"]) == 1
    assert "No AI provider" in capsys.readouterr().out
    assert main(["--env-file", env, "ask", "hello"]) == 1
    out = capsys.readouterr().out
    assert "Task failed" in out and "No AI provider" in out


def test_telegram_test_without_token(tmp_path, capsys):
    env = _env(tmp_path)
    # A keyring name of its own, so the test never sees the real DeskAgent secrets on this PC.
    with open(env, "a", encoding="utf-8") as handle:
        handle.write(f"DESKAGENT_KEYRING_SERVICE=DeskAgentTest-{tmp_path.name}\n")
    code = main(["--env-file", env, "telegram", "test"])
    out = capsys.readouterr().out
    # Windows: no token saved yet. Machines without a credential store say so instead.
    assert code == 1 and ("No Telegram bot token" in out or "Credential Manager is not available" in out)


def test_doctor_browser_check_runs(tmp_path, capsys):
    """Starts the real browser once (Edge on Windows, Chrome here); reports clearly either way."""
    env = _env(tmp_path)
    main(["--env-file", env, "init"])
    main(["--env-file", env, "doctor", "--browser"])
    out = capsys.readouterr().out
    assert "Browser started and works" in out or "Browser could not start" in out
