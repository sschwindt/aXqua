"""From the installer scripts to a plan that can be read before anything runs.

aXqua does not install TELEMAC or OpenFOAM by itself. It runs the installer scripts of
the repository named in :data:`REPOSITORY`, at the commit named in :data:`PINNED`, which
is the version this release of aXqua was tested with. Nothing is taken from a moving
branch unless the user asks for it (``--ref main``).

The OpenFOAM installer of that repository is shipped with aXqua (:data:`BUNDLED`, MIT
license), together with the source files of Olsen's sediment solvers (GPL-3.0-or-later),
because Olsen's web site is the only place they are published and it answered HTTP 502
in October 2026. The OpenFOAM and the ParaView/VisIt installations run that copy and
download nothing from the repository; a local copy (``$AXQUA_INSTALLERS``) or another
commit (``--ref``) still replaces it.

What aXqua adds to the scripts is what a click needs and a terminal does not:

*It asks no password.* The scripts install system packages with ``sudo``, which needs a
terminal. aXqua reads the package list **out of the script** (so the two cannot drift
apart), finds what is missing, and hands the one command to an administrator. The
scripts then run in their own mode without system packages (``--skip-apt``, or simply
without ``--install-system-packages``), as the ordinary user.

*It says beforehand what will happen.* A :class:`Plan` lists the commands, the folder,
the files that will exist afterwards, and everything that is not in order as findings.
The runner executes exactly the commands of the plan.

*It enters the result into the profile.* ``outputs`` maps a key of the profile
(``solvers.telemac.setup_script``) to the file the installation produces.

The scripts run in a cleaned environment: an active conda environment would otherwise
put its own ``cmake``, compilers and MPI in front of the system's, and the build would
mix the two.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from axqua.core.diagnostics import ERROR, WARNING, Finding
# One constant for the release the profile check accepts and the release that is installed.
from axqua.core.profile import OPENFOAM_RELEASE, OPENFOAM_RELEASES
from axqua.install import TELEMAC_TAG, telemac_source
from axqua.install import host as hosts
from axqua.install import visit_compat

__all__ = ["BUNDLED", "ENV_INSTALLERS", "PINNED", "REPOSITORY", "SCOPES", "SYSTEM_PATH",
           "TARGETS", "TITLES",
           "Options", "Plan", "Step", "admin_command", "clean_environment",
           "default_folder", "shadowed_tools",
           "elevation", "fetch_installers", "find_openfoam", "install_packages",
           "installer_python", "packages_needed", "packages_state", "plan"]

#: Where the installer scripts are published, and the commit this release was tested with.
REPOSITORY = "https://github.com/Ecohydraulics/numerical-software-installers"
PINNED = "c8d5867443da3e59578dde60e92ef579856fe497"

#: A local copy of the installer scripts, used instead of downloading them.
ENV_INSTALLERS = "AXQUA_INSTALLERS"

#: The folder that holds aXqua's own copy of ``OpenFOAM-installer`` (see the module text).
BUNDLED = Path(__file__).resolve().parent / "vendor"

TARGETS = ("telemac", "openfoam", "postprocessors", "gpu-compiler")

#: TELEMAC: whether it is also built for the graphics card (Options.telemac_gpu). ``auto``
#: builds it when a usable NVIDIA or AMD card and a compiler for it are found (the user's
#: order of 2026-12-11), ``yes`` builds it or says why not, ``no`` never.
TELEMAC_GPU_CHOICES = ("auto", "yes", "no")

#: In the installer scripts: aXqua's changes to TELEMAC and the build for the GPU, shared
#: by both TELEMAC installers. Scripts without it install TELEMAC as released.
TELEMAC_HELPER = "telemac-axqua/axqua_telemac.sh"

#: For whom a program is installed. ``user``: in the home folder, by the user alone, no
#: administrator rights. ``system``: in a folder below /opt that every user of the
#: computer can run from and nobody but an administrator can change.
SCOPES = ("user", "system")

#: Written into an installation for all users when it is handed over to root, so that a
#: later installation into the same folder may take it back (and nothing else).
SYSTEM_MARKER = ".axqua-installation"
TITLES = {
    "telemac": "TELEMAC",
    "openfoam": "OpenFOAM v2406 or v2606 with the sediment solvers",
    "postprocessors": "ParaView and VisIt",
    "gpu-compiler": "A compiler for the GPU (NVIDIA HPC SDK or AMD amdflang)",
}

#: What can be downloaded of the example cases of TELEMAC (Options.telemac_examples).
TELEMAC_EXAMPLES = ("inputs", "all", "none")

#: TELEMAC built on Windows itself (Options.modules): TELEMAC-2D with GAIA, or all modules.
MODULES = ("2d", "all")

#: The packages of the compiler environment of TELEMAC built on Windows, from conda-forge: the versions a Windows test computer built TELEMAC v9.1.1 with (2026-11-09).
WINDOWS_PACKAGES = ("python=3.12", "numpy", "scipy", "gfortran=15.2", "gcc=15.2", "cmake", "make", "git")

#: Where TELEMAC built on Windows comes from (no installer script: aXqua's own steps, axqua.install.windows_telemac).
_TELEMAC_SOURCE = "https://gitlab.pam-retd.fr/otm/telemac-mascaret"

#: What happens to an installation that exists in the folder (Options.reinstall).
#: ``""``/``continue``: the installer continues in it, keeping what is downloaded and
#: built; ``replace``: the earlier installation is removed first and installed anew.
REINSTALL = ("", "continue", "replace")

#: ``base -> (installer script, environment script it writes)``.
TELEMAC_SCRIPTS = {
    "debian12": ("debian12/telemac_debian12_installer.sh", "pysource.debian12.sh"),
    # the script of Debian 12 serves Debian 13 as well (installed on Debian 13.8, 2026-12-14)
    "debian13": ("debian12/telemac_debian12_installer.sh", "pysource.debian12.sh"),
    "ubuntu24": ("ubuntu24-mint22/telemac_ubuntu24_installer.sh", "pysource.mint22.sh"),
}
OPENFOAM_DIR = "OpenFOAM-installer"
PARAVIEW = Path("/usr/bin/paraview")

#: Packages that VisIt's own install script uses and the installer's lists do not name.
#: ``visit-install3_5_0`` unpacks its archive with cpio, which a full installation of
#: Debian or Ubuntu has (priority "important") and a minimal one lacks: on Debian 13.8
#: without it, VisIt was missing and the installer still ended with exit status 0
#: (2026-12-14). Added here rather than to the vendored installer, whose identity
#: would change with its list and send every existing OpenFOAM folder to ``replace``.
VISIT_INSTALL_PACKAGES = ("cpio",)

#: Packages an installer script names that its build does not use, per target. Where the
#: package sources do not offer one, a plan says so in a note instead of a warning that
#: sends the user to an administrator for nothing.
UNUSED_PACKAGES = {
    "telemac": {
        "libparmetis-dev": "the TELEMAC configuration links METIS and not ParMETIS, "
                           "which Debian 13 and Ubuntu 26.04 no longer offer",
    },
    # Ubuntu 26.04 calls it libxml2-16, whose libxml2.so.16 VisIt cannot use; the step
    # of visit_compat adds the libxml2.so.2 VisIt needs to its own folder.
    **{target: {"libxml2": "VisIt gets the libxml2.so.2 it needs from the step that adds "
                           "its libraries"} for target in ("openfoam", "postprocessors")},
}

#: Free space below which a plan warns, in GiB.
DISK_GB = {"telemac": 10, "openfoam": 4, "openfoam-source": 20, "postprocessors": 4,
           "openfoam-gpu": 25, "telemac-gpu": 4,
           # the archive, NVIDIA's unpacked installer and the installed SDK at once
           "gpu-compiler-nvidia": 30, "gpu-compiler-amd": 18}

#: The folder of the OpenFOAM installation that the build for the GPU goes into, so that
#: it is removed, continued and handed over to all users with the rest of it.
GPU_FOLDER = "gpu"

#: Where the NVIDIA HPC SDK keeps ``nvc++`` below the folder a user selects: the SDK
#: itself, ``Linux_x86_64/<version>``, its ``compilers`` folder or that folder's
#: ``bin`` (the patterns of the installer's own ``gpu.nvhpc_tools``).
NVHPC_PATTERNS = ("nvc++", "bin/nvc++", "compilers/bin/nvc++", "*/compilers/bin/nvc++",
                  "Linux_x86_64/*/compilers/bin/nvc++")

#: What a person can expect, per target.
ESTIMATES = {
    "telemac": "10 to 30 minutes",
    "telemac-all": "one to two hours; most of it downloads the example cases of TELEMAC",
    "telemac-none": "5 to 20 minutes",
    "telemac-windows": "20 to 40 minutes; the compilers are a download of several hundred MB",
    "telemac-windows-all": "one to two hours; the compilers are a download of several hundred MB",
    "telemac-windows-mpi": "25 to 45 minutes; the compilers are a download of several hundred MB",
    "telemac-windows-mpi-all": "one to two hours; the compilers are a download of several hundred MB",
    "openfoam": "a few minutes with an existing OpenFOAM",
    "openfoam-source": "several hours; OpenFOAM is compiled from its source code",
    "openfoam-gpu": "several hours more for the build for the GPU, which compiles the GPU "
                    "branch of OpenFOAM from its source code",
    "postprocessors": "a few minutes; VisIt is a download of 600 MB",
    "telemac-gpu": "10 to 30 minutes more for the build for the GPU",
    "gpu-compiler": "the download of several GB and about 10 minutes to unpack it",
    "postprocessors-paraview": "a moment",
}

#: Why VisIt is the recommended choice, said wherever a user decides against it.
VISIT_RECOMMENDED = ("aXqua recommends VisIt: its predefined figures of "
                     "three-dimensional results are rendered with it.")

_PACKAGE = re.compile(r"^[a-z0-9][a-z0-9+.\-]*$")

#: Installs VisIt with the installer's own pinned and checksummed download, without
#: the OpenFOAM build around it. Run with ``python -I -c``: nothing of aXqua and nothing
#: of the current folder is on the import path of that process.
VISIT_DRIVER = """\
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from sediment_installer.core import checked_download, clean_environment, run
from sediment_installer.visualization import install_visit

def clean_run(argv, cwd=None, log=None, env=None):
    run(argv, cwd=cwd, log=log, env=clean_environment())

prefix = Path(sys.argv[2]).expanduser().absolute()
launcher = install_visit(prefix, sys.argv[3], checked_download, clean_run)
print("VisIt launcher:", launcher, flush=True)
"""


#: Runs the OpenFOAM installer with the compilers of the operating system. The
#: installer builds with ``/usr/local/bin`` first on its search path; where that folder
#: holds another compiler, every solver fails to link against a packaged OpenFOAM. The
#: start scripts the installer writes use ``/usr/bin:/bin`` already; this gives the
#: build the same. Used only on a computer where the two differ.
OPENFOAM_DRIVER = """\
import sys
sys.path.insert(0, sys.argv[1])
from sediment_installer import core, installer

original = getattr(core, "clean_environment", None)
if original is not None:
    def system_tools_first():
        env = original()
        env["PATH"] = "/usr/bin:/bin"
        return env
    core.clean_environment = system_tools_first
    if hasattr(installer, "clean_environment"):
        installer.clean_environment = system_tools_first
