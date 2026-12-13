"""Local API on 127.0.0.1 only, protected by a bearer token.

Lets your own scripts hand tasks to DeskAgent. It is never reachable from
other computers: the host is fixed and not configurable.
"""

from __future__ import annotations

import hmac
import secrets as pysecrets
import threading
from typing import Any, Literal

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from deskagent import __version__
from deskagent.bootstrap import AppContext
from deskagent.core.task_state import TERMINAL
from deskagent.orchestration.engine import AgentEngine
from deskagent.orchestration.task_service import TaskNotFound, TaskRecord
from deskagent.security.secrets import KnownSecret

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
ENABLED_KEY = "api.enabled"
PORT_KEY = "api.port"


class NewTask(BaseModel):
    instruction: str = Field(min_length=1, max_length=10_000)
    priority: int = Field(default=5, ge=1, le=10)
    mode: Literal["auto", "plan", "review"] = "auto"
    on_screen: bool = False


def task_json(task: TaskRecord) -> dict[str, Any]:
    return {"id": task.id, "title": task.title, "status": task.status.value, "source": task.source,
            "priority": task.priority, "mode": task.mode, "result": task.result_summary, "error": task.error_message,
            "created_at": task.created_at, "finished_at": task.finished_at}


def ensure_token(ctx: AppContext) -> str:
    if ctx.secrets is None:
        raise RuntimeError("Credential Manager unavailable: the local API cannot be secured.")
    token = ctx.secrets.get(KnownSecret.LOCAL_API_TOKEN)
    if not token:
        token = pysecrets.token_urlsafe(32)
        ctx.secrets.set(KnownSecret.LOCAL_API_TOKEN, token)
    return token


def create_api(ctx: AppContext, engine: AgentEngine | None) -> FastAPI:
    app = FastAPI(title="DeskAgent local API", version=__version__,
                  docs_url=None, redoc_url=None, openapi_url=None)

    def require_token(authorization: str = Header(default="")) -> None:
        expected = ctx.secrets.get(KnownSecret.LOCAL_API_TOKEN) if ctx.secrets else None
        if not expected or not hmac.compare_digest(authorization.encode(), f"Bearer {expected}".encode()):
            ctx.audit.record("api.auth", source="api", outcome="denied")
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or wrong token.")

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__,
                "engine": "running" if engine and engine.running else "stopped"}

    @app.post("/tasks", status_code=201, dependencies=[Depends(require_token)])
    def create_task(body: NewTask) -> dict[str, Any]:
        task = ctx.tasks.create_task(body.instruction, "api", priority=body.priority, requested_by="api",
                                     mode=body.mode, on_screen=body.on_screen)
        if engine is not None:
            engine.wake()
        return task_json(task)

    @app.get("/tasks", dependencies=[Depends(require_token)])
    def list_tasks(limit: int = 20) -> list[dict[str, Any]]:
        return [task_json(t) for t in ctx.tasks.list_tasks(limit=max(1, min(limit, 200)))]

    @app.get("/tasks/{task_id}", dependencies=[Depends(require_token)])
    def get_task(task_id: int) -> dict[str, Any]:
        try:
            task = ctx.tasks.get(task_id)
        except TaskNotFound:
            raise HTTPException(404, "No such task.") from None
        data = task_json(task)
        data["steps"] = [{"index": s["step_index"], "description": s["description"], "tool": s["tool_name"],
                          "status": s["status"], "observation": s["observation"]}
                         for s in ctx.tasks.steps(task_id)]
        return data

    @app.post("/tasks/{task_id}/cancel", dependencies=[Depends(require_token)])
    def cancel(task_id: int) -> dict[str, Any]:
        try:
            task = ctx.tasks.get(task_id)
        except TaskNotFound:
            raise HTTPException(404, "No such task.") from None
        if task.status in TERMINAL:
            raise HTTPException(409, f"Task is already {task.status.value}.")
        if engine is not None:
            engine.cancel(task_id, actor="api")
        return {"id": task_id, "cancel_requested": True}

    # ── the control panel (9.0, 15.0, 20.0) ──
    from fastapi.responses import HTMLResponse

    from deskagent.api.panel import PAGE, panel_data

    @app.get("/panel", response_class=HTMLResponse)
    def panel() -> str:
        return PAGE  # holds no data; everything comes from /panel/data with the token

    @app.get("/panel/data", dependencies=[Depends(require_token)])
    def panel_json() -> dict[str, Any]:
        return panel_data(ctx, engine)

    @app.post("/panel/recipe/{name}", status_code=201, dependencies=[Depends(require_token)])
    def run_recipe(name: str) -> dict[str, Any]:
        text = (ctx.preferences.get("telegram.recipes", {}) or {}).get(name.lower())
        if not text:
            raise HTTPException(404, "No such recipe.")
        task = ctx.tasks.create_task(text, "api", requested_by="panel", title=f"recipe: {name.lower()}",
                                     on_screen=bool(ctx.preferences.get("agent.screen_default", True)))
        if engine is not None:
            engine.wake()
        return task_json(task)

    return app


def panel_address(ctx) -> str:
    """The panel's address on this computer, with the token after # (never sent to the server)."""
    return f"http://{HOST}:{int(ctx.preferences.get(PORT_KEY, DEFAULT_PORT))}/panel#t={ensure_token(ctx)}"


class LocalApiServer:
    def __init__(self, app: FastAPI, port: int = DEFAULT_PORT) -> None:
        # log_config=None: no console logging setup (DeskAgent may run without a console).
        config = uvicorn.Config(app, host=HOST, port=port, log_config=None, access_log=False)
        self.server = uvicorn.Server(config)
        self.port = port
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.server.run, name="deskagent-api", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self.server.should_exit = True
        if self._thread:
            self._thread.join(timeout)

    @property
    def started(self) -> bool:
        return bool(self.server.started)
