"""What an installation of TELEMAC or OpenFOAM can do for aXqua.

A profile names the environment script of a simulation code. Entering that script and finding the variables of the code (:meth:`SolverEnvironment.validate`) tells a working installation from a file that merely exists, but not whether the installation has the parts aXqua needs: a TELEMAC built without GAIA runs every hydraulic simulation and fails on the first morphodynamic one, and an OpenFOAM without Olsen's ``sediDriftFoam2`` runs the free-surface simulations and not the fine sediment. Both failures used to come at run time, far from the cause.

:func:`inspect` enters the script once and then looks, in the environment it produced, for each part aXqua uses (:class:`Module`). The parts are of two kinds:

* **required**: without them aXqua cannot run the code at all (TELEMAC-2D, the solvers of OpenFOAM that every simulation uses). A missing one makes the installation invalid, the error ``axqua.environment.solver_incomplete``.
* **optional**: without them one aXqua module does not work and everything else does (GAIA, TELEMAC-3D, parallel runs, user Fortran; sediDriftFoam2, the stage-discharge outflow of the BAW, the release v2406). Each missing one is the warning ``axqua.environment.module_missing``, which names what will not work.

This is what the *Setup Wizard* of the plugin shows for an existing installation, and what *Check* of the profile reports (:func:`axqua.core.profile.check` calls it).

The OpenFOAM that runs on the GPU is a second installation (``openfoam_gpu``, :data:`OPENFOAM_GPU`): OpenFOAM's GPU branch is an architecture of its own (``WM_COMPILER=Nvidia-gpu``), and what aXqua's installer compiles for it (Olsen's solvers, the library of the BAW) is only usable there when compiled with that compiler. Its required parts are ``interFoam``, ``checkMesh`` and the build for the GPU itself; Olsen's solver, the library of the BAW in a folder of that architecture and a GPU this computer shows are optional, so a computer without a GPU can build it and be told why it cannot run it.

The files are looked for on this computer, with the ``PATH`` and the variables the script set. A script inside a WSL distribution cannot be looked into from Windows, so there the parts are reported as not checked. Nothing here imports a solver backend (the rule of :mod:`axqua.core`): the names of the files it looks for are kept here, and a test compares them with the backends that use them.
"""

from __future__ import annotations

import fnmatch
import glob
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from shutil import which as _find
from typing import Any

from axqua.core.diagnostics import ERROR, WARNING, Finding

__all__ = ["BAW_LIBRARY", "FINE_SEDIMENT_SOLVER", "FV_GPU_SOURCE", "FV_WALL_FRICTION_MARKER",
           "FV_WALL_FRICTION_REFUSAL", "FV_TURBULENCE_REFUSAL", "GPU_COMPILERS", "OPENFOAM_GPU",
           "TELEMAC_GPU", "built_for", "telemac_fv_turbulence", "telemac_fv_wall_friction",
           "telemac_offload", "telemac_without_mpi", "NO_MPI_MARK",
           "Inspection", "Module", "SCRIPT_PATTERNS", "gpu_build", "gpu_visible",
           "inspect", "which_file"]

#: The OpenFOAM release aXqua installs unless asked for another (also in
#: :mod:`axqua.core.profile`).
OPENFOAM_RELEASE = "2406"

#: Every release of OpenCFD's OpenFOAM that aXqua writes its dictionaries for and that its
#: installer builds Olsen's solvers and the library of the BAW against, the default first.
#: v2606 since 1.8.1: the solvers and the library compile against it unchanged, the BAW's
#: own test and the Isar example with the rating outflow run on it (2026-12-14).
OPENFOAM_RELEASES = (OPENFOAM_RELEASE, "2606")


def openfoam_releases() -> str:
    """The supported releases in words: ``v2406 or v2606``."""
    return " or ".join("v" + release for release in OPENFOAM_RELEASES)


#: Olsen's solver of the fine sediment (``axqua.solvers.openfoam.sediment.SOLVER``).
FINE_SEDIMENT_SOLVER = "sediDriftFoam2"

#: The library of the stage-discharge outflow of the BAW
#: (``axqua.solvers.openfoam.dicts.BAW_LIBRARY``).
BAW_LIBRARY = "lib_BAW_public_BCs_v2412_20260813.so"

#: The key of the OpenFOAM installation that runs on the GPU, in a profile and here. It
#: is a second installation beside ``openfoam``: the GPU build is an architecture of its
#: own (``WM_COMPILER=Nvidia-gpu``), and everything compiled for it, Olsen's solvers and
#: the library of the BAW included, has to be compiled with the same compiler.
OPENFOAM_GPU = "openfoam_gpu"

