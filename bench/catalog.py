"""Task catalogue: each task is a directory under ``bench/tasks/``. OWNER: module H.

Layout of ``bench/tasks/<id>/``::

    task.json          id, title, category (session-critical | git-state | control | hard-noisy | hard-bigdiff | hard-hidden-state), prompt, session_critical_facts
    repo/              the committed repository snapshot (the state before agent A started)
    staged/            optional overlay applied and `git add`-ed (agent A's staged work)
    wip/               optional overlay: agent A's *unstaged* partial work at the moment of the cut-off
    setup.sh           optional bash run last in the work dir (env HOPBENCH_TASK_DIR), e.g. to leave a merge conflict
    session.json       scripted session of agent A (see bench/session_script.py), ends in a usage limit
    accept/            hidden acceptance tests (never shown to the receiving agent)
    solution/          reference overlay used only to self-check the task and by the ``oracle`` agent
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

TASKS_DIR = Path(__file__).parent / "tasks"
CATEGORIES = (
    "session-critical",
    "git-state",
    "control",
    "hard-noisy",
    "hard-bigdiff",
    "hard-hidden-state",
)


@dataclass
class Task:
    id: str
    title: str
    category: str
    prompt: str
    critical_facts: list[str] = field(default_factory=list)
    path: Path = TASKS_DIR

    @property
    def repo_dir(self) -> Path:
        return self.path / "repo"

    @property
    def wip_dir(self) -> Path:
        return self.path / "wip"

    @property
    def staged_dir(self) -> Path:
        return self.path / "staged"

    @property
    def setup_script(self) -> Path:
        return self.path / "setup.sh"

    @property
    def solution_dir(self) -> Path:
        return self.path / "solution"

    @property
    def accept_file(self) -> Path:
        return self.path / "accept" / "test_accept.py"

    @property
    def session_file(self) -> Path:
        return self.path / "session.json"


def load_task(path: Path) -> Task:
    meta = json.loads((path / "task.json").read_text(encoding="utf-8"))
    if meta["category"] not in CATEGORIES:
        raise ValueError(f"{path.name}: unknown category {meta['category']!r}")
    return Task(
        id=meta["id"],
        title=meta["title"],
        category=meta["category"],
        prompt=meta["prompt"],
        critical_facts=list(meta.get("session_critical_facts", [])),
        path=path,
    )


def load_tasks(root: Path = TASKS_DIR, only: list[str] | None = None) -> list[Task]:
    """All tasks sorted by id; ``only`` filters by exact id or unique prefix (e.g. ``t03``)."""
    tasks = [load_task(p) for p in sorted(root.iterdir()) if (p / "task.json").exists()]
    if only:
        picked = [t for t in tasks if any(t.id == o or t.id.startswith(o) for o in only)]
        missing = [o for o in only if not any(t.id == o or t.id.startswith(o) for t in tasks)]
        if missing:
            raise KeyError(f"unknown task(s): {', '.join(missing)}")
        return picked
    return tasks
