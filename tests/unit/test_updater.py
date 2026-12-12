"""Self-update from GitHub Releases: only newer versions, only files whose SHA-256 matches, never during a task."""

import hashlib
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from deskagent import __version__
from deskagent.maintenance import updater as upd


class Prefs(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, value, updated_by="system"):
        self[key] = value


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, **kw):
        self.events.append(event)


def make_ctx(tmp_path):
    return SimpleNamespace(preferences=Prefs(), secrets=None, audit=Audit(),
                           settings=SimpleNamespace(resolved_data_dir=tmp_path / "data"))


def next_version() -> str:
    major, minor, patch = upd.parse_version(__version__)
    return f"{major}.{minor}.{patch + 1}"


def test_versions_compare_as_numbers():
    assert upd.parse_version("v3.0.10") > upd.parse_version("3.0.9")
    assert upd.parse_version("v3.1") == (3, 1, 0)
    assert upd.parse_version("latest") == () and upd.parse_version("v3.0.0-beta") == ()


def test_repository_names_are_checked():
    assert upd.valid_repo("harmreuben/Desktop-Agent")
    assert not upd.valid_repo("harmreuben") and not upd.valid_repo("a/b/c") and not upd.valid_repo("../x/y")


def test_checksum_list_is_read_exactly():
    digest = "a" * 64
    text = f"{digest}  DeskAgent-Setup-3.0.1.exe\n{'b' * 64} *deskagent-source-3.0.1.zip\n"
    assert upd.expected_hash(text, "DeskAgent-Setup-3.0.1.exe") == digest
    assert upd.expected_hash(text, "deskagent-source-3.0.1.zip") == "b" * 64
    assert upd.expected_hash(text, "other.exe") is None


def test_the_right_file_is_chosen_for_each_kind_of_install():
    release = upd.Release("v3.0.1", (3, 0, 1), assets={"DeskAgent-Setup-3.0.1.exe": "u1",
                                                       "deskagent-source-3.0.1.zip": "u2", "SHA256SUMS.txt": "u3"})
    assert upd.asset_for(release, "installer") == "DeskAgent-Setup-3.0.1.exe"
    assert upd.asset_for(release, "source") == "deskagent-source-3.0.1.zip"
    with pytest.raises(upd.UpdateError):
        upd.asset_for(upd.Release("v3.0.1", (3, 0, 1), assets={"SHA256SUMS.txt": "u"}), "source")


def test_only_https_is_used():
    with pytest.raises(upd.UpdateError):
        upd._request("http://github.com/x", None)


def test_the_token_is_not_sent_on_to_the_download_server():
    request = upd._request("https://api.github.com/x", "secret-token")
    assert request.unredirected_hdrs.get("Authorization") == "Bearer secret-token"
    assert "Authorization" not in request.headers


def _zip(files: dict[str, str], prefix="deskagent-source-9.9.9/") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(prefix + name, text)
    return buffer.getvalue()


def test_a_source_update_keeps_your_environment_settings_and_keys(tmp_path):
    folder = tmp_path / "app"
    (folder / "deskagent").mkdir(parents=True)
    (folder / "deskagent" / "__init__.py").write_text('__version__ = "3.0.0"')
    (folder / ".env").write_text("SECRET=1")
    (folder / ".venv").mkdir()
    (folder / ".venv" / "marker").write_text("keep")
    (folder / "requirements.txt").write_text("a\n")
    zipped = tmp_path / "update.zip"
    zipped.write_bytes(_zip({"deskagent/__init__.py": '__version__ = "9.9.9"', "deskagent/new.py": "x = 1",
                             ".env": "SECRET=evil", ".venv/marker": "replaced", "requirements.txt": "a\nb\n"}))
    changed = upd.apply_source_zip(zipped, folder)
    assert '9.9.9' in (folder / "deskagent" / "__init__.py").read_text()
    assert (folder / "deskagent" / "new.py").is_file()
    assert (folder / ".env").read_text() == "SECRET=1" and (folder / ".venv" / "marker").read_text() == "keep"
    assert changed == ["requirements.txt"]


def test_a_zip_that_points_outside_its_folder_is_refused(tmp_path):
    folder = tmp_path / "app"
    (folder / "deskagent").mkdir(parents=True)
    zipped = tmp_path / "bad.zip"
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.writestr("deskagent/__init__.py", "x")
        archive.writestr("../evil.txt", "x")
    with pytest.raises(upd.UpdateError, match="outside"):
        upd.apply_source_zip(zipped, folder)
    assert not (tmp_path / "evil.txt").exists()