#: The key of the TELEMAC installation whose finite volumes compute on the GPU, in a
#: profile and here: aXqua's patched TELEMAC (branch ``axqua-fv``) compiled with OpenMP
#: offload (nvfortran ``-mp=gpu`` for NVIDIA, amdflang ``--offload-arch`` for AMD). A
#: second installation beside ``telemac``, which it can replace for every other run.
TELEMAC_GPU = "telemac_gpu"

#: The module of that TELEMAC with the GPU kernels, relative to ``HOMETEL``.
FV_GPU_SOURCE = "sources/telemac2d/fv_gpu.f"

#: What an OpenMP offload compiler names the device code of a kernel in a library:
#: LLVM (amdflang, flang, ifx) ``__omp_offloading_<id>_<routine>_l<line>``, the NVIDIA
#: HPC compilers (nvfortran ``-mp=gpu``) ``nvkernel_<module>_<routine>_...`` and nothing
#: of the other (code review of 2026-12-11: the NVIDIA build was taken for one for the
#: processor).
OFFLOAD_MARKS = (b"__omp_offloading_", b"nvkernel_")

#: The values of ``WM_COMPILER`` of OpenFOAM's GPU branch (``wmake/rules/linux64Nvidia-gpu``
#: and ``linux64Amd-gpu``; https://gitlab.com/openfoam/gpu/openfoam-ecse, wiki "build").
GPU_COMPILERS = ("Nvidia-gpu", "Amd-gpu")

#: What the environment script of each code is called, relative to its installation,
#: for the text of the wizard and for the hint about a file of another name.
SCRIPT_PATTERNS = {
    # a .bat is what TELEMAC built natively on Windows is entered by (cmd cannot source a .sh)
    "telemac": ("configs/pysource.*.bat", "configs/pysource.*.sh") if os.name == "nt"
               else ("configs/pysource.*.sh",),
    "openfoam": ("shell-rc.sh", "etc/bashrc"),
    OPENFOAM_GPU: ("shell-rc.sh", "etc/bashrc"),
    # the pysource of the build for the GPU, beside the one for the processor
    TELEMAC_GPU: ("configs/pysource.*gpu*.sh", "configs/pysource.*-amd.sh"),
}

#: ``(name, what it is, what does not work without it)`` of the optional parts.
TELEMAC_OPTIONAL = (
    ("telemac3d", "TELEMAC-3D",
     "the 3D simulations (Steady 3D, Unsteady 3D) and the vertical convergence study"),
    ("gaia", "GAIA",
     "the morphodynamics (sediment transport with GAIA), also in the hydrology mode"),
    ("parallel", "parallel runs (partel and an MPI launcher)",
     "simulations on more than one processor core"),
    ("fortran", "the Fortran compiler of the build",
     "user Fortran: the Green-Ampt infiltration of the hydrology mode and the "
     "gain-lose exchange"),
)
OPENFOAM_OPTIONAL = (
    ("release", "OpenFOAM " + openfoam_releases(),
     "reading the input files aXqua writes for " + openfoam_releases() + " (another "
     "release may stop at a file it does not understand)"),
    ("sediment", f"Olsen's {FINE_SEDIMENT_SOLVER}",
     "the fine sediment simulation (Morphodynamics with OpenFOAM)"),
    ("rating", "the stage-discharge outflow boundary of the BAW",
     "an OpenFOAM outflow on a stage-discharge (rating) curve"),
)

#: The programs of OpenFOAM that every aXqua simulation uses.
OPENFOAM_REQUIRED = ("interFoam", "checkMesh", "decomposePar", "reconstructPar")

#: Each module code of the TELEMAC build, by the names its files carry.
_TELEMAC_FILES = {
    "telemac2d": ("bin/telemac2d*", "lib/libtelemac2d.*", "lib/telemac2d/*"),
    "telemac3d": ("bin/telemac3d*", "lib/libtelemac3d.*", "lib/telemac3d/*"),
    "gaia": ("lib/libgaia.*", "lib/gaia/*"),
}


@dataclass
class Module:
    """One part of an installation that aXqua uses."""

    name: str
    title: str
    available: bool | None          # None: not checked (WSL, or no build folder)
    required: bool = False
    needed_for: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "title": self.title, "available": self.available,
                "required": self.required, "needed_for": self.needed_for,
                "detail": self.detail}


