"""interFoam on the GPU (``openfoam.device: gpu``), without a GPU and without OpenFOAM.

A run on the GPU is started with a second installation, OpenFOAM's GPU branch built as
an architecture of its own (``WM_COMPILER=Nvidia-gpu``), together with what aXqua's
installer compiles for it: Olsen's solvers and the stage-discharge outflow of the BAW.
What is checked here is what aXqua writes and refuses: the linear solvers of the GPU in
``fvSolution`` only for a run on the GPU, one process, the environment of the GPU build
cleared of the installation for the processor cores, a library of the BAW or an Olsen
solver of the wrong architecture refused before the run, and one GPU job at a time.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from axqua.config import OpenFoam
from axqua.core import errors, installation
from axqua.jobs import workspace
from axqua.solvers.openfoam import dicts, runtime
from test_openfoam import _Cfg  # noqa: E402

GPU = "linux64Nvidia-gpuDPInt32Opt"
CPU = "linux64GccDPInt32Opt"
SERIAL = ("DIC", "DILU", "symGaussSeidel", " GaussSeidel")


# --------------------------------------------------------------------------- #
# the setting
# --------------------------------------------------------------------------- #


def test_a_case_computes_on_the_processor_cores_unless_it_says_otherwise():
    assert OpenFoam().device == "cpu" and OpenFoam().gpu_bashrc is None


def test_the_gpu_runs_interfoam_and_nothing_else():
    OpenFoam(device="gpu").validate()
    OpenFoam(device="gpu", mode="rigid-lid").validate()       # interFoam, one phase
    with pytest.raises(ValueError, match="interFoam only"):
        OpenFoam(device="gpu", solver="interIsoFoam").validate()
    with pytest.raises(ValueError, match="'cpu' or 'gpu'"):
        OpenFoam(device="cuda").validate()


def test_a_missing_gpu_installation_matters_only_to_a_run_on_the_gpu(tmp_path):
    gone = tmp_path / "openfoam-gpu" / "shell-rc.sh"
    OpenFoam(gpu_bashrc=gone).validate()                       # set to the cores
    with pytest.raises(FileNotFoundError, match="for the GPU"):
        OpenFoam(device="gpu", gpu_bashrc=gone).validate()


def test_the_installation_for_the_gpu_is_a_setting_of_the_computer():
    from axqua.core.schema import MACHINE_FIELDS
    from axqua.core.schema_meta import CURATED

    assert "gpu_bashrc" in MACHINE_FIELDS["openfoam"]
    assert "device" not in MACHINE_FIELDS["openfoam"]          # the case decides that
    assert CURATED["openfoam.device"]["choices"] == ("cpu", "gpu")


# --------------------------------------------------------------------------- #
# the linear solvers
# --------------------------------------------------------------------------- #


def _solvers_block(text: str) -> str:
    return text[text.index("solvers"):text.index("PIMPLE")]


@pytest.mark.parametrize("mode", ["vof", "rigid-lid"])
def test_a_run_on_the_gpu_has_no_serial_smoother(mode):
    cfg = _Cfg(mode=mode)
    for stage in dicts.stages(cfg):
        block = _solvers_block(dicts.fv_solution(cfg, stage, device="gpu"))
        assert dicts.GPU_SMOOTHER in block
        for name in SERIAL:
            assert f"{name};" not in block, (stage.name, name)
        assert "solver          PCG;" not in block                 # pcorr on GAMG too


def test_a_run_on_the_cores_keeps_its_smoothers():
    """twoStageGaussSeidel exists only in OpenFOAM's GPU branch: a release stops at it."""
    cfg = _Cfg()
    for stage in dicts.stages(cfg):
        text = dicts.fv_solution(cfg, stage)
        assert dicts.GPU_SMOOTHER not in text
        assert "smoother        DIC;" in text and "preconditioner  DIC;" in text
        assert text == dicts.fv_solution(cfg, stage, device="cpu")


