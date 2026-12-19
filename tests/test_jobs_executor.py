"""Executing a job: dispatch, state sequence, failure recording, cancellation.

The dispatch tests use a **fake backend registered through the real registry**, which is
the point: if the executor could only be tested against TELEMAC then the "no solver
branching in the core" rule (plan §12) would be untested, and the first thing to break it
would go unnoticed.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from axqua.core import registry
from axqua.core.capabilities import Capability, Support
from axqua.core.errors import SolverError
from axqua.core.registry import BackendSpec, BaseBackend, CapabilitySpec
from axqua.jobs import executor, results as results_mod, submit as submit_mod
from axqua.jobs.model import JobKind, JobState
from axqua.jobs.store import read_status


class RecordingBackend(BaseBackend):
    """Records what it was asked to do, and can be told to fail."""

    name = "faketelemac"

    def __init__(self) -> None:
        self.calls: list[tuple[str, Capability | None, dict]] = []
        self.fail_with: Exception | None = None
        self.exported: list[str] = []

    def check_environment(self, cfg) -> bool:
        return True

    def _record(self, verb, cfg, capability, ctx, kwargs):
        self.calls.append((verb, capability, dict(kwargs)))
        if self.fail_with is not None:
            raise self.fail_with
        if ctx is not None:
            ctx.progress(iteration=7)
        return {"verb": verb}

    def build(self, cfg, capability=None, *, ctx=None, **kw):
        return self._record("build", cfg, capability, ctx, kw)

    def run(self, cfg, capability=None, *, ctx=None, **kw):
        return self._record("run", cfg, capability, ctx, kw)

    def study(self, cfg, capability=None, *, ctx=None, **kw):
        return self._record("study", cfg, capability, ctx, kw)

    def postprocess(self, cfg, ctx):
        self.calls.append(("postprocess", None, {}))

    def extract_objective(self, cfg, ctx):
        return 0.0472

    def export_qgis_results(self, cfg, ctx):
        self.exported.append("called")
        return []


class _FakeSpec(BackendSpec):
    """A spec that hands back a live object.

    A subclass rather than a monkeypatch because ``BackendSpec`` is a *frozen* dataclass
    - which is itself the right design (a spec is metadata and should not be mutable),
    so the test bends to it.
    """

    #: Keyed by solver name so the fixture can swap the instance per test without
    #: touching the frozen spec.
    instances: dict[str, object] = {}

    def load(self):
        return self.instances[self.name]


@pytest.fixture
def fake_backend():
    """Register a fake solver under the telemac name, and clean up after.

    Through the *real* registry, so the executor's "no solver branching" rule is
    genuinely exercised rather than assumed.
    """
    backend = RecordingBackend()
    _FakeSpec.instances["telemac"] = backend
    spec = _FakeSpec(
        name="telemac", title="fake", config_key="telemac",
        capabilities={cap: CapabilitySpec(support=Support.SUPPORTED)
                      for cap in Capability},
        enabled=lambda cfg: True,
    )
    # Discovery is lazy. Asked before anything else has listed the backends, the real
    # one is not registered yet, "previous" is None, and the cleanup below then removes
    # TELEMAC for every test that follows - which is what happened whenever this file
    # ran before one that had populated the registry.
    registry.backends()
    previous = registry._REGISTRY.get("telemac")
    registry.register(spec, replace=True)
    yield backend
    _FakeSpec.instances.pop("telemac", None)
    if previous is not None:
        registry.register(previous, replace=True)
    else:                                            # pragma: no cover
        registry._REGISTRY.pop("telemac", None)


def _submit(cfg, kind, **kwargs):
    return submit_mod.submit_job(cfg, kind, validate_env=False, dry_run=True, **kwargs)


def _create(cfg, kind, **kwargs):
    spec = submit_mod.build_spec(cfg, kind, **kwargs)
    return submit_mod.create_job(cfg, spec)


# -------------------------------------------------------------------------- dispatch


@pytest.mark.parametrize("kind,verb", [
    (JobKind.PREPROCESSING, "build"),
    (JobKind.STEADY_RUN, "run"),
    (JobKind.MESH_CONVERGENCE, "study"),
    (JobKind.CALIBRATION, "study"),
])
def test_the_kind_decides_the_backend_verb(fake_case, fake_backend, kind, verb):
    jd = _create(fake_case, kind)
    assert executor.execute(jd) == 0
    assert fake_backend.calls[0][0] == verb


def test_a_successful_job_walks_the_whole_state_sequence(fake_case, fake_backend):
    jd = _create(fake_case, JobKind.STEADY_RUN)
    executor.execute(jd)
    status = read_status(jd)
    assert status.state is JobState.COMPLETED
    assert [h["state"] for h in status.history] == \
        ["QUEUED", "STARTING", "RUNNING", "POSTPROCESSING", "COMPLETED"]
    assert status.exit_code == 0


def test_progress_reaches_status_json(fake_case, fake_backend):
    jd = _create(fake_case, JobKind.STEADY_RUN)
    executor.execute(jd)
    progress = read_status(jd).progress
    assert progress.as_dict()["iteration"] == 7


def test_a_job_without_progress_events_still_shows_as_running(fake_case, fake_backend):
    """The state on disk is what the dashboard reads, and a calibration reports no
    progress for minutes: it stood there as STARTING until it had finished."""
    seen = {}
    jd = _create(fake_case, JobKind.CALIBRATION)

    def study(cfg, capability=None, *, ctx=None, **kw):
        seen["while_running"] = read_status(jd).state

    fake_backend.study = study
    fake_backend.postprocess = lambda cfg, ctx=None: seen.setdefault(
        "while_postprocessing", read_status(jd).state)
    executor.execute(jd)
    assert seen == {"while_running": JobState.RUNNING,
                    "while_postprocessing": JobState.POSTPROCESSING}


def test_a_second_job_of_the_case_waits_for_the_first(fake_case, fake_backend,
                                                      monkeypatch):
    """*Build*, then *Submit*, clicked one after the other: the run starts when the
    build is done, and says so while it waits."""
    import threading

    from axqua.jobs import workspace

    monkeypatch.setattr(workspace, "WAIT_POLL", 0.02)
    building, finish_build = threading.Event(), threading.Event()
    order = []

    def build(cfg, capability=None, *, ctx=None, **kw):
        order.append("build")
        building.set()
        finish_build.wait(10)

    fake_backend.build = build
    fake_backend.run = lambda cfg, capability=None, *, ctx=None, **kw: order.append("run")
    first = _create(fake_case, JobKind.PREPROCESSING)
    second = _create(fake_case, JobKind.STEADY_RUN)
    a = threading.Thread(target=executor.execute, args=(first,))
    a.start()
    building.wait(10)
    b = threading.Thread(target=executor.execute, args=(second,))
    b.start()
    waiting = None
    for _ in range(1000):
        waiting = read_status(second)
        if waiting is not None and waiting.phase.startswith("waiting for"):
            break
        finish_build.wait(0.01)
    finish_build.set()
    a.join(10)
    b.join(10)
    assert waiting.state is JobState.QUEUED
    assert waiting.phase == f"waiting for {first.job_id}"
    assert order == ["build", "run"]
    done = read_status(second)
    assert done.state is JobState.COMPLETED and done.phase == ""


def test_the_result_manifest_is_written_with_the_objective(fake_case, fake_backend):
    jd = _create(fake_case, JobKind.STEADY_RUN)
    executor.execute(jd)
    payload = json.loads(jd.results_json.read_text(encoding="utf-8"))
    assert payload["objective"] == pytest.approx(0.0472)
    assert payload["job_id"] == jd.job_id
    assert fake_backend.exported == ["called"]


def test_the_result_manifest_names_the_crs_of_the_case(fake_case, fake_backend):
    """A SELAFIN file carries no CRS, so whoever opens the result needs the case's."""
    jd = _create(fake_case, JobKind.STEADY_RUN)
    executor.execute(jd)
    payload = json.loads(jd.results_json.read_text(encoding="utf-8"))
    assert payload["crs_epsg"] == fake_case.crs_epsg == 25832
    assert results_mod.ResultManifest.from_dict(payload).crs_epsg == 25832


