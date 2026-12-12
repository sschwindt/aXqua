"""TELEMAC's finite volumes on the GPU (``telemac.device: gpu``), without a GPU and without TELEMAC.

The GPU kernels live in aXqua's patched TELEMAC (branch ``axqua-fv``, module
``sources/telemac2d/fv_gpu.f``), built a second time with an OpenMP offload compiler
(nvfortran for NVIDIA, amdflang for AMD) and bound as the installation ``telemac_gpu``.
What is checked here is what aXqua decides: which installation a run enters, that a run
in finite volumes of TELEMAC-2D takes one process (the kernels are off in a parallel
run) while every other run keeps its processes, what HydroBayesCal is handed, which
jobs hold the GPU, and how an installation is recognized as one for the GPU.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from axqua.config import TelemacEnv, finite_volume_steering, telemac_processes
from axqua.core import errors, installation
from axqua.jobs import workspace

FV = "TITLE : 'reach'\nEQUATIONS : 'SAINT-VENANT FV'\nFINITE VOLUME SCHEME : 5\n"
FE = "TITLE : 'reach'\nEQUATIONS : 'SAINT-VENANT FE'\n"


def _script(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name / "configs" / f"pysource.{name}.sh"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("export HOMETEL=/nowhere\n")
    return path


def _telemac(tmp_path: Path, **values) -> TelemacEnv:
    values.setdefault("pysource", _script(tmp_path, "cpu"))
    return TelemacEnv(**values)


# --------------------------------------------------------------------------- #
# the setting
# --------------------------------------------------------------------------- #


def test_a_case_computes_on_the_processor_cores_unless_it_says_otherwise(tmp_path):
    telemac = _telemac(tmp_path)
    assert telemac.device == "cpu" and telemac.gpu_pysource is None
    assert telemac.active_pysource == telemac.pysource


def test_the_device_is_cpu_or_gpu(tmp_path):
    _telemac(tmp_path, device="gpu").validate_choice()
    with pytest.raises(ValueError, match="'cpu' or 'gpu'"):
        _telemac(tmp_path, device="cuda").validate_choice()


def test_a_missing_gpu_installation_matters_only_to_a_run_on_the_gpu(tmp_path):
    gone = tmp_path / "telemac-fv" / "configs" / "pysource.axqua-fv-gpu.sh"
    _telemac(tmp_path, gpu_pysource=gone).validate_installation()      # set to the cores
    with pytest.raises(FileNotFoundError, match="for the GPU"):
        _telemac(tmp_path, device="gpu", gpu_pysource=gone).validate_installation()
    with pytest.raises(FileNotFoundError, match="telemac_gpu in the profile"):
        _telemac(tmp_path, device="gpu").validate_installation()


def test_a_case_on_the_gpu_needs_no_installation_for_the_cores(tmp_path):
    gpu = _script(tmp_path, "gpu")
    TelemacEnv(pysource=None, device="gpu", gpu_pysource=gpu).validate_installation()


def test_the_installation_for_the_gpu_is_a_setting_of_the_computer():
    from axqua.core.machine import ENV_VARS
    from axqua.core.profile import OPTIONAL_SOLVERS, SOLVERS
    from axqua.core.schema import MACHINE_FIELDS
    from axqua.core.schema_meta import CURATED

    assert {"gpu_pysource", "gpu_environment"} <= set(MACHINE_FIELDS["telemac"])
    assert "device" not in MACHINE_FIELDS["telemac"]                # the case decides
    assert CURATED["telemac.device"].get("choices") == ("cpu", "gpu")
    assert "telemac_gpu" in SOLVERS and "telemac_gpu" in OPTIONAL_SOLVERS
    assert ENV_VARS["telemac_gpu"] == "AXQUA_TELEMAC_GPU_PYSOURCE"


# --------------------------------------------------------------------------- #
# which run computes on the GPU
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("text, expected", [
    (FV, True),
    (FE, False),
    ("EQUATIONS='SAINT-VENANT FV'", True),
    ("  equations = saint-venant fv  / HLLC", True),
    ("EQUATIONS : 'SAINT-VENANT VF'", True),                # the French name
    ("/EQUATIONS : 'SAINT-VENANT FV'\n" + FE, False),       # a comment
    ("TITLE : 'not EQUATIONS : SAINT-VENANT FV'", False),
    ("", False),
])
def test_the_steering_file_says_whether_the_run_is_in_finite_volumes(text, expected):
    assert finite_volume_steering(text) is expected


def test_only_telemac2d_in_finite_volumes_computes_on_the_gpu(tmp_path):
    gpu = _telemac(tmp_path, device="gpu", gpu_pysource=_script(tmp_path, "gpu"))
    assert gpu.computes_on_gpu(FV)
    assert gpu.computes_on_gpu(FV + "OPTION OF THE HYDROSTATIC RECONSTRUCTION : 1\n")
    assert not gpu.computes_on_gpu(FE)                      # no kernels for finite elements
    # the kernels run only with the flux kernel: HLLC and the first reconstruction
    # (the hydrology mode writes the second)
    assert not gpu.computes_on_gpu(FV + "OPTION OF THE HYDROSTATIC RECONSTRUCTION : 2\n")
    assert not gpu.computes_on_gpu(FV.replace("SCHEME : 5", "SCHEME : 6"))
    assert not gpu.computes_on_gpu(FV.replace("FINITE VOLUME SCHEME : 5\n", ""))
    assert not gpu.computes_on_gpu(FV, "telemac3d")
    assert not _telemac(tmp_path / "c").computes_on_gpu(FV)  # set to the cores


def _runtime(tmp_path, monkeypatch, **values):
    from axqua import env as env_mod

    telemac = _telemac(tmp_path, n_processors=8, **values)
    runtime = env_mod.TelemacRuntime(telemac)
    seen: list[str] = []
    monkeypatch.setattr(runtime, "run", lambda command, **kwargs: seen.append(command))
    return runtime, seen


def test_a_run_in_finite_volumes_on_the_gpu_is_one_process(tmp_path, monkeypatch):
    gpu = _script(tmp_path, "gpu")
    runtime, seen = _runtime(tmp_path, monkeypatch, device="gpu", gpu_pysource=gpu)
    assert runtime.env_script == gpu                        # the build for the GPU
    (tmp_path / "fv.cas").write_text(FV)
    (tmp_path / "fe.cas").write_text(FE)
    runtime.run_solver("fv.cas", cwd=tmp_path, ncsize=8)
    runtime.run_solver("fe.cas", cwd=tmp_path, ncsize=8)
    runtime.run_solver(tmp_path / "fv.cas", cwd=None, solver="telemac3d")
    assert "--ncsize" not in seen[0]
    assert "--ncsize=8" in seen[1] and "--ncsize=8" in seen[2]


def test_a_run_on_the_cores_keeps_its_processes(tmp_path, monkeypatch):
    runtime, seen = _runtime(tmp_path, monkeypatch, gpu_pysource=_script(tmp_path, "gpu"))
    assert runtime.env_script == runtime.env.pysource
    (tmp_path / "fv.cas").write_text(FV)
    runtime.run_solver("fv.cas", cwd=tmp_path)
    runtime.run_solver("missing.cas", cwd=tmp_path)         # unreadable: as configured
    assert all("--ncsize=8" in command for command in seen)


def test_hydrobayescal_is_handed_the_build_for_the_gpu_and_one_process(tmp_path):
    from axqua import bayescal

    gpu = _script(tmp_path, "gpu")
    cfg = SimpleNamespace(
        telemac=_telemac(tmp_path, device="gpu", gpu_pysource=gpu, n_processors=8),
        hydrodynamics=SimpleNamespace(finite_volumes=True))
    assert telemac_processes(cfg) == 1 and telemac_processes(cfg, 2) == 1
    assert Path(bayescal._telemac_environment(cfg).setup_script) == gpu
    cfg.hydrodynamics.finite_volume_scheme = 6              # WAF: no kernels, the cores
    assert telemac_processes(cfg) == 8
    cfg.hydrodynamics.finite_volume_scheme = 5
    cfg.hydrodynamics.finite_volumes = False                # finite elements: the cores
    assert telemac_processes(cfg) == 8 and telemac_processes(cfg, 2) == 2
    cfg.telemac.device = "cpu"
    cfg.hydrodynamics.finite_volumes = True
    assert telemac_processes(cfg) == 8
    assert Path(bayescal._telemac_environment(cfg).setup_script) == cfg.telemac.pysource


# --------------------------------------------------------------------------- #
# the installation
# --------------------------------------------------------------------------- #


def _build(tmp_path: Path, library: bytes | None, *, kernels: bool = True) -> dict[str, str]:
    home = tmp_path / "telemac-fv"
    build = home / "builds" / "nv-gpu"
    (build / "lib").mkdir(parents=True)
    if library is not None:
        (build / "lib" / "libtelemac2d.so").write_bytes(library)
    if kernels:
        (home / installation.FV_GPU_SOURCE).parent.mkdir(parents=True)
        (home / installation.FV_GPU_SOURCE).write_text("      MODULE FV_GPU\n")
    return {"HOMETEL": str(home), "BUILD_DIR": str(build)}


def test_a_build_for_the_gpu_is_told_by_its_library(tmp_path):
    # the names the two compilers measured on 2026-12-10 give the kernel of FVG_HYD
    amd = b"\x7fELF..." + b"__omp_offloading_10303_eca18__QMfv_gpuPfvg_hyd_l484"
    nvidia = b"\x7fELF..." + b"nvkernel_fv_gpu_fvg_hyd__F1L516_4_"
    assert installation.telemac_offload(_build(tmp_path / "a", amd)) is True
    assert installation.telemac_offload(_build(tmp_path / "n", nvidia)) is True
    assert installation.telemac_offload(_build(tmp_path / "b", b"\x7fELF host only")) is False
    assert installation.telemac_offload(_build(tmp_path / "c", None)) is None
    assert installation.telemac_offload({}) is None


def _modules(variables) -> dict:
    return {m.name: m for m in installation._telemac_gpu_modules(variables, checked=True)}


def test_the_installation_for_the_gpu_is_complete(tmp_path, monkeypatch):
    monkeypatch.setattr(installation, "gpu_visible", lambda: (True, "GPU 0: a GPU"))
    found = _modules(_build(tmp_path, installation.OFFLOAD_MARKS[1]))
    assert found["kernels"].available and found["kernels"].required
    assert found["offload"].available and found["device"].available
    assert not found["device"].required                     # a computer may only build


def test_a_telemac_without_the_kernels_or_built_for_the_cores_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(installation, "gpu_visible", lambda: (None, "no tool"))
    stock = _modules(_build(tmp_path / "a", installation.OFFLOAD_MARKS[1], kernels=False))
    assert stock["kernels"].available is False and stock["kernels"].required
    cores = _modules(_build(tmp_path / "b", b"host only"))
    assert cores["offload"].available is False and cores["offload"].required
    unknown = _modules(_build(tmp_path / "c", None))
    assert unknown["offload"].available is None and not unknown["offload"].required


def test_the_remedy_names_the_patched_telemac():
    assert "axqua-fv" in installation._remedy(installation.TELEMAC_GPU, "kernels")
    assert "GPU and its driver" in installation._remedy(installation.TELEMAC_GPU, "device")


# --------------------------------------------------------------------------- #
# jobs
# --------------------------------------------------------------------------- #


def _spec(job_id, kind="steady", device=None):
    return SimpleNamespace(job_id=job_id, solver="telemac", kind=kind,
                           options=SimpleNamespace(device=device))


@pytest.mark.parametrize("kind", sorted(workspace.TELEMAC_GPU_JOB_KINDS))
def test_the_jobs_of_telemac_2d_compute_on_the_gpu(kind, tmp_path):
    cfg = SimpleNamespace(telemac=_telemac(tmp_path, device="gpu"))
    assert workspace.on_the_gpu(_spec("a", kind=kind), cfg)
    assert not workspace.on_the_gpu(_spec("a", kind=kind),
                                    SimpleNamespace(telemac=_telemac(tmp_path / "c")))


@pytest.mark.parametrize("kind", ["preprocessing", "build-3d", "steady-3d",
                                  "vertical-convergence"])
def test_the_build_and_the_3d_jobs_stay_on_the_cores(kind, tmp_path):
    from axqua.jobs import executor

    cfg = SimpleNamespace(telemac=_telemac(tmp_path, device="gpu"))
    assert not workspace.on_the_gpu(_spec("a", kind=kind), cfg)
    executor._apply_device(cfg, _spec("a", kind=kind))
    assert cfg.telemac.device == "cpu"                      # and checks the cores' TELEMAC


def test_a_telemac_job_keeps_the_device_of_its_case(tmp_path):
    from axqua.jobs import executor

    cfg = SimpleNamespace(telemac=_telemac(tmp_path, device="gpu"))
    executor._apply_device(cfg, _spec("a"))
    assert cfg.telemac.device == "gpu"


def test_telemac_and_openfoam_jobs_on_the_gpu_take_turns(tmp_path):
    from axqua.config import OpenFoam

    cfg = SimpleNamespace(telemac=_telemac(tmp_path, device="gpu"),
                          openfoam=OpenFoam(device="gpu"))
    with workspace.held_device(_spec("first"), cfg, folder=tmp_path) as lock:
        assert lock is not None
        assert not workspace.DeviceLock("gpu", folder=tmp_path).acquire("openfoam-run")


def test_a_job_on_the_gpu_enters_the_telemac_built_for_it(fake_case, tmp_path):
    from axqua.jobs import submit as submit_mod

    gpu = _script(tmp_path, "gpu")
    fake_case.telemac.device = "gpu"
    fake_case.telemac.gpu_pysource = gpu
    fake_case.telemac.n_processors = 8
    spec = submit_mod.build_spec(fake_case, "steady")
    assert spec.solver_profile == "telemac_gpu-from-config"
    assert spec.environment["setup_script"] == str(gpu)
    # what has no kernels on the GPU keeps the cores; the run in finite volumes takes
    # one process when it starts
    assert spec.resources.mpi_processes == 8
    fake_case.telemac.device = "cpu"
    assert submit_mod.build_spec(fake_case, "steady").solver_profile == "telemac-from-config"


def test_a_job_on_the_gpu_without_its_installation_says_what_to_do(
        fake_case, tmp_path, monkeypatch):
    from axqua.jobs import submit as submit_mod

    monkeypatch.setattr(submit_mod, "_validate_and_capture",
                        lambda *args: pytest.fail("checked without an installation"))
    fake_case.telemac.device = "gpu"
    fake_case.telemac.gpu_pysource = None
    with pytest.raises(errors.EnvironmentError) as caught:
        submit_mod.submit_job(fake_case, "steady")
    assert caught.value.subject == "solvers.telemac_gpu.setup_script"
    assert "telemac.device: cpu" in caught.value.remedy


def test_the_solver_gets_the_stack_the_build_for_the_gpu_needs(monkeypatch):
    """The first steady job on the GPU: nvfortran's arrays on the stack overflowed the
    8 MB of a job, which enters a captured environment and never runs ``ulimit -s``."""
    import resource

    from axqua import env as env_mod

    calls: list[tuple] = []
    monkeypatch.setattr(resource, "getrlimit", lambda which: (8 << 20, resource.RLIM_INFINITY))
    monkeypatch.setattr(resource, "setrlimit", lambda which, limits: calls.append(limits))
    env_mod.raise_stack_limit()
    assert calls == [(resource.RLIM_INFINITY, resource.RLIM_INFINITY)]
    calls.clear()
    monkeypatch.setattr(resource, "getrlimit", lambda which: (64 << 20, 64 << 20))
    env_mod.raise_stack_limit()                              # already at its hard limit
    assert calls == []


def test_every_telemac_run_raises_the_stack_limit(tmp_path, monkeypatch):
    from axqua import env as env_mod

    raised: list[int] = []
    monkeypatch.setattr(env_mod, "raise_stack_limit", lambda: raised.append(1))
    runtime, _ = _runtime(tmp_path, monkeypatch)
    (tmp_path / "fv.cas").write_text(FV)
    runtime.run_solver("fv.cas", cwd=tmp_path)
    assert raised == [1]


def test_the_telemac_of_a_computer_is_never_its_build_for_the_gpu(tmp_path, monkeypatch):
    """The installer writes pysource.mint22-gpu.sh beside pysource.mint22.sh (2026-12-11):
    discovery of ``telemac`` takes the one for the processor cores, ``telemac_gpu`` the other."""
    from axqua.core import machine

    configs = tmp_path / "telemac-mascaret" / "configs"
    configs.mkdir(parents=True)
    for name in ("pysource.mint22.sh", "pysource.mint22-gpu.sh", "pysource.zz-amd.sh"):
        (configs / name).write_text("#!/bin/bash\n")
    monkeypatch.setattr(machine, "_discovery_roots", lambda: [tmp_path])
    monkeypatch.setattr(machine, "DISCOVERY", {
        "telemac": ("*/telemac-mascaret/configs/pysource.*.sh", "telemac-mascaret/configs/pysource.*.sh"),
        "telemac_gpu": ("telemac-mascaret/configs/pysource.*gpu*.sh",)})
    monkeypatch.delenv("AXQUA_SOLVER_ROOT", raising=False)
    assert machine._discover("telemac").name == "pysource.mint22.sh"
    assert machine._discover("telemac_gpu").name == "pysource.mint22-gpu.sh"


def test_a_telemac_folder_names_its_script_for_the_cores_beside_the_one_for_the_gpu(tmp_path):
    """``profile use telemac <folder>`` takes the one script of a folder; the GPU build's
    beside it must not make that two (2026-12-11)."""
    from axqua.core import profile

    configs = tmp_path / "telemac-mascaret" / "configs"
    configs.mkdir(parents=True)
    for name in ("pysource.mint22.sh", "pysource.mint22-gpu.sh", "pysource.template.sh"):
        (configs / name).write_text("#!/bin/bash\n")
    assert profile.locate("telemac", tmp_path / "telemac-mascaret") == configs / "pysource.mint22.sh"
    assert profile.locate("telemac", tmp_path) == configs / "pysource.mint22.sh"
    assert profile.locate("telemac_gpu", tmp_path) == configs / "pysource.mint22-gpu.sh"


def test_a_build_for_the_gpu_without_mpi_runs_everything_on_one_process(tmp_path, monkeypatch):
    """AMD's amdflang brings no MPI, so the installer builds TELEMAC for an AMD card
    without it and says so in its script (2026-12-11): every run then takes one process."""
    gpu = _script(tmp_path, "amd")
    gpu.write_text("_AXQUA_GPU_VENDOR=\"amd\"\n" + installation.NO_MPI_MARK + "\n")
    runtime, seen = _runtime(tmp_path, monkeypatch, device="gpu", gpu_pysource=gpu)
    (tmp_path / "fe.cas").write_text(FE)
    runtime.run_solver("fe.cas", cwd=tmp_path, ncsize=8)
    runtime.run_solver("fe.cas", cwd=tmp_path, ncsize=8, solver="telemac3d")
    assert not any("--ncsize" in command for command in seen)
    cfg = SimpleNamespace(telemac=runtime.env, hydrodynamics=SimpleNamespace(finite_volumes=False))
    assert telemac_processes(cfg, 8) == 1
    # the NVIDIA build has the MPI of the SDK, and the cores are never affected
    gpu.write_text('_AXQUA_GPU_VENDOR="nvidia"\n_AXQUA_MPI_ROOT="/sdk/comm_libs/mpi"\n')
    assert not runtime.env.gpu_without_mpi and telemac_processes(cfg, 8) == 8
    assert not _telemac(tmp_path, gpu_pysource=gpu).gpu_without_mpi


# --------------------------------------------------------------------------- #
# the code review of 2026-12-12
# --------------------------------------------------------------------------- #


def test_the_build_of_a_case_on_the_gpu_writes_its_steering_files_for_the_gpu_build(tmp_path):
    """The build job checked and wrote a case set to the GPU against the TELEMAC for the
    cores: the turbulence model and the wall friction the GPU runs read were those of
    the other installation, and a computer with only the GPU build could not build."""
    from axqua.jobs import executor
    from axqua.solvers.telemac import steering

    gpu = _script(tmp_path, "gpu")
    cfg = SimpleNamespace(telemac=_telemac(tmp_path, device="gpu", gpu_pysource=gpu))
    executor._apply_device(cfg, _spec("a", kind="preprocessing"))
    assert cfg.telemac.device == "gpu" and steering._telemac_script(cfg) == gpu
    assert not workspace.on_the_gpu(_spec("a", kind="preprocessing"), cfg)   # no GPU lock
    # without that build here, the build stays on the cores as before
    cfg = SimpleNamespace(telemac=_telemac(tmp_path, device="gpu",
                                           gpu_pysource=tmp_path / "gone.sh"))
    executor._apply_device(cfg, _spec("a", kind="preprocessing"))
    assert cfg.telemac.device == "cpu"


def test_a_profile_file_named_for_a_job_on_the_gpu_gives_its_own_gpu_build(tmp_path):
    """`axqua submit --profile workstation.axq-profile` on a case set to the GPU took the
    GPU build of the active profile, not the one of the named file."""
    from axqua.jobs import profiles, submit

    cpu, gpu = _script(tmp_path, "cpu"), _script(tmp_path, "gpu")
    file = tmp_path / "workstation.axq-profile"
    file.write_text("schema_version: 1\nname: workstation\nsolvers:\n"
                    f"  telemac:\n    setup_script: {cpu}\n"
                    f"  telemac_gpu:\n    setup_script: {gpu}\n"
                    f"jobs:\n  root: {tmp_path / 'jobs'}\n")
    cfg = SimpleNamespace(telemac=_telemac(tmp_path, device="gpu"))
    named = profiles.resolve(str(file), solver="telemac", cfg=cfg)
    assert named.source == file and "source" not in named.as_dict()
    found = submit.gpu_profile(cfg, "steady", SimpleNamespace(device=None), named)
    assert (found.solver, found.setup_script, found.working_root) == \
        ("telemac_gpu", gpu, tmp_path / "jobs")
    assert submit.gpu_profile(cfg, "preprocessing", SimpleNamespace(device=None), named) is None


def test_a_systel_configuration_with_amd_in_its_name_is_the_telemac_for_the_cores(tmp_path):
    """`*amd*` kept pysource.ubuntu-amd64.sh, a build for the processor, out of the TELEMAC
    of a folder and offered it as the build for the GPU."""
    from axqua.core import profile

    configs = tmp_path / "telemac-mascaret" / "configs"
    configs.mkdir(parents=True)
    (configs / "pysource.ubuntu-amd64.sh").write_text("#!/bin/bash\n")
    assert profile.locate("telemac", tmp_path / "telemac-mascaret") == \
        configs / "pysource.ubuntu-amd64.sh"
    assert profile.locate("telemac_gpu", tmp_path / "telemac-mascaret") is None
    (configs / "pysource.axqua-fv-amd.sh").write_text("#!/bin/bash\n")      # the fork's
    assert profile.locate("telemac_gpu", tmp_path / "telemac-mascaret") == \
        configs / "pysource.axqua-fv-amd.sh"


def test_the_check_of_the_gpu_build_names_it_for_a_person():
    found = installation.Inspection(solver=installation.TELEMAC_GPU, script="s", valid=False,
                                    detail="no kernels")
    verdict = found.verdict() if callable(found.verdict) else found.verdict
    assert "TELEMAC for the GPU" in verdict and "telemac_gpu" not in verdict


def test_the_status_of_a_case_on_the_gpu_checks_the_gpu_build(tmp_path, monkeypatch):
    """`axqua case-status --check-env` probed telemac.pysource whatever the device."""
    from axqua.core import environment, registry

    seen = []

    def from_config(block, legacy_script=None):
        seen.append(legacy_script)
        return SimpleNamespace(setup_script=None)

    monkeypatch.setattr(environment.SolverEnvironment, "from_config", staticmethod(from_config))
    gpu = _script(tmp_path, "gpu")
    cfg = SimpleNamespace(telemac=_telemac(tmp_path, device="gpu", gpu_pysource=gpu))
    assert registry.get("telemac").check_environment(cfg) is None and seen == [gpu]
    cfg.telemac.device = "cpu"
    registry.get("telemac").check_environment(cfg)
    assert seen[-1] == cfg.telemac.pysource


def test_the_gpu_lock_forgets_its_holder_when_it_is_released(tmp_path):
    """A user who can only read the lock file takes it without writing a name; the jobs
    waiting were then told of the previous holder, which had ended long ago."""
    lock = workspace.DeviceLock(folder=tmp_path)
    assert lock.acquire("job-a") and lock.holder() == "job-a"
    lock.release()
    assert lock.path.read_text() == "" and lock.holder() == ""
