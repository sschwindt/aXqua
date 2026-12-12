"""Turning a case configuration into a job, and starting it detached.

Submission does three things, in an order chosen so that a failure never leaves a
half-started job behind:

1. **Freeze.** The resolved configuration is written into the job directory, both as the
   record in ``job.json`` and as a loadable ``input/case-config.yml``. From that moment
   the job is reproducible from its own directory and immune to later edits of the case -
   which is the whole reason ``job.json`` stores the configuration rather than a path to
   it (plan §3).
2. **Validate.** The solver environment is probed *before* anything is launched, because
   "the setup script is wrong" discovered at submit time is a message, while the same
   fact discovered inside a detached process is an archaeology exercise.
3. **Launch**, and only then record the handle.

The environment is captured here, once, and handed to the launcher as a dict - the first
real use of :meth:`SolverEnvironment.capture`. That is what keeps a shell out of the job's
process tree.
"""

from __future__ import annotations

import getpass
import logging
import os
import socket
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from axqua.core import errors
from axqua.core.environment import ENTERED_MARKER
from axqua.core.installation import OPENFOAM_GPU, TELEMAC_GPU
from axqua.jobs import ids, index, launcher as launcher_mod, paths, profiles
from axqua.jobs.model import (KIND_META, JobKind, JobSpec, JobState, JobStatus,
                                  Resources, Workspace, parse_kind)
from axqua.jobs.paths import JobDir
from axqua.jobs.store import write_spec, write_status

log = logging.getLogger("axqua.jobs.submit")

__all__ = ["build_spec", "create_job", "gpu_profile", "submit_job"]


def build_spec(cfg: Any, kind: str | JobKind, *, profile: profiles.Profile | None = None,
               job_id: str | None = None, options: dict[str, Any] | None = None,
               np: int | None = None, workspace: str | None = None,
               source_job: str | None = None, launcher: str = "auto",
               source_config: str | os.PathLike | None = None) -> JobSpec:
    """Assemble the immutable submission record. Writes nothing."""
    from axqua.config import config_to_dict

    kind = kind if isinstance(kind, JobKind) else parse_kind(kind)
    meta = KIND_META[kind]
    job_options = meta.options.from_dict(options or {})
    gpu = gpu_profile(cfg, kind, job_options, profile)
    # a job on the GPU records the installation it computes with
    profile = gpu or profile or profiles.implicit(cfg, meta.solver)
    job_id = job_id or ids.make_job_id(getattr(cfg, "name", "case"), meta.slug)

    # Process count, most specific wins, and the *resolved* number is frozen - so a job
    # rerun a year later uses what it actually used, not what the profile says today.
    # A count among the options of the job (the plugin's MPI processes, 0 meaning unset) wins in the executor, so it is the one recorded: job.json said the case's 8 for a run on 4 (the Windows test computer, 2026-11-11).
    asked = getattr(job_options, "ncsize", None) or getattr(job_options, "n_processors", None)
    configured = getattr(getattr(cfg, meta.solver, None), "n_processors", None)
    # one process on the GPU for OpenFOAM; TELEMAC's runs in finite volumes take one when
    # they start (axqua.env), its other runs compute on the cores of this count
    mpi = 1 if gpu is not None and gpu.solver == OPENFOAM_GPU else \
        (asked or np or profile.mpi_processes or configured or 1)

    env = profile.solver_environment()
    return JobSpec(
        job_id=job_id,
        kind=kind,
        solver=meta.solver,
        solver_profile=profile.name,
        created_by={
            "user": _user(), "host": socket.gethostname(),
            "axqua": _version(), "argv": list(sys.argv[1:]),
        },
        case={
            "name": getattr(cfg, "name", "case"),
            "source_config": str(source_config) if source_config else None,
            "config": config_to_dict(cfg),
        },
        environment={
            "kind": str(env.kind),
            "setup_script": str(env.setup_script) if env.setup_script else None,
            "shell": env.shell,
            "distro": env.distro,
            "mpi_launcher": env.mpi_launcher,
            "overrides": dict(env.overrides),
            "postprocess": list(profile.postprocess),
        },
        resources=Resources(mpi_processes=int(mpi),
                            working_root=str(profile.working_root)
                            if profile.working_root else None),
        workspace=Workspace.from_dict({"mode": workspace or meta.workspace_default,
                                       "source_job": source_job}),
        options=job_options,
        launcher={"requested": launcher or "auto"},
    )