@dataclass
class Inspection:
    """What :func:`inspect` found about one installation."""

    solver: str
    script: str
    valid: bool
    detail: str = ""
    version: str = ""
    folder: str = ""
    modules: list[Module] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def missing(self) -> list[Module]:
        """The optional parts that are not there."""
        return [m for m in self.modules if not m.required and m.available is False]

    def verdict(self) -> str:
        """One sentence for a person."""
        name = {"telemac": "TELEMAC", "openfoam": "OpenFOAM",
                OPENFOAM_GPU: "OpenFOAM for the GPU",
                TELEMAC_GPU: "TELEMAC for the GPU"}.get(self.solver, self.solver)
        if not self.valid:
            return (f"This is not a usable installation of {name}: " + self.detail
                    if self.detail else f"This is not a usable installation of {name}.")
        missing = self.missing
        if not missing:
            return f"{name} was found and the installation is valid and complete."
        return (f"{name} was found and the installation is valid, but some aXqua "
                "modules will not work:\n"
                + "\n".join(f"- {_capital(m.needed_for)} ({m.title} not found)"
                            for m in missing))

    def as_dict(self) -> dict[str, Any]:
        return {"solver": self.solver, "script": self.script, "valid": self.valid,
                "detail": self.detail, "version": self.version, "folder": self.folder,
                "verdict": self.verdict(),
                "modules": [m.as_dict() for m in self.modules],
                "findings": [f.as_dict() for f in self.findings]}


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def inspect(solver: str, script: str | os.PathLike, *, binding=None,
            subject: str | None = None, timeout: float = 120.0) -> Inspection:
    """Enter the environment script of *solver* and report what the installation has.

    *binding* is the :class:`~axqua.core.profile.SolverBinding` of a profile (how to enter the script: kind, shell, distribution, overrides); without one the script is entered as on this computer. Never raises.
    """
    from axqua.core.environment import SolverEnvironment, default_kind
    from axqua.core.profile import installation_of

    from axqua.core import wsl

    subject = subject or f"solvers.{solver}.setup_script"
    unc = wsl.from_unc(script)
    script = Path(script) if unc else Path(script).expanduser()
    out = Inspection(solver=solver, script=str(script), valid=False)
    folder = installation_of(solver, script)
    out.folder = str(folder or "")

    def add(severity: str, code: str, message: str, remedy: str = "") -> None:
        out.findings.append(Finding(severity, code, message, subject=subject,
                                    remedy=remedy))

    kind = getattr(binding, "environment", None) or ("wsl" if unc else default_kind())
    in_wsl = str(kind) == "wsl"
    distro = getattr(binding, "distro", None) or (unc[0] if unc else None)
    if in_wsl and distro is None and os.name == "nt":
        distro = wsl.default_distro()
    # From Windows, a file inside WSL is reached through \\wsl.localhost\<distro>\..., so its parts can be looked for as on Linux (they used to be "not checked")
    look = not in_wsl or (os.name == "nt" and distro is not None)
    if solver not in SCRIPT_PATTERNS:
        out.detail = f"aXqua knows no simulation code called {solver}"
        add(ERROR, "axqua.environment.solver_unreachable", out.detail)
        return out
    if (not in_wsl or unc) and not script.is_file():
        out.detail = f"the file {script} does not exist"
        add(ERROR, "axqua.environment.script_missing",
            f"the environment script of {solver} does not exist: {script}",
            "Select the script of the installation on this computer.")
        return out
    if not _named_like(solver, script):
        add(WARNING, "axqua.environment.unusual_script",
            f"{script.name} is not named like an environment script of {solver} ("
            + " or ".join(SCRIPT_PATTERNS[solver]) + ")",
            "Check that this is the script that sets up the installation.")

    overrides = dict(getattr(binding, "overrides", None) or {})
    if getattr(binding, "config_name", None):
        overrides.setdefault("USETELCFG", binding.config_name)
    environment = SolverEnvironment(
        kind=kind, setup_script=script, shell=getattr(binding, "shell", None),
        distro=distro,
        mpi_launcher=getattr(binding, "mpi_launcher", None), overrides=overrides)
    status = environment.validate(solver, timeout=timeout)
    if not status.ok:
        out.detail = status.detail
        add(ERROR, "axqua.environment.solver_unreachable",
            f"{solver} cannot be reached: {status.detail}",
            "Check that this is the environment script of a working installation.")
        return out
    if status.ambient:
        add(WARNING, "axqua.environment.ambient",
            f"the variables of {solver} were already set before its environment script "
            "ran, so the script may not be what provides them",
            "A job does not inherit the settings of a terminal. Make sure the script "
            "itself sets up the installation.")

    variables = dict(status.variables)
    if in_wsl and look:
        variables = seen_from_windows(variables, distro)
    if solver in ("telemac", TELEMAC_GPU):
        out.version = _telemac_version(variables)
        out.modules = _telemac_modules(variables, checked=look)
        if solver == TELEMAC_GPU:
            out.modules += _telemac_gpu_modules(variables, checked=look)
    elif solver == OPENFOAM_GPU:
        out.version = str(variables.get("WM_PROJECT_VERSION", ""))
        out.modules = _openfoam_gpu_modules(variables, checked=look)
    else:
        out.version = str(variables.get("WM_PROJECT_VERSION", ""))
        out.modules = _openfoam_modules(variables, checked=look)
        if look and gpu_build(variables):
            add(WARNING, "axqua.environment.gpu_build_for_cpu",
                f"this OpenFOAM is a build for the GPU ({variables.get('WM_OPTIONS', '')}), "
                "bound as the installation that runs on processor cores",
                f"Bind it as {OPENFOAM_GPU} and an OpenFOAM {openfoam_releases()} as openfoam.")

    lacking = [m for m in out.modules if m.required and m.available is False]
    out.valid = not lacking
    if lacking:
        out.detail = ("the environment was entered, but "
                      + ", ".join(m.title for m in lacking) + " "
                      + ("is" if len(lacking) == 1 else "are") + " missing")
        add(ERROR, "axqua.environment.solver_incomplete",
            f"{solver}: {out.detail}",
            "Select the environment script of a complete build, or install the "
            "program again with the Setup Wizard.")
    else:
        out.detail = status.detail
    for module in out.modules:
        if module.required or module.available is not False:
            continue
        if module.name == "release":
            add(WARNING, "axqua.environment.openfoam_version",
                f"this is OpenFOAM {out.version or 'of an unknown version'}; aXqua writes "
                f"input files for {openfoam_releases()}",
                f"Bind the environment script of OpenFOAM {openfoam_releases()}.")
            continue
        add(WARNING, "axqua.environment.module_missing",
            f"{solver} has no {module.title}, so {module.needed_for} will not work",
            _remedy(solver, module.name))
    return out