@pytest.mark.parametrize("stored", [None, "", "none", 0, -1])
def test_a_manifest_without_a_usable_crs_reads_as_none(stored):
    """Older jobs have no entry, and a broken one must not stop a result from opening."""
    assert results_mod.ResultManifest.from_dict({"crs_epsg": stored}).crs_epsg is None


def test_the_options_reach_the_backend(fake_case, fake_backend):
    jd = _create(fake_case, JobKind.STEADY_RUN, options={"ncsize": 6})
    executor.execute(jd)
    assert fake_backend.calls[0][2]["ncsize"] == 6


def test_the_process_count_of_the_job_reaches_the_backend(fake_case, fake_backend):
    """--np 1 was frozen in resources.mpi_processes and never read: TELEMAC got the case's 8 and a build without MPI refused them (the Windows test computer, 2026-11-09)."""
    jd = _create(fake_case, JobKind.STEADY_RUN, np=1)
    executor.execute(jd)
    assert fake_backend.calls[0][2]["ncsize"] == 1
    fake_backend.calls.clear()
    executor.execute(_create(fake_case, JobKind.STEADY_RUN, np=3, options={"ncsize": 6}))
    assert fake_backend.calls[0][2]["ncsize"] == 6                       # an option of the job wins
    fake_backend.calls.clear()
    executor.execute(_create(fake_case, JobKind.PREPROCESSING, np=3))
    assert "ncsize" not in fake_backend.calls[0][2]                      # a kind without a count gets none
    fake_backend.calls.clear()
    # a calibration runs every simulation on the job's count too (it had no ncsize until 1.7.1)
    executor.execute(_create(fake_case, JobKind.CALIBRATION, np=32))
    assert fake_backend.calls[0][2]["ncsize"] == 32