def create_job(cfg: Any, spec: JobSpec, *, job_root: str | os.PathLike | None = None
               ) -> JobDir:
    """Claim the directory and freeze the inputs. Nothing is launched."""
    from axqua.config import dump_config

    root = paths.job_root(explicit=job_root,
                          profile_root=spec.resources.working_root,
                          config_root=getattr(cfg, "job_root", None))
    jd = _claim(root, spec)
    jd.input.mkdir(parents=True, exist_ok=True)

    # A loadable copy beside the record. The record is what the job *was*; this is what
    # the executor actually loads, and a test asserts the two agree.
    dump_config(cfg, jd.frozen_config, base=jd.input)
    write_spec(jd, spec)
    write_status(jd, JobStatus.initial(spec))
    log.info("created job %s in %s", spec.job_id, jd.root)
    return jd


def _claim(root: Path, spec: JobSpec) -> JobDir:
    """Create the directory, redrawing the id on the (very unlikely) collision."""
    for attempt in range(ids.MAX_REDRAWS):
        candidate = JobDir(root / spec.job_id)
        try:
            return candidate.create()
        except FileExistsError:
            if attempt + 1 >= ids.MAX_REDRAWS:
                break
            date, slug, _tail = ids.parse_job_id(spec.job_id)
            spec.job_id = ids.make_job_id(slug, when=date)
            log.debug("job id collision; redrawing as %s", spec.job_id)
    raise errors.ConfigError(
        f"could not claim a job directory under {root}",
        subject="job_root",
        remedy="Check that the job root is writable.",
    )


def submit_job(cfg: Any, kind: str | JobKind, *,
               profile: profiles.Profile | None = None,
               options: dict[str, Any] | None = None,
               job_root: str | os.PathLike | None = None,
               np: int | None = None, workspace: str | None = None,
               source_job: str | None = None, launcher: str = "auto",
               source_config: str | os.PathLike | None = None,
               validate_env: bool = True, dry_run: bool = False) -> JobSpec | JobDir:
    """Freeze, validate, launch. Returns the :class:`JobDir`, or the spec on a dry run."""
    refuse = getattr(cfg, "refuse_if_imported", None)
    if callable(refuse):
        refuse(f"the job {str(kind)!r}")
    spec = build_spec(cfg, kind, profile=profile, options=options, np=np,
                      workspace=workspace, source_job=source_job, launcher=launcher,
                      source_config=source_config)
    if dry_run:
        # A preview: the plugin shows exactly what would be submitted without leaving a
        # directory behind for the user to clean up.
        return spec

    gpu = gpu_profile(cfg, spec.kind, spec.options, profile)
    named = profile if profile is not None and profile is not gpu \
        and profile.solver not in (OPENFOAM_GPU, TELEMAC_GPU) else None
    resolved = named or profiles.implicit(cfg, spec.solver)
    if gpu is not None and gpu.solver == TELEMAC_GPU:
        # every TELEMAC run of the job enters the build for the GPU, which also runs
        # what has no kernels there on the cores: its environment is the job's own
        _require_gpu_script(gpu)
        resolved = gpu
    env = resolved.solver_environment()
    captured: dict[str, str] = {}
    with collect_warnings() as warned:
        if validate_env and spec.meta.needs_environment:
            if gpu is not None and gpu.solver == OPENFOAM_GPU:
                # The installation the run computes with is the one checked, so a job
                # on the GPU is refused before anything starts if that cannot run it,
                # and not because the installation for the cores is missing (code
                # review of 2026-12-09). The job's own environment stays that of the
                # cores, which converts the result to VTK; the run sources its own.
                _check_gpu_profile(gpu, spec)
                captured = _captured_quietly(resolved)
            else:
                captured = _validate_and_capture(resolved, env, spec)
                _fit_processes_to_installation(spec, captured, explicit_np=np, env=env)

    jd = create_job(cfg, spec, job_root=job_root)
    _note_in_runner_log(jd, warned)
    if spec.workspace.mode == "case":
        # The ticket that fixes this job's place among the jobs of its case. Written
        # here and not by the runner, so that the order is the order of submission and
        # not the order in which the detached runners happen to start.
        from axqua.jobs import workspace as case_queue

        try:
            case_queue.enqueue(cfg.model_dir, spec, jd.root)
        except OSError as exc:
            log.debug("no ticket written (%s); the runner writes it when it starts", exc)
    try:
        _launch(jd, spec, env, captured, resolved)
    except Exception as exc:                        # noqa: BLE001
        # The directory exists and is a valid record of a job that failed to start, so
        # it is marked FAILED rather than deleted - a job that vanishes gives the user
        # nothing to read.
        _record_launch_failure(jd, spec, exc)
        raise
    _index(jd)
    return jd


