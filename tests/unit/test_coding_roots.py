from pathlib import Path

import pytest

from deskagent.coding import project as proj
from deskagent.coding.project import CodeSpace
from deskagent.coding.roots import CodeRoots, is_secret_file
from deskagent.core.errors import PermissionDenied


class Prefs(dict):
    def get(self, key, default=None):
        return super().get(key, default)

    def set(self, key, value, updated_by="system"):
        self[key] = value


@pytest.fixture
def roots(tmp_path):
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    return CodeRoots(Prefs(), tmp_path / "ws", tmp_path / "data", home, anywhere=False)  # the approved-folders rules


@pytest.fixture
def space(roots, tmp_path):
    return CodeSpace(roots, tmp_path / "ws" / ".backups" / "code", tmp_path / "data" / "servers")


def make(roots, name="app"):
    p = roots.roots()[0] / name
    p.mkdir(parents=True)
    return p


def test_default_root_is_created(roots, tmp_path):
    assert roots.roots() == [(tmp_path / "ws" / "projects").resolve()] and roots.roots()[0].is_dir()


@pytest.mark.parametrize("bad", ["/", "home", "home/..", "data", "data/sub", "home/AppData/Local/x"])
def test_bad_roots_refused(roots, tmp_path, bad):
    folder = Path("/") if bad == "/" else tmp_path / bad
    folder.mkdir(parents=True, exist_ok=True)
    with pytest.raises(PermissionDenied):
        roots.add(folder)


def test_add_and_remove_root(roots, tmp_path):
    code = tmp_path / "home" / "Documents" / "Code"
    (code / "site").mkdir(parents=True)
    roots.add(code)
    assert roots.project("site") == (code / "site").resolve()
    assert roots.remove(code) and code.resolve() not in roots.roots()
    with pytest.raises(PermissionDenied):
        roots.project(str(code / "site"))


def test_project_must_be_inside_a_root(roots, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    with pytest.raises(PermissionDenied, match="not inside"):
        roots.project(str(outside))
    with pytest.raises(PermissionDenied):
        roots.project(str(roots.roots()[0]))  # the root itself is not a project
    with pytest.raises(PermissionDenied, match="no project"):
        roots.project("missing")


@pytest.mark.parametrize("name", [".env", ".env.local", "server.pem", "id_rsa", "credentials.json", "x.key"])
def test_secret_files(name):
    assert is_secret_file(Path(name))


def test_env_example_is_not_secret():
    assert not is_secret_file(Path(".env.example"))


def test_file_rules(roots):
    p = make(roots)
    for bad in ("../x.py", ".env", "/etc/passwd"):
        with pytest.raises(PermissionDenied):
            roots.file(p, bad)
    for managed in (".git/config", ".venv/lib/x.py", "node_modules/a/index.js"):
        with pytest.raises(PermissionDenied):
            roots.file(p, managed, write=True)
    assert roots.file(p, "src\\a.py", write=True) == (p / "src" / "a.py").resolve()


def test_write_edit_backup(space, roots):
    p = make(roots)
    target = roots.file(p, "a.py", write=True)
    assert proj.write_file(space, p, target, "x = 1\ny = 2\n", overwrite=False) is None
    with pytest.raises(PermissionDenied, match="already exists"):
        proj.write_file(space, p, target, "z", overwrite=False)
    saved, line = proj.edit_file(space, p, target, "y = 2", "y = 3")
    assert line == 2 and target.read_text() == "x = 1\ny = 3\n" and saved.read_text() == "x = 1\ny = 2\n"
    with pytest.raises(PermissionDenied, match="not found"):
        proj.edit_file(space, p, target, "nope", "x")
    target.write_text("a\na\n")
    with pytest.raises(PermissionDenied, match="2 times"):
        proj.edit_file(space, p, target, "a", "b")


def test_edit_handles_windows_line_endings(space, roots):
    p = make(roots)
    target = p / "w.py"
    target.write_bytes(b"def f():\r\n    return 1\r\n")
    proj.edit_file(space, p, target, "def f():\n    return 1", "def f():\n    return 2")
    assert target.read_bytes() == b"def f():\r\n    return 2\r\n"


def test_list_read_search_skip_secrets_and_venv(roots):
    p = make(roots)
    (p / "main.py").write_text("print('hello')\nTOKEN = 'abc'\n")
    (p / ".env").write_text("TOKEN=supersecret\n")
    (p / ".venv" / "lib").mkdir(parents=True)
    (p / ".venv" / "lib" / "x.py").write_text("TOKEN\n")
    files, total = proj.list_files(p)
    assert total == 2 and any("hidden" in f for f in files) and not any(".venv" in f for f in files)
    hits = proj.search(p, "token")
    assert hits == ["main.py:2: TOKEN = 'abc'"]
    shown, n = proj.read_file(p / "main.py")
    assert n == 2 and shown.startswith("1| print")


def test_folder_named_appdata_outside_home_is_fine(tmp_path):
    """Windows puts pytest's temp folders under AppData\\Local\\Temp of the REAL home; only the user's own
    AppData (first folder below home) is private."""
    home = tmp_path / "home"
    home.mkdir()
    roots = CodeRoots(Prefs(), tmp_path / "AppData" / "Local" / "Temp" / "ws", tmp_path / "data", home)
    code = tmp_path / "AppData" / "Local" / "Temp" / "code"
    code.mkdir(parents=True)
    assert roots.add(code) == code.resolve()
    private = home / "AppData" / "Roaming" / "x"
    private.mkdir(parents=True)
    with pytest.raises(PermissionDenied):
        roots.add(private)


def test_any_normal_folder_can_be_a_project_when_reach_is_the_whole_pc(tmp_path):
    home = tmp_path / "home"
    (home / "Documents" / "loggy 3").mkdir(parents=True)
    (home / "AppData" / "Local" / "app").mkdir(parents=True)
    roots = CodeRoots(Prefs({"files.reach": "machine"}), tmp_path / "ws", tmp_path / "data", home)
    assert roots.project(str(home / "Documents" / "loggy 3")) == (home / "Documents" / "loggy 3").resolve()
    with pytest.raises(PermissionDenied):
        roots.project(str(home / "AppData" / "Local" / "app"))  # app data stays off-limits
    with pytest.raises(PermissionDenied):
        roots.project(str(home))  # the home folder itself is too broad
