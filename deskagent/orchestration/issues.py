"""The fix-later list: steps that failed during a task, kept so the task can carry on with the rest of the job and
come back to them at the end (3.0).

A failed step never ends a task by itself. It becomes a numbered problem here, the AI is told to carry on with
the parts that do not depend on it, and when the rest is done (or the time set aside for fixing arrives) the AI
gets the open problems back, one by one, to solve with a different approach. The final report lists what was
fixed along the way and what is still not solved.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Which argument says what a step was working on, so a later success on the same thing marks the problem fixed.
TARGET_KEYS = ("path", "file", "file_path", "project", "folder", "url", "window_title", "app", "name", "target")

RETRY = "retry"        # may work later or another way: retried in the fix-up phase
BLOCKED = "blocked"    # refused by a safety rule: never retried, another route is needed
DECLINED = "declined"  # you said no (or did not answer): never retried, never worked around


TEST_WORDS = ("unittest", "pytest", "nose2", "manage.py test", "npm test", "npm run test", "jest", "vitest")


def _command_text(arguments: dict) -> str:
    command = arguments.get("command")
    if isinstance(command, list):
        return " ".join(str(c) for c in command).strip().lower()
    return command.strip().lower() if isinstance(command, str) else ""


def is_test_run(tool: str, arguments: dict | None) -> bool:
    """Running the project's tests, whichever way it was written (task #82 tried six spellings of one test run)."""
    if tool == "code.run_tests":
        return True
    return tool in ("code.run", "desktop.run_in_terminal", "code.run_in_terminal") and \
        any(w in _command_text(arguments or {}) for w in TEST_WORDS)


def _project_key(arguments: dict) -> str:
    raw = str(arguments.get("project") or arguments.get("folder") or "").strip().strip('"').replace("/", "\\")
    return raw.rstrip("\\").rsplit("\\", 1)[-1].lower()


def target_of(arguments: dict | None, tool: str = "") -> str:
    """A short, comparable description of what a step acted on ("path=C:\\x\\a.py", "command=python -m unittest").
    Every test run of one project is the same thing ("tests=nyumba-rentals"), however the command was spelled; any
    other command is told apart by the command itself, not the project (task #82: one passing command marked five
    different failing ones as fixed)."""
    arguments = arguments or {}
    if is_test_run(tool, arguments):
        return f"tests={_project_key(arguments)}"
    command = _command_text(arguments)
    if command:
        return "command=" + command[:200]
    for key in TARGET_KEYS:
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            return f"{key}={value.strip().lower()[:200]}"
    return ""


def proves_tests_pass(tool: str, arguments: dict | None) -> bool:
    """Only a full test run that was required to pass shows the tests are fixed: not a run told that failing is
    fine, and not a run of one file (task #82: an allow_failure run of test_cli.py "fixed" the failing suite)."""
    arguments = arguments or {}
    if arguments.get("allow_failure") is True or arguments.get("require_pass") is False:
        return False
    if tool == "code.run_tests":
        return not str(arguments.get("path") or "").strip()
    words = _command_text(arguments).split()
    return not any(w.endswith(".py") or w.startswith("tests.") or "::" in w for w in words[1:])


def near_target(a: str, b: str) -> bool:
    """The same thing, or a corrected spelling of it (Documents/note.txt → Documents/notes.txt): only then does a
    redo right after a failure count as fixing it. Reading b.txt after a.txt failed fixes nothing."""
    if a == b:
        return True
    if not a or not b or a.split("=", 1)[0] != b.split("=", 1)[0]:
        return False
    from difflib import SequenceMatcher

    tail_a, tail_b = a.split("=", 1)[1].replace("\\", "/").rsplit("/", 1)[-1], \
        b.split("=", 1)[1].replace("\\", "/").rsplit("/", 1)[-1]
    return SequenceMatcher(None, tail_a, tail_b).ratio() >= 0.88


def _same_error(a: str, b: str) -> bool:
    return a.strip().lower()[:120] == b.strip().lower()[:120]