@contextmanager
def collect_warnings() -> Iterator[list[str]]:
    """The warnings the ``axqua`` logger gives while the block runs, as text.

    A warning of the submit (a process count fitted to the installation, solver variables from the ambient shell) went only to the stderr of the submitting process, which the plugin does not show: on the Windows test computer (2026-11-09) the job ran on 1 process and nothing in QGIS said why.
    """
    found: list[str] = []

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            try:
                found.append(record.getMessage())
            except Exception:                       # noqa: BLE001
                self.handleError(record)

    handler = _Collect(logging.WARNING)
    root = logging.getLogger("axqua")
    root.addHandler(handler)
    try:
        yield found
    finally:
        root.removeHandler(handler)


def _note_in_runner_log(jd: JobDir, warned: list[str]) -> None:
    """The warnings of the submit at the top of the job's ``runner.log``, where ``axqua logs`` and the job list find them later.

    The runner appends to the same file when it starts.
    """
    if not warned:
        return
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        jd.runner_log.parent.mkdir(parents=True, exist_ok=True)
        with open(jd.runner_log, "a", encoding="utf-8") as fh:
            for text in warned:
                fh.write(f"{stamp} WARNING axqua.jobs.submit: {text}\n")
    except OSError as exc:
        log.debug("the warnings of the submit were not written to %s (%s)",
                  jd.runner_log, exc)


def _fit_processes_to_installation(spec: JobSpec, variables: dict[str, str], *,
                                   explicit_np: int | None, env=None) -> None:
    """A TELEMAC built without MPI runs on one process: a count from the case or the profile becomes 1, a count asked for with the job is refused before anything starts.

    TELEMAC itself stops such a run only after reading the case ("Parallel inconsistency"), and the plugin's default (MPI processes 0, as set for the case) took the case's 8 on the Windows test computer (2026-11-09), whose TELEMAC was built without MPI.
    """
    if spec.solver != "telemac" or not hasattr(spec.options, "ncsize"):
        return
    option = spec.options.ncsize
    wanted = option or spec.resources.mpi_processes
    if not wanted or wanted <= 1:
        return
    from axqua.core import installation

    kind = getattr(env, "kind", None)
    if str(getattr(kind, "value", kind) or "") == "wsl" and os.name == "nt":
        # a TELEMAC inside WSL: its Linux paths as Windows reaches them, as `axqua profile check` looks at it (review of 2026-11-10: the raw Linux PATH found neither partel nor mpirun from Windows and cut every WSL job to one process)
        from axqua.core import wsl
        distro = getattr(env, "distro", None) or wsl.cached_default_distro()
        if not distro:
            return
        variables = installation.seen_from_windows(variables, distro)
    parallel = next((m for m in installation._telemac_modules(variables, checked=True)
                     if m.name == "parallel"), None)
    if parallel is None or parallel.available is not False:
        return                                      # parallel, or nothing aXqua can tell
    launcher = str(getattr(env, "mpi_launcher", None) or "").split()
    if _partel_only(parallel) and launcher and installation._which(launcher[0], variables):
        return                                      # the launcher the profile names (srun, ...) is there
    if option or (explicit_np and explicit_np > 1):
        raise errors.ConfigError(
            f"{wanted} processes were asked for, but this TELEMAC runs on one process only "
            f"({parallel.detail})",
            subject="ncsize" if option else "np",
            remedy="Run on one process (MPI processes 1 in the plugin, --np 1), or build "
                   "TELEMAC with MPI.")
    log.warning("this TELEMAC runs on one process only (%s): the job runs on 1 instead of "
                "the %d set for the case or the computer", parallel.detail, wanted)
    spec.resources.mpi_processes = 1