def test_the_gpu_changes_the_linear_solvers_and_nothing_else():
    cfg = _Cfg(mode="vof")
    stage = dicts.stages(cfg)[-1]
    cpu = dicts.fv_solution(cfg, stage).splitlines()
    gpu = dicts.fv_solution(cfg, stage, device="gpu").splitlines()
    changed = [(a, b) for a, b in zip(cpu, gpu) if a != b]
    assert len(cpu) == len(gpu) and changed
    assert all(("solver" in a or "smoother" in a or "preconditioner" in a)
               and ("solver" in b or "smoother" in b) for a, b in changed), changed


def test_the_fine_sediment_run_has_the_smoothers_of_its_device(tmp_path):
    from axqua.solvers.openfoam import sediment

    (tmp_path / "system").mkdir()
    text = sediment.write_solution(tmp_path, "gpu").read_text()
    assert text.count(dicts.GPU_SMOOTHER) == 3
    assert not any(f"{name};" in text for name in SERIAL)
    text = sediment.write_solution(tmp_path).read_text()
    assert dicts.GPU_SMOOTHER not in text and "symGaussSeidel;" in text


# --------------------------------------------------------------------------- #
# the installation
# --------------------------------------------------------------------------- #


def test_a_build_for_the_gpu_is_told_by_its_compiler():
    assert installation.gpu_build({"WM_COMPILER": "Nvidia-gpu"})
    assert installation.gpu_build({"WM_OPTIONS": "linux64Amd-gpuDPInt32Opt"})
    assert not installation.gpu_build({"WM_COMPILER": "Gcc", "WM_OPTIONS": CPU})
    assert not installation.gpu_build({})


def test_a_file_is_of_the_architecture_whose_folder_holds_it():
    variables = {"WM_OPTIONS": GPU}
    assert installation.built_for(f"/x/user/platforms/{GPU}/lib/a.so", variables)
    assert not installation.built_for(f"/x/user/platforms/{CPU}/lib/a.so", variables)
    assert not installation.built_for(f"/x/user/platforms/{GPU}/lib/a.so", {})


def _gpu_stack(tmp_path: Path, fake_bashrc: Path, *, options: str = GPU,
               library_in: str | None = GPU, solver: bool = True) -> Path:
    """A shell-rc.sh like the one of ``install.py --gpu``, around the fake OpenFOAM."""
    apps = tmp_path / "user" / "platforms" / options / "bin"
    apps.mkdir(parents=True)
    libs = tmp_path / "user" / "platforms" / options / "lib"
    libs.mkdir(parents=True)
    if solver:
        program = apps / installation.FINE_SEDIMENT_SOLVER
        program.write_text("#!/bin/sh\n")
        program.chmod(0o755)
    if library_in is not None:
        folder = tmp_path / "user" / "platforms" / library_in / "lib"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / installation.BAW_LIBRARY).touch()
        libs = folder
    compiler = "Nvidia-gpu" if "Nvidia-gpu" in options else "Gcc"
    script = tmp_path / "shell-rc.sh"
    script.write_text(
        f'source "{fake_bashrc}"\nexport WM_PROJECT_VERSION=v2606\n'
        f'export WM_COMPILER={compiler} WM_OPTIONS={options}\n'
        f'export FOAM_USER_APPBIN="{apps}" FOAM_USER_LIBBIN="{libs}"\n'
        f'export PATH="$FOAM_USER_APPBIN:$PATH"\n')
    return script


def _modules(found) -> dict:
    return {m.name: m.available for m in found.modules}


def test_the_stack_for_the_gpu_is_complete(tmp_path, fake_bashrc, monkeypatch):
    monkeypatch.setattr(installation, "gpu_visible", lambda: (True, "GPU 0: a GPU"))
    found = installation.inspect(installation.OPENFOAM_GPU,
                                 _gpu_stack(tmp_path, fake_bashrc))
    assert found.valid and _modules(found) == {
        "solvers": True, "offload": True, "sediment": True, "rating": True,
        "device": True}, found.modules
    assert "OpenFOAM for the GPU" in found.verdict()