# --------------------------------------------------------------------------- failure


def test_a_solver_failure_is_recorded_with_its_stable_code(fake_case, fake_backend):
    fake_backend.fail_with = SolverError("telemac2d exited with code 1",
                                         return_code=1, component="telemac2d",
                                         remedy="Read the listing.")
    jd = _create(fake_case, JobKind.STEADY_RUN)
    assert executor.execute(jd) == 1
    status = read_status(jd)
    assert status.state is JobState.FAILED
    assert status.error["code"] == "axqua.solver"
    assert status.error["remedy"] == "Read the listing."
    assert status.exit_code == 1


def test_the_failure_is_in_the_runner_log_as_well(fake_case, fake_backend):
    """Plan §24 requires both: the record is what a GUI acts on, the log is what a
    person reads."""
    fake_backend.fail_with = SolverError("it went wrong", component="telemac2d")
    jd = _create(fake_case, JobKind.STEADY_RUN)
    executor.execute(jd)
    assert "it went wrong" in jd.runner_log.read_text(encoding="utf-8")


def test_an_unexpected_exception_is_labelled_honestly(fake_case, fake_backend):
    """Not mislabeled as a solver error - 'axqua did not anticipate this' is the
    truthful code."""
    fake_backend.fail_with = KeyError("surprise")
    jd = _create(fake_case, JobKind.STEADY_RUN)
    executor.execute(jd)
    assert read_status(jd).error["code"] == "axqua.unexpected"


