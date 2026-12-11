import pytest
from pydantic import ValidationError

from deskagent.config.settings import load_settings


def test_defaults(tmp_path):
    s = load_settings(env_file=None, data_dir=tmp_path)
    assert s.log_level == "INFO"
    assert s.db_path == tmp_path.resolve() / "deskagent.db"
    assert s.log_dir == tmp_path.resolve() / "logs"


def test_env_file_is_read(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"DESKAGENT_DATA_DIR={tmp_path / 'd'}\nDESKAGENT_LOG_LEVEL=debug\n", encoding="utf-8")
    s = load_settings(env_file=env)
    assert s.log_level == "DEBUG"
    assert s.resolved_data_dir == (tmp_path / "d").resolve()


def test_empty_data_dir_falls_back_to_user_folder(tmp_path):
    env = tmp_path / ".env"
    env.write_text("DESKAGENT_DATA_DIR=\n", encoding="utf-8")
    s = load_settings(env_file=env)
    assert s.data_dir is None
    assert "DeskAgent" in str(s.resolved_data_dir)


def test_invalid_retention_rejected(tmp_path):
    with pytest.raises(ValidationError):
        load_settings(env_file=None, data_dir=tmp_path, audit_retention_days=5)


def test_ensure_directories(tmp_path):
    s = load_settings(env_file=None, data_dir=tmp_path / "new")
    s.ensure_directories()
    assert s.log_dir.is_dir()