def test_a_library_of_the_baw_built_for_the_cores_does_not_count(
        tmp_path, fake_bashrc, monkeypatch):
    """Both installations build a library of the same name; the one compiled with GCC,
    loaded into the GPU build, hands it memory the GPU cannot reach."""
    monkeypatch.setattr(installation, "gpu_visible", lambda: (None, "no tool"))
    found = installation.inspect(installation.OPENFOAM_GPU,
                                 _gpu_stack(tmp_path, fake_bashrc, library_in=CPU))
    modules = {m.name: m for m in found.modules}
    assert found.valid and modules["rating"].available is False
    assert CPU not in modules["rating"].detail or GPU in modules["rating"].detail
    assert "--gpu" in " ".join(f.remedy or "" for f in found.findings)


def test_a_build_for_the_cores_is_no_installation_for_the_gpu(
        tmp_path, fake_bashrc, monkeypatch):
    monkeypatch.setattr(installation, "gpu_visible", lambda: (True, "GPU 0"))
    found = installation.inspect(installation.OPENFOAM_GPU,
                                 _gpu_stack(tmp_path, fake_bashrc, options=CPU))
    assert not found.valid and _modules(found)["offload"] is False


def test_a_gpu_build_bound_for_the_cores_is_reported(tmp_path, fake_bashrc, monkeypatch):
    monkeypatch.setattr(installation, "gpu_visible", lambda: (True, "GPU 0"))
    found = installation.inspect("openfoam", _gpu_stack(tmp_path, fake_bashrc))
    assert "axqua.environment.gpu_build_for_cpu" in [f.code for f in found.findings]


def test_the_gpu_is_looked_for_and_never_raises(monkeypatch):
    monkeypatch.setattr(installation, "_find", lambda name: None)
    assert installation.gpu_visible() == (None, "neither nvidia-smi nor rocm-smi is "
                                                "installed")
    monkeypatch.setattr(installation, "_find",
                        lambda name: "/usr/bin/nvidia-smi" if name == "nvidia-smi" else None)
    listed = subprocess.CompletedProcess([], 0, stdout="GPU 0: NVIDIA X (UUID: 1)\n",
                                         stderr="")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: listed)
    assert installation.gpu_visible() == (True, "GPU 0: NVIDIA X (UUID: 1)")
    failed = subprocess.CompletedProcess([], 9, stdout="",
                                         stderr="couldn't communicate with the driver")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: failed)
    assert installation.gpu_visible() == (False, "couldn't communicate with the driver")

    def hangs(*_a, **_k):
        raise subprocess.TimeoutExpired("nvidia-smi", 15)

    monkeypatch.setattr(subprocess, "run", hangs)
    assert installation.gpu_visible()[0] is False


def test_the_profile_may_name_an_installation_for_the_gpu_and_need_not():
    from axqua.core import machine, profile

    assert installation.OPENFOAM_GPU in profile.SOLVERS
    assert installation.OPENFOAM_GPU in profile.OPTIONAL_SOLVERS
    assert profile.LAYOUT[installation.OPENFOAM_GPU][0] == "shell-rc.sh"
    assert machine.ENV_VARS[installation.OPENFOAM_GPU] == "AXQUA_OPENFOAM_GPU_BASHRC"


def test_a_profile_without_a_gpu_installation_has_nothing_to_say_about_it(tmp_path):
    from axqua.core import profile

    found = profile._check_binding(profile.AxquaProfile(), installation.OPENFOAM_GPU,
                                   probe=False, timeout=1.0)
    assert found == []


def test_the_case_finds_the_gpu_installation_where_it_finds_the_other(
        tmp_path, monkeypatch):
    from axqua.core import machine

    script = tmp_path / "openfoam-gpu-v2606" / "shell-rc.sh"
    script.parent.mkdir()
    script.write_text("export WM_COMPILER=Nvidia-gpu\n")
    monkeypatch.setenv("AXQUA_OPENFOAM_GPU_BASHRC", str(script))
    found = machine.resolve(installation.OPENFOAM_GPU, configured=None, case_dir=tmp_path)
    assert Path(found.path) == script


# --------------------------------------------------------------------------- #
# the runtime
# --------------------------------------------------------------------------- #


def test_a_run_on_the_gpu_without_its_installation_says_what_to_do():
    with pytest.raises(errors.EnvironmentError) as caught:
        runtime.OpenFoamRuntime(OpenFoam(device="gpu"))
    assert "Use the GPU: yes" in caught.value.remedy
    assert caught.value.subject == "solvers.openfoam_gpu.setup_script"