def _partel_only(parallel) -> bool:
    """Whether the parallel module lacks only an MPI launcher of the usual names, with partel there."""
    return str(parallel.detail or "") == "no MPI launcher on the PATH"


def _validate_and_capture(profile: profiles.Profile, env, spec: JobSpec
                          ) -> dict[str, str]:
    status = profile.validate()
    if not status.ok:
        raise errors.EnvironmentError(
            f"the {spec.solver} environment for profile {profile.name!r} is not usable: "
            f"{status.detail}",
            subject="profile.setup_script",
            remedy="Fix the setup script, then run 'axqua profiles validate'.",
            missing=list(status.missing),
        )
    if status.ambient:
        # Present is not the same as provided: a detached job does not inherit an
        # interactive shell, so a sentinel that only exists because of /etc/profile.d
        # will be absent when it matters.
        log.warning("these solver variables came from the ambient shell rather than the "
                    "setup script, and a detached job will not inherit them: %s",
                    ", ".join(status.ambient))
    return dict(status.variables)


def gpu_profile(cfg: Any, kind: Any, options: Any,
                profile: profiles.Profile | None = None) -> profiles.Profile | None:
    """The profile of the installation built for the GPU, for a job that computes on it.

    ``None`` for every other job. The OpenFOAM of ``openfoam_gpu`` for the OpenFOAM
    kinds, the TELEMAC of ``telemac_gpu`` for the TELEMAC kinds
    (:data:`axqua.jobs.workspace.TELEMAC_GPU_JOB_KINDS`). A named profile of that
    installation is used as it is, a named profile file gives its binding of it;
    otherwise the binding of this computer (:func:`profiles.implicit`).
    """
    from types import SimpleNamespace

    from axqua.jobs import workspace as _workspace

    if not _workspace.on_the_gpu(SimpleNamespace(kind=kind, options=options), cfg):
        return None
    name = str(getattr(kind, "value", kind) or "")
    solver = TELEMAC_GPU if name in _workspace.TELEMAC_GPU_JOB_KINDS else OPENFOAM_GPU
    if profile is not None and profile.solver == solver:
        return profile
    source = getattr(profile, "source", None)
    if source is not None:
        # `--profile <file>` names the computer: its build for the GPU, not the one of
        # the active profile (code review of 2026-12-12)
        from axqua.core import profile as plugin_profile

        found = profiles.from_plugin_profile(plugin_profile.load(source), solver, cfg)
        if found is not None:
            found.source = Path(source)
            return found
    return profiles.implicit(cfg, solver)


