"""A calibration stopped on request ends by itself and keeps its report.

The calibration video of 2026-12-15 stopped a calibration during its active learning, as
the docs tell users to do with ``until_converged``. The HydroBayesCal driver did not
listen to the cancel: ``axqua cancel`` ended the whole process tree after waiting, nothing
wrote the report of the iterations that had run, *Load results* found nothing, and the
friction table kept the values of the last run. Now a cancel stops the driver and its
simulations (:func:`axqua.hbc.stoppable`), and the TELEMAC backend writes the report of
what was saved and records it before the job ends as CANCELLED.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from axqua import bayescal, hbc
from axqua.core.environment import SolverEnvironment
from axqua.jobs.executor import JobCancelled

posix_only = pytest.mark.skipif(os.name == "nt", reason="process groups are POSIX")

DRIVER = """
import subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
Path("pids").write_text(f"{child.pid}\\n")
time.sleep(60)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:                                   # a zombie has ended; only its parent's wait is due
        state = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
    except OSError:
        return True
    return state != "Z"


def _driver(folder: Path, text: str) -> Path:
    driver = folder / "bal_driver.py"
    driver.write_text(text, encoding="utf-8")
    return driver


def _environment() -> SolverEnvironment:
    environment = SolverEnvironment(kind="posix")
    environment.assume_entered = True       # a bare shell, no setup script to source
    return environment


@posix_only
def test_a_cancel_stops_the_driver_and_what_it_started(tmp_path, monkeypatch):
    monkeypatch.setattr(hbc, "DRIVER_STOP_GRACE", 3.0)
    driver = _driver(tmp_path, DRIVER)
    pids = tmp_path / "pids"
    asked = []

    def should_stop() -> bool:
        asked.append(time.monotonic())
        return pids.exists() and len(asked) > 4

    start = time.monotonic()
    with hbc.stoppable(should_stop), pytest.raises(hbc.DriverStopped):
        hbc.launch_driver(_environment(), driver, tmp_path / "config.py")
    assert time.monotonic() - start < 30
    child = int(pids.read_text())
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(child)                # the simulation the driver started is gone too


@posix_only
def test_without_a_stop_the_driver_runs_to_its_end(tmp_path):
    driver = _driver(tmp_path, "import sys; sys.exit(3)\n")
    assert hbc.launch_driver(_environment(), driver, tmp_path / "config.py") == 3
    with hbc.stoppable(lambda: False):
        assert hbc.launch_driver(_environment(), driver, tmp_path / "config.py") == 3


class _Ctx:
    def __init__(self) -> None:
        self.recorded: list[tuple[str, Path]] = []

    def should_stop(self) -> bool:
        return True

    def record(self, name, path, **_kwargs) -> None:
        if Path(path).exists():
            self.recorded.append((name, Path(path)))


def _case(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(calibration_dir=tmp_path / "calibration-validation")


def test_a_stopped_calibration_records_the_report_of_what_was_saved(tmp_path,
                                                                     monkeypatch):
    from axqua.solvers.telemac import backend

    cfg = _case(tmp_path)
    folder = cfg.calibration_dir / bayescal.MULTIFLOW
    monkeypatch.setattr(bayescal, "calibration_situations", lambda c: ["August 2026"])

    def report(c, where):
        out = Path(where) / "report"
        out.mkdir(parents=True)
        for name in ("evidence.png", "posteriors.png", "roughness-zones-calibrated.gpkg"):
            (out / name).write_bytes(b"x")
        return {"evidence": out / "evidence.png"}
    monkeypatch.setattr(bayescal, "report", report)

    ctx = _Ctx()
    with pytest.raises(JobCancelled):
        with backend._stoppable_calibration(cfg, ctx, report=True):
            raise hbc.DriverStopped("stopped")
    names = [name for name, _ in ctx.recorded]
    assert "Calibration: evidence and relative entropy" in names
    assert "Calibrated roughness zones" in names
    assert all(path.parent == folder / "report" for _, path in ctx.recorded)


def test_a_stop_before_anything_was_saved_records_no_report(tmp_path, monkeypatch):
    """A stop during the initial design: HydroBayesCal has saved no iteration yet."""
    from axqua.solvers.telemac import backend

    monkeypatch.setattr(bayescal, "calibration_situations", lambda c: [])
    monkeypatch.setattr(bayescal, "report", lambda c, where: {})
    ctx = _Ctx()
    with pytest.raises(JobCancelled):
        with backend._stoppable_calibration(_case(tmp_path), ctx, report=True):
            raise hbc.DriverStopped("stopped")
    assert ctx.recorded == []


def test_the_stop_reaches_the_driver_only_inside_a_job(tmp_path):
    """Outside a job (a case script) there is no cancel to listen to."""
    from axqua.solvers.telemac import backend

    with backend._stoppable_calibration(_case(tmp_path), None, report=True):
        assert hbc._STOP.get() is None
    ctx = _Ctx()
    with backend._stoppable_calibration(_case(tmp_path), ctx, report=True):
        assert hbc._STOP.get() == ctx.should_stop
    assert hbc._STOP.get() is None