def _release(tmp_path, payload: bytes, *, good_hash=True):
    name = f"deskagent-source-{next_version()}.zip"
    digest = hashlib.sha256(payload if good_hash else b"other").hexdigest()
    files = {"sums": f"{digest}  {name}\n".encode(), "asset": payload}
    release = upd.Release(f"v{next_version()}", upd.parse_version(next_version()),
                          assets={name: "https://api.github.com/asset", upd.SUMS_NAME: "https://api.github.com/sums"})

    def fake_download(url, target, token, limit=upd.MAX_DOWNLOAD):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(files["sums"] if url.endswith("sums") else files["asset"])
        return target
    return release, fake_download


def test_install_checks_the_checksum_before_anything_changes(tmp_path, monkeypatch):
    release, fake_download = _release(tmp_path, b"zip bytes", good_hash=False)
    monkeypatch.setattr(upd, "download", fake_download)
    applied = []
    monkeypatch.setattr(upd, "apply_source_zip", lambda *a: applied.append(a) or [])
    updater = upd.Updater(make_ctx(tmp_path))
    updater.kind = "source"
    result = updater.install(release)
    assert "did not match its SHA-256" in result and not applied


def test_install_waits_while_a_task_is_running(tmp_path, monkeypatch):
    release, fake_download = _release(tmp_path, b"zip bytes")
    downloads = []
    monkeypatch.setattr(upd, "download", lambda *a, **k: downloads.append(a))
    updater = upd.Updater(make_ctx(tmp_path), is_idle=lambda: False)
    assert updater.install(release).startswith("A task is running") and not downloads


def test_install_never_goes_back_to_an_older_version(tmp_path):
    updater = upd.Updater(make_ctx(tmp_path))
    old = upd.Release("v1.0.0", (1, 0, 0), assets={})
    assert "already the newest" in updater.install(old)


def test_a_good_source_update_is_applied_and_restarts(tmp_path, monkeypatch):
    release, fake_download = _release(tmp_path, b"zip bytes")
    monkeypatch.setattr(upd, "download", fake_download)
    applied, restarted, quits = [], [], []
    monkeypatch.setattr(upd, "apply_source_zip", lambda path, folder: applied.append(path) or [])
    ctx = make_ctx(tmp_path)
    updater = upd.Updater(ctx, quit_app=lambda: quits.append(1))
    updater.kind = "source"
    monkeypatch.setattr(updater, "_restart_source", lambda: restarted.append(1))
    result = updater.install(release)
    assert result.startswith("Installing DeskAgent") and applied and restarted
    done = json.loads((tmp_path / "data" / upd.DONE_FILE).read_text())
    assert done["to"] == next_version() and "update.install" in ctx.audit.events


def test_after_the_restart_the_update_is_reported_once(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / upd.DONE_FILE).write_text(json.dumps({"from": "2.9.9", "to": __version__, "notes": "Faster."}))
    text = upd.report_finished_update(data)
    assert text.startswith(f"✅ DeskAgent updated to {__version__}") and "Faster." in text
    assert upd.report_finished_update(data) is None


def test_check_reports_a_newer_release(tmp_path, monkeypatch):
    def fake_latest(repo, token=None):
        assert repo == "harmreuben/Desktop-Agent"
        return upd.Release(f"v{next_version()}", upd.parse_version(next_version()), notes="Notes")
    monkeypatch.setattr(upd, "latest_release", fake_latest)
    status = upd.Updater(make_ctx(tmp_path)).check()
    assert status.available and status.latest == next_version() and "is available" in status.describe()


def test_check_failure_is_reported_not_raised(tmp_path, monkeypatch):
    def broken(repo, token=None):
        raise upd.UpdateError("no connection to GitHub (offline)")
    monkeypatch.setattr(upd, "latest_release", broken)
    status = upd.Updater(make_ctx(tmp_path)).check()
    assert not status.available and "no connection" in status.describe()


