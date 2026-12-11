"""Development servers (e.g. `python -m http.server`, `npm run dev`) that keep running between steps.

Each server writes to its own log file. Checks only ever talk to this computer (localhost).
All servers are stopped when DeskAgent closes.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from deskagent.coding.runner import check_command, command_env, commands_visible, kill_tree, popen_flags, start_visible
from deskagent.core.errors import EnvironmentProblem, PermissionDenied

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
MAX_SERVERS = 5
NAME = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")


@dataclass
class DevServer:
    name: str
    project: Path
    argv: list[str]
    process: subprocess.Popen
    log_path: Path
    started: float

    @property
    def running(self) -> bool:
        return self.process.poll() is None


def check_local_url(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"http://{url}")
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() not in LOCAL_HOSTS:
        raise PermissionDenied("Only addresses on this computer (http://localhost:PORT/…) can be checked.")
    return parsed.geturl()


class DevServers:
    def __init__(self, log_dir: Path) -> None:
        self.log_dir = log_dir
        self._servers: dict[str, DevServer] = {}
        self._lock = threading.Lock()

    def list(self) -> list[DevServer]:
        with self._lock:
            return list(self._servers.values())

    def start(self, name: str, project: Path, argv: list[str]) -> DevServer:
        if not NAME.match(name):
            raise PermissionDenied("Server names use letters, numbers, dot, dash and underscore.")
        final = check_command(argv, project)
        with self._lock:
            old = self._servers.get(name)
            if old is not None and old.running:
                raise PermissionDenied(f"A server called '{name}' is already running. Stop it first.")
            if sum(s.running for s in self._servers.values()) >= MAX_SERVERS:
                raise PermissionDenied(f"At most {MAX_SERVERS} dev servers can run at once.")
            self.log_dir.mkdir(parents=True, exist_ok=True)
            log_path = self.log_dir / f"{name}.log"
            if commands_visible():  # Screen mode: the server runs in a window the user can see
                proc = start_visible(final, project, log_path, self.log_dir / f"{name}.exit", linger=5)
                server = DevServer(name, project, [Path(final[0]).name, *final[1:]], proc, log_path,
                                   time.monotonic())
                self._servers[name] = server
                return server
            log = open(log_path, "wb")
            try:
                proc = subprocess.Popen(final, cwd=project, env=command_env(project), stdin=subprocess.DEVNULL,
                                        stdout=log, stderr=subprocess.STDOUT, **popen_flags())
            except OSError as exc:
                raise EnvironmentProblem(f"Could not start the server: {exc}") from exc
            finally:
                log.close()
            server = DevServer(name, project, [Path(final[0]).name, *final[1:]], proc, log_path, time.monotonic())
            self._servers[name] = server
            return server

    def log_tail(self, name: str, chars: int = 3000) -> str:
        server = self._servers.get(name)
        if server is None or not server.log_path.exists():
            return ""
        return server.log_path.read_bytes()[-chars:].decode("utf-8", errors="replace")

    def stop(self, name: str) -> bool:
        with self._lock:
            server = self._servers.pop(name, None)
        if server is None:
            return False
        if server.running:
            kill_tree(server.process.pid)
        try:
            server.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        return True

    def stop_all(self) -> None:
        for name in [s.name for s in self.list()]:
            self.stop(name)


def http_check(url: str, *, expect_text: str = "", wait_seconds: float = 0, token=None) -> tuple[bool, str]:
    """GETs a local URL, retrying until it answers or wait_seconds pass."""
    url = check_local_url(url)
    deadline = time.monotonic() + max(0.0, min(wait_seconds, 120))
    last = ""
    while True:
        if token is not None:
            token.raise_if_cancelled()
        try:
            response = httpx.get(url, timeout=5, follow_redirects=False, trust_env=False)
            body = response.text[:2000]
            ok = response.status_code < 400 and (not expect_text or expect_text in response.text)
            last = f"HTTP {response.status_code} from {url}\n{body}"
            if ok:
                return True, last
            if response.status_code < 400 and expect_text:
                last = f"{last}\n(the text {expect_text!r} was not found)"
        except httpx.HTTPError as exc:
            last = f"No answer from {url}: {type(exc).__name__}"
        if time.monotonic() >= deadline:
            return False, last
        time.sleep(0.5)