def _remedy(solver: str, name: str) -> str:
    if solver == OPENFOAM_GPU and name in ("sediment", "rating"):
        return ("It has to be compiled for the GPU build itself, with the same compiler: "
                "the OpenFOAM installer of aXqua does that with --gpu, and the "
                "shell-rc.sh of that installation sets it up.")
    if solver == TELEMAC_GPU and name in ("kernels", "offload"):
        return ("Bind the environment script of aXqua's patched TELEMAC (branch axqua-fv) "
                "built for the GPU: nvfortran -mp=gpu for NVIDIA, amdflang -fopenmp "
                "--offload-arch for AMD.")
    if solver in (OPENFOAM_GPU, TELEMAC_GPU) and name == "device":
        return ("Runs on the GPU need a GPU and its driver on this computer. The "
                "installation can still be built here.")
    if solver == "openfoam" and name in ("sediment", "rating"):
        return ("The OpenFOAM installation of the Setup Wizard compiles it; its "
                "shell-rc.sh sets it up.")
    if name == "parallel":
        return "Install an MPI library (OpenMPI) and build TELEMAC with it."
    return f"Build {solver} with this module, or leave it if the module is not used."


def _named_like(solver: str, script: Path) -> bool:
    text = script.as_posix()
    return any(fnmatch.fnmatch(text, "*/" + pattern) or fnmatch.fnmatch(script.name, pattern)
               for pattern in SCRIPT_PATTERNS[solver])


#: Marks variables of a WSL installation translated into the paths Windows sees them by.
SEEN_FROM_WINDOWS = "AXQUA_SEEN_FROM_WINDOWS"


def _which(name: str, variables: dict[str, str]) -> str | None:
    # on the PATH the script set, not on the one of this process
    if variables.get(SEEN_FROM_WINDOWS) or (os.name == "nt" and name.lower().endswith(".py")):
        # shutil.which on Windows accepts only the extensions of PATHEXT: Linux programs have none, and .py is not among them on most computers (the Windows test computer, 2026-11-09), although aXqua hands TELEMAC's launchers to Python and never runs them by their extension
        return which_file(name, variables.get("PATH", ""))
    return _find(name, path=variables.get("PATH", ""))


def which_file(name: str, path: str) -> str | None:
    """The first file called *name* in the folders of the Windows *path* (separated by ``;``), whatever its extension."""
    for folder in path.split(";"):
        candidate = Path(folder.strip('"')) / name if folder else None
        if candidate is not None and candidate.is_file():
            return str(candidate)
    return None


def seen_from_windows(variables: dict[str, str], distro: str) -> dict[str, str]:
    """The variables a script set inside the WSL distribution *distro*, with their Linux paths as Windows reaches them (``\\\\wsl.localhost\\<distro>\\...``), so the parts of the installation can be looked for from Windows."""
    from axqua.core.wsl import to_unc, to_windows

    def one(path: str) -> str:
        return to_windows(path, distro) if path.startswith("/mnt/") else to_unc(distro, path)

    out = {}
    for key, value in variables.items():
        if key == "PATH":
            out[key] = ";".join(one(part) for part in value.split(":") if part.startswith("/"))
        elif value.startswith("/") and ":" not in value and "\n" not in value:
            out[key] = one(value)
        else:
            out[key] = value
    out[SEEN_FROM_WINDOWS] = "1"
    return out