def test_a_missing_file_gets_a_config_code_and_a_remedy(fake_case, fake_backend):
    fake_backend.fail_with = FileNotFoundError("no such file: geometry.slf")
    jd = _create(fake_case, JobKind.STEADY_RUN)
    executor.execute(jd)
    error = read_status(jd).error
    assert error["code"] == "axqua.config"
    assert "case-config.yml" in error["remedy"]


def test_a_postprocessing_failure_does_not_discard_a_successful_run(fake_case,
                                                                   fake_backend,
                                                                   monkeypatch):
    """Hours of solver time are worth more than a missing figure."""
    def explode(cfg, ctx):
        raise RuntimeError("the plot library fell over")
    monkeypatch.setattr(fake_backend, "postprocess", explode)

    jd = _create(fake_case, JobKind.STEADY_RUN)
    assert executor.execute(jd) == 0
    assert read_status(jd).state is JobState.COMPLETED
    payload = json.loads(jd.results_json.read_text(encoding="utf-8"))
    assert any("postprocess" in w for w in payload["summary"]["warnings"])


# ---------------------------------------------------------------------- cancellation


def test_a_cancel_request_present_before_the_start_settles_immediately(fake_case,
                                                                      fake_backend):
    jd = _create(fake_case, JobKind.STEADY_RUN)
    jd.cancel_request.write_text("{}", encoding="utf-8")
    assert executor.execute(jd) == 0
    assert read_status(jd).state is JobState.CANCELLED
    assert fake_backend.calls == []


def test_a_cancel_noticed_mid_run_ends_as_cancelled(fake_case, fake_backend,
                                                    monkeypatch):
    def cancel_midway(cfg, capability=None, *, ctx=None, **kw):
        jd_ = ctx.job_dir
        jd_.cancel_request.write_text("{}", encoding="utf-8")
        ctx.cancel.interval = 0.0        # do not wait for the poll window
        ctx.check_cancelled()
    monkeypatch.setattr(fake_backend, "run", cancel_midway)

    jd = _create(fake_case, JobKind.STEADY_RUN)
    assert executor.execute(jd) == 130
    status = read_status(jd)
    assert status.state is JobState.CANCELLED
    assert "CANCEL_REQUESTED" in [h["state"] for h in status.history]


def test_what_a_cancelled_job_recorded_is_in_its_result_manifest(fake_case, fake_backend,
                                                                monkeypatch, tmp_path):
    """A calibration stopped during its active learning records its report before the
    job ends as CANCELLED; without a manifest, *Load results* found nothing (the
    calibration video, 2026-12-15). A cancel that recorded nothing writes none."""
    report = tmp_path / "evidence.png"
    report.write_bytes(b"png")

    def stopped_with_a_report(cfg, capability=None, *, ctx=None, **kw):
        ctx.record("Calibration: evidence and relative entropy", report, kind="figure")
        ctx.job_dir.cancel_request.write_text("{}", encoding="utf-8")
        ctx.cancel.interval = 0.0
        ctx.check_cancelled()
    monkeypatch.setattr(fake_backend, "run", stopped_with_a_report)

    jd = _create(fake_case, JobKind.STEADY_RUN)
    assert executor.execute(jd) == 130
    assert read_status(jd).state is JobState.CANCELLED
    manifest = results_mod.read_manifest(jd)
    assert [e.name for e in manifest.entries] == [
        "Calibration: evidence and relative entropy"]

    def stopped_with_nothing(cfg, capability=None, *, ctx=None, **kw):
        ctx.job_dir.cancel_request.write_text("{}", encoding="utf-8")
        ctx.cancel.interval = 0.0
        ctx.check_cancelled()
    monkeypatch.setattr(fake_backend, "run", stopped_with_nothing)
    jd = _create(fake_case, JobKind.STEADY_RUN)
    assert executor.execute(jd) == 130
    assert not jd.results_json.exists()


# ------------------------------------------------------------------------ workspace


