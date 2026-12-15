"""The control panel (9.0, 15.0, 20.0): one page in your browser with this PC, your other PCs (through the team
folder), the current job, recent tasks, projects and recipes.

It is served by the local API, so it is reachable only from this computer (127.0.0.1). The page itself holds no
data; everything it shows comes from /panel/data, which needs the API token. "Open the control panel" in Settings
opens it with the token after the # in the address, which the browser never sends to any server.
"""

from __future__ import annotations

import platform
import re
import time
from pathlib import Path
from typing import Any

from deskagent import __version__


def pc_name(preferences) -> str:
    default = re.sub(r"[^a-z0-9]", "", platform.node().lower())[:12] or "pc"
    return str(preferences.get("telegram.pc_name", default) or default)


def panel_data(ctx, engine) -> dict[str, Any]:
    from deskagent.sessions import projects as pj
    from deskagent.sessions import team as tm

    job = None
    if engine is not None and getattr(engine, "current_task", None):
        try:
            task = ctx.tasks.get(engine.current_task)
            title = task.title
        except Exception:  # noqa: BLE001
            title = f"task #{engine.current_task}"
        started, asked = getattr(engine, "job_started", None), getattr(engine, "job_asked", None)
        problems = getattr(engine, "_problems", None)
        open_items = [f"#{p.number} {p.step[:80]}" for p in getattr(problems, "items", []) if not p.fixed][:8]
        job = {"id": engine.current_task, "title": title, "asked_minutes": asked,
               "minutes": round((time.monotonic() - started) / 60) if started else None,
               "step": getattr(engine, "current_step", None), "problems": open_items}
    state_word = "stopped"
    if engine is not None:
        state_word = "paused" if getattr(engine, "paused", False) else ("working" if job else "free")
    tasks = [{"id": t.id, "title": t.title, "status": t.status.value, "finished": t.finished_at,
              "result": (t.result_summary or t.error_message or "")[:240]} for t in ctx.tasks.list_tasks(limit=15)]
    projects = [{"name": p["name"], "status": p["status"], "day": min(p["next"] + 1, p["days"]), "days": p["days"],
                 "at": p["at"], "next": p["parts"][p["next"]] if p["next"] < len(p["parts"]) else ""}
                for p in (ctx.preferences.get(pj.ITEMS_KEY, {}) or {}).values()]
    recipes = sorted((ctx.preferences.get("telegram.recipes", {}) or {}).keys())
    from deskagent.sessions import lineup as lu

    lu_state = dict(lu.empty_state(), **(ctx.preferences.get(lu.STATE_KEY, {}) or {}))
    finished = {d["index"]: d for d in lu_state.get("done", [])}
    lineup = {"active": bool(lu_state.get("active")), "items": [
        {"name": name, "state": ("running" if lu_state.get("active") and i == lu_state.get("index") else
                                 ("done" if finished.get(i, {}).get("ok") else "did not finish") if i in finished
                                 else "waiting")}
        for i, name in enumerate(ctx.preferences.get(lu.ITEMS_KEY, []) or [])]}
    me = pc_name(ctx.preferences)
    pcs = [{"pc": me, "state": state_word, "task": job["title"] if job else None, "version": __version__, "away": False,
            "this": True}]
    if ctx.preferences.get(tm.ON_KEY, False) and ctx.preferences.get(tm.FOLDER_KEY) and ctx.secrets is not None:
        key = ctx.secrets.get(tm.KEY_NAME)
        if key:
            team = tm.Team(Path(ctx.preferences.get(tm.FOLDER_KEY)), key, me)
            pcs += [{"pc": s["pc"], "state": s.get("state"), "task": s.get("task"), "version": s.get("version"),
                     "away": s.get("away"), "this": False} for s in team.statuses() if s.get("pc") != me]
    return {"pc": me, "version": __version__, "state": state_word, "job": job,
            "tasks": tasks, "projects": projects, "recipes": recipes, "pcs": pcs, "lineup": lineup}


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>DeskAgent control panel</title>
<style>
:root{--bg:#0f1115;--card:#171a21;--line:#262b36;--text:#e7e9ee;--muted:#9aa3b2;--accent:#5b8cff;--ok:#3fb27f;
--warn:#e0a33a;--bad:#e05a5a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 "Segoe UI",system-ui,
sans-serif}header{display:flex;align-items:center;gap:12px;padding:16px 24px;border-bottom:1px solid var(--line)}
h1{font-size:18px;margin:0}.muted{color:var(--muted)}main{display:grid;grid-template-columns:repeat(auto-fit,
minmax(320px,1fr));gap:16px;padding:20px 24px}section{background:var(--card);border:1px solid var(--line);
border-radius:10px;padding:14px 16px}h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;
color:var(--muted);margin:0 0 10px}.row{display:flex;justify-content:space-between;gap:8px;padding:7px 0;
border-top:1px solid var(--line)}.row:first-of-type{border-top:0}.pill{font-size:12px;padding:1px 8px;
border-radius:99px;background:#232836}.working,.running,.planning{color:var(--accent)}.free,.completed,.active,.done{color:var(--ok)}
.failed,.cancelled,.away,.stopped{color:var(--bad)}.paused,.draft,.queued{color:var(--warn)}textarea{width:100%;
min-height:70px;background:#0f1218;color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px;
font:inherit}button{background:var(--accent);color:#fff;border:0;border-radius:8px;padding:7px 12px;font:inherit;
cursor:pointer}button.ghost{background:#232836;color:var(--text)}#err{color:var(--bad);padding:0 24px}
.bar{height:6px;background:#232836;border-radius:6px;overflow:hidden;margin:8px 0}.bar i{display:block;height:100%;
background:var(--accent)}
</style></head><body>
<header><h1>DeskAgent</h1><span class="muted" id="who"></span><span style="flex:1"></span>
<span class="muted" id="updated"></span></header>
<p id="err"></p>
<main>
<section><h2>Your PCs</h2><div id="pcs"></div></section>
<section><h2>Current job</h2><div id="job" class="muted">Nothing running.</div></section>
<section><h2>New task on this PC</h2><textarea id="text" placeholder="What should it do?"></textarea>
<p><label><input type="checkbox" id="screen" checked> on screen</label> <button id="send">Start</button></p></section>
<section><h2>Recent tasks</h2><div id="tasks"></div></section>
<section><h2>Projects</h2><div id="projects" class="muted"></div></section>
<section><h2>Saved projects</h2><div id="recipes" class="muted"></div></section>
<section><h2>Line-up</h2><div id="lineup" class="muted"></div></section>
</main>
<script>
const token = new URLSearchParams(location.hash.slice(1)).get("t") || "";
const hdr = {"Authorization": "Bearer " + token, "Content-Type": "application/json"};
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
async function api(path, body) {
  const r = await fetch(path, body === undefined ? {headers: hdr} : {method: "POST", headers: hdr,
    body: JSON.stringify(body)});
  if (!r.ok) throw new Error(r.status === 401 ? "Open the panel from DeskAgent's Settings (the token is missing)."
    : "DeskAgent answered " + r.status);
  return r.json();
}
function rows(items, f) { return items.length ? items.map(f).join("") : '<div class="muted">none</div>'; }
async function load() {
  try {
    const d = await api("/panel/data");
    document.getElementById("err").textContent = "";
    document.getElementById("who").textContent = d.pc + " · DeskAgent " + d.version;
    document.getElementById("updated").textContent = "updated " + new Date().toLocaleTimeString();
    document.getElementById("pcs").innerHTML = rows(d.pcs, p => `<div class="row"><span>${esc(p.pc)}${p.this ?
      ' <span class="pill">this PC</span>' : ""}<br><span class="muted">${esc(p.task || "")}</span></span>
      <span class="${p.away ? "away" : esc(p.state)}">${p.away ? "away" : esc(p.state)} · ${esc(p.version)}</span></div>`);
    const j = d.job;
    document.getElementById("job").innerHTML = !j ? "Nothing running." : `<div><b>#${j.id}</b> ${esc(j.title)}</div>
      ${j.asked_minutes ? `<div class="bar"><i style="width:${Math.min(100, 100 * j.minutes / j.asked_minutes)}%"></i>
      </div><div class="muted">${j.minutes} of ${j.asked_minutes} min</div>` : `<div class="muted">${j.minutes ?? 0}
      min</div>`}<div class="muted">${esc(j.step || "")}</div>${j.problems.length ? `<div>Fix-later: ${j.problems
      .map(esc).join("; ")}</div>` : ""}<p><button class="ghost" onclick="cancelTask(${j.id})">Cancel</button></p>`;
    document.getElementById("tasks").innerHTML = rows(d.tasks, t => `<div class="row"><span>#${t.id}
      ${esc(t.title)}<br><span class="muted">${esc(t.result)}</span></span><span class="${esc(t.status)}">
      ${esc(t.status)}</span></div>`);
    document.getElementById("projects").innerHTML = rows(d.projects, p => `<div class="row"><span>${esc(p.name)}
      <br><span class="muted">next: ${esc(p.next)}</span></span><span class="${esc(p.status)}">${esc(p.status)} · day
      ${p.day}/${p.days} at ${esc(p.at)}</span></div>`);
    document.getElementById("lineup").innerHTML = (d.lineup.active ? '<div class="working">running</div>' :
      '<div class="muted">stopped (start it with /lineup start)</div>') + rows(d.lineup.items, (it, i) =>
      `<div class="row"><span>${i + 1}. ${esc(it.name)}</span><span class="${it.state === "done" ? "done" :
      it.state === "running" ? "working" : it.state === "waiting" ? "queued" : "failed"}">${esc(it.state)}</span></div>`);
    document.getElementById("recipes").innerHTML = rows(d.recipes, r => `<div class="row"><span>${esc(r)}</span>
      <button class="ghost" onclick="runRecipe('${esc(r)}')">Run</button></div>`);
  } catch (e) { document.getElementById("err").textContent = e.message; }
}
async function cancelTask(id) { await api(`/tasks/${id}/cancel`, {}); load(); }
async function runRecipe(name) { await api(`/panel/recipe/${encodeURIComponent(name)}`, {}); load(); }
document.getElementById("send").onclick = async () => {
  const text = document.getElementById("text").value.trim();
  if (!text) return;
  await api("/tasks", {instruction: text, on_screen: document.getElementById("screen").checked});
  document.getElementById("text").value = ""; load();
};
load(); setInterval(load, 5000);
</script></body></html>"""
