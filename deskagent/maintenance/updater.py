"""Self-update from GitHub Releases (3.0): every PC running DeskAgent keeps itself up to date.

How it works
- Every few hours (and at start-up) DeskAgent asks GitHub for the newest release of the repository set in Settings
  (default harmreuben/Desktop-Agent). Releases marked "pre-release" or "draft" are ignored, and an older or equal
  version is never installed.
- A release carries SHA256SUMS.txt and either DeskAgent-Setup-<version>.exe (for PCs that installed DeskAgent with
  the installer) or deskagent-source-<version>.zip (for PCs that run it from its folder with Python). The file is
  downloaded over HTTPS into DeskAgent's data folder, and its SHA-256 must match the list, or nothing happens.
- It is installed only when no task is running or waiting (never in the middle of your work), then DeskAgent
  restarts by itself and Telegram says which version it is on.

Trust: whoever can publish a release in that repository can change DeskAgent on every PC. Keep that GitHub account
protected with two-factor sign-in. A private repository needs a read-only access token (Settings → Updates); it is
kept in Windows Credential Manager like the other keys.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from deskagent import __version__

log = logging.getLogger("deskagent.update")

REPO_KEY = "update.repo"
CHECK_KEY = "update.check"            # look for new versions by itself
AUTO_KEY = "update.auto_install"      # install them by itself when no task is running
LAST_KEY = "update.last_check"
DELAY_KEY = "update.delay_hours"      # 4.0: this PC takes a release only this long after it came out (0 = at once)
SKIP_KEY = "update.skip_versions"     # 4.0: versions that failed their self-test here; never installed again
TOKEN_SECRET = "github_update_token"  # only for a private repository; read-only "Contents" access is enough
DEFAULT_REPO = "harmreuben/Desktop-Agent"
CHECK_EVERY_HOURS = 6
API = "https://api.github.com"
SUMS_NAME = "SHA256SUMS.txt"
MAX_DOWNLOAD = 400 * 1024 * 1024
DONE_FILE = "update-done.json"
# Never copied over a source install: your environment, settings and keys stay as they are.
KEEP = frozenset({".venv", ".env", ".git", "data", "dist", "build", "__pycache__", ".pytest_cache"})


class UpdateError(Exception):
    pass


CURRENT: "Updater | None" = None  # the running app's updater (Settings and Telegram use it)


def parse_version(text: str) -> tuple[int, ...]:
    """'v3.0.1' → (3, 0, 1). Anything else → ()."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", (text or "").strip())
    if not match:
        return ()
    return tuple(int(part or 0) for part in match.groups())


def install_kind() -> str:
    """'installer' for DeskAgent.exe (made by the installer), 'source' for DeskAgent run from its folder."""
    return "installer" if getattr(sys, "frozen", False) else "source"