def test_the_gpu_installation_is_entered_even_inside_a_job(tmp_path, monkeypatch):
    """A job runs in the captured environment of the installation for the cores and
    would skip sourcing another one."""
    from axqua.config import Environment
    from axqua.core.environment import ENTERED_MARKER

    monkeypatch.setenv(ENTERED_MARKER, "1")
    cpu, gpu = tmp_path / "cpu.sh", tmp_path / "gpu.sh"
    cpu.touch()
    gpu.touch()
    of = OpenFoam(bashrc=cpu, gpu_bashrc=gpu, device="gpu",
                  environment=Environment(setup_script=cpu))
    rt = runtime.OpenFoamRuntime(of)
    assert rt.device == "gpu" and Path(rt.env_script) == gpu
    assert rt.environment.assume_entered is False
    on_cores = runtime.OpenFoamRuntime(of, device="cpu")
    assert on_cores.device == "cpu" and Path(on_cores.env_script) == cpu


def test_the_gpu_run_does_not_inherit_the_installation_for_the_cores(tmp_path):
    stack = tmp_path / "openfoam-sediment-v2406"
    (stack / "user").mkdir(parents=True)
    (stack / "shell-rc.sh").touch()
    base = {
        "HOME": "/home/u", "CUDA_VISIBLE_DEVICES": "0",
        "WM_PROJECT_DIR": "/usr/lib/openfoam/openfoam2406",
        "WM_PROJECT_USER_DIR": str(stack / "user"),
        "FOAM_USER_LIBBIN": f"{stack}/user/platforms/{CPU}/lib",
        "MPI_ARCH_PATH": "/usr/lib/x86_64-linux-gnu/openmpi",
        "AXQUA_ENV_CAPTURED": "1",
        "PATH": f"{stack}/bin:/usr/lib/openfoam/openfoam2406/platforms/{CPU}/bin:/usr/bin",
        "LD_LIBRARY_PATH": (f"{stack}/user/platforms/{CPU}/lib:"
                            f"/usr/lib/openfoam/openfoam2406/platforms/{CPU}/lib:/opt/x/lib"),
    }
    out = runtime.gpu_process_environment(base)
    assert out == {"HOME": "/home/u", "CUDA_VISIBLE_DEVICES": "0", "PATH": "/usr/bin",
                   "LD_LIBRARY_PATH": "/opt/x/lib"}


def _gpu_runtime(tmp_path, monkeypatch, *, answers=None, **of):
    """A runtime for the GPU whose shell commands are recorded, not run."""
    script = tmp_path / "shell-rc.sh"
    script.touch()
    rt = runtime.OpenFoamRuntime(OpenFoam(gpu_bashrc=script, device="gpu", **of))
    calls = []

    def run(self, command, cwd=None, check=True, on_line=None, should_stop=None,
            env=None, grace=20.0):
        calls.append(SimpleNamespace(command=command, env=env, cwd=cwd))
        stdout = (answers or {}).get("probe", "") if "printf" in command else ""
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(runtime.ShellRuntime, "run", run)
    return rt, calls


def test_a_run_on_the_gpu_gets_a_memory_pool_and_a_clean_environment(
        tmp_path, monkeypatch):
    monkeypatch.setenv("WM_PROJECT_DIR", "/usr/lib/openfoam/openfoam2406")
    monkeypatch.delenv("FOAM_MEMORY_POOL", raising=False)
    rt, calls = _gpu_runtime(tmp_path, monkeypatch)
    rt.run("interFoam")
    assert calls[0].command.endswith("&& interFoam")
    assert runtime.GPU_MEMORY_POOL in calls[0].command
    assert '${FOAM_MEMORY_POOL:-' in calls[0].command        # the installation's wins
    assert "WM_PROJECT_DIR" not in calls[0].env


