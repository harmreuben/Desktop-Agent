import pytest

from deskagent.database.connection import Database
from deskagent.database.providers_repository import PRESETS, ProviderRepository, validate_base_url
from deskagent.database.speed_repository import SpeedRepository
from deskagent.database.telegram_repository import TelegramUserRepository, parse_telegram_id

# ───────────── providers ─────────────


def test_openrouter_preset_is_openai_compatible():
    preset = PRESETS["OpenRouter"]
    assert preset.provider_type == "openai_compatible"
    assert preset.base_url == "https://openrouter.ai/api/v1"


def test_first_provider_becomes_default_and_gets_secret_name(db):
    repo = ProviderRepository(db)
    pid = repo.save(name="OpenRouter", provider_type="openai_compatible",
                    base_url="https://openrouter.ai/api/v1/", default_model="vendor/model")
    p = repo.get(pid)
    assert p.is_default and p.secret_name == f"provider.{pid}.api_key"
    assert p.base_url == "https://openrouter.ai/api/v1"  # trailing slash removed
    assert repo.default().id == pid


def test_switching_default_keeps_exactly_one(db):
    repo = ProviderRepository(db)
    a = repo.save(name="A", provider_type="openai", base_url=None, default_model=None)
    b = repo.save(name="B", provider_type="anthropic", base_url=None, default_model=None,
                  is_default=True)
    assert repo.default().id == b
    assert [p.is_default for p in repo.list()].count(True) == 1
    repo.save(provider_id=a, name="A", provider_type="openai", base_url=None,
              default_model="m", is_default=True)
    assert repo.default().id == a


@pytest.mark.parametrize(
    "kwargs",
    [
        {"name": "", "provider_type": "openai", "base_url": None},
        {"name": "x", "provider_type": "bogus", "base_url": None},
        {"name": "x", "provider_type": "openai_compatible", "base_url": None},
        {"name": "x", "provider_type": "openai_compatible", "base_url": "http://evil.example.com/v1"},
        {"name": "x", "provider_type": "openai_compatible", "base_url": "ftp://host"},
    ],
)
def test_provider_validation(db, kwargs):
    with pytest.raises(ValueError):
        ProviderRepository(db).save(default_model=None, **kwargs)


def test_duplicate_provider_name_rejected(db):
    repo = ProviderRepository(db)
    repo.save(name="Same", provider_type="openai", base_url=None, default_model=None)
    with pytest.raises(ValueError, match="already exists"):
        repo.save(name="Same", provider_type="gemini", base_url=None, default_model=None)


def test_local_http_allowed():
    assert validate_base_url("http://localhost:11434/v1") == "http://localhost:11434/v1"


def test_delete_provider(db):
    repo = ProviderRepository(db)
    pid = repo.save(name="A", provider_type="openai", base_url=None, default_model=None)
    repo.delete(pid)
    assert repo.list() == []

# ───────────── speed ─────────────


def test_default_active_profile_is_human_46_50_60(db):
    active = SpeedRepository(db).active()
    assert active.name == "human" and active.values == (46, 50, 60)


def test_custom_values_persist_across_restart(tmp_path):
    from deskagent.database.migrator import migrate

    path = tmp_path / "s.db"
    db = Database(path)
    migrate(db)
    SpeedRepository(db).save_custom(70, 20, 35)
    reopened = SpeedRepository(Database(path))
    assert reopened.active().name == "custom"
    assert reopened.active().values == (70, 20, 35)
    assert reopened.profile("human").values == (46, 50, 60)  # built-ins untouched


def test_speed_values_validated(db):
    with pytest.raises(ValueError):
        SpeedRepository(db).save_custom(101, 0, 0)


def test_app_overrides(db):
    repo = SpeedRepository(db)
    oid = repo.add_override("Excel", "excel.exe", "slow", "clipboard", 250)
    [o] = repo.overrides()
    assert (o.process_name, o.speed_profile, o.typing_mode, o.extra_delay_ms) == \
        ("EXCEL.EXE", "slow", "clipboard", 250)
    with pytest.raises(ValueError, match="already"):
        repo.add_override("Excel again", "EXCEL.EXE", None)
    with pytest.raises(ValueError):
        repo.add_override("Bad", "notepad", None)
    assert repo.remove_override(oid)
    assert repo.overrides() == []

# ───────────── telegram ─────────────


def test_telegram_users(db):
    repo = TelegramUserRepository(db)
    rid = repo.add(" 123456789 ", "Johnson")
    assert repo.authorised_ids() == {123456789}
    with pytest.raises(ValueError, match="already"):
        repo.add(123456789)
    repo.set_flags(rid, is_authorised=False, can_approve=True)
    [u] = repo.list()
    assert not u.is_authorised and not u.can_approve  # cannot approve when not authorised
    assert repo.authorised_ids() == set()
    assert repo.remove(rid)


@pytest.mark.parametrize("bad", ["", "abc", "-5", "0", "12345678901234"])
def test_telegram_id_validation(bad):
    with pytest.raises(ValueError):
        parse_telegram_id(bad)


def test_ollama_cloud_preset():
    preset = PRESETS["Ollama Cloud"]
    assert preset.provider_type == "openai_compatible"
    assert preset.base_url == "https://ollama.com/v1" and preset.needs_key
    assert validate_base_url(preset.base_url) == preset.base_url