def code_folder() -> Path:
    """The folder DeskAgent runs from (the one that holds the deskagent package, or DeskAgent.exe)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def valid_repo(repo: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", repo or ""))


@dataclass
class Release:
    tag: str
    version: tuple[int, ...]
    notes: str = ""
    url: str = ""
    assets: dict[str, str] = field(default_factory=dict)  # file name -> API download address
    published: str = ""  # when it came out (ISO time from GitHub)

    def hours_old(self) -> float:
        try:
            when = datetime.fromisoformat(self.published.replace("Z", "+00:00"))
        except ValueError:
            return 1e9
        return (datetime.now(timezone.utc) - when).total_seconds() / 3600

    @property
    def label(self) -> str:
        return ".".join(str(p) for p in self.version)


@dataclass
class Status:
    current: str = __version__
    latest: str | None = None
    available: bool = False
    notes: str = ""
    error: str | None = None
    checked_at: str | None = None
    kind: str = field(default_factory=install_kind)
    wait_hours: float = 0.0   # still waiting this long before this PC takes it (update.delay_hours)
    skipped: bool = False     # it failed its self-test on this PC before

    def describe(self) -> str:
        if self.error:
            return f"DeskAgent {self.current}. Could not check for updates: {self.error}"
        if self.skipped:
            return (f"DeskAgent {self.latest} failed its self-test on this PC before, so it is not installed "
                    f"again (this PC stays on {self.current} until a newer version comes out).")
        if self.available and self.wait_hours > 0:
            return (f"DeskAgent {self.latest} is available; this PC takes new versions a while after they come out, "
                    f"so it installs in about {self.wait_hours:.0f} hour(s) (or send /update now).")
        if self.available:
            return f"DeskAgent {self.latest} is available (this PC has {self.current})."
        return f"DeskAgent {self.current} is up to date" + (f" (newest release: {self.latest})." if self.latest
                                                           else ".")


# ───────────── talking to GitHub ─────────────
def _request(url: str, token: str | None, accept: str = "application/vnd.github+json") -> urllib.request.Request:
    if not url.startswith("https://"):
        raise UpdateError("Only HTTPS addresses are used for updates.")
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": f"DeskAgent/{__version__}",
                                                   "X-GitHub-Api-Version": "2022-11-28"})
    if token:
        # not sent on to the download server GitHub redirects to (it would refuse a second sign-in)
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return request


def _open(request, timeout: float = 30):
    try:
        return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 - https only, checked above
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("no release found (is the repository right, and private ones given a token?)") from exc
        if exc.code in (401, 403):
            raise UpdateError(f"GitHub refused the request ({exc.code}): check the access token, or try later "
                              "(GitHub limits checks without a token to 60 an hour)") from exc
        raise UpdateError(f"GitHub answered {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"no connection to GitHub ({getattr(exc, 'reason', exc)})") from exc


def latest_release(repo: str, token: str | None = None) -> Release:
    if not valid_repo(repo):
        raise UpdateError(f"“{repo}” is not a GitHub repository name (owner/name).")
    with _open(_request(f"{API}/repos/{repo}/releases/latest", token)) as response:
        data = json.loads(response.read().decode("utf-8"))
    version = parse_version(str(data.get("tag_name", "")))
    if not version:
        raise UpdateError(f"the newest release's tag “{data.get('tag_name')}” is not a version like v3.0.1")
    assets = {a["name"]: a["url"] for a in data.get("assets", []) if a.get("name") and a.get("url")}
    return Release(str(data["tag_name"]), version, str(data.get("body") or "")[:3000], str(data.get("html_url", "")),
                   assets, str(data.get("published_at") or ""))


def release_by_tag(repo: str, tag: str, token: str | None = None) -> Release:
    """One release by its tag (to go back to the version before a failed update)."""
    if not valid_repo(repo) or not re.fullmatch(r"v?\d+\.\d+(\.\d+)?", tag or ""):
        raise UpdateError("not a repository and version tag")
    with _open(_request(f"{API}/repos/{repo}/releases/tags/{tag}", token)) as response:
        data = json.loads(response.read().decode("utf-8"))
    assets = {a["name"]: a["url"] for a in data.get("assets", []) if a.get("name") and a.get("url")}
    return Release(str(data["tag_name"]), parse_version(str(data["tag_name"])), "", "", assets,
                   str(data.get("published_at") or ""))


def asset_for(release: Release, kind: str) -> str:
    """The file this PC needs from the release."""
    pattern = r"DeskAgent-Setup-.*\.exe" if kind == "installer" else r"deskagent-source-.*\.zip"
    name = next((n for n in release.assets if re.fullmatch(pattern, n, re.IGNORECASE)), None)
    if name is None:
        raise UpdateError(f"release {release.tag} has no {'installer' if kind == 'installer' else 'source zip'} "
                          "for this kind of install")
    return name


def download(url: str, target: Path, token: str | None, limit: int = MAX_DOWNLOAD) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    size = 0
    with _open(_request(url, token, accept="application/octet-stream"), timeout=120) as response, \
            open(partial, "wb") as out:
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            size += len(block)
            if size > limit:
                raise UpdateError("the download is far larger than expected; stopped")
            out.write(block)
    partial.replace(target)
    return target


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def expected_hash(sums_text: str, name: str) -> str | None:
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    return None


# ───────────── applying an update ─────────────
def apply_source_zip(zip_path: Path, folder: Path) -> list[str]:
    """Copy a source release over the running folder, keeping .venv, .env, data and Git untouched. Returns the
    files that changed in a way that needs a package install (requirements.txt)."""
    staging = zip_path.with_suffix("")
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.namelist():
            resolved = (staging / member).resolve()
            if staging.resolve() not in resolved.parents and resolved != staging.resolve():
                raise UpdateError("the source zip has a file that points outside its folder; refused")
        archive.extractall(staging)
    roots = [p for p in staging.iterdir()]
    source = roots[0] if len(roots) == 1 and roots[0].is_dir() and not (staging / "deskagent").exists() else staging
    if not (source / "deskagent" / "__init__.py").is_file():
        raise UpdateError("the source zip does not contain DeskAgent")
    old_requirements = (folder / "requirements.txt").read_bytes() if (folder / "requirements.txt").is_file() else b""
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if relative.parts and relative.parts[0] in KEEP or "__pycache__" in relative.parts:
            continue
        destination = folder / relative
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
    shutil.rmtree(staging, ignore_errors=True)
    new_requirements = (folder / "requirements.txt").read_bytes() if (folder / "requirements.txt").is_file() else b""
    return ["requirements.txt"] if new_requirements != old_requirements else []


def _console_python() -> str:
    from deskagent.coding.runner import console_python

    return console_python()


def _detached() -> dict:
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        return {"creationflags": flags, "close_fds": True}
    return {"start_new_session": True, "close_fds": True}


def restart_command(kind: str) -> list[str]:
    if kind == "installer":
        return [str(Path(sys.executable).resolve())]
    exe = Path(sys.executable)
    windowed = exe.with_name("pythonw.exe")
    return [str(windowed if windowed.exists() else exe), "-m", "deskagent", "app"]


class Updater:
    """Checks GitHub and installs new releases. ``is_idle`` says whether a task is running or waiting;
    ``quit_app`` closes DeskAgent so the new version can start; ``notify`` reaches you (Telegram)."""

    def __init__(self, ctx, *, is_idle=lambda: True, quit_app=None, notify=None) -> None:
        self.ctx = ctx
        self.is_idle = is_idle
        self.quit_app = quit_app
        self.notify = notify or (lambda text: None)
        self.status = Status()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._busy = threading.Lock()
        self._release: Release | None = None
        self.folder = Path(ctx.settings.resolved_data_dir) / "updates"
        self.kind = install_kind()

    # settings
    @property
    def repo(self) -> str:
        return str(self.ctx.preferences.get(REPO_KEY, DEFAULT_REPO) or DEFAULT_REPO).strip()

    def token(self) -> str | None:
        try:
            return self.ctx.secrets.get(TOKEN_SECRET) if self.ctx.secrets is not None else None
        except Exception:  # noqa: BLE001
            return None

    # checking
    def check(self) -> Status:
        status = Status(checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        try:
            release = latest_release(self.repo, self.token())
            status.latest = release.label
            status.notes = release.notes
            status.available = release.version > parse_version(__version__)
            status.skipped = status.available and release.label in self._skipped()
            delay = float(self.ctx.preferences.get(DELAY_KEY, 0) or 0)
            status.wait_hours = max(0.0, delay - release.hours_old()) if status.available else 0.0
            self._release = release if status.available and not status.skipped else None
        except UpdateError as exc:
            status.error = str(exc)
        self.status = status
        try:
            self.ctx.preferences.set(LAST_KEY, status.checked_at, "updater")
        except Exception:  # noqa: BLE001
            pass
        return status

    # installing
    def _skipped(self) -> list[str]:
        return [str(v) for v in (self.ctx.preferences.get(SKIP_KEY, []) or [])]

    def install(self, release: Release | None = None, *, now: bool = True) -> str:
        """Download, check and install. Returns what happened; DeskAgent closes and restarts on success. ``now``
        False (the automatic check) respects this PC's waiting time; you asking (/update now) does not."""
        if not self._busy.acquire(blocking=False):
            return "An update is already being installed."
        try:
            release = release or self._release or self._fresh_release()
            if release is None:
                return self.status.describe()
            if release.version <= parse_version(__version__):
                return f"DeskAgent {__version__} is already the newest version."
            if release.label in self._skipped():
                return (f"DeskAgent {release.label} failed its self-test on this PC before, so it is not installed "
                        "again.")
            delay = float(self.ctx.preferences.get(DELAY_KEY, 0) or 0)
            if not now and release.hours_old() < delay:
                return f"Waiting: this PC takes new versions {delay:g} hours after they come out."
            if not self.is_idle():
                return "A task is running or waiting; the update installs as soon as it is finished."
            token = self.token()
            name = asset_for(release, self.kind)
            if SUMS_NAME not in release.assets:
                raise UpdateError(f"release {release.tag} has no {SUMS_NAME}, so the download cannot be checked")
            sums = download(release.assets[SUMS_NAME], self.folder / f"{release.tag}-{SUMS_NAME}", token,
                            limit=1 << 20).read_text(encoding="utf-8", errors="replace")
            wanted = expected_hash(sums, name)
            if wanted is None:
                raise UpdateError(f"{SUMS_NAME} does not list {name}")
            path = download(release.assets[name], self.folder / name, token)
            if sha256(path) != wanted:
                path.unlink(missing_ok=True)
                raise UpdateError(f"{name} did not match its SHA-256 checksum, so it was deleted and not installed")
            if not self.is_idle():  # a task arrived during the download
                return "Downloaded; it installs as soon as the current task is finished."
            backup = backup_code(code_folder(), self.folder / f"rollback-{__version__}.zip") \
                if self.kind == "source" else None
            self._record_done(release, backup)
            self.ctx.audit.record("update.install", actor="updater", source="system",
                                  details={"from": __version__, "to": release.label, "kind": self.kind})
            if self.kind == "installer":
                self._run_installer(path)
            else:
                needs_packages = apply_source_zip(path, code_folder())
                if needs_packages:
                    self._install_packages()
                self._restart_source()
            return f"Installing DeskAgent {release.label}; it restarts by itself."
        except UpdateError as exc:
            self.status.error = str(exc)
            log.warning("Update failed: %s", exc)
            return f"The update was not installed: {exc}"
        finally:
            self._busy.release()

    def _fresh_release(self) -> Release | None:
        self.check()
        return self._release

    def _record_done(self, release: Release, backup: Path | None = None) -> None:
        done = Path(self.ctx.settings.resolved_data_dir) / DONE_FILE
        done.write_text(json.dumps({"from": __version__, "to": release.label, "notes": release.notes[:1500],
                                    "kind": self.kind, "backup": str(backup) if backup else None,
                                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}), encoding="utf-8")

    # going back (4.0)
    def roll_back(self, info: dict) -> str:
        """The new version failed its self-test: never install it again here, and go back to the one before."""
        failed = str(info.get("to") or __version__)
        skipped = self._skipped()
        if failed not in skipped:
            self.ctx.preferences.set(SKIP_KEY, (skipped + [failed])[-20:], "updater")
        previous = str(info.get("from") or "")
        self.ctx.audit.record("update.rollback", actor="updater", source="system",
                              details={"failed": failed, "back_to": previous})
        try:
            if info.get("kind", self.kind) == "source":
                backup = Path(str(info.get("backup") or ""))
                if not backup.is_file():
                    raise UpdateError("the copy of the previous version is missing")
                apply_source_zip(backup, code_folder())
                self._restart_source()
            else:
                release = release_by_tag(self.repo, f"v{previous}", self.token())
                name = asset_for(release, "installer")
                sums = download(release.assets[SUMS_NAME], self.folder / f"v{previous}-{SUMS_NAME}", self.token(),
                                limit=1 << 20).read_text(encoding="utf-8", errors="replace")
                path = download(release.assets[name], self.folder / name, self.token())
                if sha256(path) != expected_hash(sums, name):
                    raise UpdateError("the previous version's installer did not match its checksum")
                self._run_installer(path)
        except (UpdateError, KeyError, OSError) as exc:
            return (f"⚠️ DeskAgent {failed} failed its self-test, and going back to {previous} did not work: {exc}. "
                    "Install the previous version by hand.")
        return (f"⚠️ DeskAgent {failed} failed its self-test on this PC, so it is going back to {previous} and will "
                f"not install {failed} again.")

    def _run_installer(self, setup: Path) -> None:
        log_file = self.folder / "install.log"
        subprocess.Popen([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                          "/RELAUNCH", f"/LOG={log_file}"], **_detached())
        self._quit()

    def _install_packages(self) -> None:
        folder = code_folder()
        subprocess.run([_console_python(), "-m", "pip", "install", "--quiet", "-r", str(folder / "requirements.txt")],
                       cwd=folder, timeout=900, check=False,
                       **({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}))

    def _restart_source(self) -> None:
        env = dict(os.environ, DESKAGENT_RESTART_WAIT=str(os.getpid()))
        subprocess.Popen(restart_command("source"), cwd=code_folder(), env=env, **_detached())
        self._quit()

    def _quit(self) -> None:
        if self.quit_app is not None:
            self.quit_app()

    # the background check
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="deskagent-updater", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        if self._stop.wait(90):  # let DeskAgent finish starting first
            return
        while not self._stop.is_set():
            if self.ctx.preferences.get(CHECK_KEY, True):
                status = self.check()
                if status.available:
                    self._announce(status)
                    if self.ctx.preferences.get(AUTO_KEY, True):
                        self._install_when_idle()
            if self._stop.wait(CHECK_EVERY_HOURS * 3600):
                return

    _announced: str | None = None

    def _announce(self, status: Status) -> None:
        if self._announced == status.latest:
            return
        self._announced = status.latest
        auto = self.ctx.preferences.get(AUTO_KEY, True)
        self.notify(f"⬆️ DeskAgent {status.latest} is available (this PC has {status.current}). "
                    + ("It installs by itself as soon as no task is running." if auto
                       else "Send /update now to install it."))

    def _install_when_idle(self) -> None:
        while not self._stop.is_set():
            if self.is_idle():
                result = self.install(now=False)
                if result.startswith("Waiting:"):
                    return
                if not result.startswith("A task is running"):
                    if result.startswith("The update was not installed"):
                        self.notify(f"⚠️ {result}")
                    return
            if self._stop.wait(60):
                return