raise SystemExit(installer.main(sys.argv[2:]))
"""


#: Prints the identity the OpenFOAM installer writes into a folder it installs into: a
#: hash of its own files and of the OpenFOAM it builds on. The installer refuses to
#: continue a folder whose identity differs, so the plan compares the two first.
IDENTITY_DRIVER = """\
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from sediment_installer import installer
reuse = Path(sys.argv[2]) if sys.argv[2] else None
release = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] else None
print(installer.identity(SimpleNamespace(reuse_openfoam=reuse, openfoam_version=release)))
"""


# --------------------------------------------------------------------------- options


@dataclass
class Options:
    """What a user can choose. Everything has a default that works."""

    folder: Path | None = None          # where to install
    scope: str = "user"                 # user: for me only | system: for all users
    tag: str = ""                       # TELEMAC: version tag; empty = the script's own
    salome: Path | None = None          # TELEMAC: a SALOME archive, optional
    #: TELEMAC: how much of its example cases to download. ``inputs``: the files a
    #: run of an example reads; ``all``: reference results and manuals as well;
    #: ``none``: the steering files only, which come with the source code.
    telemac_examples: str = "inputs"
    reuse_openfoam: str = "auto"        # auto | no | the etc/bashrc of an OpenFOAM v2406 or v2606
    #: OpenFOAM: the release, ``v2406`` or ``v2606``; empty: the release of the OpenFOAM
    #: the installation builds on, else v2406.
    openfoam_version: str = ""
    jobs: int | None = None             # processes for compiling
    visualization: bool = True          # OpenFOAM: also the postprocessors
    #: Whether VisIt is installed with the postprocessors. Recommended, and a choice:
    #: without it, ParaView alone is entered in the profile.
    visit: bool = True
    examples: bool = False
    smoke_test: bool = True
    installers: Path | None = None      # a local copy of the installer scripts
    ref: str = ""                       # another commit or branch of the scripts
    base: str = ""                      # the base of an unrecognized derivative
    bind: bool = True                   # enter the result into the profile
    #: What happens to an earlier installation in the folder (see :data:`REINSTALL`).
    reinstall: str = ""
    #: With ``reinstall: replace``: the folder of the earlier installation to remove,
    #: where it is not the installation folder (an OpenFOAM stack of another release,
    #: whose folder is named for it). Unset: the installation folder itself.
    replaces: Path | None = None
    #: Windows: build TELEMAC as a Windows program in the user folder, without WSL and without an administrator (one processor core unless ``mpi``; the command line sets ``mpi`` unless ``--one-core``).
    native: bool = False
    #: TELEMAC built on Windows: ``2d`` (TELEMAC-2D with GAIA, the tested build) or ``all``.
    modules: str = "2d"
    #: TELEMAC built on Windows: with parallel runs, MS-MPI and METIS in the installation folder (still no administrator).
    mpi: bool = False
    #: OpenFOAM: also build it for one NVIDIA GPU (``install.py --gpu``), into the folder
    #: :data:`GPU_FOLDER` of the installation. Off unless asked: OpenFOAM computes on the
    #: processor cores, and every case does until it says ``openfoam.device: gpu``.
    gpu: bool = False
    #: OpenFOAM for the GPU: the folder of the NVIDIA HPC SDK, which the user installed.
    #: aXqua installs nothing of NVIDIA (the user, 2026-12-08).
    nvhpc: Path | None = None
    #: OpenFOAM for the GPU: its compute capability (``cc86``), where ``nvidia-smi``
    #: cannot tell it. TELEMAC: also ``gfx1100`` for an AMD card.
    gpu_arch: str = ""
    #: TELEMAC: also built for the graphics card (:data:`TELEMAC_GPU_CHOICES`).
    telemac_gpu: str = "auto"
    #: TELEMAC: as released, without aXqua's changes (and so without the build for the GPU).
    stock: bool = False
    #: TELEMAC for an AMD card: the folder of amdflang (default: searched).
    amdflang: Path | None = None
    #: TELEMAC: build only the variant for the GPU into the installation in ``folder``.
    gpu_only: bool = False
    #: The compiler for the GPU: the user accepted its license (NVIDIA's license, AMD's
    #: notice of pre-production software), which the wizard shows.
    accept_license: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Options":
        data = dict(data or {})
        known = {f for f in cls.__dataclass_fields__}
        unknown = sorted(set(data) - known)
        if unknown:
            from axqua.core.errors import ConfigError
            raise ConfigError(f"unknown installation option {unknown[0]!r}",
                              subject=unknown[0],
                              remedy="Known options: " + ", ".join(sorted(known)))
        out = cls()
        for key, value in data.items():
            if key in ("folder", "salome", "installers", "nvhpc", "amdflang", "replaces"):
                value = Path(value).expanduser() if value not in (None, "") else None
            elif key == "jobs":
                value = int(value) if value not in (None, "") else None
            elif key in ("visualization", "visit", "examples", "smoke_test", "bind", "native", "mpi",
                         "gpu", "stock", "gpu_only", "accept_license"):
                value = bool(value)
            elif key == "scope":
                value = str(value or "user").strip().lower()
                if value not in SCOPES:
                    from axqua.core.errors import ConfigError
                    raise ConfigError(f"scope must be one of {', '.join(SCOPES)}, "
                                      f"got {value!r}", subject="scope")
            elif key == "reinstall":
                value = str(value or "").strip().lower()
                if value not in REINSTALL:
                    from axqua.core.errors import ConfigError
                    raise ConfigError("reinstall must be one of continue, replace, "
                                      f"got {value!r}", subject="reinstall")
            elif key == "openfoam_version":
                value = openfoam_version(value)
            elif key == "modules":
                value = str(value or "2d").strip().lower()
                if value not in MODULES:
                    from axqua.core.errors import ConfigError
                    raise ConfigError(f"modules must be one of {', '.join(MODULES)}, got {value!r}",
                                      subject="modules")
            elif key == "gpu_arch":
                value = str(value or "").strip().lower()
                if value and not re.fullmatch(r"cc[0-9]{2,3}|gfx[0-9]{2,4}[0-9a-f]?", value):
                    from axqua.core.errors import ConfigError
                    raise ConfigError("gpu_arch is a compute capability such as cc86 (NVIDIA) or an "
                                      f"architecture such as gfx1100 (AMD), got {value!r}",
                                      subject="gpu_arch")
            elif key == "telemac_gpu":
                value = str(value or "auto").strip().lower()
                if value not in TELEMAC_GPU_CHOICES:
                    from axqua.core.errors import ConfigError
                    raise ConfigError(f"telemac_gpu must be one of {', '.join(TELEMAC_GPU_CHOICES)}, "
                                      f"got {value!r}", subject="telemac_gpu")
            elif key == "telemac_examples":
                if isinstance(value, bool):         # the switch this setting once was
                    value = "inputs" if value else "none"
                value = str(value or "inputs").strip().lower()
                if value not in TELEMAC_EXAMPLES:
                    from axqua.core.errors import ConfigError
                    raise ConfigError(
                        f"telemac_examples must be one of {', '.join(TELEMAC_EXAMPLES)}, "
                        f"got {value!r}", subject="telemac_examples")
            else:
                value = str(value or "")
            setattr(out, key, value)
        if not out.reuse_openfoam:
            out.reuse_openfoam = "auto"
        return out

    def as_dict(self) -> dict[str, Any]:
        return {
            "folder": str(self.folder) if self.folder else "",
            "scope": self.scope,
            "tag": self.tag,
            "salome": str(self.salome) if self.salome else "",
            "telemac_examples": self.telemac_examples,
            "reuse_openfoam": self.reuse_openfoam,
            "jobs": self.jobs,
            "visualization": self.visualization,
            "visit": self.visit,
            "examples": self.examples,
            "smoke_test": self.smoke_test,
            "installers": str(self.installers) if self.installers else "",
            "ref": self.ref,
            "base": self.base,
            "bind": self.bind,
            "reinstall": self.reinstall,
            "native": self.native,
            "modules": self.modules,
            "mpi": self.mpi,
            "gpu": self.gpu,
            "nvhpc": str(self.nvhpc) if self.nvhpc else "",
            "gpu_arch": self.gpu_arch,
            "telemac_gpu": self.telemac_gpu,
            "stock": self.stock,
            "amdflang": str(self.amdflang) if self.amdflang else "",
            "gpu_only": self.gpu_only,
            "accept_license": self.accept_license,
        }


def windows_folder() -> Path:
    """Where TELEMAC built on Windows goes when the user names no folder: the source code, the build and the compiler environment side by side."""
    return Path.home() / "opt" / "telemac"


def conda_base(prefix: str | None = None) -> Path | None:
    """The conda installation aXqua runs from (Miniforge, Miniconda, Anaconda), or ``None``.

    aXqua is installed in an environment of it (``<base>\\envs\\axqua-env``); the plugin starts it without the variables of an activated conda, so the folder of this Python is what tells.
    """
    candidates = []
    if os.environ.get("CONDA_EXE"):
        candidates.append(Path(os.environ["CONDA_EXE"]).resolve().parents[1])
    here = Path(prefix or sys.prefix)
    candidates += [here.parents[1]] if here.parent.name.lower() == "envs" else []
    candidates.append(here)
    for base in candidates:
        if conda_program(base):
            return base
    return None


def conda_program(base: Path) -> Path | None:
    """The conda program of the installation *base*."""
    names = (("Scripts", "conda.exe"), ("condabin", "conda.bat"), ("_conda.exe",), ("bin", "conda"),
             ("condabin", "conda"))
    return next((base.joinpath(*name) for name in names if base.joinpath(*name).is_file()), None)


def openfoam_version(value: Any) -> str:
    """An OpenFOAM release as the installer names it (``v2606``), or '' for the default.

    ``2606`` and ``v2606`` are the same; a release aXqua does not support is a
    :class:`~axqua.core.errors.ConfigError`.
    """
    text = str(value or "").strip().lower().removeprefix("v")
    if not text:
        return ""
    if text not in OPENFOAM_RELEASES:
        from axqua.core.errors import ConfigError
        raise ConfigError(f"openfoam_version must be one of "
                          f"{', '.join('v' + r for r in OPENFOAM_RELEASES)}, got {value!r}",
                          subject="openfoam_version")
    return "v" + text


def default_folder(target: str, scope: str = "user", release: str = "") -> Path:
    """Where *target* is installed when the user names no folder.

    For all users, the folders below /opt are those that the discovery of
    :mod:`axqua.core.machine` searches, so the aXqua of every other user of the
    computer finds the installation without a profile entry. OpenFOAM's folder is named
    for its *release* (``v2606``; default v2406).
    """
    sediment = "openfoam-sediment-" + (openfoam_version(release) or "v" + OPENFOAM_RELEASE)
    if scope == "system":
        return {
            "telemac": Path("/opt/telemac"),
            "openfoam": Path("/opt") / sediment,
            "postprocessors": Path("/opt/axqua-postprocessors"),
            # a compiler for the GPU is always the user's own (gpu-compiler refuses system)
            "gpu-compiler": Path.home() / "opt",
        }[target]
    home = Path.home()
    return {
        "gpu-compiler": home / "opt",
        "telemac": home / "opt",
        "openfoam": home / ".local" / sediment,
        "postprocessors": home / ".local" / "axqua-postprocessors",
    }[target]


def existing_installation(target: str, installed: dict[str, str]) -> dict[str, Any]:
    """The folder of an installation of *target* that exists, told from its programs.

    *installed* maps a program (``telemac``, ``openfoam``, ``paraview``, ``visit``) to
    the file aXqua runs for it. The answer names the folder an installation wizard
    offers to install into again, and whether aXqua may remove what is in it: only an
    installation that one of the installers made is ever removed, never an OpenFOAM or
    a ParaView of the operating system.
    """
    out: dict[str, Any] = {"folder": "", "removable": False, "removes": "", "release": ""}
    if target == "telemac" and installed.get("telemac"):
        home = Path(installed["telemac"]).parent.parent       # configs/pysource.*.sh
        if home.name == "telemac-mascaret":
            out.update(folder=str(home.parent), removes=str(home),
                       removable=(home / "sources").is_dir() and (home / "configs").is_dir())
        else:
            out["folder"] = str(home)
    elif target == "openfoam" and installed.get("openfoam"):
        script = Path(installed["openfoam"])
        if (script.parent / ".sediment-installer.json").is_file():
            out.update(folder=str(script.parent), removes=str(script.parent),
                       removable=True, release=stack_release(script.parent))
        else:                                                 # <openfoam>/etc/bashrc
            api = _api(script)
            out.update(folder=str(script.parent.parent), release=f"v{api}" if api else "")
    elif target == "postprocessors" and installed.get("visit"):
        launcher = Path(installed["visit"])
        if len(launcher.parts) > 4 and launcher.parents[1].name.startswith("visit") \
                and launcher.parents[2].name == "apps":
            out.update(folder=str(launcher.parents[3]), removes=str(launcher.parents[1]),
                       removable=True)
    return out


def _removal(target: str, folder: Path) -> tuple[list[Path], str]:
    """What ``reinstall: replace`` removes in *folder*, or ``([], why not)``.

    Only what one of the installers made: the folder ``telemac-mascaret`` of TELEMAC
    (not the folder around it, which may hold other things), a folder the OpenFOAM
    installer marked as its own, and the VisIt folders below ``apps``.
    """
    folder = Path(os.path.abspath(folder))
    if folder in _NOT_A_FOLDER_FOR_ALL or folder == Path.home() or len(folder.parts) < 3:
        return [], f"{folder} is not the folder of one installation"
    if target == "telemac":
        home = folder / "telemac-mascaret"
        if not home.exists():
            return [], f"{folder} holds no TELEMAC installation"
        if not ((home / "sources").is_dir() and (home / "configs").is_dir()):
            return [], f"{home} does not look like a TELEMAC installation"
        return [home], ""
    if target == "openfoam":
        if not folder.exists():
            return [], f"{folder} holds no installation"
        if not (folder / ".sediment-installer.json").is_file():
            return [], (f"{folder} was not made by the OpenFOAM installer of aXqua, so "
                        "aXqua does not remove it")
        return [folder], ""
    if target == "gpu-compiler":
        return [], ("aXqua does not remove a compiler; it installs a missing one and keeps "
                    "one that is there")
    found = sorted(p for p in (folder / "apps").glob("visit*") if p.is_dir()) \
        if (folder / "apps").is_dir() else []
    if not found:
        return [], f"{folder} holds no VisIt installation"
    return found, ""


def default_jobs() -> int:
    """Processes for compiling: at most 8, and one per 2 GiB of memory.

    The rule of the OpenFOAM installer, repeated here so that the plan can show the
    number before the installer runs.
    """
    jobs = min(os.cpu_count() or 1, 8)
    try:
        memory = Path("/proc/meminfo").read_text().split("MemTotal:", 1)[1].split()[0]
        jobs = min(jobs, max(1, int(memory) // (2 * 1024 * 1024)))
    except (OSError, IndexError, ValueError):
        pass
    return jobs


# ----------------------------------------------------------------------- environment


#: The search path of an installation: the programs of the operating system first.
#: Everything the installers build against is a system package, compiled with the
#: system's compilers. A compiler that somebody once built into ``/usr/local/bin``
#: would otherwise come first, and what it compiles cannot be linked with them.
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/usr/local/sbin"

#: Build programs whose copy in ``/usr/local/bin`` changes what an installer builds.
SHADOWING = ("gcc", "g++", "c++", "cc", "cpp", "gfortran", "f95", "ld", "as", "ar",
             "make", "cmake", "flex", "bison", "mpirun", "mpicc", "mpicxx", "mpif90")


def shadowed_tools(local: Path = Path("/usr/local/bin"),
                   system: Path = Path("/usr/bin")) -> list[str]:
    """Build programs of the operating system that ``/usr/local/bin`` overrides."""
    found = []
    for name in SHADOWING:
        ours, theirs = system / name, local / name
        try:
            if ours.exists() and theirs.is_file() and not os.path.samefile(ours, theirs):
                found.append(name)
        except OSError:
            continue
    return found


def clean_environment() -> dict[str, str]:
    """The environment an installer runs in: the system's, and nothing of conda.

    The proxy and certificate variables are kept, because without them a download
    behind a proxy fails, and ``TELEMAC_REPO``, by which the scripts and aXqua's own
    download take TELEMAC from another server; the display variables are kept for the graphical installers
    of the postprocessors.

    The language is English (``C.UTF-8``) whatever the computer is set to: aXqua reads the answers of apt (``Unable to locate package``, ``selecting ... instead of``), which a German system writes in German, and an English installation log is one language with the English lines of aXqua (review of 2026-11-06).
    """
    if os.name == "nt":
        return _clean_windows_environment()
    keep = {"HOME", "USER", "LOGNAME", "TERM", "DISPLAY", "WSL_INTEROP", "WSL_DISTRO_NAME", "WSLENV",
            "AXQUA_WSL_DISTRO",
            "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
            "XAUTHORITY", "http_proxy", "https_proxy", "no_proxy",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "TELEMAC_REPO"}
    env = {key: value for key, value in os.environ.items() if key in keep}
    env["PATH"] = SYSTEM_PATH
    env["LANG"] = env["LC_ALL"] = "C.UTF-8"
    # The OpenFOAM installer is Python. Without this, running it leaves compiled
    # files beside its sources, which for a local copy of the scripts
    # (AXQUA_INSTALLERS) is somebody's working folder: the first real runs left 17
    # such files in the clone they were given. The commands also carry -B, because
    # an isolated interpreter (-I) does not read this variable.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


#: What a Windows program needs of the environment: the folders of the user and of Windows, the processor, the proxy.
WINDOWS_KEEP = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE", "USERNAME",
                "USERDOMAIN", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
                "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES", "ALLUSERSPROFILE", "PUBLIC", "TEMP", "TMP",
                "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "OS", "COMPUTERNAME",
                "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
                "AXQUA_DATA_DIR", "AXQUA_HOME")


def _clean_windows_environment() -> dict[str, str]:
    """The environment of an installation step on Windows: Windows itself, nothing of conda or of QGIS.

    The search path is the one of Windows alone, as on the test computer where the build ran: a conda environment's or QGIS's compilers and DLLs would otherwise mix into it. The steps that need the compilers add their environment themselves.
    """
    upper = {key.upper(): value for key, value in os.environ.items()}
    env = {key: upper[key] for key in WINDOWS_KEEP if key in upper}
    root = env.get("SYSTEMROOT") or env.get("WINDIR") or r"C:\Windows"
    env["PATH"] = ";".join([rf"{root}\system32", root, rf"{root}\System32\Wbem"])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    return env


def _run(argv: list[str], *, timeout: float = 120.0, cwd: Path | None = None
         ) -> subprocess.CompletedProcess:
    return subprocess.run([str(a) for a in argv], capture_output=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=clean_environment(),
                          cwd=str(cwd) if cwd else None, check=False)


def _which(name: str) -> str | None:
    return shutil.which(name, path=clean_environment()["PATH"])


# ------------------------------------------------------------------ installer scripts


def _is_commit(ref: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{40}", ref))


def _other_installers(options: Options) -> bool:
    """Whether the user named installer scripts other than the ones of this release."""
    return bool(options.installers or os.environ.get(ENV_INSTALLERS) or options.ref)


def fetch_installers(options: Options, *, root: Path | None = None) -> Path:
    """The folder with the installer scripts, downloading them when needed.

    A local copy (``options.installers`` or ``$AXQUA_INSTALLERS``) is used as it is and
    never modified. Otherwise the repository is cloned into aXqua's data folder and set
    to the requested commit. A commit is fetched once; a branch is updated every time.
    """
    from axqua.core.errors import EnvironmentError as AxquaEnvironmentError

    local = options.installers or os.environ.get(ENV_INSTALLERS)
    if local:
        path = Path(local).expanduser().resolve()
        if not path.is_dir():
            raise AxquaEnvironmentError(
                f"the folder of the installer scripts does not exist: {path}",
                subject="installers")
        return path

    from axqua.jobs import paths

    ref = options.ref or PINNED
    root = Path(root) if root else paths.data_dir() / "installers"
    target = root / re.sub(r"[^A-Za-z0-9._-]", "_", ref)[:60]
    marker = target / ".axqua-installers"
    if _is_commit(ref) and marker.is_file() and marker.read_text().strip() == ref:
        return target

    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".fetch-{os.getpid()}"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        if _which("git"):
            _clone(ref, staging)
        else:
            _download_archive(ref, staging)
        (staging / ".axqua-installers").write_text(ref + "\n", encoding="utf-8")
        if target.exists():
            shutil.rmtree(target)                 # aXqua's own copy, replaced whole
        staging.rename(target)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise AxquaEnvironmentError(
            f"the installer scripts could not be downloaded from {REPOSITORY}: {exc}",
            subject="installers",
            remedy="Check the internet connection, or download the repository by hand "
                   f"and name its folder in the environment variable {ENV_INSTALLERS}."
        ) from exc
    return target


def _clone(ref: str, staging: Path) -> None:
    done = _run(["git", "clone", "--quiet", "--no-checkout", REPOSITORY, staging],
                timeout=600)
    if done.returncode:
        raise RuntimeError((done.stderr or done.stdout).strip()[-400:])
    done = _run(["git", "-C", staging, "checkout", "--quiet", "--detach",
                 ref if _is_commit(ref) else f"origin/{ref}"], timeout=120)
    if done.returncode:
        raise RuntimeError((done.stderr or done.stdout).strip()[-400:])
    if _is_commit(ref):
        head = _run(["git", "-C", staging, "rev-parse", "HEAD"]).stdout.strip()
        if head != ref:
            raise RuntimeError(f"the repository is at {head}, not at the requested {ref}")


def _download_archive(ref: str, staging: Path) -> None:
    """Without git: the archive of that commit, unpacked with the paths checked."""
    import tarfile
    import tempfile
    import urllib.request

    url = f"{REPOSITORY}/archive/{ref}.tar.gz"
    with tempfile.TemporaryDirectory(dir=staging.parent) as scratch:
        archive = Path(scratch) / "installers.tar.gz"
        with urllib.request.urlopen(url, timeout=120) as response, \
                open(archive, "wb") as out:               # nosec B310 - https constant
            shutil.copyfileobj(response, out)
        unpacked = Path(scratch) / "unpacked"
        unpacked.mkdir()
        with tarfile.open(archive) as tar:
            for member in tar.getmembers():
                name = Path(member.name)
                if name.is_absolute() or ".." in name.parts or member.issym() \
                        or member.islnk() or member.isdev():
                    raise RuntimeError(f"unexpected entry in the archive: {member.name}")
            try:
                tar.extractall(unpacked, filter="data")
            except TypeError:                             # a Python before the filters
                tar.extractall(unpacked)                  # nosec B202 - members checked
        tops = [p for p in unpacked.iterdir() if p.is_dir()]
        if len(tops) != 1:
            raise RuntimeError("the archive does not hold exactly one folder")
        tops[0].rename(staging)


def _marker_identity(marker: Path) -> str:
    """The identity the OpenFOAM installer wrote into a folder, or ''."""
    import json

    try:
        return str(json.loads(marker.read_text(encoding="utf-8")).get("identity") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def installer_identity(checkout: Path, python: str | None,
                       reuse: Path | None, release: str = "") -> str:
    """The identity the OpenFOAM installer of *checkout* gives a folder, or ''.

    Computed by the installer's own function, so that the plan and the installer
    cannot disagree about it. *release* is the one the plan passes (``v2606``), ''
    where it passes none.
    """
    if not python:
        return ""
    try:
        done = subprocess.run(
            [python, "-I", "-B", "-c", IDENTITY_DRIVER, str(Path(checkout) / OPENFOAM_DIR),
             str(Path(reuse).expanduser().resolve()) if reuse else "", release],
            capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = done.stdout.strip().splitlines()
    return lines[-1].strip() if done.returncode == 0 and lines else ""


def installer_python(checkout: Path) -> str | None:
    """An interpreter that can run the OpenFOAM installer, or ``None``.

    The installer is tried with the interpreter that runs aXqua first and then with the
    newer ones on the search path. Trying is the only reliable test: a version of the
    installer uses a form of formatted string that Python accepts from 3.12 on, and a
    later version may not.
    """
    folder = Path(checkout) / OPENFOAM_DIR
    files = sorted((folder / "sediment_installer").glob("*.py")) + [folder / "install.py"]
    files = [str(f) for f in files if f.is_file()]
    if not files:
        return None
    probe = ("import sys\n"
             "for name in sys.argv[1:]:\n"
             "    compile(open(name, encoding='utf-8').read(), name, 'exec')\n")
    seen: list[str] = []
    for candidate in (sys.executable, _which("python3.14"), _which("python3.13"),
                      _which("python3.12"), _which("python3")):
        if not candidate or candidate in seen:
            continue
        seen.append(candidate)
        try:
            if _run([candidate, "-I", "-c", probe, *files], timeout=60).returncode == 0:
                return candidate
        except (OSError, subprocess.SubprocessError):
            continue
    return None


# -------------------------------------------------------------------------- packages


def _script_packages(text: str, function: str) -> list[str]:
    """The packages a shell function installs with ``apt-get install``."""
    body = re.search(re.escape(function) + r"\(\)\s*\{(.*?)\n\}", text, re.S)
    if not body:
        return []
    names: list[str] = []
    for block in re.finditer(r"apt-get install((?:[^\n]*\\\n)*[^\n]*)", body.group(1)):
        for word in block.group(1).replace("\\\n", " ").split():
            if word in ("||", "&&", ";"):
                break
            if _PACKAGE.match(word) and word not in names:
                names.append(word)
    return names


def _python_list(text: str, name: str) -> list[str]:
    """A list of strings assigned to *name* in Python source, read without running it."""
    found = re.search(r"^" + re.escape(name) + r"\s*=\s*(\[.*?\])", text, re.S | re.M)
    if not found:
        return []
    try:
        value = ast.literal_eval(found.group(1))
    except (ValueError, SyntaxError):
        return []
    return [str(v) for v in value if _PACKAGE.match(str(v))]


def packages_needed(target: str, checkout: Path, host: hosts.Host,
                    options: Options) -> list[str]:
    """The system packages *target* needs, as its installer script names them."""
    checkout = Path(checkout)
    if target == "telemac":
        script = TELEMAC_SCRIPTS.get(host.base)
        if not script or not (checkout / script[0]).is_file():
            return []
        text = (checkout / script[0]).read_text(encoding="utf-8", errors="replace")
        names = _script_packages(text, "apt_install_deps_telemac")
        if options.salome:
            for name in _script_packages(text, "apt_install_deps_salome"):
                if name not in names:
                    names.append(name)
        return names
    source = checkout / OPENFOAM_DIR / "sediment_installer" / "installer.py"
    if not source.is_file():
        return []
    text = source.read_text(encoding="utf-8", errors="replace")
    gui = _python_list(text, "GUI_PACKAGES")
    if not options.visit:
        # The list is ParaView and the system libraries the VisIt download needs.
        gui = [name for name in gui if name == "paraview"]
    else:
        gui += [name for name in VISIT_INSTALL_PACKAGES if name not in gui]
    if target == "postprocessors":
        return gui
    return _python_list(text, "BUILD_PACKAGES") + (gui if options.visualization else [])


def packages_state(names: list[str]) -> tuple[list[str], list[str]]:
    """``(missing, unavailable)`` of *names* on this system.

    ``dpkg-query`` says what is installed. What it does not know is then put to
    ``apt-get --simulate``, which needs no privileges and resolves what the first
    question cannot: a name that another installed package provides is not missing, and
    a name the package sources do not offer cannot be installed at all.
    """
    names = [n for n in names if _PACKAGE.match(n)]
    if not names or not _which("dpkg-query"):
        return [], []
    done = _run(["dpkg-query", "-W", "-f=${Package} ${db:Status-Abbrev}\\n", *names])
    installed = {line.split()[0].split(":")[0] for line in done.stdout.splitlines()
                 if len(line.split()) >= 2 and line.split()[1].startswith("ii")}
    open_names = [n for n in names if n not in installed]
    if not open_names or not _which("apt-get"):
        return open_names, []

    missing, unavailable, remaining = list(open_names), [], list(open_names)
    for _ in range(3):
        try:
            trial = _run(["apt-get", "--simulate", "--no-install-recommends", "install",
                          *remaining], timeout=120)
        except (OSError, subprocess.SubprocessError):
            break                                     # cannot tell: all stay missing
        text = trial.stdout + "\n" + trial.stderr
        if trial.returncode == 0:
            would = {name.split(":")[0] for name in re.findall(r"^Inst (\S+)", text, re.M)}
            # "Note, selecting 'libtiff-dev' instead of 'libtiff5-dev'"
            instead = {old: new for new, old in
                       re.findall(r"selecting '([^']+)' instead of '([^']+)'", text)}
            missing = [n for n in remaining if instead.get(n, n).split(":")[0] in would]
            break
        gone = [n for n in re.findall(
            r"(?:Unable to locate package |Package '?)([a-z0-9][a-z0-9+.\-]*)", text)
            if n in remaining]
        if not gone:
            missing = list(remaining)
            break
        # apt names a package without a candidate twice ("Package x is not available
        # ..." and "E: Package 'x' has no installation candidate"), so the plan said
        # its note twice (Ubuntu 26.04, libparmetis-dev, 2026-12-10)
        unavailable += [n for n in dict.fromkeys(gone) if n not in unavailable]
        remaining = [n for n in remaining if n not in gone]
        missing = list(remaining)
        if not remaining:
            break
    return missing, unavailable


#: The programs the OpenFOAM installer looks for before it builds anything.
BUILD_TOOLS = ("git", "gcc", "g++", "make", "flex", "bison", "cmake", "mpirun")


def _tools_missing(checkout: Path) -> list[str]:
    """The build programs the OpenFOAM installer requires and this computer lacks."""
    tools = list(BUILD_TOOLS)
    source = Path(checkout) / OPENFOAM_DIR / "sediment_installer" / "installer.py"
    try:
        found = re.search(r"for tool in (\([^)]*\)):",
                          source.read_text(encoding="utf-8", errors="replace"))
        if found:
            tools = [str(v) for v in ast.literal_eval(found.group(1))]
    except (OSError, ValueError, SyntaxError):
        pass
    return [tool for tool in tools if _which(tool) is None]


def admin_command(target: str, missing: list[str]) -> str:
    """The one command an administrator runs to install *missing*."""
    if not missing:
        return ""
    recommends = "" if target == "telemac" else " --no-install-recommends"
    return ("sudo apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get install "
            f"-y{recommends} " + " ".join(missing))


def elevation() -> str:
    """How this session can get administrator rights: ``wsl``, ``pkexec`` or ``""``.

    Inside WSL, ``wsl.exe -u root`` gives the root of the distribution without a password and without an administrator of Windows (that is how WSL works), so the student's computer without administrator rights can still install the system packages. ``pkexec`` shows the password dialog of a Linux desktop, so aXqua never sees a password; WSLg sets ``DISPLAY`` but has no polkit agent, which is why ``wsl`` is asked first. Without either, the command is shown and an administrator runs it.
    """
    if _wsl_exe() and _wsl_distro():
        return "wsl"
    graphical = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    return "pkexec" if graphical and _which("pkexec") else ""


def _wsl_distro() -> str:
    """The distribution this process runs in, or ``""`` outside WSL."""
    return os.environ.get("AXQUA_WSL_DISTRO") or os.environ.get("WSL_DISTRO_NAME") or ""


def _wsl_exe() -> str:
    """``wsl.exe`` of Windows as a program inside WSL reaches it (interoperability), or ``""``."""
    if not _wsl_distro():
        return ""
    found = shutil.which("wsl.exe")
    if found:
        return found
    for candidate in ("/mnt/c/Windows/System32/wsl.exe", "/mnt/c/WINDOWS/system32/wsl.exe"):
        if os.access(candidate, os.X_OK):
            return candidate
    return ""


def wsl_root(argv: list[str]) -> list[str]:
    """*argv* as the root of this WSL distribution."""
    # --exec: after --, the default shell of the distribution would parse the joined command line again (a folder with a space or a $)
    return [_wsl_exe(), "-d", _wsl_distro(), "-u", "root", "--exec", *argv]


def install_packages(target: str, missing: list[str], log_dir: Path) -> dict[str, Any]:
    """Install *missing* through the password dialog of the desktop. Never raises.

    The command is the one :func:`admin_command` shows, run by ``pkexec`` instead of
    ``sudo``. The names were checked against the pattern of a package name before, so
    nothing but package names reaches the shell that joins the two ``apt-get`` calls.
    """
    import time

    names = [n for n in missing if _PACKAGE.match(n)]
    command = admin_command(target, names)
    if not names:
        return {"returncode": 0, "log": "", "message": "nothing to install"}
    way = elevation()
    if way not in ("pkexec", "wsl"):
        return {"returncode": 127, "log": "",
                "message": "this session cannot ask for administrator rights; an "
                           "administrator runs: " + command}
    recommends = "" if target == "telemac" else " --no-install-recommends"
    script = ("apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y"
              + recommends + " " + " ".join(names))
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"packages-{time.strftime('%Y%m%d-%H%M%S')}.log"
    with open(log_path, "ab") as out:
        try:
            elevated = wsl_root(["/bin/sh", "-c", script]) if way == "wsl" else ["pkexec", "/bin/sh", "-c", script]
            code = subprocess.call(elevated,
                                   stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT, env=clean_environment())
        except OSError as exc:
            return {"returncode": 127, "log": str(log_path),
                    "message": f"pkexec could not be started: {exc}"}
    if code == 0:
        message = "the packages were installed"
    elif code == 126:
        message = "the password dialog was closed; nothing was installed"
    elif code == 127:
        message = ("administrator rights were not granted; an administrator runs: "
                   + command)
    else:
        message = f"apt-get ended with an error (exit code {code}); see {log_path}"
    return {"returncode": code, "log": str(log_path), "message": message}


# -------------------------------------------------------------------------- OpenFOAM


def _api(bashrc: Path) -> str:
    """The release an ``etc/bashrc`` belongs to, from the installation's own record."""
    info = bashrc.parent.parent / "META-INFO" / "api-info"
    try:
        for line in info.read_text(encoding="utf-8").splitlines():
            if line.startswith("api="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def find_openfoam(release: str = "") -> Path | None:
    """The ``etc/bashrc`` of an OpenFOAM that is already on this computer: of *release*
    (``v2606``), else of any release aXqua supports, the default release first."""
    wanted = [openfoam_version(release).removeprefix("v")] if release else list(OPENFOAM_RELEASES)
    candidates: list[Path] = []
    try:
        from axqua.core import machine
        known = machine.resolve("openfoam")
        if known:
            candidates.append(Path(known.path))
    except Exception:                                   # noqa: BLE001 - only a hint
        pass
    home = Path.home()
    for api in wanted:
        candidates += [
            Path(f"/usr/lib/openfoam/openfoam{api}/etc/bashrc"),
            Path(f"/opt/openfoam{api}/etc/bashrc"),
            Path(f"/opt/OpenFOAM/OpenFOAM-v{api}/etc/bashrc"),
            home / "OpenFOAM" / f"OpenFOAM-v{api}" / "etc" / "bashrc",
        ]
    for api in wanted:
        for candidate in candidates:
            if candidate.name == "bashrc" and candidate.is_file() and _api(candidate) == api:
                return candidate
    return None


# ------------------------------------------------------------------------------ plan


@dataclass
class Step:
    """One command of an installation. *env* adds to the cleaned environment."""

    name: str
    argv: list[str]
    cwd: str = ""
    env: dict[str, str] = field(default_factory=dict)
    #: An optional command may fail without failing the installation: what it adds is
    #: reported as missing, and the program itself is installed.
    optional: bool = False
    #: Run with the rights of an administrator (pkexec, or sudo in a terminal).
    admin: bool = False

    def as_dict(self) -> dict[str, Any]:
        settings = " ".join(f"{key}={_quote(value)}" for key, value in self.env.items())
        return {"name": self.name, "argv": list(self.argv), "cwd": self.cwd,
                "env": dict(self.env), "optional": self.optional, "admin": self.admin,
                "command": ("sudo " if self.admin else "")
                + (settings + " " if settings else "")
                + " ".join(_quote(a) for a in self.argv)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Step":
        return cls(name=str(data.get("name", "")),
                   argv=[str(a) for a in data.get("argv") or []],
                   cwd=str(data.get("cwd") or ""),
                   env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
                   optional=bool(data.get("optional")),
                   admin=bool(data.get("admin")))


def _quote(text: str) -> str:
    if "\n" in text:
        return "'<a short Python program>'"
    if os.name == "nt":                     # as the Command Prompt reads it
        return subprocess.list2cmdline([text])
    import shlex
    return shlex.quote(text)


@dataclass
class Plan:
    """What an installation would do. Nothing in it has happened yet."""

    target: str
    host: hosts.Host
    options: Options
    folder: Path
    installers: Path | None = None
    steps: list[Step] = field(default_factory=list)
    needed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    unavailable: list[str] = field(default_factory=list)
    package_note: str = ""              # why missing packages may not matter here
    outputs: dict[str, str] = field(default_factory=dict)
    #: Keys of ``outputs`` that are an addition to what this target installs. A missing
    #: one is reported and does not fail the installation.
    optional_outputs: list[str] = field(default_factory=list)
    expects: list[str] = field(default_factory=list)
    estimate: str = ""
    notes: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        """Whether the installation can be started at all.

        A plan without a command can still be one: ParaView alone is a package of the
        operating system, and what is left to do is to enter it in the profile.
        """
        return bool(self.steps or self.outputs) \
            and not any(f.severity == ERROR for f in self.findings)

    @property
    def _native(self) -> bool:
        return self.host.system == "windows" and self.target == "telemac" and self.options.native

    def as_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "title": TITLES[self.target],
            "host": self.host.as_dict(),
            "options": self.options.as_dict(),
            "folder": str(self.folder),
            "installers": {"path": str(self.installers) if self.installers else "",
                           "repository": ("bundled with aXqua" if self.installers == BUNDLED else
                                          _TELEMAC_SOURCE if self._native else REPOSITORY),
                           "ref": ("" if self.installers == BUNDLED or self._native
                                   else self.options.ref or PINNED)},
            "steps": [step.as_dict() for step in self.steps],
            "packages": {"needed": self.needed, "missing": self.missing,
                         "unavailable": self.unavailable,
                         "command": admin_command(self.target, self.missing),
                         "elevation": elevation() if self.missing else "",
                         "note": self.package_note},
            "outputs": dict(self.outputs),
            "optional_outputs": list(self.optional_outputs),
            "expects": list(self.expects),
            "estimate": self.estimate,
            "notes": list(self.notes),
            "findings": [f.as_dict() for f in self.findings],
            "ready": self.ready,
        }


def _free_gb(folder: Path) -> float | None:
    existing = next((p for p in (folder, *folder.parents) if p.exists()), None)
    if existing is None:
        return None
    try:
        return shutil.disk_usage(existing).free / 1024 ** 3
    except OSError:
        return None


#: What a Windows computer without WSL needs, once. Everything after it happens in the plugin, without an administrator.
WINDOWS_REMEDY = ("An administrator of this computer sets up WSL once: 'wsl --install -d Ubuntu-24.04' in a "
                  "terminal with administrator rights, then a restart. Open Ubuntu from the Start menu and "
                  "create a Linux user. The Setup Wizard then installs TELEMAC and OpenFOAM into it, "
                  "without an administrator.")


def plan(target: str, options: Options | None = None, *,
         host: hosts.Host | None = None, check_packages: bool = True) -> Plan:
    """What installing *target* on this computer takes. Never raises for a finding.

    The installer scripts are read for this, because the list of system packages is read
    out of them: those of TELEMAC are downloaded (2 MB), the OpenFOAM installer is the
    copy shipped with aXqua. A plan with an error finding has no steps that could be
    started; a plan with warnings can.
    """
    from axqua.core.errors import AxquaError, ConfigError

    if target not in TARGETS:
        raise ConfigError(f"unknown installation {target!r}", subject="target",
                          remedy="One of: " + ", ".join(TARGETS))
    options = options or Options()
    host = host or hosts.detect(base=options.base or None)
    native = host.system == "windows" and target == "telemac" and options.native
    release = _release(options, _reuse(options)) if target == "openfoam" else ""
    folder = (options.folder or (windows_folder() if native
                                 else default_folder(target, options.scope, release))).expanduser()
    if not folder.is_absolute():
        folder = Path.cwd() / folder
    out = Plan(target=target, host=host, options=options, folder=folder)
    subject = f"install.{target}"

    def add(severity: str, code: str, message: str, remedy: str = "",
            where: str = subject) -> None:
        out.findings.append(Finding(severity, code, message, subject=where,
                                    remedy=remedy))

    if options.mpi and not native:
        add(ERROR, "axqua.install.mpi_native_only",
            "the choice of MPI is for TELEMAC built in Windows itself; TELEMAC installed on Linux or inside WSL "
            "has parallel runs anyway", "Leave out --mpi, or build TELEMAC in Windows itself (--native).",
            where=f"{subject}.mpi")
        return out
    # ---- the computer ------------------------------------------------------------
    if native:
        _plan_telemac_windows(out, add)
        if any(f.severity == ERROR for f in out.findings):
            out.steps = []
        return out
    if target == "gpu-compiler" and host.system != "windows":
        _plan_gpu_compiler(out, add)
        if any(f.severity == ERROR for f in out.findings):
            out.steps = []
        return out
    if host.system == "windows":
        add(ERROR, "axqua.install.windows_needs_wsl",
            "TELEMAC and OpenFOAM run in the Windows Subsystem for Linux (WSL 2), which is not set up on this computer" + (f" ({host.pretty})" if host.pretty else ""),
            WINDOWS_REMEDY)
        return out
    if not host.supported:
        add(ERROR, "axqua.install.unsupported_system",
            f"there is no installer for this system ({host.describe()}); the "
            "installers cover " + ", ".join(hosts.BASES.values()) + " and systems "
            "built on them",
            "On a system that is built on one of these, name its base with --base. "
            "Otherwise install the program by hand and enter it in the profile.")
        return out
    if host.newer:
        add(WARNING, "axqua.install.newer_system", host.newer_note(),
            "If the installation stops with an error, Report issue sends the end of "
            "its log. A package that the newer release no longer offers is named "
            "on this tab.")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        add(ERROR, "axqua.install.as_root",
            "the installers refuse to run as the user root",
            "Start aXqua as an ordinary user.")
    if target != "telemac" and not host.x86_64:
        add(ERROR, "axqua.install.unsupported_system",
            f"the installer for {TITLES[target]} supports x86-64 computers only; "
            f"this is {host.machine or 'another architecture'}")
    if host.wsl and str(folder).startswith("/mnt/"):
        add(ERROR, "axqua.install.windows_folder",
            f"{folder} is a folder of Windows; a build there is slower by an order "
            "of magnitude and the OpenFOAM installer refuses it",
            "Select a folder in the Linux file system, for example below your home "
            "folder.", where=f"{subject}.folder")
    if any(ch.isspace() for ch in str(folder)):
        add(ERROR, "axqua.install.folder_with_space",
            f"the folder {folder} has a space in its name; neither TELEMAC nor "
            "OpenFOAM can be built in such a folder",
            "Select a folder without spaces.", where=f"{subject}.folder")

    # ---- the installer scripts ---------------------------------------------------
    try:
        checkout = (BUNDLED if target != "telemac" and not _other_installers(options)
                    else fetch_installers(options))
    except AxquaError as exc:
        add(ERROR, "axqua.install.no_installer", exc.message, exc.remedy or "")
        return out
    out.installers = checkout

    builder = {"telemac": _plan_telemac, "openfoam": _plan_openfoam,
               "postprocessors": _plan_postprocessors}[target]
    builder(out, checkout, add)
    replaced: list[Path] = []
    if options.reinstall == "replace":
        earlier = Path(os.path.abspath(Path(options.replaces).expanduser())) \
            if options.replaces else folder
        replaced, why = _removal(target, earlier)
        if not replaced:
            add(ERROR, "axqua.install.nothing_to_replace",
                f"there is no earlier installation to remove: {why}",
                "Select the folder of the existing installation, or install into a "
                "new folder.", where=f"{subject}.folder")
    if options.scope == "system":
        _for_all_users(out, add, gone=Path(os.path.abspath(folder)) in replaced)
    if replaced and out.steps:
        system = options.scope == "system"
        out.steps.insert(0, Step(
            "Remove the earlier installation" + (" (administrator)" if system else ""),
            ["/bin/rm", "-rf", "--", *(str(path) for path in replaced)], admin=system))
        elsewhere = options.replaces and Path(os.path.abspath(folder)) not in replaced
        out.notes.append("The earlier installation is removed before it is installed "
                         "again: " + ", ".join(str(path) for path in replaced)
                         + (f"; the new one goes into {folder}." if elsewhere else "."))

    # ---- system packages ---------------------------------------------------------
    out.needed = packages_needed(target, checkout, host, options)
    if not out.needed and out.steps:
        add(WARNING, "axqua.install.packages_unknown",
            "the list of system packages could not be read from the installer, so "
            "aXqua cannot tell whether one is missing",
            "The installation stops with a message if a package is missing.")
    elif check_packages:
        out.missing, out.unavailable = packages_state(out.needed)
        if out.missing:
            remedy = ("An administrator installs them with: "
                      + admin_command(target, out.missing))
            if target == "openfoam" and _reuse(options) is not None \
                    and not _tools_missing(checkout):
                # The list is what compiling OpenFOAM itself takes. Building the
                # solvers against an installed OpenFOAM needs the compiler tools
                # only, and those are all here.
                out.package_note = ("They are needed to compile OpenFOAM itself. With "
                                    "the installed OpenFOAM the installation normally "
                                    "works without them.")
                remedy = out.package_note + " " + remedy
            add(WARNING, "axqua.install.packages_missing",
                f"{len(out.missing)} of {len(out.needed)} system packages are not "
                "installed: " + " ".join(out.missing), remedy,
                where=f"{subject}.packages")
        unused = UNUSED_PACKAGES.get(target, {})
        for name in [n for n in out.unavailable if n in unused]:
            out.notes.append(f"The package sources of this system do not offer {name}, "
                             f"which the installation does not need: {unused[name]}.")
        needed_but_gone = [n for n in out.unavailable if n not in unused]
        if needed_but_gone:
            add(WARNING, "axqua.install.packages_unavailable",
                "the package sources of this system do not offer: "
                + " ".join(needed_but_gone),
                "The installation may still work if another package provides the "
                "same files. Otherwise an administrator has to add a package source.",
                where=f"{subject}.packages")

    # ---- space -------------------------------------------------------------------
    key = "openfoam-source" if target == "openfoam" and not _reuse(options) else target
    out.estimate = out.estimate or ESTIMATES[key]
    if target == "postprocessors" and not options.visit and out.outputs \
            and not PARAVIEW.is_file():
        # Nothing but the system package is installed here, so without it there is
        # nothing to enter in the profile.
        add(ERROR, "axqua.install.packages_required",
            "without VisIt, this installation is the system package of ParaView "
            "alone, which is not installed yet",
            "Install the system packages listed here, then check again.",
            where=f"{subject}.packages")
    free = _free_gb(folder)
    # --gpu-only builds into an installation that is there: the GPU build alone
    needed = (0 if target == "telemac" and options.gpu_only else DISK_GB[key]) \
        + (DISK_GB["openfoam-gpu"]
                             if target == "openfoam" and options.gpu else 0) \
        + (DISK_GB["telemac-gpu"] if target == "telemac"
           and any(step.name == "Build TELEMAC for the GPU" for step in out.steps) else 0)
    if out.steps and free is not None and free < needed:
        add(WARNING, "axqua.install.little_space",
            f"{free:.0f} GiB are free in {folder}; the installation needs about "
            f"{needed} GiB", "Select a folder on a drive with more free space.",
            where=f"{subject}.folder")
    if any(f.severity == ERROR for f in out.findings):
        out.steps = []
    return out


def _searched_release(options: Options) -> str:
    """The release the search for an installed OpenFOAM looks for, '' for any.

    With installer scripts other than the ones aXqua ships (``--installers``, ``--ref``,
    ``$AXQUA_INSTALLERS``), an unnamed release is v2406, the only one every version of
    the installer builds: finding a v2606 there refused a plan that had compiled v2406
    (code review of 2026-12-14). An OpenFOAM the user selects still decides itself.
    """
    return options.openfoam_version or (f"v{OPENFOAM_RELEASE}" if _other_installers(options)
                                        else "")


def _reuse(options: Options) -> Path | None:
    """The OpenFOAM the installation builds on, or ``None`` to compile one."""
    choice = (options.reuse_openfoam or "auto").strip()
    if choice.lower() == "no":
        return None
    if choice.lower() == "auto":
        return find_openfoam(_searched_release(options))
    return Path(choice).expanduser()


def _installer_text(checkout: Path) -> str:
    """The source of the OpenFOAM installer in *checkout*, '' where it cannot be read."""
    try:
        return (Path(checkout) / OPENFOAM_DIR / "sediment_installer" / "installer.py").read_text(
            encoding="utf-8")
    except OSError:
        return ""


def _release(options: Options, reuse: Path | None) -> str:
    """The release an OpenFOAM installation is of: the one asked for, else the one of
    the OpenFOAM it builds on, else the default (``v2406``)."""
    found = _api(reuse) if reuse is not None and reuse.is_file() else ""
    return (options.openfoam_version or (f"v{found}" if found in OPENFOAM_RELEASES else "")
            or f"v{OPENFOAM_RELEASE}")


def stack_release(folder: Path) -> str:
    """The OpenFOAM release (``v2406``) of an installation the OpenFOAM installer made in
    *folder*, from the ``etc/bashrc`` its ``shell-rc.sh`` sources, else from its
    ``receipt.json``; '' where neither says."""
    try:
        script = (Path(folder) / "shell-rc.sh").read_text(encoding="utf-8")
        sourced = re.search(r"^source\s+(\S+/etc/bashrc)\s*$", script, re.M)
        if sourced and _api(Path(sourced.group(1))):
            return "v" + _api(Path(sourced.group(1)))
    except OSError:
        pass
    import json

    from axqua.core.errors import AxquaError
    try:
        release = json.loads((Path(folder) / "receipt.json").read_text(encoding="utf-8"))
        return openfoam_version(release.get("openfoam_release") or "")
    except (OSError, ValueError, AttributeError, AxquaError):
        return ""


#: Folders an installation for all users must never be: the hand-over at its end gives
#: the whole folder to root.
_NOT_A_FOLDER_FOR_ALL = {Path(p) for p in ("/", "/opt", "/usr", "/usr/local", "/home",
                                           "/srv", "/var", "/etc", "/tmp", "/mnt")}


def _owner() -> str:
    import grp
    import pwd

    return (pwd.getpwuid(os.getuid()).pw_name + ":"
            + grp.getgrgid(os.getgid()).gr_name)


def _for_all_users(out: Plan, add, *, gone: bool = False) -> None:
    """Install for all users: the same build, between two commands of an administrator.

    The installers refuse to run as root, and they have to: they compile for hours. So
    an administrator creates the folder for the user first, the user builds in it as
    with an installation for themselves, and an administrator hands it over to root at
    the end, readable for everyone and writable for nobody else. *gone*: the folder is
    removed first, to be installed anew (``reinstall: replace``).
    """
    if not out.steps:
        return                      # nothing is built (ParaView alone, a package)
    subject = f"install.{out.target}"
    folder = Path(os.path.abspath(out.folder))
    if folder in _NOT_A_FOLDER_FOR_ALL or folder == Path.home() \
            or len(folder.parts) < 3:
        add(ERROR, "axqua.install.folder_for_all_users",
            f"{folder} cannot be the folder of an installation for all users, because "
            "it is handed over to the administrator as a whole at the end",
            f"Select a folder of its own, such as {default_folder(out.target, 'system')}.",
            where=f"{subject}.folder")
        return
    if Path.home() in folder.parents:
        add(WARNING, "axqua.install.folder_in_home",
            f"{folder} is inside your home folder, which other users usually cannot "
            "open",
            f"For all users, select a folder outside of it, such as "
            f"{default_folder(out.target, 'system')}.", where=f"{subject}.folder")
    owner = _owner()
    if not folder.exists() or gone:
        out.steps.insert(0, Step(
            "Create the folder for all users (administrator)",
            ["/usr/bin/install", "-d", "-m", "0755", "-o", owner.split(":")[0],
             "-g", owner.split(":")[1], str(folder)], admin=True))
    elif not os.access(folder, os.W_OK):
        if not (folder / SYSTEM_MARKER).is_file():
            add(ERROR, "axqua.install.folder_not_writable",
                f"{folder} exists and you cannot write into it; it was not made by an "
                "installation of aXqua for all users",
                "Select a folder that does not exist yet.", where=f"{subject}.folder")
            return
        out.steps.insert(0, Step(
            "Take the installation back to continue it (administrator)",
            ["/bin/chown", "-R", owner, str(folder)], admin=True))
    out.steps.append(Step(
        "Hand the installation over to all users (administrator)",
        ["/bin/sh", "-c", 'chown -R root:root -- "$1" && chmod -R u+rwX,go+rX,go-w -- '
         '"$1" && touch -- "$1/' + SYSTEM_MARKER + '"', "hand-over", str(folder)],
        admin=True))
    out.notes.append(
        "Installed for all users of this computer: the password of an administrator is "
        "asked twice, before the build to create the folder and at its end to hand it "
        "over to root. Every user can run the programs; only an administrator can "
        "change them.")
    if elevation() == "wsl":
        out.notes[-1] = ("Installed for all users of the WSL distribution: the folder is created before the build and handed over to root at its end, as the root of the distribution, which needs no password.")
    elif elevation() != "pkexec":
        out.notes.append(
            "This session has no password dialog of the desktop. Start the installation "
            "in a terminal with 'axqua install start ... --foreground', where sudo asks "
            "for the password.")


def _plan_telemac(out: Plan, checkout: Path, add) -> None:
    script = TELEMAC_SCRIPTS.get(out.host.base)
    subject = "install.telemac"
    if script is None or not (checkout / script[0]).is_file():
        add(ERROR, "axqua.install.unsupported_system",
            f"the TELEMAC installer covers Debian 12 and Ubuntu 24.04 (with Linux Mint "
            f"22); this system is built on {hosts.BASES.get(out.host.base, 'another')}",
            "Install TELEMAC as its documentation describes and enter its "
            "environment script in the profile.")
        return
    root = out.folder
    home = root / "telemac-mascaret"
    tag = out.options.tag or TELEMAC_TAG
    helper = (checkout / TELEMAC_HELPER).is_file()
    if out.options.gpu_only:
        if not (home / "sources").is_dir():
            add(ERROR, "axqua.install.nothing_to_replace",
                f"there is no TELEMAC installation in {home} to build for the GPU",
                "Select the folder that holds telemac-mascaret.", where=f"{subject}.folder")
            return
        if out.options.reinstall == "replace":
            add(ERROR, "axqua.install.gpu_only_replace",
                "only the build for the GPU is made, so nothing is removed and installed again",
                "Leave out --reinstall replace.", where=f"{subject}.reinstall")
            return
        _plan_telemac_gpu(out, checkout, script, add, helper=helper, only=True)
        return
    if out.options.salome and not Path(out.options.salome).is_file():
        add(ERROR, "axqua.install.file_missing",
            f"the SALOME archive {out.options.salome} does not exist",
            "Select the downloaded archive, or leave the field empty: aXqua does not "
            "need SALOME.", where=f"{subject}.salome")
    if home.exists() and out.options.reinstall != "replace":
        add(WARNING, "axqua.install.folder_exists",
            f"{home} exists already; the installer keeps its source code and builds "
            "TELEMAC in it again",
            "Select another folder to leave this installation untouched.",
            where=f"{subject}.folder")
    if _which("git") and _which("git-lfs"):
        # The script does this itself only together with the system packages.
        out.steps.append(Step("Prepare Git for large files", ["git", "lfs", "install"]))
    # Always named: the scripts' own default is an older version than aXqua installs.
    argv = ["/bin/bash", str(checkout / script[0]), "--root", str(root), "--skip-apt",
            "--tag", tag]
    if out.options.salome:
        argv += ["--salome-tar", str(out.options.salome)]
    patch = telemac_patch(tag)
    sediment = telemac_sediment_patch(tag)
    if not out.options.stock and sediment.is_file():
        # a step of aXqua's own, before the scripts: they find the folder and compile what is in it
        out.steps.append(Step("Download the source code of TELEMAC and correct its suspended sediment",
                              [sys.executable, "-B", "-m", telemac_source.__name__, "--home", str(home), "--tag", tag, "--patch", str(sediment)],
                              env={} if out.options.telemac_examples == "all" else {"GIT_LFS_SKIP_SMUDGE": "1"}))
        out.notes.append(SEDIMENT_NOTE.format(name=sediment.name))
    else:
        out.notes.append(SEDIMENT_STOCK_NOTE)
    if helper:
        if out.options.stock:
            argv += ["--stock"]
        elif patch.is_file():
            # the patch this aXqua was tested with, not the one of the scripts
            argv += ["--fv-patch", str(patch)]
        argv += ["--gpu", "off"]            # the build for the GPU is a step of its own
        if out.options.telemac_gpu == "yes" and (out.options.stock or not patch.is_file()):
            # asked for and impossible: an error, not a build that leaves it out without
            # a word (code review of 2026-12-12)
            add(ERROR, "axqua.install.no_gpu",
                "TELEMAC as released has no kernels for the GPU" if out.options.stock
                else f"aXqua's changes, which contain the kernels for the GPU, are made for "
                     f"TELEMAC {TELEMAC_TAG}, not {tag}",
                "Leave out --stock (Install as released), or --gpu." if out.options.stock
                else f"Install TELEMAC {TELEMAC_TAG}, or leave out --gpu.",
                where=f"{subject}.gpu")
            return
    elif out.options.telemac_gpu == "yes":
        add(ERROR, "axqua.install.no_installer",
            "these installer scripts install TELEMAC as released and cannot build it for "
            "the GPU", "Leave the installer scripts and their version empty.",
            where=f"{subject}.gpu")
        return
    # The binary files of the example cases and the manuals are 1,500 files in Git LFS,
    # 1.65 GB, which Git fetches one by one at the checkout: on the development
    # computer more than an hour of an installation whose build takes minutes. Nothing
    # in the source code is stored that way. So the checkout leaves them out unless
    # everything is asked for, and what a run of an example reads is fetched afterwards
    # as one list (see axqua.install.telemac_examples).
    choice = out.options.telemac_examples
    out.steps.append(Step("Download and build TELEMAC", argv,
                          env={} if choice == "all" else {"GIT_LFS_SKIP_SMUDGE": "1"}))
    out.outputs["solvers.telemac.setup_script"] = str(home / "configs" / script[1])
    out.expects.append(str(home / "builds" / "*" / "bin" / "telemac2d"))
    out.notes.append(f"TELEMAC {tag} is installed in {home}.")
    if not helper:
        out.notes.append("These installer scripts install TELEMAC as released, without "
                         "aXqua's changes and without the build for the GPU.")
    elif out.options.stock:
        out.notes.append("TELEMAC is installed as released (--stock): its finite volumes run "
                         "with constant viscosity and without wall friction, and there is no "
                         "build for the GPU.")
    elif patch.is_file():
        out.notes.append(f"aXqua's changes to TELEMAC {tag} are applied: the finite volumes "
                         "of TELEMAC-2D with every turbulence model and with wall friction, "
                         "and their kernels for the GPU (the file " + patch.name + "; "
                         "--stock installs TELEMAC as released).")
    else:
        out.notes.append(f"aXqua's changes are made for TELEMAC {TELEMAC_TAG}; {tag} is "
                         "installed as released.")
    if choice == "inputs":
        out.steps.append(Step(
            "Download the input files of the example cases",
            [sys.executable, "-B", "-m", "axqua", "install", "telemac-examples",
             str(home)],
            optional=True))
        out.notes.append("Of the example cases of TELEMAC, the files that a run reads "
                         "are downloaded (about 360 files, 460 MB), without the "
                         "reference results and the manuals. To get those later, run "
                         f"'git lfs pull' in {home}.")
    elif choice == "none":
        out.estimate = ESTIMATES["telemac-none"]
        out.notes.append("The example cases of TELEMAC come with their steering files "
                         "only. To get their geometry files later, run 'axqua install "
                         f"telemac-examples {home}'.")
    else:
        out.estimate = ESTIMATES["telemac-all"]
        out.notes.append("All files of the example cases and the manuals of TELEMAC "
                         "are downloaded (1,500 files, 1.65 GB).")
    if not out.options.salome:
        out.notes.append("SALOME is not installed. aXqua does not need it.")
    if helper and not out.options.stock and patch.is_file():
        base = out.estimate or ESTIMATES["telemac"]
        if _plan_telemac_gpu(out, checkout, script, add, helper=helper, only=False):
            out.estimate = base + "; " + ESTIMATES["telemac-gpu"]
    out.notes.append(TELEMAC_DEFAULT_NOTE)


#: Told with every installation of TELEMAC (the user's order of 2026-12-11: users must be
#: informed that the default stays the processor cores).
TELEMAC_DEFAULT_NOTE = ("TELEMAC computes on the processor cores, in parallel, by default; a "
                        "new case of aXqua computes there in finite volumes. A case computes "
                        "its finite volumes on the GPU only when it says telemac.device: gpu, "
                        "and only with a build for the GPU.")


def telemac_patch(tag: str) -> Path:
    """aXqua's changes to TELEMAC *tag*, shipped with aXqua (absent for other versions)."""
    return BUNDLED / "telemac-axqua" / f"axqua-fv-{tag}.patch"


def telemac_sediment_patch(tag: str) -> Path:
    """aXqua's correction of the suspended sediment in the finite volumes of TELEMAC *tag*, a file of its own beside :func:`telemac_patch` (absent for other versions, whose runs aXqua corrects in the folder of the case)."""
    return BUNDLED / "telemac-axqua" / f"axqua-sediment-{tag}.patch"


#: Told with an installation whose TELEMAC has the correction of the suspended sediment, and with one as released.
SEDIMENT_NOTE = "aXqua's correction of suspended sediment in the finite volumes is applied before TELEMAC is compiled (the file {name}), whatever the installer scripts do."
SEDIMENT_STOCK_NOTE = "TELEMAC as released settles suspended sediment in the finite volumes in a way that becomes unstable in water a few millimeters deep. aXqua corrects this in the folder of each case that needs it."


def telemac_gpu_script(home: Path, script_name: str) -> Path:
    """The environment script the installer writes for the build for the GPU."""
    return Path(home) / "configs" / script_name.replace(".sh", "-gpu.sh")


def _plan_telemac_gpu(out: Plan, checkout: Path, script: tuple[str, str], add, *,
                      helper: bool, only: bool) -> bool:
    """The build of TELEMAC for the graphics card, after the one for the processor cores.

    A step of its own (``--gpu-only``), as for OpenFOAM: optional after the build for the
    cores, so a failure leaves that build in place and bound, and the only step with
    ``only`` (``--gpu-only``). Planned when a usable NVIDIA or AMD card and a compiler for
    it are found here; otherwise the plan says why not and what to do (the compiler
    wizard), and with ``telemac_gpu: yes`` that is an error. Whether a step was planned.
    """
    from axqua.install import gpu

    subject = "install.telemac"
    options = out.options
    home = out.folder / "telemac-mascaret"
    choice = "yes" if only else options.telemac_gpu
    if choice == "no":
        out.notes.append("TELEMAC is not built for the GPU (--no-gpu).")
        return False

    def without(message: str, remedy: str = "") -> bool:
        if choice == "yes":
            add(ERROR, "axqua.install.no_gpu", message, remedy, where=f"{subject}.gpu")
        else:
            out.notes.append(f"TELEMAC is not built for the GPU: {message}."
                             + (f" {remedy}" if remedy else ""))
        return False

    if not helper:
        return without("these installer scripts cannot build it",
                       "Leave the installer scripts and their version empty.")
    if only and not (home / "sources" / "telemac2d" / "fv_gpu.f").is_file():
        return without(f"{home} has no kernels for the GPU, because it was installed "
                       "without aXqua's changes",
                       "Install TELEMAC again: Remove the existing installation and install "
                       "it again in its folder.")
    card = gpu.detect()
    if card.vendor not in (gpu.NVIDIA, gpu.AMD):
        return without(card.why or "this computer has no NVIDIA or AMD graphics card")
    if not card.usable:
        return without(card.why, "The driver of the graphics card is installed by an "
                       "administrator; aXqua never installs or changes it.")
    nvidia = card.vendor == gpu.NVIDIA
    named = options.nvhpc if nvidia else options.amdflang
    compiler = gpu.find_compiler(card.vendor, named)
    what = "the NVIDIA HPC SDK" if nvidia else "AMD's amdflang"
    if compiler is None:
        return without(f"no compiler for the {card.describe()} is found ({what}"
                       + (f" in {named}" if named else "") + ")",
                       "The wizard Install, GPU compiler (axqua install start gpu-compiler) "
                       "installs it into a folder of your own and then builds TELEMAC for "
                       "the GPU.")
    arch = options.gpu_arch or card.arch
    argv = ["/bin/bash", str(checkout / script[0]), "--root", str(out.folder), "--skip-apt",
            "--gpu-only", "--gpu", card.vendor, "--nvhpc" if nvidia else "--amdflang",
            str(compiler), "--gpu-arch", arch]
    out.steps.append(Step("Build TELEMAC for the GPU", argv, optional=not only))
    target = telemac_gpu_script(home, script[1])
    output = "solvers.telemac_gpu.setup_script"
    out.outputs[output] = str(target)
    if only:
        out.expects.append(str(home / "builds" / "*-gpu" / "bin" / "telemac2d"))
        out.estimate = ESTIMATES["telemac-gpu"].replace(" more", "")
    else:
        out.optional_outputs.append(output)
    out.notes.append(f"TELEMAC is also built for the GPU, the {card.describe()}, with {what} "
                     f"in {compiler}; its environment script is {target}."
                     + ("" if only else " If this build fails, the build for the processor "
                        "cores is kept."))
    if not nvidia:
        out.notes.append("AMD's drop of amdflang brings no MPI, so every run with this build "
                         "computes on one process. AMD calls the drop pre-production "
                         "software, and TELEMAC's kernels were compiled for AMD cards but "
                         "never run on one.")
    return True


def _telemac_home() -> Path | None:
    """The folder ``telemac-mascaret`` of the TELEMAC aXqua uses here, if it has one."""
    try:
        from axqua.core import machine

        found = machine.resolve("telemac")
    except Exception:                       # noqa: BLE001 - a hint, never fatal
        return None
    if not found:
        return None
    home = Path(found.path).parent.parent           # configs/pysource.*.sh
    return home if home.name == "telemac-mascaret" else None


def _plan_gpu_compiler(out: Plan, add) -> None:
    """Install the compiler TELEMAC's GPU kernels need, then build TELEMAC for the GPU.

    The wizard the user asked for on 2026-12-11: the card is detected (NVIDIA: the HPC
    SDK, AMD: amdflang; anything else: nothing to install), its driver checked (never
    installed), the license accepted, the pinned archive downloaded and checked into a
    folder of the user's own, and the TELEMAC in the profile built for the GPU with it.
    """
    from axqua.install import gpu

    subject = "install.gpu-compiler"
    options = out.options
    out.estimate = ESTIMATES["gpu-compiler"]
    if not out.host.x86_64:
        add(ERROR, "axqua.install.unsupported_system",
            "the compilers for the GPU are installed on x86-64 computers; this is "
            f"{out.host.machine or 'another architecture'}")
        return
    if options.scope == "system":
        add(ERROR, "axqua.install.compiler_for_you",
            "a compiler for the GPU is installed for you alone, into a folder of your own",
            "Install it for yourself; other users install their own.",
            where=f"{subject}.scope")
        return
    card = gpu.detect()
    out.notes.append("Graphics card: " + card.describe()
                     + ("" if card.usable else f" ({card.why})") + ".")
    if card.vendor not in (gpu.NVIDIA, gpu.AMD):
        add(ERROR, "axqua.install.no_gpu",
            card.why or "this computer has no NVIDIA or AMD graphics card",
            "TELEMAC and OpenFOAM compute on the processor cores; there is nothing to "
            "install.", where=f"{subject}.gpu")
        return
    if not card.usable:
        add(ERROR, "axqua.install.gpu_driver", card.why,
            "The driver of the graphics card is installed by an administrator; aXqua never "
            "installs or changes it. Check again afterwards.", where=f"{subject}.gpu")
        return
    nvidia = card.vendor == gpu.NVIDIA
    named = options.nvhpc if nvidia else options.amdflang
    folder = Path(named).expanduser() if named else \
        out.folder / ("nvidia/hpc_sdk" if nvidia else "amd")
    found = gpu.find_compiler(card.vendor, named) or (
        gpu.find_compiler(card.vendor, folder) if folder.exists() else None)
    if found is not None:
        out.estimate = "a moment"
        out.notes.append(f"The compiler is there already: {found}. Nothing is downloaded.")
    else:
        download, why = gpu.compiler_download(card)
        if download is None:
            add(ERROR, "axqua.install.no_compiler_download", why,
                "TELEMAC computes on the processor cores.", where=f"{subject}.gpu")
            return
        if not options.accept_license:
            if nvidia:
                add(ERROR, "axqua.install.license",
                    "the NVIDIA HPC SDK comes with NVIDIA's license, which you accept "
                    f"before it is downloaded: {gpu.NVHPC_LICENSE}",
                    "Read the license, then tick I accept the license (axqua install ... "
                    "--accept-license).", where=f"{subject}.accept_license")
            else:
                add(ERROR, "axqua.install.license",
                    "AMD calls its drops of amdflang pre-production software, which may not "
                    f"be fully functional; read its notice first: {gpu.AMD_NOTICE}",
                    "Tick I accept the license (axqua install ... --accept-license).",
                    where=f"{subject}.accept_license")
        free = _free_gb(folder)
        needed = DISK_GB["gpu-compiler-" + card.vendor]
        if free is not None and free < needed:
            add(WARNING, "axqua.install.little_space",
                f"{free:.0f} GiB are free in {folder}; the download and the installation "
                f"need about {needed} GiB at once", "Select a folder on a drive with more "
                "free space.", where=f"{subject}.folder")
        out.steps.append(Step(
            f"Download and install {download.what}",
            [sys.executable, "-B", "-m", gpu.__name__, "install", card.vendor,
             "--folder", str(folder), "--url", download.url, "--md5", download.md5,
             "--size", str(download.size)]))
        out.notes.append(f"{download.what[0].upper() + download.what[1:]} is downloaded "
                         f"from {download.url} ({download.gigabytes:.1f} GB, checked against "
                         f"its published MD5 sum) and installed into {folder}, for you alone. "
                         "Nothing is installed for other users, and the driver of the card "
                         "is not changed.")
        found = folder
    # ---- then TELEMAC for the GPU, if TELEMAC with aXqua's changes is installed here
    home = _telemac_home()
    script = TELEMAC_SCRIPTS.get(out.host.base)
    if home is None:
        out.notes.append("No TELEMAC installed by the installer of aXqua was found. Its "
                         "installation (Install, TELEMAC) builds TELEMAC for the GPU with "
                         "this compiler.")
    elif not (home / "sources" / "telemac2d" / "fv_gpu.f").is_file():
        out.notes.append(f"The TELEMAC in {home} was installed without aXqua's changes and "
                         "has no kernels for the GPU. Install TELEMAC again; its "
                         "installation then builds it for the GPU with this compiler.")
    elif script is not None:
        try:
            checkout = fetch_installers(options)
        except Exception as exc:            # noqa: BLE001 - the compiler is still useful
            out.notes.append(f"TELEMAC is not built for the GPU here: {exc}")
            checkout = None
        if checkout is not None and (checkout / TELEMAC_HELPER).is_file():
            out.installers = checkout
            argv = ["/bin/bash", str(checkout / script[0]), "--root", str(home.parent),
                    "--skip-apt", "--gpu-only", "--gpu", card.vendor,
                    "--nvhpc" if nvidia else "--amdflang", str(found),
                    "--gpu-arch", options.gpu_arch or card.arch]
            out.steps.append(Step("Build TELEMAC for the GPU", argv, optional=True))
            output = "solvers.telemac_gpu.setup_script"
            out.outputs[output] = str(telemac_gpu_script(home, script[1]))
            out.optional_outputs.append(output)
            out.estimate = (ESTIMATES["telemac-gpu"].replace(" more", "") if out.estimate == "a moment"
                            else out.estimate + "; " + ESTIMATES["telemac-gpu"])
            out.notes.append(f"Then the TELEMAC in {home} is built for the GPU and entered "
                             "in the profile as telemac_gpu.")
    out.notes.append(TELEMAC_DEFAULT_NOTE)


def _plan_telemac_windows(out: Plan, add) -> None:
    """TELEMAC built on Windows itself: no WSL, no administrator; one processor core, or parallel with ``mpi``.

    A conda environment with the GNU compilers for Windows from conda-forge, then the steps of :mod:`axqua.install.windows_telemac`: the source code with Git, for the parallel build MS-MPI and METIS, CMake with MinGW Makefiles, the build, and the environment script ``configs\\pysource.win.bat`` (``pysource.win-mpi.bat``). These are the commands a Windows test computer without administrator rights built TELEMAC v9.1.1 with and ran the Isar example on (2026-11-09 on one core, 2026-11-11 on four). The example cases of TELEMAC come with their steering files only.
    """
    from axqua.install import windows_telemac as wt

    subject = "install.telemac"
    options, root = out.options, out.folder
    home, env = root / "telemac-mascaret", root / "telemac-build"
    if any(ch.isspace() for ch in str(root)):
        add(ERROR, "axqua.install.folder_with_space",
            f"the folder {root} has a space in its name; TELEMAC cannot be built in such a folder",
            "Select a folder without spaces, for example opt\\telemac in your user folder.",
            where=f"{subject}.folder")
    if options.scope == "system":
        add(ERROR, "axqua.install.windows_user_only",
            "TELEMAC built on Windows is installed for you alone, in your user folder; an installation for all "
            "users of a Windows computer is not available", "Install it for yourself.", where=f"{subject}.scope")
    if options.salome:
        out.notes.append("SALOME is not installed with TELEMAC built on Windows. aXqua does not need it.")
    base = conda_base()
    conda = conda_program(base) if base else None
    if conda is None:
        add(ERROR, "axqua.install.conda_missing",
            "TELEMAC built on Windows takes its compilers from conda-forge, and aXqua does not run from a conda "
            "installation (Miniforge, Miniconda or Anaconda)",
            "Install aXqua in a conda environment as the installation guide describes, then start this "
            "installation from that aXqua.")
        return
    if home.exists() and options.reinstall != "replace":
        add(WARNING, "axqua.install.folder_exists",
            f"{home} exists already; the installation keeps its source code and builds TELEMAC in it again",
            "Select another folder to leave this installation untouched.", where=f"{subject}.folder")
    python = [sys.executable, "-B", "-m", wt.__name__]
    where = ["--home", str(home), "--env", str(env)]
    compilers = env / "Library" / "bin" / "x86_64-w64-mingw32-gfortran.exe"
    if compilers.is_file():
        out.notes.append(f"The compiler environment {env} exists and is used as it is.")
    else:
        out.steps.append(Step("Download the compilers (conda-forge)",
                              [str(conda), "create", "-y", "--override-channels", "-c", "conda-forge",
                               "--prefix", str(env), *WINDOWS_PACKAGES]))
    tag = options.tag or wt.TAG
    patch = telemac_patch(tag)
    changes = [] if options.stock or not patch.is_file() else ["--patch", str(patch)]
    sediment = telemac_sediment_patch(tag)
    corrected = not options.stock and sediment.is_file()
    if corrected:
        changes = ["--patch", str(sediment), *changes]
    out.steps.append(Step("Download the source code of TELEMAC",
                          [*python, "source", *where, "--tag", tag, *changes]))
    out.notes.append(SEDIMENT_NOTE.format(name=sediment.name) if corrected else SEDIMENT_STOCK_NOTE)
    if not options.stock and patch.is_file():
        out.notes.append(f"aXqua's changes to TELEMAC {tag} are applied after the download: the "
                         "finite volumes of TELEMAC-2D with every turbulence model and with wall "
                         "friction (--stock builds TELEMAC as released). The build for the GPU is "
                         "made on Linux and inside WSL only.")
    out.notes.append(TELEMAC_DEFAULT_NOTE)
    mpi = ["--mpi"] if options.mpi else []
    jobs = str(options.jobs or default_jobs())
    if options.mpi:
        out.steps.append(Step("Prepare MS-MPI", [*python, "msmpi", *where]))
        out.steps.append(Step("Compile METIS", [*python, "metis", *where, "--jobs", jobs]))
    out.steps.append(Step("Configure the build", [*python, "configure", *where, *mpi]))
    out.steps.append(Step("Compile TELEMAC", [*python, "build", *where, "--jobs", jobs,
                                              "--modules", options.modules, *mpi]))
    out.steps.append(Step("Write the environment script", [*python, "script", *where, *mpi]))
    out.outputs["solvers.telemac.setup_script"] = str(home / "configs" / wt.script_name(options.mpi))
    out.expects.append(str(wt.build_dir(home, options.mpi) / "bin" / "telemac2d.exe"))
    if options.mpi:
        out.expects.append(str(wt.build_dir(home, True) / "bin" / "partel.exe"))
    out.notes.append(f"TELEMAC {options.tag or wt.TAG} is built as a Windows program in {home}, with the GNU "
                     f"compilers of conda-forge in {env}. No administrator and no WSL are needed.")
    if options.mpi:
        out.notes.append(
            f"It runs simulations on several processor cores (MPI). MS-MPI 10.1.3 of Microsoft and METIS 5.1.0.3 "
            f"are downloaded into {wt.msmpi_dir(home)} and {wt.metis_dir(home)} and checked against the files "
            "aXqua was tested with; nothing is installed in Windows itself. Before TELEMAC is compiled, MS-MPI "
            "runs a test on two processes.")
    else:
        out.notes.append("It runs every simulation on one processor core: this build has no parallel computing "
                         "(MPI). Leave out --one-core for the parallel build.")
    out.notes += [
        "TELEMAC-2D with GAIA is built, as tested on Windows." if options.modules == "2d" else
        "All modules are built, also TELEMAC-3D. TELEMAC-3D and GAIA ran TELEMAC's reference cases on a Windows "
        "build; with aXqua only TELEMAC-2D has been tested on Windows so far.",
        "The example cases of TELEMAC come with their steering files only."]
    if options.reinstall == "replace":
        replaced, why = _removal("telemac", root)
        if not replaced:
            add(ERROR, "axqua.install.nothing_to_replace", f"there is no earlier installation to remove: {why}",
                "Select the folder of the existing installation, or install into a new folder.",
                where=f"{subject}.folder")
        else:
            out.steps.insert(0, Step("Remove the earlier installation",
                                     [*python, "remove", *(str(path) for path in replaced)]))
            out.notes.append("The earlier installation is removed before it is installed again: "
                             + ", ".join(str(path) for path in replaced) + ".")
    out.estimate = ESTIMATES["telemac-windows" + ("-mpi" if options.mpi else "")
                             + ("" if options.modules == "2d" else "-all")]
    free = _free_gb(root)
    if free is not None and free < DISK_GB["telemac"]:
        add(WARNING, "axqua.install.little_space",
            f"{free:.0f} GiB are free in {root}; the installation needs about {DISK_GB['telemac']} GiB",
            "Select a folder on a drive with more free space.", where=f"{subject}.folder")


def _plan_openfoam(out: Plan, checkout: Path, add) -> None:
    subject = "install.openfoam"
    prefix = out.folder
    python = installer_python(checkout)
    if python is None:
        add(ERROR, "axqua.install.python_too_old",
            "the OpenFOAM installer does not run with any Python on this computer; "
            f"aXqua itself runs with Python {sys.version_info.major}."
            f"{sys.version_info.minor}",
            "Install Python 3.12 or newer, for example with Miniforge, and run aXqua "
            "with it.")
        return
    marker = prefix / ".sediment-installer.json"
    replaces = out.options.replaces
    replace = out.options.reinstall == "replace" and (
        not replaces or Path(os.path.abspath(Path(replaces).expanduser())) == Path(os.path.abspath(prefix)))
    reuse = _reuse(out.options)
    release = _release(out.options, reuse)
    # the release is passed only where it is not the default, which every installer knows
    passed = "" if release == f"v{OPENFOAM_RELEASE}" else release
    if passed and "--openfoam-version" not in _installer_text(checkout):
        add(ERROR, "axqua.install.openfoam_release_unknown",
            f"the OpenFOAM installer in {checkout} builds v{OPENFOAM_RELEASE} only, "
            f"not {release}",
            "Install with the installer that comes with aXqua (leave out --installers "
            f"and --ref), or choose v{OPENFOAM_RELEASE}.", where=f"{subject}.openfoam_version")
        return
    if prefix.exists() and not marker.is_file() and any(prefix.iterdir()):
        add(ERROR, "axqua.install.folder_in_use",
            f"{prefix} exists and was not made by this installer, which only installs "
            "into a new folder or continues its own installation",
            "Select a folder that does not exist yet.", where=f"{subject}.folder")
    elif marker.is_file() and not replace:
        written = _marker_identity(marker)
        current = installer_identity(checkout, python, reuse, passed)
        if written and current and written != current:
            add(ERROR, "axqua.install.installer_changed",
                f"{prefix} holds an installation made by another version of the "
                "installer or against another OpenFOAM, which the installer does not "
                "continue",
                "Remove the earlier installation and install it again (the choice "
                "for an existing installation in the settings), or select a new "
                "folder.", where=f"{subject}.folder")
        else:
            add(WARNING, "axqua.install.folder_exists",
                f"{prefix} holds an installation of this installer, which is continued",
                "Select a new folder, or remove the earlier installation first, to "
                "install from the beginning.", where=f"{subject}.folder")

    jobs = out.options.jobs or default_jobs()
    shadowed = shadowed_tools()
    if shadowed:
        head = [python, "-I", "-B", "-c", OPENFOAM_DRIVER, str(checkout / OPENFOAM_DIR)]
        out.notes.append(
            "The build uses the compilers of the operating system. The folder "
            "/usr/local/bin holds other versions of " + ", ".join(shadowed)
            + ", with which the solvers cannot be linked to a packaged OpenFOAM.")
    else:
        head = [python, "-B", str(checkout / OPENFOAM_DIR / "install.py")]
    argv = head + ["--prefix", str(prefix), "--jobs", str(jobs)]
    if passed:
        argv += ["--openfoam-version", passed]
    supported = " or ".join("v" + r for r in OPENFOAM_RELEASES)
    if reuse is not None:
        api = _api(reuse) if reuse.is_file() else ""
        if not reuse.is_file():
            add(ERROR, "axqua.install.file_missing",
                f"the OpenFOAM environment script {reuse} does not exist",
                f"Select the file etc/bashrc of an OpenFOAM {supported}, or let aXqua "
                "compile OpenFOAM.", where=f"{subject}.reuse_openfoam")
        elif api not in ("", *OPENFOAM_RELEASES):
            add(ERROR, "axqua.install.wrong_openfoam",
                f"{reuse} belongs to OpenFOAM release {api}; the sediment "
                f"solvers are built against {supported}",
                f"Select the etc/bashrc of {supported}, or let aXqua compile "
                "it.", where=f"{subject}.reuse_openfoam")
        elif api and f"v{api}" != release:
            add(ERROR, "axqua.install.wrong_openfoam",
                f"{reuse} belongs to OpenFOAM v{api}, not to the {release} asked for",
                f"Select the etc/bashrc of {release}, or choose v{api}.",
                where=f"{subject}.reuse_openfoam")
        argv += ["--reuse-openfoam", str(reuse)]
        out.notes.append(f"The OpenFOAM {release} in {reuse.parent.parent} "
                         "is used; only the sediment solvers and the outflow boundary "
                         "are compiled.")
    else:
        add(WARNING, "axqua.install.compiles_openfoam",
            f"no OpenFOAM {release} was found on this computer, so it is "
            "compiled from its source code, which takes several hours and about "
            "20 GiB",
            f"If {release} is installed, select its etc/bashrc.",
            where=f"{subject}.reuse_openfoam")
    viewers = out.options.visualization
    visit = viewers and out.options.visit
    if visit:
        argv += ["--visit-platform", hosts.visit_build(out.host.base)]
    else:
        # The installer has one switch for both programs. ParaView is the package of
        # the operating system either way, and aXqua enters it in the profile itself.
        argv.append("--skip-visualization")
    if out.options.examples:
        argv.append("--examples")
    if out.options.smoke_test:
        argv.append("--smoke-test")
    out.steps.append(Step("Build the OpenFOAM sediment stack", argv))
    out.outputs["solvers.openfoam.setup_script"] = str(prefix / "shell-rc.sh")
    out.expects.append(str(prefix / "receipt.json"))
    out.expects.append(str(prefix / "user" / "platforms" / "*" / "bin" / "sediDriftFoam2"))
    # Additions to the solvers: a build of hours is not lost to a missing viewer.
    if viewers:
        out.outputs["postprocessors.paraview"] = str(PARAVIEW)
        out.optional_outputs.append("postprocessors.paraview")
    if visit:
        out.outputs["postprocessors.visit"] = str(
            prefix / "apps" / f"visit-*-{hosts.visit_build(out.host.base)}" / "bin" / "visit")
        out.optional_outputs.append("postprocessors.visit")
        _visit_libraries(out, prefix)
    out.notes.append("Installed are sediDriftFoam, sediDriftFoam2, the stage-discharge "
                     "outflow boundary of the BAW"
                     + (", ParaView and VisIt." if visit else
                        " and ParaView." if viewers else "."))
    if viewers and not visit:
        out.notes.append("VisIt is not installed, as selected. " + VISIT_RECOMMENDED
                         + " It can be added at any time with the installation of "
                         "ParaView and VisIt.")
    if out.options.gpu:
        _plan_gpu(out, checkout, head, jobs, add)


def _one_per_version(paths) -> list[Path]:
    """One path per file, through the version folder (the installer's ``one_per_version``)."""
    kept: dict[Path, Path] = {}
    for path in sorted(paths, key=lambda p: not (len(p.parents) > 2 and p.parents[2].is_symlink())):
        kept[path.resolve()] = path
    return sorted(kept.values())


def nvhpc_compiler(root: Path | str) -> tuple[Path | None, str]:
    """``nvc++`` of the NVIDIA HPC SDK at or below *root*, or ``(None, why not)``.

    The same search as the installer's own (``gpu.nvhpc_tools``), so that the plan
    says before anything runs what the build would stop at: exactly one ``nvc++``, and
    ``nvcc`` of the same version, which Umpire's memory pool is compiled with.
    """
    root = Path(root).expanduser()
    if not root.is_dir():
        return None, f"the folder {root} does not exist"
    found: list[Path] = []
    for pattern in NVHPC_PATTERNS:
        # one version, two paths: NVIDIA links Linux_x86_64/2025 to 25.11
        found = _one_per_version(path for path in root.glob(pattern) if path.is_file())
        if found:
            break
    if not found:
        return None, f"there is no nvc++ in {root}, so it is not a folder of the NVIDIA HPC SDK"
    if len(found) > 1:
        return None, (f"{root} holds several versions of the NVIDIA HPC SDK ("
                      + ", ".join(str(path.parent.parent.parent.name) for path in found)
                      + ")")
    binary = found[0].parent
    version = binary.parent.parent
    if not any(path.is_file() for path in (binary / "nvcc", *version.glob("cuda/*/bin/nvcc"),
                                           version / "cuda" / "bin" / "nvcc")):
        return None, f"there is no nvcc beside {found[0]}; the SDK was installed without CUDA"
    return found[0], ""


def find_nvhpc() -> Path | None:
    """The NVIDIA HPC SDK in one of the folders its own installer suggests, or ``None``.

    Read only: what the wizard fills in, for the user to confirm. ``~/opt/nvidia/hpc_sdk``
    (where the compiler wizard installs it) and ``~/nvidia/hpc_sdk`` first (an SDK of the
    user's own), then ``/opt/nvidia/hpc_sdk``.
    """
    for root in (Path.home() / "opt" / "nvidia" / "hpc_sdk", Path.home() / "nvidia" / "hpc_sdk",
                 Path("/opt/nvidia/hpc_sdk")):
        try:
            if root.is_dir() and nvhpc_compiler(root)[0] is not None:
                return root
        except OSError:
            continue
    return None


def gpu_visible(timeout: float = 15.0) -> tuple[bool, str]:
    """Whether ``nvidia-smi`` lists an NVIDIA GPU, and what it says otherwise. Read only."""
    smi = shutil.which("nvidia-smi") or next(
        (path for path in ("/usr/lib/wsl/lib/nvidia-smi",) if os.path.isfile(path)), None)
    if smi is None:
        return False, "nvidia-smi, which comes with the driver of the GPU, is not installed"
    try:
        done = subprocess.run([smi, "-L"], capture_output=True, text=True, timeout=timeout,
                              check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"nvidia-smi did not answer ({exc})"
    listed = [line for line in done.stdout.splitlines() if line.startswith("GPU ")]
    if done.returncode != 0 or not listed:
        said = (done.stderr or done.stdout).strip().splitlines()
        return False, "nvidia-smi lists no GPU" + (f": {said[0]}" if said else "")
    return True, listed[0]


def _plan_gpu(out: Plan, checkout: Path, head: list[str], jobs: int, add) -> None:
    """The build of OpenFOAM for one NVIDIA GPU, after the one for the processor cores.

    ``install.py --gpu`` of the vendored installer (change 8 of its ``VENDORED.md``):
    the GPU branch of OpenFOAM, Umpire, Olsen's solvers and the outflow boundary of the
    BAW compiled with ``nvc++`` of the SDK the user installed. It is an addition: a
    failure leaves the installation for the processor cores in place, so the step is
    optional, and its script is entered in the profile as ``openfoam_gpu``.
    """
    subject = "install.openfoam"
    if not (checkout / OPENFOAM_DIR / "sediment_installer" / "gpu.py").is_file():
        add(ERROR, "axqua.install.no_installer",
            "these installer scripts cannot build OpenFOAM for the GPU; the copy that "
            "comes with aXqua can",
            "Leave the installer scripts and their version empty, or answer No to the "
            "question about the GPU.", where=f"{subject}.gpu")
        return
    root = out.options.nvhpc
    if root is None:
        add(ERROR, "axqua.install.nvhpc_missing",
            "the build for the GPU needs the NVIDIA HPC SDK, and no folder of it is "
            "selected",
            "Install the NVIDIA HPC SDK into a folder of your own and select that "
            "folder; aXqua installs nothing of NVIDIA. Or answer No to the question "
            "about the GPU: OpenFOAM then computes on the processor cores.",
            where=f"{subject}.nvhpc")
        return
    compiler, why = nvhpc_compiler(root)
    if compiler is None:
        add(ERROR, "axqua.install.nvhpc_missing", why,
            "Select the folder the NVIDIA HPC SDK was installed into (it holds "
            "Linux_x86_64/<version>/compilers/bin/nvc++), or the folder of one of its "
            "versions.", where=f"{subject}.nvhpc")
        return
    visible, what = gpu_visible()
    arch = out.options.gpu_arch
    if not visible and not arch:
        add(ERROR, "axqua.install.no_gpu",
            f"no NVIDIA GPU can be seen on this computer: {what}",
            "The driver of the GPU is installed by an administrator, never by aXqua. "
            "Without a GPU, answer No: OpenFOAM computes on the processor cores.",
            where=f"{subject}.gpu")
        return
    if not visible:
        add(WARNING, "axqua.install.no_gpu",
            f"no NVIDIA GPU can be seen on this computer ({what}); OpenFOAM is built "
            f"for {arch} as given, but runs on the GPU need one",
            "Check that the driver of the GPU works (nvidia-smi lists the GPU).",
            where=f"{subject}.gpu")
    prefix = out.folder / GPU_FOLDER
    argv = head + ["--gpu", "--nvhpc", str(root), "--prefix", str(prefix),
                   "--jobs", str(jobs)]
    if arch:
        argv += ["--gpu-arch", arch]
    out.steps.append(Step("Build OpenFOAM for the GPU", argv, optional=True))
    output = "solvers.openfoam_gpu.setup_script"
    out.outputs[output] = str(prefix / "shell-rc.sh")
    out.optional_outputs.append(output)
    out.estimate = (ESTIMATES["openfoam" if _reuse(out.options) else "openfoam-source"]
                    + "; " + ESTIMATES["openfoam-gpu"])
    out.notes.append(
        f"OpenFOAM is also built for the GPU ({what if visible else arch}) into {prefix}, "
        f"with nvc++ of {compiler.parent.parent.parent} and the GPU branch of OpenFOAM "
        "(interFoam, Olsen's solvers and the outflow boundary of the BAW). Cases still "
        "compute on the processor cores until they say openfoam.device: gpu. If this "
        "build fails, the installation for the processor cores is kept.")
    if (prefix / ".sediment-installer.json").is_file() and out.options.reinstall != "replace":
        out.notes.append(f"The build for the GPU in {prefix} is continued. Built with "
                         "another SDK or for another GPU, it is refused there: remove the "
                         "existing installation first.")


def _visit_libraries(out: Plan, prefix: Path) -> None:
    """After VisIt, the libraries of its base system that this newer system lacks
    (:mod:`axqua.install.visit_compat`). Optional: without them VisIt does not start,
    but the rest of the installation stands."""
    build = hosts.visit_build(out.host.base)
    lacking = visit_compat.lacking(build)
    if not lacking:
        return
    out.steps.append(Step(
        "Add the libraries VisIt needs",
        [sys.executable, "-B", "-m", visit_compat.__name__, str(prefix), build],
        optional=True))
    out.notes.append(
        "This system no longer has " + ", ".join(lacking) + ", which VisIt's build for "
        f"{hosts.BASES.get(build, build)} needs; the library of that "
        "release is added to VisIt's own folder, and the system is not changed.")


def _plan_postprocessors(out: Plan, checkout: Path, add) -> None:
    subject = "install.postprocessors"
    prefix = out.folder
    if not (checkout / OPENFOAM_DIR / "sediment_installer" / "visualization.py").is_file():
        add(ERROR, "axqua.install.no_installer",
            "this version of the installer scripts has no installer for VisIt")
        return
    out.outputs["postprocessors.paraview"] = str(PARAVIEW)
    if not out.options.visit:
        # ParaView is all that is left, so it has to be there: nothing runs, and the
        # installation consists of entering it in the profile.
        out.estimate = ESTIMATES["postprocessors-paraview"]
        out.notes.append("ParaView is the package of the operating system and is "
                         "entered in the profile. VisIt is not installed, as selected. "
                         + VISIT_RECOMMENDED)
        return
    python = sys.executable
    argv = [python, "-I", "-B", "-c", VISIT_DRIVER, str(checkout / OPENFOAM_DIR),
            str(prefix), hosts.visit_build(out.host.base)]
    out.steps.append(Step("Download and install VisIt", argv))
    _visit_libraries(out, prefix)
    out.outputs["postprocessors.visit"] = str(
        prefix / "apps" / f"visit-*-{hosts.visit_build(out.host.base)}" / "bin" / "visit")
    # VisIt is what this target installs, so only ParaView may be missing.
    out.optional_outputs.append("postprocessors.paraview")
    out.notes.append("ParaView is the package of the operating system. VisIt is "
                     f"downloaded from its publisher and installed in {prefix}.")
    if not PARAVIEW.is_file():
        add(WARNING, "axqua.install.paraview_missing",
            "ParaView is not installed; it is one of the system packages listed here",
            "It is entered in the profile once the packages are installed.",
            where=f"{subject}.packages")