# --------------------------------------------------------------------------- TELEMAC


def telemac_build(variables: dict[str, str]) -> Path | None:
    """The build folder of a TELEMAC environment: ``BUILD_DIR`` of v9 (CMake), the configuration ``USETELCFG`` below ``$HOMETEL/builds``, or the one build there is."""
    build = variables.get("BUILD_DIR")
    if build and Path(build).is_dir():
        return Path(build)
    home = variables.get("HOMETEL")
    if not home:
        return None
    builds = Path(home) / "builds"
    config = variables.get("USETELCFG")
    if config and (builds / config).is_dir():
        return builds / config
    found = sorted(p for p in builds.glob("*") if p.is_dir()) if builds.is_dir() else []
    return found[0] if len(found) == 1 else None


#: The line with which the finite-volume kernel of TELEMAC-2D refuses friction on lateral
#: boundaries (``telemac2d_fv.F``; v9.1.1, v9.1.2 and the main branch of 2026-12).
FV_WALL_FRICTION_REFUSAL = "WALL FRICTION NOT TAKEN INTO ACCOUNT"

#: The line the fork of aXqua (branch ``axqua-fv``) carries in its place in
#: ``telemac2d_fv.F``, where it applies the wall stress.
FV_WALL_FRICTION_MARKER = "WALL FRICTION IS APPLIED IN SOURCE_MOMENT"


#: The line with which ``init_fv.f`` of every TELEMAC release refuses a turbulence model
#: other than constant viscosity with finite volumes.
FV_TURBULENCE_REFUSAL = "TURBULENCE MODEL NOT TAKEN INTO ACCOUNT"

#: The finite-volume Spalart-Allmaras model of aXqua's changes (commit cc9e1017d of the
#: branch ``axqua-fv``), the last of the models it added.
FV_TURBULENCE_SOURCE = "sources/telemac2d/spalart_allmaras_fv.f"


def _telemac_sources(script: str | os.PathLike | None) -> Path | None:
    if not script:
        return None
    from axqua.core.profile import installation_of

    try:
        return installation_of("telemac", script)
    except (OSError, ValueError):
        return None


#: The line by which the environment script that the installer of aXqua writes for a
#: build for the GPU says that the build has no MPI (AMD's amdflang brings none).
NO_MPI_MARK = '_AXQUA_MPI_ROOT=""'


def telemac_without_mpi(script: str | os.PathLike | None) -> bool:
    """Whether the TELEMAC of *script* was built without MPI by aXqua's installer.

    Its build for an AMD card (``configs/pysource.<system>-gpu.sh`` with
    :data:`NO_MPI_MARK`) computes every run on one process. ``False`` for any other
    script and whenever the script cannot be read.
    """
    if not script:
        return False
    try:
        text = Path(script).expanduser().read_text(errors="replace")
    except OSError:
        return False
    return any(line.strip() == NO_MPI_MARK for line in text.splitlines())


def telemac_fv_turbulence(script: str | os.PathLike | None) -> bool:
    """Whether the TELEMAC entered by *script* runs every turbulence model in finite volumes.

    Read from the sources, as :func:`telemac_fv_wall_friction`: aXqua's changes (the
    patch the installer applies by default since 2026-12-11) bring
    :data:`FV_TURBULENCE_SOURCE` and take :data:`FV_TURBULENCE_REFUSAL` out of
    ``init_fv.f``. ``False`` whenever that cannot be told, so an installation aXqua does
    not know keeps the constant viscosity every TELEMAC release accepts.
    """
    folder = _telemac_sources(script)
    if folder is None:
        return False
    try:
        text = (folder / "sources" / "telemac2d" / "init_fv.f").read_text(errors="replace")
    except OSError:
        return False
    return (folder / FV_TURBULENCE_SOURCE).is_file() and FV_TURBULENCE_REFUSAL not in text


def telemac_fv_wall_friction(script: str | os.PathLike | None) -> bool:
    """Whether the TELEMAC entered by *script* applies wall friction with finite volumes.

    Read from the sources of the installation the script belongs to, without entering
    it: ``sources/telemac2d/telemac2d_fv.F`` must carry :data:`FV_WALL_FRICTION_MARKER`
    and not :data:`FV_WALL_FRICTION_REFUSAL`. Asking for the fork's own line, not only for
    the absence of the refusal, keeps a release that words or places its refusal
    otherwise on the safe side. ``False`` whenever that cannot be told (no script, a
    script outside of an installation, no sources), so an installation aXqua does not
    know keeps the finite volumes without wall friction that every TELEMAC release runs.
    The sources are read, not the build: a fork whose sources were changed and not
    built again is taken for what its sources say.
    """
    if not script:
        return False
    from axqua.core.profile import installation_of

    try:
        folder = installation_of("telemac", script)
        if folder is None:
            return False
        text = (folder / "sources" / "telemac2d" / "telemac2d_fv.F").read_text(
            errors="replace")
        return FV_WALL_FRICTION_MARKER in text and FV_WALL_FRICTION_REFUSAL not in text
    except OSError:
        return False