def _require_gpu_script(gpu: profiles.Profile) -> None:
    if gpu.setup_script is not None:
        return
    if gpu.solver == TELEMAC_GPU:
        raise errors.EnvironmentError(
            "the job computes on the GPU (telemac.device: gpu), but no TELEMAC built "
            "for the GPU is named for this computer",
            subject=f"solvers.{TELEMAC_GPU}.setup_script",
            remedy="Build aXqua's patched TELEMAC for the GPU, enter its environment "
                   f"script in the profile (axqua profile use {TELEMAC_GPU} <folder>), "
                   "or run on the processor cores (telemac.device: cpu).")
    raise errors.EnvironmentError(
        "the job computes on the GPU (openfoam.device: gpu), but no OpenFOAM built "
        "for the GPU is named for this computer",
        subject=f"solvers.{OPENFOAM_GPU}.setup_script",
        remedy="Install it with the installation wizard of OpenFOAM (Use the GPU: "
               "yes), enter an existing one in the profile (axqua profile use "
               f"{OPENFOAM_GPU} <folder>), or run on the processor cores "
               "(openfoam.device: cpu).")


def _check_gpu_profile(gpu: profiles.Profile, spec: JobSpec) -> None:
    _require_gpu_script(gpu)
    _validate_and_capture(gpu, gpu.solver_environment(), spec)


def _captured_quietly(profile: profiles.Profile) -> dict[str, str]:
    """The variables of *profile*'s installation, or none where it cannot be entered.

    For a job on the GPU, whose run does not need the installation for the cores:
    without one, only the conversion to VTK is missing, which the report says.
    """
    if profile.setup_script is None:
        return dict(os.environ)
    status = profile.validate()
    return dict(status.variables) if status.ok else dict(os.environ)


def _launch(jd: JobDir, spec: JobSpec, env, captured: dict[str, str],
            profile: profiles.Profile) -> None:
    if os.name == "nt" and str(getattr(env, "kind", "")) == "wsl":
        # The runner is a Windows process and enters WSL for every solver command; the captured Linux variables (a Linux PATH) would only break the Windows side.
        captured = {}
        captured.update(os.environ)
    elif not captured:
        try:
            captured = env.capture()
        except Exception as exc:                    # noqa: BLE001
            log.warning("could not capture the solver environment (%s); the job will "
                        "source it itself", exc)
            captured = dict(os.environ)
        else:
            pass
    else:
        captured = {**os.environ, **captured}

    # The marker the child reads to know it must not source the setup script again -
    # which is what keeps a shell out of the job's process tree.
    captured[ENTERED_MARKER] = "1"
    captured["AXQUA_JOB_DIR"] = str(jd.root)
    captured["PYTHONUNBUFFERED"] = "1"
    if env.distro:
        captured["AXQUA_WSL_DISTRO"] = str(env.distro)

    # "auto" on the command line means "no opinion", so the profile's choice applies.
    # Reading it as a choice of its own - which `or` does, since the string is truthy -
    # meant a launcher set in a profile was never used.
    requested = spec.launcher.get("requested") or "auto"
    if requested == "auto":
        requested = profile.launcher or "auto"
    chosen = launcher_mod.select_launcher(env, prefer=requested)
    argv = launcher_mod.runner_argv(jd.root)
    handle = chosen.submit(jd, argv, env=captured, cwd=jd.root)

    from axqua.jobs.store import read_status
    status = read_status(jd) or JobStatus.initial(spec)
    status.launcher = handle.as_dict()
    status.transition(JobState.STARTING)
    write_status(jd, status)


def _record_launch_failure(jd: JobDir, spec: JobSpec, exc: BaseException) -> None:
    from axqua.jobs.store import read_status
    try:
        status = read_status(jd) or JobStatus.initial(spec)
        status.error = errors.ErrorRecord.from_exception(exc).as_dict()
        status.transition(JobState.FAILED)
        write_status(jd, status)
    except Exception:                               # noqa: BLE001 - pragma: no cover
        log.debug("could not record the launch failure", exc_info=True)


def _index(jd: JobDir) -> None:
    try:
        row = index.row_for(jd)
        if row is not None:
            index.JobIndex().upsert(row)
    except Exception as exc:                        # noqa: BLE001
        # Bookkeeping never fails a submission (plan §24).
        log.debug("could not index %s: %s", jd.root, exc)


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:                               # noqa: BLE001 - pragma: no cover
        return "unknown"


def _version() -> str:
    from axqua import __version__
    return __version__