def test_a_run_on_the_gpu_is_one_process(tmp_path, monkeypatch):
    rt, calls = _gpu_runtime(tmp_path, monkeypatch)
    seen = {}
    monkeypatch.setattr(dicts, "activate",
                        lambda case, stage, cfg=None, **kw: seen.update(kw))
    monkeypatch.setattr(runtime.OpenFoamRuntime, "_prepare",
                        lambda self, case, n, layout: seen.update(n=n))
    monkeypatch.setattr(runtime.Layout, "of", staticmethod(lambda case: None))
    rt.run_stage(tmp_path, "run", end_time=10.0, n_processors=16, cfg=_Cfg(),
                 show_progress=False)
    assert seen == {"device": "gpu", "n": 1}
    assert not any("mpirun" in c.command or "-parallel" in c.command for c in calls)


def _probe(options=GPU, compiler="Nvidia-gpu", libbin="", appbin=""):
    return (f"WM_COMPILER={compiler}\nWM_OPTIONS={options}\nWM_PROJECT_VERSION=v2606\n"
            f"FOAM_USER_LIBBIN={libbin}\nFOAM_LIBBIN=\nFOAM_USER_APPBIN={appbin}\n"
            "FOAM_APPBIN=\n")


def test_a_build_for_the_cores_named_for_the_gpu_is_refused(tmp_path, monkeypatch):
    rt, _calls = _gpu_runtime(tmp_path, monkeypatch,
                              answers={"probe": _probe(CPU, "Gcc")})
    with pytest.raises(errors.EnvironmentError, match="build for the processor"):
        rt.check_gpu_build()


@pytest.mark.parametrize("where, accepted", [(GPU, True), (CPU, False), (None, False)])
def test_the_outflow_of_the_baw_needs_its_library_built_for_the_gpu(
        tmp_path, monkeypatch, where, accepted):
    folder = tmp_path / "platforms" / (where or GPU) / "lib"
    folder.mkdir(parents=True)
    if where is not None:
        (folder / installation.BAW_LIBRARY).touch()
    rt, _calls = _gpu_runtime(tmp_path, monkeypatch,
                              answers={"probe": _probe(libbin=str(folder))})
    if accepted:
        assert rt.check_gpu_build(library=installation.BAW_LIBRARY)["WM_OPTIONS"] == GPU
    else:
        with pytest.raises(errors.EnvironmentError, match="stage-discharge") as caught:
            rt.check_gpu_build(library=installation.BAW_LIBRARY)
        assert "Use the GPU: yes" in caught.value.remedy


def test_the_fine_sediment_on_the_gpu_needs_olsens_solver_built_for_it(
        tmp_path, monkeypatch):
    folder = tmp_path / "platforms" / CPU / "bin"
    folder.mkdir(parents=True)
    (folder / installation.FINE_SEDIMENT_SOLVER).touch()
    rt, _calls = _gpu_runtime(tmp_path, monkeypatch,
                              answers={"probe": _probe(appbin=str(folder))})
    with pytest.raises(errors.EnvironmentError, match="Olsen's sediDriftFoam2"):
        rt.check_gpu_build(program=installation.FINE_SEDIMENT_SOLVER)


def test_the_backend_checks_the_gpu_build_for_the_outflow_of_the_baw(
        tmp_path, monkeypatch):
    from axqua.solvers.openfoam.backend import BACKEND

    (tmp_path / "constant" / "polyMesh").mkdir(parents=True)
    (tmp_path / "constant" / "polyMesh" / "faces").touch()
    asked = []

    class Refusing:
        def __init__(self, of, *, device=None):
            self.device = device or of.device

        def check_gpu_build(self, *, library=None, program=None):
            asked.append(library)
            raise errors.EnvironmentError("no library", subject="x")

    monkeypatch.setattr(runtime, "OpenFoamRuntime", Refusing)
    cfg = _Cfg(outflow_boundary="rating-curve")
    cfg.openfoam_case_dir = tmp_path
    with pytest.raises(errors.EnvironmentError):
        BACKEND.run(cfg, None, device="gpu", check_mesh=False)
    assert asked == [installation.BAW_LIBRARY]
    asked.clear()
    cfg = _Cfg()
    cfg.openfoam_case_dir = tmp_path
    with pytest.raises(errors.EnvironmentError):
        BACKEND.run(cfg, None, device="gpu", check_mesh=False)
    assert asked == [None]                     # a fixed level needs no library


