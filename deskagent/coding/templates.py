"""Starter projects. Each one comes with a test that passes, so the agent starts from green."""

from __future__ import annotations

import re
from pathlib import Path

from deskagent.coding.roots import PROJECT_NAME
from deskagent.core.errors import PermissionDenied

GITIGNORE = """.venv/
venv/
__pycache__/
*.pyc
.pytest_cache/
node_modules/
dist/
build/
.env
.env.*
!.env.example
*.log
"""


def _module(name: str) -> str:
    module = re.sub(r"\W+", "_", name.lower()).strip("_") or "app"
    return "app_" + module if module[0].isdigit() else module


def _python(name: str) -> dict[str, str]:
    mod = _module(name)
    return {
        f"{mod}/__init__.py": "",
        f"{mod}/main.py": ('"""Entry point."""\n\n\ndef greet(name: str) -> str:\n'
                           '    return f"Hello, {name}!"\n\n\nif __name__ == "__main__":\n'
                           '    print(greet("world"))\n'),
        "tests/test_main.py": (f"from {mod}.main import greet\n\n\ndef test_greet():\n"
                               '    assert greet("Ann") == "Hello, Ann!"\n'),
        "pyproject.toml": (f'[project]\nname = "{name}"\nversion = "0.1.0"\nrequires-python = ">=3.10"\n\n'
                           '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = ["."]\n'),
        "requirements.txt": "pytest\n",
        "README.md": f"# {name}\n\nRun: `python -m {mod}.main`\n\nTest: `python -m pytest`\n",
    }


def _fastapi(name: str) -> dict[str, str]:
    return {
        "app/__init__.py": "",
        "app/main.py": ('"""FastAPI application."""\n\nfrom fastapi import FastAPI\n\napp = FastAPI(title="'
                        + name + '")\n\n\n@app.get("/health")\ndef health() -> dict:\n'
                        '    return {"status": "ok"}\n'),
        "tests/test_health.py": ("from fastapi.testclient import TestClient\n\nfrom app.main import app\n\n\n"
                                 "def test_health():\n    response = TestClient(app).get(\"/health\")\n"
                                 "    assert response.status_code == 200\n"
                                 "    assert response.json() == {\"status\": \"ok\"}\n"),
        "pyproject.toml": (f'[project]\nname = "{name}"\nversion = "0.1.0"\nrequires-python = ">=3.10"\n\n'
                           '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = ["."]\n'),
        "requirements.txt": "fastapi\nuvicorn\nhttpx\npytest\n",
        "README.md": (f"# {name}\n\nRun: `python -m uvicorn app.main:app --reload`\n\n"
                      "Test: `python -m pytest`\n"),
    }


def _static(name: str) -> dict[str, str]:
    return {
        "index.html": ('<!DOCTYPE html>\n<html lang="en">\n<head>\n  <meta charset="utf-8">\n'
                       '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
                       f'  <title>{name}</title>\n  <link rel="stylesheet" href="styles.css">\n</head>\n<body>\n'
                       f'  <main>\n    <h1>{name}</h1>\n    <p id="message">Hello!</p>\n  </main>\n'
                       '  <script src="script.js"></script>\n</body>\n</html>\n'),
        "styles.css": ("body { font-family: system-ui, sans-serif; margin: 0; padding: 2rem; }\n"
                       "main { max-width: 48rem; margin: 0 auto; }\n"),
        "script.js": "document.getElementById('message').textContent = 'Hello from script.js';\n",
        "README.md": f"# {name}\n\nPreview: `python -m http.server 8000` then open http://localhost:8000\n",
    }


def _node(name: str) -> dict[str, str]:
    package = re.sub(r"[^a-z0-9._-]", "-", name.lower())
    return {
        "package.json": ('{\n  "name": "' + package + '",\n  "version": "0.1.0",\n  "type": "module",\n'
                         '  "scripts": {\n    "start": "node index.js",\n    "test": "node --test"\n  }\n}\n'),
        "index.js": ("export function greet(name) {\n  return `Hello, ${name}!`;\n}\n\n"
                     "if (import.meta.url === `file://${process.argv[1]}`) console.log(greet('world'));\n"),
        "test/index.test.js": ("import { test } from 'node:test';\nimport assert from 'node:assert/strict';\n"
                               "import { greet } from '../index.js';\n\n"
                               "test('greet', () => {\n  assert.equal(greet('Ann'), 'Hello, Ann!');\n});\n"),
        "README.md": f"# {name}\n\nRun: `npm start`\n\nTest: `npm test`\n",
    }


TEMPLATES = {"python": _python, "fastapi": _fastapi, "static": _static, "node": _node, "empty": lambda n: {
    "README.md": f"# {n}\n"}}


def create(root: Path, name: str, kind: str) -> tuple[Path, list[str]]:
    if not PROJECT_NAME.match(name or ""):
        raise PermissionDenied("Project names use letters, numbers, dot, dash and underscore (max 64), "
                               "starting with a letter or number.")
    if kind not in TEMPLATES:
        raise PermissionDenied(f"Unknown template '{kind}'. Choose: {', '.join(TEMPLATES)}.")
    project = (root / name).resolve()
    if project.exists() and any(project.iterdir()):
        raise PermissionDenied(f"{project} already exists and is not empty. Pick another name.")
    files = {".gitignore": GITIGNORE, **TEMPLATES[kind](name)}
    for rel, content in files.items():
        path = project / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
    return project, sorted(files)