@dataclass
class Problem:
    number: int
    step: str
    tool: str
    target: str
    error: str
    kind: str = RETRY
    attempts: int = 1
    step_ids: list[int] = field(default_factory=list)
    fixed: bool = False
    how: str = ""
    gave_up: str = ""
    seen_at: int = 0            # the clock of its latest failure (20.0.3)
    claimed: bool = False       # the AI said "solved another way" but no step showed it
    exc: BaseException | None = field(default=None, repr=False, compare=False)

    @property
    def open(self) -> bool:
        return not self.fixed and not self.gave_up

    def line(self) -> str:
        tried = f" (tried {self.attempts} times)" if self.attempts > 1 else ""
        return f"#{self.number} {self.step[:140]} [{self.tool}] — {self.error[:220]}{tried}"


class ProblemList:
    """The task's numbered problems. Repeats of the same failure (same tool, same thing, same error) are counted
    on one problem instead of being listed again."""

    def __init__(self) -> None:
        self.items: list[Problem] = []
        self.clock = 0                                 # counts failures and successes, in order
        self.worked: list[tuple[int, str, str]] = []   # (clock, tool, target) of every step that worked

    # ───────── recording ─────────
    def add(self, step: str, tool: str, arguments: dict | None, error: str, kind: str = RETRY,
            step_id: int | None = None, exc: BaseException | None = None) -> Problem:
        target = target_of(arguments, tool)
        for problem in self.items:
            if problem.open and problem.target == target and (
                    target.startswith("tests=") or (problem.tool == tool and _same_error(problem.error, error))):
                # every failing run of the same tests is one problem, however it was spelled or whatever it said
                problem.attempts += 1
                self.clock += 1
                problem.seen_at = self.clock
                if step_id is not None:
                    problem.step_ids.append(step_id)
                return problem
        self.clock += 1
        problem = Problem(len(self.items) + 1, step, tool, target, error, kind,
                          step_ids=[step_id] if step_id is not None else [], seen_at=self.clock, exc=exc)
        self.items.append(problem)
        return problem

    def succeeded(self, tool: str, arguments: dict | None, step: str) -> list[Problem]:
        """A step worked: problems on the same tool and the same thing (or the same tool with no particular
        thing) count as fixed. Returns the problems this fixed."""
        target = target_of(arguments, tool)
        self.clock += 1
        self.worked.append((self.clock, tool, target))
        self.worked = self.worked[-500:]
        if target.startswith("tests=") and not proves_tests_pass(tool, arguments):
            return []
        fixed = []
        for problem in self.items:
            if problem.open and problem.kind == RETRY and problem.target == target and (
                    problem.tool == tool or target.startswith("tests=")):
                problem.fixed, problem.how = True, f"“{step[:120]}” worked"
                fixed.append(problem)
        return fixed

    @staticmethod
    def fix(problem: Problem, how: str) -> None:
        if problem.open:
            problem.fixed, problem.how = True, how[:160]

    def first_unsolved(self) -> Problem | None:
        return next((p for p in self.items if not p.fixed), None)

    def mark(self, fixed: list[int] | None = None, gave_up: dict[int, str] | list[int] | None = None) -> None:
        """What the AI reports after seeing the results: problems it solved, and problems it could not solve even
        with a different approach."""
        for number in fixed or []:
            problem = self.get(number)
            if problem is not None and problem.open:
                proof = self.proof_for(problem)
                if proof:
                    problem.fixed, problem.how = True, f"solved another way: {proof}"
                else:
                    problem.claimed = True  # task #87: ten problems "solved another way" that no step had solved
        reasons = gave_up if isinstance(gave_up, dict) else {n: "no other way worked" for n in (gave_up or [])}
        for number, why in reasons.items():
            problem = self.get(int(number))
            if problem is not None and problem.open:
                problem.gave_up = (why or "no other way worked")[:200]

    def proof_for(self, problem: Problem) -> str:
        """A step that worked after the problem's last failure and did the same kind of thing: the same tool, or
        the same file or address. "" when there is none, so the AI's word alone does not close a problem."""
        if problem.target.startswith("tests="):
            return ""  # only a passing full test run fixes failing tests (that is checked as steps run)
        for clock, tool, target in reversed(self.worked):
            if clock <= problem.seen_at:
                break
            if tool == problem.tool or (target and problem.target and near_target(target, problem.target)):
                return f"a later {tool} step worked"
        return ""

    def get(self, number: int) -> Problem | None:
        return next((p for p in self.items if p.number == number), None)

    # ───────── reading ─────────
    def open_items(self, kind: str | None = None) -> list[Problem]:
        return [p for p in self.items if p.open and (kind is None or p.kind == kind)]

    def to_retry(self) -> list[Problem]:
        return self.open_items(RETRY)

    def planner_note(self, fixing: bool) -> str:
        """The open problems, for the AI's next plan."""
        open_ = self.open_items()
        if not open_:
            return ""
        retry = [p for p in open_ if p.kind == RETRY]
        blocked = [p for p in open_ if p.kind != RETRY]
        lines = []
        if fixing and retry:
            lines.append("\n\nFIX-UP PHASE: the rest of the job is done (or the time for fixing has come). Solve these "
                         "problems now, one at a time. For each, first look at why it failed (desktop.look, read the "
                         "file, list the windows), then use a genuinely DIFFERENT approach from before, and check "
                         "the result. In your JSON add \"fixed\": [numbers] only for problems a step that WORKED "
                         "shows are solved (your word alone does not count: a claim with no such step is reported "
                         "as not solved), and \"gave_up\": {\"number\": \"reason\"} for any you cannot solve another way. "
                         "When none are left, finish (continue_after false).")
        elif retry:
            lines.append("\n\nProblems on the fix-later list (do NOT stop for them): carry on with the parts of the "
                         "job that do not depend on them. Only if your very next work needs one, try ONE different "
                         "way now; otherwise leave it, it is retried at the end. A problem tried 2 or more times "
                         "must not be tried again until the fix-up phase. If a result shows one is solved, add "
                         "\"fixed\": [numbers] to your JSON.")
        lines += [f"- {p.line()}" for p in retry[:15]]
        if blocked:
            lines.append("Never retry these, and do not reach the same result another way (a safety rule refused "
                         "them, or the user said no):")
            lines += [f"- {p.line()}" for p in blocked[:10]]
        return "\n".join(lines)

    def report(self) -> str:
        """For the final report: what was fixed along the way and what is still not solved."""
        if not self.items:
            return ""
        fixed = [p for p in self.items if p.fixed]
        left = [p for p in self.items if not p.fixed]
        parts = []
        if fixed:
            parts.append("Fixed along the way:\n" + "\n".join(f"- #{p.number} {p.step[:120]} ({p.how})"
                                                              for p in fixed[:15]))
        if left:
            lines = []
            for p in left[:15]:
                why = {BLOCKED: "not allowed", DECLINED: "you said no or did not answer"}.get(p.kind, p.gave_up)
                if p.claimed and not why:
                    why = "the AI said it was solved another way, but no later step shows it"
                lines.append(f"- #{p.number} {p.step[:120]}: {p.error[:200]}" + (f" ({why})" if why else ""))
            parts.append("Not solved:\n" + "\n".join(lines))
        return "\n\n".join(parts)

    def dump(self) -> list[dict]:
        """The open problems, to carry into a resumed task (4.0)."""
        return [{"step": p.step, "tool": p.tool, "target": p.target, "error": p.error[:400], "kind": p.kind,
                 "attempts": p.attempts} for p in self.items if p.open]

    def load(self, saved: list[dict] | None) -> None:
        for item in saved or []:
            try:
                self.items.append(Problem(len(self.items) + 1, str(item["step"]), str(item["tool"]),
                                          str(item.get("target", "")), str(item["error"]), str(item.get("kind", RETRY)),
                                          int(item.get("attempts", 1))))
            except (KeyError, TypeError, ValueError):
                continue

    def step_ids(self) -> set[int]:
        """Every failed step recorded here (each is named in the final report)."""
        return {step_id for p in self.items for step_id in p.step_ids}

    @property
    def unsolved(self) -> int:
        return sum(1 for p in self.items if not p.fixed)