# --------------------------------------------------------------------------- #
# the jobs
# --------------------------------------------------------------------------- #


def _spec(job_id, kind="openfoam-run", device=None):
    return SimpleNamespace(job_id=job_id, solver="openfoam", kind=kind,
                           options=SimpleNamespace(device=device))


class _Cancel:
    def __init__(self, after):
        self.after, self.looks = after, 0

    def check(self):
        self.looks += 1
        if self.looks >= self.after:
            raise KeyboardInterrupt("cancelled while waiting")


def test_which_jobs_compute_on_the_gpu():
    gpu, cpu = SimpleNamespace(openfoam=OpenFoam(device="gpu")), SimpleNamespace(
        openfoam=OpenFoam())
    assert workspace.on_the_gpu(_spec("a"), gpu)
    assert workspace.on_the_gpu(_spec("a", device="gpu"), cpu)       # the option wins
    assert not workspace.on_the_gpu(_spec("a", device="cpu"), gpu)
    assert workspace.on_the_gpu(_spec("a", kind="openfoam-sediment"), gpu)
    assert not workspace.on_the_gpu(_spec("a", kind="openfoam-calibration"), gpu)
    assert not workspace.on_the_gpu(_spec("a", kind="openfoam-build"), gpu)


def test_jobs_on_the_gpu_take_turns(tmp_path):
    cfg = SimpleNamespace(openfoam=OpenFoam(device="gpu"))
    with workspace.held_device(_spec("first"), cfg, folder=tmp_path) as lock:
        assert lock is not None
        with pytest.raises(KeyboardInterrupt):
            with workspace.held_device(_spec("second", kind="openfoam-sediment"), cfg,
                                       cancel=_Cancel(after=2), poll=0.01,
                                       folder=tmp_path):
                raise AssertionError("the second must not start")
        # one on the cores does not wait
        with workspace.held_device(_spec("third", device="cpu"), cfg,
                                   folder=tmp_path) as free:
            assert free is None
    with workspace.held_device(_spec("second"), cfg, folder=tmp_path) as lock:
        assert lock is not None


def test_the_option_of_a_job_replaces_the_device_of_the_case():
    from axqua.jobs import executor

    cfg = SimpleNamespace(openfoam=OpenFoam())
    executor._apply_device(cfg, _spec("a", device="gpu"))
    assert cfg.openfoam.device == "gpu"
    executor._apply_device(cfg, _spec("a", device=None))
    assert cfg.openfoam.device == "gpu"
    cfg = SimpleNamespace(openfoam=OpenFoam(solver="interIsoFoam"))
    with pytest.raises(errors.ConfigError, match="interFoam only"):
        executor._apply_device(cfg, _spec("a", device="gpu"))
    assert cfg.openfoam.device == "cpu"


def test_the_run_options_accept_the_device():
    from axqua.jobs.model import OpenFoamRunOptions, OpenFoamSedimentRunOptions

    assert OpenFoamRunOptions.from_dict({"device": "gpu"}).device == "gpu"
    assert OpenFoamSedimentRunOptions.from_dict({"device": "gpu"}).device == "gpu"
    assert OpenFoamRunOptions().device is None


# --------------------------------------------------------------------------- #
# the code review of 2026-12-09
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("kind", ["openfoam-calibration", "openfoam-validation",
                                  "openfoam-build", "openfoam-sediment-build"])
def test_a_job_that_never_computes_on_the_gpu_checks_the_installation_for_the_cores(kind):
    """Finding 1: a calibration of a case set to the GPU checked the installation for
    the GPU, which HydroBayesCal never uses, and was refused without one."""
    from axqua.jobs import executor

    cfg = SimpleNamespace(openfoam=OpenFoam(device="gpu"))
    executor._apply_device(cfg, _spec("a", kind=kind))
    assert cfg.openfoam.device == "cpu"
    on_the_gpu = SimpleNamespace(openfoam=OpenFoam(device="gpu"))
    executor._apply_device(on_the_gpu, _spec("a"))
    assert on_the_gpu.openfoam.device == "gpu"