def test_latest_release_reads_githubs_answer(monkeypatch):
    answer = {"tag_name": "v9.9.9", "body": "What's new", "html_url": "https://github.com/x/y/releases/v9.9.9",
              "assets": [{"name": "SHA256SUMS.txt", "url": "https://api.github.com/a/1"}]}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False
    seen = []
    monkeypatch.setattr(upd.urllib.request, "urlopen",
                        lambda request, timeout=30: seen.append(request.full_url) or Response(json.dumps(answer).encode()))
    release = upd.latest_release("harmreuben/Desktop-Agent")
    assert seen == ["https://api.github.com/repos/harmreuben/Desktop-Agent/releases/latest"]
    assert release.version == (9, 9, 9) and release.assets == {"SHA256SUMS.txt": "https://api.github.com/a/1"}


def test_restart_uses_the_windowed_python_for_a_source_install():
    command = upd.restart_command("source")
    assert command[-3:] == ["-m", "deskagent", "app"]


def test_release_workflow_and_installer_relaunch_are_in_place():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "SHA256SUMS.txt" in workflow and "deskagent-source-" in workflow and "DeskAgent-Setup-" in workflow
    iss = (root / "packaging" / "deskagent.iss").read_text(encoding="utf-8")
    assert "Check: Relaunching" in iss and "/RELAUNCH" in iss


# ───────────── 4.0: safer updates ─────────────
def test_a_pc_can_wait_before_taking_a_new_release(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    fresh = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    monkeypatch.setattr(upd, "latest_release", lambda repo, token=None: upd.Release(
        f"v{next_version()}", upd.parse_version(next_version()), published=fresh))
    ctx = make_ctx(tmp_path)
    ctx.preferences.set(upd.DELAY_KEY, 24)
    updater = upd.Updater(ctx)
    status = updater.check()
    assert status.available and 21 < status.wait_hours < 23 and "installs in about 22" in status.describe()
    downloads = []
    monkeypatch.setattr(upd, "download", lambda *a, **k: downloads.append(a))
    assert updater.install(now=False).startswith("Waiting:") and not downloads


def test_a_version_that_failed_its_self_test_is_never_installed_again(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    ctx.preferences.set(upd.SKIP_KEY, [next_version()])
    monkeypatch.setattr(upd, "latest_release", lambda repo, token=None: upd.Release(
        f"v{next_version()}", upd.parse_version(next_version())))
    updater = upd.Updater(ctx)
    status = updater.check()
    assert status.skipped and "failed its self-test" in status.describe()
    assert "failed its self-test" in updater.install(upd.Release(f"v{next_version()}",
                                                               upd.parse_version(next_version())))


def test_after_an_update_a_failed_self_test_asks_to_go_back(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / upd.DONE_FILE).write_text(json.dumps({"from": "2.9.9", "to": __version__, "kind": "source",
                                                  "backup": str(tmp_path / "rollback.zip")}))
    message, failed = upd.finish_update(data, lambda: ["the desktop tools did not load"])
    assert failed["from"] == "2.9.9" and "desktop tools" in message
    (data / upd.DONE_FILE).write_text(json.dumps({"from": "2.9.9", "to": __version__}))
    message, failed = upd.finish_update(data, lambda: [])
    assert failed is None and "self-test passed" in message


def test_a_source_rollback_restores_the_copy_and_skips_the_bad_version(tmp_path, monkeypatch):
    folder = tmp_path / "app"
    (folder / "deskagent").mkdir(parents=True)
    (folder / "deskagent" / "__init__.py").write_text('__version__ = "3.0.0"')
    (folder / ".env").write_text("KEEP")
    backup = upd.backup_code(folder, tmp_path / "rollback.zip")
    (folder / "deskagent" / "__init__.py").write_text('__version__ = "9.9.9"')  # the bad update
    monkeypatch.setattr(upd, "code_folder", lambda: folder)
    ctx = make_ctx(tmp_path)
    updater = upd.Updater(ctx)
    restarted = []
    monkeypatch.setattr(updater, "_restart_source", lambda: restarted.append(1))
    text = updater.roll_back({"from": "3.0.0", "to": "9.9.9", "kind": "source", "backup": str(backup)})
    assert "going back to 3.0.0" in text and restarted
    assert '3.0.0' in (folder / "deskagent" / "__init__.py").read_text() and (folder / ".env").read_text() == "KEEP"
    assert ctx.preferences.get(upd.SKIP_KEY) == ["9.9.9"] and "update.rollback" in ctx.audit.events


def test_the_self_test_names_what_is_broken(tmp_path):
    class BrokenDb:
        def connection(self):
            raise RuntimeError("disk full")
    ctx = SimpleNamespace(db=BrokenDb())
    assert any("database" in p for p in upd.self_test(ctx))