def _has(build: Path, patterns) -> bool:
    return any(glob.glob(str(build / pattern)) for pattern in patterns)


def _telemac_version(variables: dict[str, str]) -> str:
    home = variables.get("HOMETEL")
    if not home:
        return ""
    for name in ("VERSION", "version.txt"):
        path = Path(home) / name
        if path.is_file():
            return path.read_text(errors="replace").strip().splitlines()[0][:40]
    return ""


def _fortran_compiler(build: Path, variables: dict[str, str]) -> tuple[bool | None, str]:
    """The compiler TELEMAC compiles user Fortran with, and whether it is there.

    TELEMAC v9 reads it from ``build_commands.json`` of the build, the older versions from ``cmd_obj`` of the configuration file ``SYSTELCFG``.
    """
    command = ""
    commands = build / "build_commands.json"
    if commands.is_file():
        try:
            data = json.loads(commands.read_text())
            command = str(data["telemac2d"]["library"]["compile"])
        except (ValueError, KeyError, TypeError):
            command = ""
    if not command:
        systel = variables.get("SYSTELCFG")
        if systel and Path(systel).is_file():
            for line in Path(systel).read_text(errors="replace").splitlines():
                key, _, value = line.partition(":")
                if key.strip() == "cmd_obj" and value.strip():
                    command = value.strip()
                    break
    if not command:
        return None, "the build names no compiler"
    compiler = command.split()[0]
    found = _which(compiler, variables) or (compiler if Path(compiler).is_file() else None)
    return (found is not None), compiler


def _telemac_modules(variables: dict[str, str], *, checked: bool) -> list[Module]:
    launcher = _which("telemac2d.py", variables) if checked else None
    build = telemac_build(variables) if checked else None
    core = Module("telemac2d", "TELEMAC-2D", None, required=True,
                  needed_for="every TELEMAC simulation")
    modules = [core]
    if not checked:
        core.detail = "not checked: the installation is inside WSL"
        modules += [Module(name, title, None, needed_for=what,
                           detail="not checked: the installation is inside WSL")
                    for name, title, what in TELEMAC_OPTIONAL]
        return modules
    if launcher is None:
        core.available = False
        core.detail = "telemac2d.py is not on the PATH the script sets"
    elif build is None:
        # A launcher without a build folder aXqua can find: the launcher decides.
        core.available = True
        core.detail = f"{launcher}; no build folder found below $HOMETEL/builds"
    else:
        core.available = _has(build, _TELEMAC_FILES["telemac2d"])
        core.detail = str(build) if core.available else f"not built in {build}"
    for name, title, what in TELEMAC_OPTIONAL:
        module = Module(name, title, None, needed_for=what)
        if name in _TELEMAC_FILES:
            if build is None:
                module.detail = "not checked: no build folder found"
            else:
                module.available = _has(build, _TELEMAC_FILES[name])
                if name == "telemac3d" and module.available:
                    module.available = _which("telemac3d.py", variables) is not None
                module.detail = str(build)
        elif name == "parallel":
            partel = ((build is not None and _has(build, ("bin/partel*",)))
                      or _which("partel", variables) is not None)
            mpi = next((m for m in (variables.get("MPIRUN", ""), "mpiexec", "mpirun")
                        if m and _which(m.split()[0], variables)), None)
            module.available = bool(partel and mpi)
            module.detail = ("partel and " + mpi if module.available else
                             "no MPI launcher on the PATH" if partel else "no partel")
        elif name == "fortran":
            if build is None:
                module.detail = "not checked: no build folder found"
            else:
                module.available, module.detail = _fortran_compiler(build, variables)
        modules.append(module)
    return modules


# -------------------------------------------------------------------------- OpenFOAM