_HOLD = """
import sys, time
sys.path.insert(0, sys.argv[2])
from axqua.jobs import workspace
lock = workspace.DeviceLock(folder=sys.argv[1])
assert lock.acquire("job-of-another")
print("held", flush=True)
time.sleep(60)
"""


def test_the_gpu_is_held_for_the_computer_and_freed_with_the_process_that_holds_it(tmp_path):
    """Finding 2: the lock was a file in the data folder of one user, so the jobs of two
    users shared the card, and a home folder shared between two computers made the
    jobs of one wait for the GPU of the other."""
    import os
    import stat
    import sys

    source = Path(workspace.__file__).resolve().parents[2]
    child = subprocess.Popen([sys.executable, "-c", _HOLD, str(tmp_path), str(source)],
                             stdout=subprocess.PIPE, text=True)
    lock = workspace.DeviceLock(folder=tmp_path)
    try:
        assert child.stdout.readline().strip() == "held"
        assert not lock.acquire("mine")
        assert lock.holder() == "job-of-another"
    finally:
        child.kill()
        child.wait()
        child.stdout.close()
    assert lock.acquire("mine")                    # the system freed it with the process
    try:
        assert lock.holder() == "mine"
        if os.name != "nt":
            assert stat.S_IMODE(lock.path.stat().st_mode) == 0o666
            assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o1777
    finally:
        lock.release()
    assert lock.path.exists()                      # never deleted: it may be another's


def test_the_lock_of_the_gpu_belongs_to_the_computer_not_to_a_user():
    from axqua.jobs import paths as jobpaths
    from axqua.jobs import procs

    lock = workspace.DeviceLock()
    assert lock.folder == workspace.device_folder()
    assert jobpaths.data_dir() not in lock.path.parents
    assert Path.home() not in lock.path.parents
    assert lock.path.name.startswith("gpu-") and procs.host_id().split(".")[0] in lock.path.name


def test_the_installation_for_the_gpu_is_entered_its_own_way(tmp_path):
    """Finding 3: the GPU installation was entered the way the one for the cores is
    (its WSL, its distribution, its shell), from a copy of the CPU environment."""
    from axqua.config import Environment

    gpu = tmp_path / "gpu" / "shell-rc.sh"
    gpu.parent.mkdir()
    gpu.touch()
    of = OpenFoam(gpu_bashrc=gpu, device="gpu",
                  environment=Environment(kind="posix", shell="/opt/cpu/bin/bash"),
                  gpu_environment=Environment(kind="wsl", distro="Ubuntu-24.04"))
    env = runtime.gpu_environment(of)
    assert str(getattr(env.kind, "value", env.kind)) == "wsl"
    assert env.distro == "Ubuntu-24.04" and env.shell is None
    assert Path(env.setup_script) == gpu and env.assume_entered is False


def test_the_case_enters_the_gpu_installation_as_its_own_profile_entry_says(monkeypatch):
    from axqua import config
    from axqua.config import Environment
    from axqua.core import profile as plugin_profile
    from axqua.core import schema

    monkeypatch.setattr(plugin_profile, "load_active", lambda *a, **k: None)
    script = "\\\\wsl.localhost\\Ubuntu\\home\\u\\.local\\openfoam-gpu-v2606\\shell-rc.sh"
    env = config._machine_environment("openfoam_gpu", Environment(), script)
    assert (env.kind, env.distro) == ("wsl", "Ubuntu")
    assert "gpu_environment" in schema.MACHINE_FIELDS["openfoam"]


def test_a_job_on_the_gpu_records_the_installation_for_the_gpu(fake_case, tmp_path):
    """Finding 4: the submission bound and recorded the installation for the cores."""
    from axqua.jobs import submit as submit_mod

    gpu = tmp_path / "openfoam-gpu" / "shell-rc.sh"
    gpu.parent.mkdir()
    gpu.touch()
    fake_case.openfoam.gpu_bashrc = gpu
    fake_case.openfoam.n_processors = 8
    spec = submit_mod.build_spec(fake_case, "openfoam-run", options={"device": "gpu"})
    assert spec.solver_profile == "openfoam_gpu-from-config"
    assert spec.environment["setup_script"] == str(gpu)
    assert spec.resources.mpi_processes == 1
    cores = submit_mod.build_spec(fake_case, "openfoam-run")
    assert cores.solver_profile == "openfoam-from-config"
    assert cores.resources.mpi_processes == 8