def test_a_build_lands_in_the_case_folders_where_the_run_looks_for_it(
        fake_case, fake_backend):
    """Build, then run, with no options, has to work: the run reads the case folder."""
    captured = {}
    original = Path(fake_case.model_dir)

    def capture(cfg, capability=None, *, ctx=None, **kw):
        captured["model_dir"] = Path(cfg.model_dir)
    fake_backend.build = capture

    jd = _create(fake_case, JobKind.PREPROCESSING)
    executor.execute(jd)
    assert captured["model_dir"] == original


def test_the_status_of_a_build_names_its_stage(fake_case, fake_backend):
    """The progress of a build stood at 0/5 from its first to its last second (2026-12-19)."""
    from axqua.logsetup import log_step

    seen = []

    def build(cfg, capability=None, *, ctx=None, **kw):
        for number, name in ((1, "clip DEM(s)"), (2, "generate mesh")):
            with log_step(f"stage {number}/5: {name}"):
                progress = read_status(ctx.job_dir).progress      # already written while the stage runs
                seen.append((progress.step, progress.n_steps, progress.step_name))
    fake_backend.build = build

    assert executor.execute(_create(fake_case, JobKind.PREPROCESSING)) == 0
    assert seen == [(1, 5, "clip DEM(s)"), (2, 5, "generate mesh")]


def test_a_build_can_still_be_kept_in_its_own_job_directory(fake_case, fake_backend):
    """``--workspace job``: a self-contained build, for a run that names it."""
    captured = {}

    def capture(cfg, capability=None, *, ctx=None, **kw):
        captured["model_dir"] = Path(cfg.model_dir)
    fake_backend.build = capture

    jd = _create(fake_case, JobKind.PREPROCESSING, workspace="job")
    executor.execute(jd)
    assert captured["model_dir"] == jd.simulation


def test_a_run_kind_stays_in_the_case_folders(fake_case, fake_backend):
    """A run hotstarts from a result already sitting in the case's model_dir; copying
    it would violate the large-data rule."""
    captured = {}
    original = Path(fake_case.model_dir)

    def capture(cfg, capability=None, *, ctx=None, **kw):
        captured["model_dir"] = Path(cfg.model_dir)
    fake_backend.run = capture

    jd = _create(fake_case, JobKind.STEADY_RUN)
    executor.execute(jd)
    assert captured["model_dir"] == original


# ---------------------------------------------------------------- the study question


def test_a_study_never_reads_stdin(fake_case, fake_backend, monkeypatch):
    """The executor always injects ``ask``, so the study's own stdin prompt is
    unreachable inside a job. Monkeypatched to raise, so a regression is loud."""
    import axqua.convergence as convergence

    def forbidden(*args, **kwargs):
        raise AssertionError("a detached job asked stdin a question")
    monkeypatch.setattr(convergence, "_default_ask", forbidden, raising=False)

    answers = {}

    def study(cfg, capability=None, *, ctx=None, **kw):
        answers["resume"] = ctx.ask("Reuse the 2 completed levels?")
        answers["extend"] = ctx.ask("Refine one level further?")
    fake_backend.study = study

    jd = _create(fake_case, JobKind.MESH_CONVERGENCE,
                 options={"answers": {"resume": True, "extend": True}})
    executor.execute(jd)
    assert answers == {"resume": True, "extend": True}
    assert "Refine one level further?" in jd.runner_log.read_text(encoding="utf-8")


# -------------------------------------------------------------------- the frozen job


