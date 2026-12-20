"""The plugin's view of jobs, and the polling policy that keeps it cheap.

A naive timer over a scratch volume with hundreds of jobs becomes its own performance
problem, so the policy is explicit (plan §18):

* **Poll only what is not terminal.** A COMPLETED job never changes again. Whether the row
  is on screen does not matter: the end of a job also changes the tabs and the workflow.
* **Stat before parse.** Compare ``status.json``'s mtime and skip the read when it has
  not moved. This is the single biggest saving, because most polls find nothing new -
  a solver that writes status every two seconds is still idle from the dashboard's point
  of view for the other 90% of the time.
* **Adapt the interval**: ~2 s while something is running and the dock is visible, ~30 s
  when it is hidden, and stop entirely when nothing is running.
* **Never poll the solver's own output.** Only ``status.json``.

Reading ``status.json`` directly rather than shelling out for every row is deliberate:
the file is the runner's published interface, it is written atomically, and a CLI call per
visible row per two seconds would be a process spawn storm. The CLI is used for the
things that need axqua's own judgment - reconciling a dead process, listing, and
every mutation.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TERMINAL_STATES = {"COMPLETED", "FAILED", "CANCELLED"}
#: QUEUED belongs here. It is neither terminal nor uninteresting: a job sits in it from
#: the moment it is submitted until the launcher picks it up, which is exactly when the
#: user is watching hardest. Leaving it out made ``interval_ms`` return "stop the timer"
#: for a dashboard whose only job had just been submitted, and the row then never moved
#: until somebody pressed Refresh.
ACTIVE_STATES = {"QUEUED", "STARTING", "RUNNING", "POSTPROCESSING", "CANCEL_REQUESTED"}

#: Poll intervals in milliseconds.
INTERVAL_ACTIVE_MS = 2000
INTERVAL_HIDDEN_MS = 30000
INTERVAL_IDLE_MS = 0            # 0 = stop the timer entirely


def _number(value: Any) -> float | None:
    """*value* as a float, or None if it is not a number.

    ``status.json`` is written by a solver-side process, and a crashed or half-written
    run can put ``null``, ``"n/a"`` or a string in a field the dashboard formats with
    ``:.4g``. That raises a TypeError inside a QTimer slot, with the table half painted
    and no traceback anywhere the user can see - so every numeric field is asked rather
    than assumed. Booleans are excluded on purpose: ``True`` is an int in Python, and
    "1.000 cells" would be a lie about a flag.
    """
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None      # NaN formats, but means nothing


@dataclass
class Job:
    """One row of the dashboard. Small by construction (plan §26)."""

    job_id: str
    root: Path
    kind: str = ""
    solver: str = ""
    case_name: str = ""
    #: The case file the job was submitted with.
    source: str = ""
    state: str = "QUEUED"
    created: str = ""
    updated: str = ""
    finished: str = ""
    phase: str = ""
    progress: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] = field(default_factory=dict)
    _mtime: float = 0.0

    # -- state --------------------------------------------------------------------
    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    @property
    def is_active(self) -> bool:
        return self.state in ACTIVE_STATES

    def belongs_to(self, case: str | Path | None) -> bool:
        """Whether the job was submitted with the case file *case*."""
        return bool(case and self.source) and os.path.realpath(self.source) == os.path.realpath(case)

    @property
    def status_path(self) -> Path:
        return self.root / "status.json"

    # -- display ------------------------------------------------------------------
    @property
    def progress_text(self) -> str:
        """One column, whatever the job kind is.

        This is why progress is typed per kind rather than flattened: a steady run has a
        simulated-time fraction, a convergence study has levels, and a calibration has an
        objective. A single set of columns would leave most of them empty.

        A job that waits for another job of its case says that first: its progress is
        still empty, and "run 0" beside STARTING reads as a job that hangs.
        """
        if self.phase.startswith("waiting for") and not self.is_terminal:
            return self.phase
        p = self.progress or {}
        kind = str(p.get("kind", ""))
        if kind == "solver_run":
            duration, time = _number(p.get("duration")), _number(p.get("simulated_time"))
            iteration = _number(p.get("iteration")) or 0
            if duration and time is not None:
                return f"{min(time / duration, 1.0) * 100:.0f}%  (it {iteration:.0f})"
            if time is not None:
                return f"t={time:.0f}s  it={iteration:.0f}"
        if kind == "ladder":
            done, total = p.get("levels_done", 0), p.get("levels_total")
            text = f"level {done}" + (f"/{total}" if total else "")
            if p.get("pending_question"):
                text += "  (question pending)"
            return text
        if kind == "calibration":
            # run = the parameter set; a calibration at several discharges runs each
            # set once per situation, so the situation and its place are shown too
            it, mx = p.get("iteration"), p.get("max_iterations")
            best = _number(p.get("best_objective"))
            text = f"run {it or 0}" + (f"/{mx}" if mx else "")
            if p.get("stage"):
                text += f", {p['stage']}"
            if p.get("flow"):
                k, n = p.get("flow_index"), p.get("n_flows")
                text += f", {p['flow']}" + (f" ({k}/{n})" if k and n else "")
            return text + (f"  best {best:.4g}" if best is not None else "")
        if kind == "preprocessing":
            return f"{p.get('step', 0)}/{p.get('n_steps', 5)} {p.get('step_name') or ''}".strip()
        if kind == "openfoam_build":
            cells = _number(p.get("cells"))
            if cells:
                return f"{int(cells):,} cells"
        return self.phase or ""

    @property
    def objective_text(self) -> str:
        best = _number((self.progress or {}).get("best_objective"))
        return f"{best:.4g}" if best is not None else "-"

    @property
    def error_text(self) -> str:
        if not self.error:
            return ""
        parts = [str(self.error.get("message") or "")]
        if self.error.get("remedy"):
            parts.append(str(self.error["remedy"]))
        return "\n".join(p for p in parts if p)

    # -- construction -------------------------------------------------------------
    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Job":
        """From ``axqua list --json``."""
        return cls(
            job_id=str(row.get("job_id") or ""),
            root=Path(str(row.get("root") or "")),
            kind=str(row.get("kind") or ""),
            solver=str(row.get("solver") or ""),
            case_name=str(row.get("case_name") or ""),
            source=str(row.get("source_config") or ""),
            state=str(row.get("state") or "QUEUED"),
            created=str(row.get("created") or ""),
            updated=str(row.get("updated") or ""),
            finished=str(row.get("finished") or ""),
        )

    def apply_status(self, payload: dict[str, Any]) -> bool:
        """Fold a ``status.json`` document in. True when anything visible changed."""
        before = (self.state, self.phase, json.dumps(self.progress, sort_keys=True))
        self.state = str(payload.get("state") or self.state)
        self.phase = str(payload.get("phase") or "")
        self.progress = dict(payload.get("progress") or {}) \
            if isinstance(payload.get("progress"), dict) else {}
        self.error = dict(payload.get("error") or {})
        self.updated = str(payload.get("updated") or self.updated)
        self.finished = str(payload.get("finished") or self.finished)
        after = (self.state, self.phase, json.dumps(self.progress, sort_keys=True))
        return before != after

    def refresh_from_disk(self) -> bool:
        """Re-read ``status.json``, but only if it moved.

        The mtime check is the polling policy's main saving: most polls of a running job
        find a file that has not been rewritten since the last one, and skipping the
        parse turns the poll into a single ``stat``.
        """
        path = self.status_path
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return False
        if mtime <= self._mtime:
            return False
        self._mtime = mtime
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # Caught mid-replace. The next poll will read the complete file; reporting
            # the job as broken here would be wrong and alarming.
            return False
        return self.apply_status(payload) if isinstance(payload, dict) else False


def step_jobs(phases: list[dict], jobs, case: str | Path) -> dict[str, Job]:
    """``step key -> job`` for the steps of a workflow whose job of *case* is running, waiting or failed.

    Several steps can be done by one kind of job: the model is built before the survey and again for the surveyed flow. A job belongs to the first step that is neither done nor waiting for a step that nothing works on. Where only one step has a kind of job, a running job belongs to it also before the earlier steps are done, because no button is locked. *jobs* are in the order of the job list, the newest first.
    """
    own = [job for job in jobs if job.belongs_to(case)]
    found: dict[str, Job] = {}
    at_work, taken = set(), set()
    steps = [step for phase in phases if phase.get("active") for step in phase["steps"]]
    shared = Counter(kind for step in steps for kind in set(step.get("jobs") or ()))
    for step in steps:
        if step["state"] not in ("open", "waiting"):
            continue
        early = not set(step.get("waits_for") or ()) <= at_work
        mine = [job for job in own if job.kind in (step.get("jobs") or ()) and not (early and (shared[job.kind] > 1 or not job.is_active))]
        job = next((job for job in mine if job.is_active and job.job_id not in taken), None)
        if job is not None:
            at_work.add(step["title"])
        elif mine and mine[0].state == "FAILED" and mine[0].job_id not in taken:
            job = mine[0]
        if job is not None:
            found[step["key"]] = job
            taken.add(job.job_id)
    return found


class JobTable:
    """The dashboard's model: jobs, and how often to look at them."""

    def __init__(self) -> None:
        self.jobs: list[Job] = []
        self._by_id: dict[str, Job] = {}

    def __len__(self) -> int:
        return len(self.jobs)

    def __iter__(self):
        return iter(self.jobs)

    def get(self, job_id: str) -> Job | None:
        return self._by_id.get(job_id)

    def replace(self, rows: list[dict]) -> None:
        """Rebuild from a ``list`` call, keeping live progress for jobs we already had.

        Preserving the in-memory progress matters: ``list`` reports the state but not the
        iteration count, so a naive replace would blank the progress column on every
        refresh and make a running job look stalled.
        """
        jobs, by_id = [], {}
        for row in rows:
            job = Job.from_row(row)
            existing = self._by_id.get(job.job_id)
            if existing is not None:
                job.progress = existing.progress
                job.phase = existing.phase
                job.error = existing.error
                job._mtime = existing._mtime
            jobs.append(job)
            by_id[job.job_id] = job
        self.jobs, self._by_id = jobs, by_id

    @property
    def has_active(self) -> bool:
        return any(job.is_active for job in self.jobs)

    def poll(self, visible_ids: list[str] | None = None) -> list[Job]:
        """Refresh the rows worth refreshing. Returns those that changed."""
        changed = []
        wanted = set(visible_ids) if visible_ids is not None else None
        for job in self.jobs:
            if job.is_terminal:
                continue                    # can never change again
            if wanted is not None and job.job_id not in wanted:
                continue                    # not on screen
            if job.refresh_from_disk():
                changed.append(job)
        return changed

    def interval_ms(self, *, visible: bool) -> int:
        """How long until the next poll - or zero, meaning stop."""
        if not self.has_active:
            return INTERVAL_IDLE_MS
        return INTERVAL_ACTIVE_MS if visible else INTERVAL_HIDDEN_MS