def test_the_submission_of_a_job_on_the_gpu_checks_the_installation_for_the_gpu(
        fake_case, tmp_path, monkeypatch):
    from axqua.jobs import submit as submit_mod

    seen: list[str] = []
    monkeypatch.setattr(submit_mod, "_validate_and_capture",
                        lambda profile, env, spec: seen.append(profile.solver) or {})
    monkeypatch.setattr(submit_mod, "_captured_quietly",
                        lambda profile: seen.append("quietly:" + profile.solver) or {})
    monkeypatch.setattr(submit_mod, "create_job",
                        lambda cfg, spec, job_root=None: SimpleNamespace(root=tmp_path))
    monkeypatch.setattr(submit_mod, "_note_in_runner_log", lambda jd, warned: None)
    monkeypatch.setattr(submit_mod, "_launch", lambda *args: seen.append("launched"))
    monkeypatch.setattr(submit_mod, "_index", lambda jd: None)
    monkeypatch.setattr(workspace, "enqueue", lambda *args: None)

    with pytest.raises(errors.EnvironmentError) as caught:
        submit_mod.submit_job(fake_case, "openfoam-run", options={"device": "gpu"})
    assert caught.value.subject == "solvers.openfoam_gpu.setup_script"
    assert "Use the GPU" in caught.value.remedy and seen == []

    gpu = tmp_path / "openfoam-gpu" / "shell-rc.sh"
    gpu.parent.mkdir()
    gpu.touch()
    fake_case.openfoam.gpu_bashrc = gpu
    submit_mod.submit_job(fake_case, "openfoam-run", options={"device": "gpu"})
    assert seen == ["openfoam_gpu", "quietly:openfoam", "launched"]
    seen.clear()
    submit_mod.submit_job(fake_case, "openfoam-run")
    assert seen == ["openfoam", "launched"]


def test_a_profile_entry_of_the_gpu_installation_runs_one_process():
    from axqua.core.profile import SolverBinding
    from axqua.jobs import profiles

    plugin = SimpleNamespace(
        name="laptop", job_root=None, launcher=None,
        script=lambda solver: "/srv/u/opt/openfoam/gpu/shell-rc.sh" if solver == "openfoam_gpu" else None,
        solvers={"openfoam_gpu": SolverBinding(environment="wsl", distro="Ubuntu", mpi_processes=8)})
    found = profiles.from_plugin_profile(plugin, "openfoam_gpu", SimpleNamespace(openfoam=OpenFoam()))
    assert (found.solver, found.environment, found.distro, found.mpi_processes) == \
        ("openfoam_gpu", "wsl", "Ubuntu", 1)


# --------------------------------------------------------------------------- #
# the code review of 2026-12-12
# --------------------------------------------------------------------------- #


def test_the_fine_sediment_run_on_the_gpu_ignores_the_free_surface_solver():
    """sediDriftFoam2 computes the fine sediment, whatever openfoam.solver says, and the
    job was refused with "runs interFoam only" for a case set to interIsoFoam."""
    from axqua.jobs import executor

    cfg = SimpleNamespace(openfoam=OpenFoam(solver="interIsoFoam"))
    executor._apply_device(cfg, _spec("a", kind="openfoam-sediment", device="gpu"))
    assert cfg.openfoam.device == "gpu"


def test_the_device_of_a_job_is_checked_without_the_installation(tmp_path):
    """A removed installation for the cores made a GPU run fail with a raw
    FileNotFoundError (axqua.unexpected); the environment check is where it belongs."""
    from axqua.jobs import executor

    cfg = SimpleNamespace(openfoam=OpenFoam(bashrc=tmp_path / "gone" / "bashrc"))
    executor._apply_device(cfg, _spec("a", device="gpu"))
    assert cfg.openfoam.device == "gpu"