def _openfoam_modules(variables: dict[str, str], *, checked: bool) -> list[Module]:
    if not checked:
        note = "not checked: the installation is inside WSL"
        return ([Module("solvers", "the OpenFOAM solvers", None, required=True,
                        needed_for="every OpenFOAM simulation", detail=note)]
                + [Module(name, title, None, needed_for=what, detail=note)
                   for name, title, what in OPENFOAM_OPTIONAL])
    absent = [name for name in OPENFOAM_REQUIRED if _which(name, variables) is None]
    modules = [Module("solvers", "the OpenFOAM solvers", not absent, required=True,
                      needed_for="every OpenFOAM simulation",
                      detail=("missing: " + ", ".join(absent)) if absent
                      else ", ".join(OPENFOAM_REQUIRED))]
    version = str(variables.get("WM_PROJECT_VERSION", ""))
    for name, title, what in OPENFOAM_OPTIONAL:
        module = Module(name, title, None, needed_for=what)
        if name == "release":
            module.available = any(release in version for release in OPENFOAM_RELEASES)
            module.detail = f"OpenFOAM {version or 'of an unknown version'}"
        elif name == "sediment":
            found = _which(FINE_SEDIMENT_SOLVER, variables)
            module.available = found is not None
            module.detail = found or f"no {FINE_SEDIMENT_SOLVER} on the PATH"
        elif name == "rating":
            folders = [variables.get("FOAM_USER_LIBBIN", ""), variables.get("FOAM_LIBBIN", ""),
                       *variables.get("LD_LIBRARY_PATH", "").split(os.pathsep)]
            found = next((str(Path(f) / BAW_LIBRARY) for f in folders
                          if f and (Path(f) / BAW_LIBRARY).is_file()), None)
            module.available = found is not None
            module.detail = found or f"no {BAW_LIBRARY} in the library folders"
        modules.append(module)
    return modules


# ------------------------------------------------------------------ OpenFOAM, GPU


#: The programs of OpenFOAM that a run on the GPU uses: it runs as one process, so
#: decomposePar and reconstructPar are not among them.
OPENFOAM_GPU_REQUIRED = ("interFoam", "checkMesh")

#: ``(name, what it is, what does not work without it)`` of the optional parts of the
#: GPU installation.
OPENFOAM_GPU_OPTIONAL = (
    ("sediment", f"Olsen's {FINE_SEDIMENT_SOLVER} compiled for the GPU",
     "the fine sediment simulation on the GPU"),
    ("rating", "the stage-discharge outflow boundary of the BAW compiled for the GPU",
     "an outflow on a stage-discharge (rating) curve on the GPU"),
    ("device", "a GPU this computer shows", "runs on the GPU on this computer"),
)


def gpu_build(variables: dict[str, str]) -> bool:
    """Whether the OpenFOAM environment *variables* is the build for the GPU.

    The GPU branch is packaged as an architecture of its own: ``WM_COMPILER`` is
    ``Nvidia-gpu`` or ``Amd-gpu``, and ``WM_OPTIONS`` carries the same word
    (``linux64Nvidia-gpuDPInt32Opt``).
    """
    compiler = str(variables.get("WM_COMPILER", ""))
    options = str(variables.get("WM_OPTIONS", ""))
    return compiler in GPU_COMPILERS or any(name in options for name in GPU_COMPILERS)