def test_the_frozen_config_reloads_to_the_same_case(fake_case, fake_backend):
    """``input/case-config.yml`` is what the executor actually loads, so reloading it
    must give back the same case - same settings and, critically, the same **resolved**
    data paths.

    The last part is not automatic. ``dump_config`` writes a path relative to the file's
    own directory when it sits underneath it and absolute otherwise; a case whose geodata
    lives outside the job directory therefore has to come out absolute, or the frozen
    config would point at files inside the job that were never copied there.
    """
    from axqua.config import load_config
    from axqua.jobs.store import read_spec

    jd = _create(fake_case, JobKind.STEADY_RUN)
    reloaded = load_config(jd.frozen_config)

    assert reloaded.name == fake_case.name
    assert reloaded.boundaries.prescribed_flowrate == \
        fake_case.boundaries.prescribed_flowrate
    assert reloaded.hydrodynamics.duration == fake_case.hydrodynamics.duration
    # The geodata lives outside the job, so its path must have survived as an absolute
    # one rather than being rewritten into a directory that holds no data.
    assert Path(reloaded.geodata.boundary) == Path(fake_case.geodata.boundary)
    assert Path(reloaded.telemac.pysource) == Path(fake_case.telemac.pysource)

    # And the record agrees with the file about what was asked for.
    recorded = read_spec(jd).case["config"]
    assert recorded["boundaries"]["prescribed_flowrate"] == \
        fake_case.boundaries.prescribed_flowrate


def test_editing_the_case_afterwards_does_not_change_a_created_job(fake_case,
                                                                   fake_backend):
    jd = _create(fake_case, JobKind.STEADY_RUN)
    original = jd.frozen_config.read_text(encoding="utf-8")
    (Path(fake_case.config_dir) / "case-config.yml").write_text(
        "project:\n  name: rewritten\n", encoding="utf-8")
    assert jd.frozen_config.read_text(encoding="utf-8") == original


def test_the_submission_record_is_read_only(fake_case, fake_backend):
    jd = _create(fake_case, JobKind.STEADY_RUN)
    mode = jd.spec.stat().st_mode
    assert not mode & 0o222, "job.json should not be writable"


# ------------------------------------------------------------- architectural guards


def test_nothing_in_jobs_imports_a_solver_except_the_executor():
    """The job system is solver-agnostic; only the executor may dispatch to one, and
    only through the registry. Checked by reading the source, so a function-local
    import cannot slip through."""
    pattern = re.compile(r"(from|import)\s+axqua\.solvers")
    root = Path(sys.modules["axqua"].__file__).parent / "jobs"
    offenders = [p.relative_to(root) for p in root.rglob("*.py")
                 if p.name != "executor.py" and pattern.search(p.read_text("utf-8"))]
    assert offenders == []


def test_a_build_that_names_its_hotstart_prepares_no_seed(monkeypatch):
    """The build takes the result the job names in place of the seed, so preparing
    the seed anyway reported a result that was not used and, in a case without a 2D
    result, started a TELEMAC pre-run for nothing."""
    from types import SimpleNamespace

    from axqua import prerun
    from axqua.jobs.model import OpenFoamBuildOptions

    def _no_seed(*args, **kwargs):
        raise AssertionError("the seed must not be prepared")

    monkeypatch.setattr(prerun, "ensure_seed", _no_seed)
    steps = []
    ctx = SimpleNamespace(sink=SimpleNamespace(step=lambda name, **kw: steps.append(name)))
    spec = SimpleNamespace(kind=JobKind.OPENFOAM_BUILD,
                           options=OpenFoamBuildOptions(hotstart="coarse/depth-averaged.slf"))
    assert executor._pre_step(spec, object(), ctx) == {}
    assert steps == ["seed"]


@pytest.mark.parametrize("parallel", [False, True, None])
def test_a_telemac_without_mpi_runs_a_default_count_on_one_process(fake_case, monkeypatch,
                                                                    parallel):
    """The plugin's default (MPI processes 0) took the case's 8, which a TELEMAC built without MPI refused (the Windows test computer, 2026-11-09)."""
    from axqua.core import installation

    monkeypatch.setattr(installation, "_telemac_modules", lambda variables, checked: [
        installation.Module("parallel", "parallel runs", parallel, detail="no partel")])
    fake_case.telemac.n_processors = 8
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN)
    submit_mod._fit_processes_to_installation(spec, {}, explicit_np=None)
    assert spec.resources.mpi_processes == (1 if parallel is False else 8)