def backup_code(folder: Path, target: Path) -> Path:
    """A copy of the running version's code (not .venv, .env, data or Git), to go back to if the update fails."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in folder.rglob("*"):
            relative = path.relative_to(folder)
            if not path.is_file() or (relative.parts and relative.parts[0] in KEEP) or "__pycache__" in relative.parts:
                continue
            archive.write(path, relative.as_posix())
    return target


def finish_update(data_dir: Path, self_test=None) -> tuple[str | None, dict | None]:
    """After a restart: (message for you, or None) and, when the new version failed its self-test, what is needed
    to go back (the caller rolls back). The marker is read once."""
    done = Path(data_dir) / DONE_FILE
    if not done.is_file():
        return None, None
    try:
        info = json.loads(done.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    done.unlink(missing_ok=True)
    if parse_version(str(info.get("to", ""))) != parse_version(__version__):
        return f"⚠️ An update to {info.get('to')} was started, but DeskAgent is still on {__version__}.", None
    problems = self_test() if self_test is not None else []
    if problems:
        return "; ".join(problems)[:600], info
    notes = str(info.get("notes") or "").strip()
    return (f"✅ DeskAgent updated to {__version__} (from {info.get('from')}); its self-test passed."
            + (f"\n\nWhat's new:\n{notes[:1200]}" if notes else "")), None


def report_finished_update(data_dir: Path) -> str | None:
    """After a restart: what was updated (once)."""
    return finish_update(data_dir)[0]


def self_test(ctx, engine=None, desktop=None) -> list[str]:
    """What must work right after an update; an empty list means it passed."""
    problems = []
    try:
        with ctx.db.connection() as conn:
            conn.execute("SELECT COUNT(*) FROM tasks").fetchone()
    except Exception as exc:  # noqa: BLE001
        problems.append(f"the database cannot be read ({exc})")
    if engine is not None:
        try:
            from deskagent.ai.planner import Planner

            names = engine.registry.names()
            Planner(None, engine.registry, engine.home, engine.workspace)  # the AI's instructions can be built
            if len(names) < 20:
                problems.append(f"only {len(names)} tools are loaded")
            if desktop is not None and "desktop.open_app" not in names:
                problems.append("the desktop tools did not load")
        except Exception as exc:  # noqa: BLE001
            problems.append(f"the agent cannot plan ({exc})")
    if sys.platform == "win32" and desktop is None:
        problems.append("desktop control did not start")
    return problems


def wait_for_previous(pid_text: str | None, seconds: float = 60) -> None:
    """A restart after an update: wait for the old DeskAgent to close before taking over."""
    if not pid_text or not pid_text.isdigit():
        return
    pid = int(pid_text)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            import psutil

            if not psutil.pid_exists(pid):
                return
        except ImportError:
            return
        time.sleep(0.5)