def gpu_visible(timeout: float = 15.0) -> tuple[bool | None, str]:
    """Whether this computer shows a GPU, and which: ``nvidia-smi -L`` (NVIDIA) or ``rocm-smi`` (AMD).

    ``None`` where neither program is there, which says nothing either way (a computer
    that only builds). Never raises.
    """
    import subprocess

    for program, argv in (("nvidia-smi", ["-L"]), ("rocm-smi", ["--showproductname"])):
        path = _find(program)
        if path is None:
            continue
        try:
            done = subprocess.run([path, *argv], capture_output=True, text=True,
                                  timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"{program} failed: {exc}"
        lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
        if done.returncode == 0 and lines:
            return True, lines[0]
        return False, (done.stderr.strip() or done.stdout.strip()
                       or f"{program} lists no GPU")
    return None, "neither nvidia-smi nor rocm-smi is installed"


def built_for(path: str, variables: dict[str, str]) -> bool:
    """Whether *path* lies in a folder of the architecture of *variables*.

    A library or a program that aXqua's installer compiles lands in
    ``<prefix>/user/platforms/$WM_OPTIONS/...``. The CPU and the GPU installation build
    files of the same name (the BAW library is ``lib_BAW_public_BCs_v2412_20260813.so``
    in both), and one compiled with GCC for the CPU, loaded into the GPU build, hands
    memory the GPU cannot reach to code that runs there.
    """
    options = str(variables.get("WM_OPTIONS", ""))
    return bool(options) and options in Path(path).parts


def telemac_offload(variables: dict[str, str]) -> bool | None:
    """Whether the TELEMAC-2D library of the build of *variables* carries GPU kernels.

    Read from ``lib/libtelemac2d.so`` (``.dll`` on Windows) of :func:`telemac_build`:
    an OpenMP offload compiler leaves the device code of every kernel there under one of
    :data:`OFFLOAD_MARKS`, a build for the processor has none. ``None`` where the build or
    its library cannot be found, which says nothing either way.
    """
    build = telemac_build(variables)
    if build is None:
        return None
    for name in ("libtelemac2d.so", "libtelemac2d.dll", "libtelemac2d.dylib"):
        library = build / "lib" / name
        if library.is_file():
            break
    else:
        return None
    import mmap

    try:
        with open(library, "rb") as handle, \
                mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
            return any(data.find(mark) >= 0 for mark in OFFLOAD_MARKS)
    except (OSError, ValueError):
        return None


def _telemac_gpu_modules(variables: dict[str, str], *, checked: bool) -> list[Module]:
    """The parts that make a TELEMAC the installation for the GPU (:data:`TELEMAC_GPU`)."""
    what = "the finite volumes of TELEMAC-2D on the GPU"
    if not checked:
        note = "not checked: the installation is inside WSL"
        return [Module("kernels", "the finite-volume kernels for the GPU", None,
                       required=True, needed_for=what, detail=note),
                Module("offload", "the build for the GPU", None, required=True,
                       needed_for=what, detail=note),
                Module("device", "a GPU this computer shows", None,
                       needed_for="runs on the GPU on this computer", detail=note)]
    home = variables.get("HOMETEL", "")
    source = Path(home) / FV_GPU_SOURCE if home else None
    has_kernels = source is not None and source.is_file()
    offload = telemac_offload(variables)
    device = Module("device", "a GPU this computer shows", None,
                    needed_for="runs on the GPU on this computer")
    device.available, device.detail = gpu_visible()
    return [
        Module("kernels", "the finite-volume kernels for the GPU", has_kernels,
               required=True, needed_for=what,
               detail=str(source) if has_kernels else
               f"no {FV_GPU_SOURCE} in {home or 'HOMETEL (not set)'}: not aXqua's patched "
               "TELEMAC"),
        # None (no library found) is not held against it: the kernels decide
        Module("offload", "the build for the GPU", offload, required=offload is False,
               needed_for=what,
               detail={True: "libtelemac2d carries OpenMP offload kernels",
                       False: "libtelemac2d has no OpenMP offload kernels: a build for "
                              "the processor",
                       None: "the library libtelemac2d of the build was not found"}[offload]),
        device,
    ]


def _openfoam_gpu_modules(variables: dict[str, str], *, checked: bool) -> list[Module]:
    if not checked:
        note = "not checked: the installation is inside WSL"
        return ([Module("solvers", "the OpenFOAM solvers", None, required=True,
                        needed_for="every OpenFOAM simulation on the GPU", detail=note),
                 Module("offload", "the build for the GPU", None, required=True,
                        needed_for="every OpenFOAM simulation on the GPU", detail=note)]
                + [Module(name, title, None, needed_for=what, detail=note)
                   for name, title, what in OPENFOAM_GPU_OPTIONAL])
    absent = [name for name in OPENFOAM_GPU_REQUIRED if _which(name, variables) is None]
    options = str(variables.get("WM_OPTIONS", ""))
    modules = [
        Module("solvers", "the OpenFOAM solvers", not absent, required=True,
               needed_for="every OpenFOAM simulation on the GPU",
               detail=("missing: " + ", ".join(absent)) if absent
               else ", ".join(OPENFOAM_GPU_REQUIRED)),
        Module("offload", "the build for the GPU", gpu_build(variables), required=True,
               needed_for="every OpenFOAM simulation on the GPU",
               detail=(f"WM_OPTIONS {options}" if options else "WM_OPTIONS is not set")
               + ("" if gpu_build(variables) else
                  f"; a build for the GPU has WM_COMPILER {' or '.join(GPU_COMPILERS)}")),
    ]
    for name, title, what in OPENFOAM_GPU_OPTIONAL:
        module = Module(name, title, None, needed_for=what)
        if name == "sediment":
            found = _which(FINE_SEDIMENT_SOLVER, variables)
            module.available = found is not None
            module.detail = found or f"no {FINE_SEDIMENT_SOLVER} on the PATH"
        elif name == "rating":
            folders = [variables.get("FOAM_USER_LIBBIN", ""), variables.get("FOAM_LIBBIN", "")]
            found = next((str(Path(f) / BAW_LIBRARY) for f in folders
                          if f and (Path(f) / BAW_LIBRARY).is_file()), None)
            module.available = found is not None and built_for(found, variables)
            module.detail = (found if module.available else
                             f"{found} is not in a folder of {options}" if found else
                             f"no {BAW_LIBRARY} in FOAM_USER_LIBBIN or FOAM_LIBBIN")
        elif name == "device":
            module.available, module.detail = gpu_visible()
        modules.append(module)
    return modules