def test_the_fitted_count_is_written_into_the_runner_log_of_the_job(fake_case, monkeypatch,
                                                                    tmp_path):
    """``axqua logs`` and the job list read ``runner.log``; the warning of the submit was only on the stderr of the process that submitted (the Windows test computer, 2026-11-09)."""
    from axqua.core import installation

    monkeypatch.setattr(installation, "_telemac_modules", lambda variables, checked: [
        installation.Module("parallel", "parallel runs", False, detail="no partel")])
    monkeypatch.setattr(submit_mod, "_validate_and_capture", lambda *a, **k: {})
    monkeypatch.setattr(submit_mod, "_launch", lambda *a, **k: None)
    monkeypatch.setattr(submit_mod, "_index", lambda jd: None)
    fake_case.telemac.n_processors = 8
    jd = submit_mod.submit_job(fake_case, JobKind.STEADY_RUN, job_root=tmp_path / "jobs")
    text = jd.runner_log.read_text(encoding="utf-8")
    assert "WARNING axqua.jobs.submit: this TELEMAC runs on one process only" in text
    assert "instead of the 8 set for the case" in text
    assert json.loads(jd.spec.read_text(encoding="utf-8"))["resources"]["mpi_processes"] == 1


def test_a_telemac_in_wsl_is_looked_at_as_windows_reaches_it(fake_case, monkeypatch, tmp_path, as_windows):
    """Review of 2026-11-10: from Windows, the raw Linux PATH of a TELEMAC inside WSL found neither partel nor mpirun, so every WSL job was cut to one process."""
    from types import SimpleNamespace

    from axqua.core import installation

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name in ("partel", "mpirun"):
        (bin_ / name).write_text("")
    seen = {}

    def translated(variables, distro):
        seen["distro"] = distro
        return {"PATH": str(bin_), installation.SEEN_FROM_WINDOWS: "1"}

    as_windows(submit_mod)
    monkeypatch.setattr(installation, "seen_from_windows", translated)
    fake_case.telemac.n_processors = 8
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN)
    env = SimpleNamespace(kind=SimpleNamespace(value="wsl"), distro="Ubuntu", mpi_launcher="mpirun")
    submit_mod._fit_processes_to_installation(spec, {"PATH": "/usr/bin:/opt/telemac/bin"}, explicit_np=None, env=env)
    assert seen == {"distro": "Ubuntu"} and spec.resources.mpi_processes == 8


def test_the_mpi_launcher_of_the_profile_counts(fake_case, tmp_path):
    """A cluster's srun is no mpirun, and its TELEMAC runs in parallel all the same."""
    from types import SimpleNamespace

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name in ("partel", "srun"):
        (bin_ / name).write_text("")
        (bin_ / name).chmod(0o755)
    fake_case.telemac.n_processors = 16
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN)
    env = SimpleNamespace(kind=SimpleNamespace(value="posix"), distro=None, mpi_launcher="srun --mpi=pmix")
    submit_mod._fit_processes_to_installation(spec, {"PATH": str(bin_)}, explicit_np=None, env=env)
    assert spec.resources.mpi_processes == 16
    plain = SimpleNamespace(kind=SimpleNamespace(value="posix"), distro=None, mpi_launcher="mpirun")
    submit_mod._fit_processes_to_installation(spec, {"PATH": str(bin_)}, explicit_np=None, env=plain)
    assert spec.resources.mpi_processes == 1                 # without it: no MPI launcher, one process


def test_a_named_profile_without_a_count_leaves_it_to_the_case(fake_case):
    """Review of 2026-11-10: an entry of profiles.yml without mpi_processes read as 1, which won over the case's 16 once the executor ran the job's count."""
    from axqua.jobs.profiles import Profile

    fake_case.telemac.n_processors = 16
    profile = Profile.from_dict("cluster", {"solver": "telemac", "setup_script": "/opt/t/pysource.sh"})
    assert profile.mpi_processes == 0 and "mpi_processes" not in profile.as_dict()
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, profile=profile)
    assert spec.resources.mpi_processes == 16
    named = Profile.from_dict("cluster", {"solver": "telemac", "setup_script": "/opt/t/pysource.sh",
                                          "mpi_processes": 4})
    assert submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, profile=named).resources.mpi_processes == 4


def test_the_count_of_the_options_is_the_one_recorded(fake_case):
    """The plugin's MPI processes 4 ran on 4 while job.json said the case's 8 (the Windows test computer, 2026-11-11)."""
    fake_case.telemac.n_processors = 8
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, options={"ncsize": 4})
    assert spec.resources.mpi_processes == 4 and spec.options.ncsize == 4
    assert submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, np=2,
                                 options={"ncsize": 4}).resources.mpi_processes == 4
    assert submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, np=2,
                                 options={"ncsize": 0}).resources.mpi_processes == 2
    assert submit_mod.build_spec(fake_case, JobKind.STEADY_RUN).resources.mpi_processes == 8


def test_a_count_of_0_runs_the_count_that_is_recorded(fake_case):
    """Review of 2026-11-12: job.json said 2 for --np 2 --option ncsize=0, while the executor passed 0 on and TELEMAC ran on the environment's count."""
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, np=2, options={"ncsize": 0})
    assert spec.resources.mpi_processes == 2
    assert executor._with_processes(spec, spec.options.as_kwargs())["ncsize"] == 2
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, np=2, options={"ncsize": 4})
    assert executor._with_processes(spec, spec.options.as_kwargs())["ncsize"] == 4


def test_a_count_asked_for_with_the_job_is_refused_by_a_telemac_without_mpi(fake_case,
                                                                            monkeypatch):
    from axqua.core import errors, installation

    monkeypatch.setattr(installation, "_telemac_modules", lambda variables, checked: [
        installation.Module("parallel", "parallel runs", False, detail="no partel")])
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, np=4)
    with pytest.raises(errors.ConfigError, match="4 processes were asked for") as caught:
        submit_mod._fit_processes_to_installation(spec, {}, explicit_np=4)
    assert caught.value.subject == "np"
    spec = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, options={"ncsize": 2})
    with pytest.raises(errors.ConfigError, match="2 processes") as caught:
        submit_mod._fit_processes_to_installation(spec, {}, explicit_np=None)
    assert caught.value.subject == "ncsize"
    one = submit_mod.build_spec(fake_case, JobKind.STEADY_RUN, np=1)
    submit_mod._fit_processes_to_installation(one, {}, explicit_np=1)     # one is fine
    assert one.resources.mpi_processes == 1
    build = submit_mod.build_spec(fake_case, JobKind.PREPROCESSING, np=4)
    submit_mod._fit_processes_to_installation(build, {}, explicit_np=4)   # a build runs no solver


def test_a_job_whose_environment_fails_says_why():
    """It said only "not available on this machine"; the reason, a missing bare
    ``python`` (Ubuntu 26.04, 2026-12-10), was a DEBUG line of runner.log."""
    from types import SimpleNamespace

    from axqua.core import errors
    from axqua.jobs.executor import _check_environment

    backend = SimpleNamespace(check_environment=lambda cfg: False,
                              environment_problem="RuntimeError: python: command not found")
    with pytest.raises(errors.EnvironmentError) as caught:
        _check_environment(backend, None, SimpleNamespace(solver="telemac"))
    assert caught.value.message == ("the telemac environment is not available on this "
                                    "machine (RuntimeError: python: command not found)")
    quiet = SimpleNamespace(check_environment=lambda cfg: False)
    with pytest.raises(errors.EnvironmentError) as caught:
        _check_environment(quiet, None, SimpleNamespace(solver="openfoam"))
    assert caught.value.message.endswith("this machine")
