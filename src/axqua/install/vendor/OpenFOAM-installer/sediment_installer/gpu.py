"""``install.py --gpu``: OpenFOAM's GPU branch with Olsen's solvers and the BAW library.

Added by aXqua (see VENDORED.md). NOT RUN YET: written and unit-tested on 2026-12-09
while the computer it is meant for was busy; the first real build is the test.

What it builds, in a prefix of its own (default ``~/.local/openfoam-gpu-v2606``):

* OpenFOAM ``feature-gpu-interFoam`` of OpenCFD's GPU project, pinned to one commit
  (:data:`OPENFOAM_GPU_SHA`), API 2606: interFoam whose MULES, pressure and momentum
  loops run on one NVIDIA GPU through C++17 parallel algorithms (``-stdpar=gpu``). Only
  this branch has the GPU smoother ``twoStageGaussSeidel`` aXqua writes for such runs.
* ThirdParty-v2606, for its sources of Umpire, the memory pool, built here with CUDA
  (``makeUMPIRE`` of v2606 collects ``-D`` options but does not pass them to cmake, so
  this module calls cmake itself with the options of that script plus CUDA).
* Olsen's sediDriftFoam, sediDriftFoam2, sediDriftFoam2Rating and the library of the
  BAW (``waterLevel_alpha_prgh``), compiled with the same compiler. With memory that is
  managed rather than unified (a GPU whose ``nvidia-smi -q`` shows ``Addressing Mode:
  None``), code built by another compiler cannot hand its memory to the GPU, so a
  library of the GCC stack must never be loaded into this one.

What it does not do: install anything of NVIDIA. The NVIDIA HPC SDK (``nvc++``; OpenCFD
tested 24.9) has to exist already in a folder of the user (``--nvhpc``), and the driver
stays as it is; the compute capability and the memory model are read from
``nvidia-smi`` (read only) or given. No ParaView or VisIt: the stack for the processor
cores provides them, and converts results.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

from .core import InstallError, capture, claim_prefix, clean_environment, run, sha256, write_generated
from . import installer
from .installer import Toolchain

OPENFOAM_GPU_REPO = "https://gitlab.com/openfoam/gpu/openfoam-ecse.git"
#: ``feature-gpu-interFoam`` on 2026-12-07 ("Merge branch 'feature-gpu-interFoam-StokesI'").
OPENFOAM_GPU_SHA = "028f66799f265f7b2f39627e2bf5c0be9444731b"
OPENFOAM_GPU_API = "2606"
OPENFOAM_GPU_ABI = "linux64Nvidia-gpuDPInt32Opt"
#: Named for the version of the branch's bashrc (``WM_PROJECT_VERSION=v2606``): the
#: bashrc looks for ``ThirdParty-v2606`` beside the project folder.
THIRD_PARTY = {
    "ThirdParty-v2606": ("https://dl.openfoam.com/source/v2606/ThirdParty-v2606.tar.gz",
                         "3c7ccd88c5698a9c77a636b01f26e35d7042f15f14c2364cfd2d403030bf3f4a"),
}
#: The compiler rule of the branch, rewritten for the GPU of this computer (the tip
#: of the branch has ``-stdpar=multicore -gpu=cc90,cuda12.6,mem:unified,managed``).
RULE = "wmake/rules/General/Nvidia-gpu/c++"
#: The memory pool of a run where the caller sets none; the same as aXqua's default.
MEMORY_POOL = "managed; size=1024; incr=1024"
PREFIX = Path.home() / ".local/openfoam-gpu-v2606"
TOOLS = ("interFoam", "checkMesh", "setFields", "foamDictionary", "simpleFoam")


def one_per_version(paths) -> list[Path]:
    """*paths* with one path per file: NVIDIA's installer links the year to the version
    (``Linux_x86_64/2025 -> 25.11``), so one version is found twice. The path through
    the version folder is kept."""
    kept: dict[Path, Path] = {}
    for path in sorted(paths, key=lambda p: not (len(p.parents) > 2 and p.parents[2].is_symlink())):
        kept[path.resolve()] = path
    return sorted(kept.values())


def nvhpc_tools(root: Path) -> tuple[Path, Path, Path]:
    """``(bin, lib, nvcc)`` of the NVIDIA HPC SDK at or below *root*.

    *root* may be the SDK itself (``.../hpc_sdk``), ``Linux_x86_64/<version>``, its
    ``compilers`` folder or that folder's ``bin``. Exactly one ``nvc++`` must be found:
    several versions in one SDK are a choice the installer does not make.
    """
    root = Path(root).expanduser().absolute()
    if not root.is_dir():
        raise InstallError(f"NVIDIA HPC SDK folder not found: {root}")
    found = []
    for pattern in ("nvc++", "bin/nvc++", "compilers/bin/nvc++", "*/compilers/bin/nvc++",
                    "Linux_x86_64/*/compilers/bin/nvc++"):
        found = one_per_version(path for path in root.glob(pattern) if path.is_file())
        if found:
            break
    if not found:
        raise InstallError(f"No nvc++ in {root}; give --nvhpc the folder of the NVIDIA HPC SDK")
    if len(found) > 1:
        raise InstallError("Several nvc++ below " + str(root) + ": "
                           + ", ".join(str(path) for path in found)
                           + "; give --nvhpc the folder of one version (Linux_x86_64/<version>)")
    binary = found[0].parent
    version = binary.parent.parent                       # Linux_x86_64/<version>
    nvcc = next((path for path in (binary / "nvcc", *sorted(version.glob("cuda/*/bin/nvcc")),
                                   version / "cuda/bin/nvcc") if path.is_file()), None)
    if nvcc is None:
        raise InstallError(f"No nvcc beside {found[0]}: Umpire's memory pool needs CUDA of the SDK")
    return binary, binary.parent / "lib", nvcc


def detect_gpu(nvidia_smi: str | None = None) -> tuple[str | None, str | None, str]:
    """``(arch, memory, name)`` of the first GPU from ``nvidia-smi``, read only.

    *arch* is ``ccNN`` from the compute capability, *memory* ``unified`` where the
    addressing mode is HMM or ATS and ``managed`` otherwise; ``(None, None, reason)``
    where there is no ``nvidia-smi`` or it does not answer.
    """
    program = nvidia_smi or shutil.which("nvidia-smi")
    if not program:
        return None, None, "no nvidia-smi"
    try:
        listed = subprocess.run([program, "--query-gpu=name,compute_cap", "--format=csv,noheader"],
                                capture_output=True, text=True, timeout=30)
        details = subprocess.run([program, "-q"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        return None, None, f"nvidia-smi failed: {error}"
    first = next((line for line in listed.stdout.splitlines() if line.strip()), "")
    if listed.returncode or "," not in first:
        return None, None, (listed.stderr or listed.stdout).strip() or "nvidia-smi lists no GPU"
    name, capability = (part.strip() for part in first.rsplit(",", 1))
    if not re.fullmatch(r"\d+\.\d", capability):
        return None, None, f"unexpected compute capability {capability!r}"
    mode = re.search(r"Addressing Mode\s*:\s*(\S+)", details.stdout or "")
    memory = "unified" if mode and mode.group(1).upper() in ("HMM", "ATS") else "managed"
    return "cc" + capability.replace(".", ""), memory, name


def compiler_rule(text: str, arch: str, memory: str) -> str:
    """The branch's rule *text* with its one ``CC :=`` line compiling for *arch* and *memory*.

    ``-stdpar=gpu`` offloads the parallel algorithms, ``-gpu=<arch>,mem:<memory>`` names
    the GPU and how memory is shared, ``FOAM_OFFLOAD`` switches OpenFOAM's loops to the
    offloaded form and ``FOAM_USE_UMPIRE`` its allocations to the memory pool.
    """
    if not re.fullmatch(r"cc\d{2,3}", arch or ""):
        raise InstallError(f"--gpu-arch must look like cc86, not {arch!r}")
    if memory not in ("managed", "unified"):
        raise InstallError(f"--gpu-memory must be managed or unified, not {memory!r}")
    lines = text.splitlines(keepends=True)
    index = [i for i, line in enumerate(lines) if re.match(r"CC\s+:=", line)]
    if len(index) != 1:
        raise InstallError(f"Unexpected {RULE}: {len(index)} lines set CC")
    lines[index[0]] = (f"CC         := nvc++$(COMPILER_VERSION) -std=c++17 -stdpar=gpu "
                       f"-gpu={arch},mem:{memory} -DFOAM_OFFLOAD -DFOAM_USE_UMPIRE\n")
    return "".join(lines)


def toolchain(args, tools: tuple[Path, Path, Path]) -> Toolchain:
    return Toolchain(compiler="Nvidia-gpu", api=OPENFOAM_GPU_API, abi=OPENFOAM_GPU_ABI,
                     bin=str(tools[0]), lib=str(tools[1]),
                     exports=(("FOAM_MEMORY_POOL", MEMORY_POOL),),
                     title=f"OpenCFD %s for the GPU ({args.gpu_arch}, mem:{args.gpu_memory}); "
                           "sediment stack ready")


def fetch_openfoam(prefix: Path, arch: str, memory: str) -> Path:
    """The branch at its pinned commit in ``src/OpenFOAM-gpu``, with the compiler rule of
    this GPU and an ``etc/prefs.sh`` that selects the compiler; returns its bashrc.

    Resumes an interrupted fetch; refuses a checkout of another commit, with other
    changes, or whose rule says another GPU (a new prefix is the way to another GPU).
    """
    destination = prefix / "src/OpenFOAM-gpu"
    env = clean_environment()
    marker = destination / ".installer-git-target"
    if not destination.exists():
        destination.mkdir(parents=True)
        marker.write_text(OPENFOAM_GPU_SHA + "\n")
        run(["git", "init", str(destination)], env=env)
        run(["git", "-C", str(destination), "remote", "add", "origin", OPENFOAM_GPU_REPO], env=env)
    elif destination.is_symlink() or not marker.is_file() or marker.read_text().strip() != OPENFOAM_GPU_SHA:
        raise InstallError("Foreign OpenFOAM source tree; preserving it")
    head = subprocess.run(["git", "-C", str(destination), "rev-parse", "--verify", "HEAD"],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if head.returncode:
        if capture(["git", "-C", str(destination), "remote", "get-url", "origin"], env=env) != OPENFOAM_GPU_REPO:
            raise InstallError("OpenFOAM clone origin changed; preserving checkout")
        run(["git", "-C", str(destination), "fetch", "--depth=1", "origin", OPENFOAM_GPU_SHA],
            env=env, log=prefix / "logs/openfoam-gpu-fetch.log")
        run(["git", "-C", str(destination), "checkout", "--detach", OPENFOAM_GPU_SHA], env=env)
    if capture(["git", "-C", str(destination), "rev-parse", "HEAD"], env=env) != OPENFOAM_GPU_SHA:
        raise InstallError("Existing OpenFOAM checkout has a different revision; no reset will be performed")
    rule = compiler_rule(capture(["git", "-C", str(destination), "show", "HEAD:" + RULE], env=env) + "\n",
                         arch, memory)
    changed = [name for name in capture(["git", "-C", str(destination), "diff", "--name-only", "HEAD"],
                                        env=env).splitlines() if name]
    if [name for name in changed if name != RULE]:
        raise InstallError("Edited OpenFOAM sources: " + ", ".join(changed) + "; preserving them")
    target = destination / RULE
    if RULE in changed and target.read_text() != rule:
        raise InstallError(f"{target} was compiled for another GPU or edited; choose a new prefix")
    target.write_text(rule)
    write_generated(destination / "etc/prefs.sh",
                    "# Generated by openfoam-sediment-installer --gpu\n"
                    "export WM_COMPILER=Nvidia-gpu WM_MPLIB=SYSTEMOPENMPI\n")
    return destination / "etc/bashrc"


#: Umpire with CUDA, with the options of ThirdParty-v2606's makeUMPIRE, into the folder
#: OpenFOAM's wmake looks in (``etc/config.sh/umpire``). Arguments: nvcc, the
#: compute capability as a number (86).
UMPIRE = r'''set -e
nvcc=$1; capability=$2
. "$WM_PROJECT_DIR/etc/config.sh/umpire"
source_dir="$WM_THIRD_PARTY_DIR/sources/umpire/$umpire_version"
[[ -d "$source_dir" ]] || { echo "No Umpire sources: $source_dir" >&2; exit 1; }
if [[ -f "$UMPIRE_ARCH_PATH/include/umpire/Umpire.hpp" && -f "$UMPIRE_ARCH_PATH/lib/libumpire.a" \
      && -f "$UMPIRE_ARCH_PATH/.installer-cuda-$capability" ]]; then
    echo "Umpire with CUDA already built: $UMPIRE_ARCH_PATH"; exit 0
fi
build="$WM_THIRD_PARTY_DIR/build/$WM_ARCH$WM_COMPILER/$umpire_version"
rm -rf "$build" "$UMPIRE_ARCH_PATH"
mkdir -p "$build"
cmake -S "$source_dir" -B "$build" \
    -DCMAKE_INSTALL_PREFIX="$UMPIRE_ARCH_PATH" -DCMAKE_INSTALL_LIBDIR="$UMPIRE_ARCH_PATH/lib" \
    -DCMAKE_BUILD_TYPE=Release -DCAMP_ENABLE_TESTS=OFF -DENABLE_ASTYLE=OFF -DENABLE_DOCS=OFF \
    -DENABLE_DOXYGEN=OFF -DENABLE_EXAMPLES=OFF -DENABLE_FORTRAN=OFF -DENABLE_TESTS=OFF \
    -DCMAKE_C_COMPILER=nvc -DCMAKE_CXX_COMPILER=nvc++ \
    -DENABLE_CUDA=ON -DUMPIRE_ENABLE_CUDA=ON -DCMAKE_CUDA_COMPILER="$nvcc" \
    -DCMAKE_CUDA_ARCHITECTURES="$capability"
cmake --build "$build" -j "$WM_NCOMPPROCS"
cmake --install "$build"
touch "$UMPIRE_ARCH_PATH/.installer-cuda-$capability"
'''

#: libOpenFOAM must carry the memory pool, or ``FOAM_MEMORY_POOL`` is ignored
#: ("memory pool : not available" in the header of a run).
UMPIRE_LINKED = r'''nm -C "$FOAM_LIBBIN/libOpenFOAM.so" | grep -q "umpire::" \
    || { echo "libOpenFOAM.so has no Umpire: the memory pool is not available" >&2; exit 1; }'''


def build_core(bashrc: Path, prefix: Path, args, chain: Toolchain, nvcc: Path) -> None:
    source = bashrc.parent.parent
    capability = args.gpu_arch.removeprefix("cc")
    installer.foam_command(bashrc, prefix, ["/bin/bash", "-c", UMPIRE, "umpire", str(nvcc), capability],
                           args.jobs, log=prefix / "logs/umpire.log", toolchain=chain)
    marker = prefix / ".core-built"
    if not marker.exists() or args.rebuild_core:
        installer.foam_command(bashrc, prefix, ["./Allwmake", "-j", str(args.jobs)], args.jobs,
                               cwd=source, log=prefix / "logs/openfoam-Allwmake.log", toolchain=chain)
    for command in TOOLS:
        installer.foam_command(bashrc, prefix, [command, "-help"], args.jobs,
                               log=prefix / "logs/core-verification.log", toolchain=chain)
    installer.foam_command(bashrc, prefix, ["/bin/bash", "-c", UMPIRE_LINKED], args.jobs,
                           log=prefix / "logs/core-verification.log", toolchain=chain)
    marker.write_text("Required tools verified, not a full scientific validation.\n", encoding="utf-8")


def library_path(prefix: Path) -> Path:
    return prefix / "user/platforms" / OPENFOAM_GPU_ABI / "lib" / installer.BAW_LIBRARY


def _settle(args) -> None:
    """The defaults of ``--gpu``: its prefix, the GPU from nvidia-smi where not given."""
    if args.prefix == installer.parser().get_default("prefix"):
        args.prefix = PREFIX
    if args.gpu_arch is None or args.gpu_memory is None:
        arch, memory, reason = detect_gpu()
        if args.gpu_arch is None:
            if arch is None:
                raise InstallError(f"Cannot read the GPU ({reason}); give --gpu-arch, e.g. cc86")
            args.gpu_arch = arch
        args.gpu_memory = args.gpu_memory or memory or "managed"
    compiler_rule("CC := x\n", args.gpu_arch, args.gpu_memory)      # validates both


def plan(args) -> None:
    print("No actions executed. Plan (GPU):")
    prefix = PREFIX if args.prefix == installer.parser().get_default("prefix") else args.prefix
    print(f"  User-owned prefix: {prefix}")
    print(f"  OpenFOAM GPU branch {OPENFOAM_GPU_SHA[:10]} (feature-gpu-interFoam, API {OPENFOAM_GPU_API}) "
          f"+ ThirdParty-v2606, compiled with nvc++ of {args.nvhpc or '(--nvhpc required)'}")
    print(f"  GPU: {args.gpu_arch or 'from nvidia-smi'}, memory {args.gpu_memory or 'from nvidia-smi'}; "
          "nothing of NVIDIA is installed")
    print(f"  Umpire memory pool with CUDA; default FOAM_MEMORY_POOL '{MEMORY_POOL}'")
    print("  Olsen's solvers and the BAW library compiled for the GPU build")
    print(f"  Compile jobs: {args.jobs}; sudo apt packages: {args.install_system_packages}")
    print("  No ParaView/VisIt: the stack for the processor cores provides them")


def write_receipt(prefix: Path, args, chain: Toolchain, library: Path, nvcc: Path) -> None:
    receipt = {
        "generated_by": "openfoam-sediment-installer", "installer_identity": installer.identity(args),
        "openfoam": {"repository": OPENFOAM_GPU_REPO, "commit": OPENFOAM_GPU_SHA,
                     "api": OPENFOAM_GPU_API, "abi": OPENFOAM_GPU_ABI},
        "third_party": THIRD_PARTY,
        "gpu": {"arch": args.gpu_arch, "memory": args.gpu_memory, "memory_pool": MEMORY_POOL},
        "nvhpc": {"bin": chain.bin, "lib": chain.lib, "nvcc": str(nvcc),
                  "version": capture([str(Path(chain.bin) / "nvc++"), "--version"],
                                     env=clean_environment()).strip().splitlines()[:2]},
        "olsen_sources": json.loads((installer.REPO / "sediment_installer/olsen_sources.json").read_text()),
        "baw_commit": installer.BAW_SHA, "baw_library_sha256": sha256(library),
        "validation": "compiled only; not yet run on a GPU by aXqua",
    }
    target = prefix / "receipt.json"
    if target.exists() and json.loads(target.read_text()).get("generated_by") != receipt["generated_by"]:
        raise InstallError("Foreign receipt.json will not be replaced")
    target.write_text(json.dumps(receipt, indent=2) + "\n")


def install(args) -> None:
    if sys.platform != "linux":
        raise InstallError("The GPU build runs on Linux (inside WSL on Windows)")
    if os.geteuid() == 0:
        raise InstallError("Run as a normal user; --install-system-packages uses sudo only for apt")
    if platform.machine().lower() not in ("x86_64", "amd64"):
        raise InstallError("The GPU recipe supports x86_64 only")
    if args.jobs < 1:
        raise InstallError("--jobs must be positive")
    if args.reuse_openfoam:
        raise InstallError("--gpu compiles OpenFOAM's GPU branch; --reuse-openfoam does not apply")
    if args.nvhpc is None:
        raise InstallError("--gpu needs --nvhpc: the folder of the NVIDIA HPC SDK (installed by the user, "
                           "not by this installer)")
    tools = nvhpc_tools(args.nvhpc)
    args.nvhpc = tools[0]
    _settle(args)
    if args.source_cache is not None:
        args.source_cache = args.source_cache.expanduser().absolute()
        if not args.source_cache.is_dir():
            raise InstallError(f"Archive cache directory not found: {args.source_cache}")
    os_release = installer.read_os_release()
    if os_release.get("ID") not in ("debian", "ubuntu", "linuxmint") and not {"debian", "ubuntu"}.intersection(os_release.get("ID_LIKE", "").split()):
        raise InstallError("Requires Debian or a Debian/Ubuntu derivative with apt-get")
    prefix = args.prefix.expanduser().absolute()
    if "microsoft" in platform.release().lower() and str(prefix).startswith("/mnt/"):
        raise InstallError("Build inside the WSL Linux filesystem, not /mnt/c (use default prefix)")
    claim_prefix(prefix, installer.identity(args))
    if shutil.disk_usage(prefix).free < 25 * 1024 ** 3:
        raise InstallError("The GPU build needs at least 25 GiB free")
    if args.install_system_packages:
        run(["sudo", "apt-get", "update"], env=clean_environment())
        run(["sudo", "apt-get", "install", "-y", "--no-install-recommends", *installer.BUILD_PACKAGES],
            env=clean_environment())
    for tool in ("git", "gcc", "g++", "make", "flex", "bison", "cmake", "mpirun", "nm"):
        if shutil.which(tool, path=clean_environment()["PATH"]) is None:
            raise InstallError(f"Missing {tool}; rerun with --install-system-packages")
    chain = toolchain(args, tools)
    installer.acquire_core(prefix, args.source_cache, artifacts=THIRD_PARTY)
    bashrc = fetch_openfoam(prefix, args.gpu_arch, args.gpu_memory)
    report = installer.foam_command(bashrc, prefix, ["/bin/bash", "-c", r'''
printf 'root=%s\nabi=%s\n' "$WM_PROJECT_DIR" "$WM_OPTIONS"
foamEtcFile -show-api
nvc++ --version | head -2
'''], args.jobs, capture_output=True, log=prefix / "logs/environment-probe.log", toolchain=chain)
    target = prefix / "build-environment.txt"
    if target.exists() and target.read_text() != report + "\n":
        raise InstallError("Toolchain/OpenFOAM changed: choose a new prefix to avoid mixing object ABIs")
    target.write_text(report + "\n", encoding="utf-8")
    print(report)
    build_core(bashrc, prefix, args, chain, tools[2])
    sources = installer.acquire_olsen(prefix)
    installer.build_olsen(sources, bashrc, prefix, args, toolchain=chain)
    baw = installer.fetch_baw(prefix)
    installer.foam_command(bashrc, prefix, ["/bin/bash", "-c", ". ./AllWmake"], args.jobs,
                           cwd=baw / "boundaryConditions", log=prefix / "logs/baw-wmake.log", toolchain=chain)
    library = library_path(prefix)
    if not library.is_file():
        raise InstallError("BAW library missing after build")
    ldd = installer.foam_command(bashrc, prefix, ["ldd", str(library)], args.jobs, capture_output=True,
                                 toolchain=chain)
    (prefix / "logs/baw-ldd.txt").write_text(ldd + "\n")
    if "not found" in ldd:
        raise InstallError("BAW library has missing shared-library dependencies")
    installer.write_launchers(prefix, bashrc, None, args.jobs, toolchain=chain)
    args.examples = False
    installer.prepare_cases(prefix, baw, args)
    if args.smoke_test:
        installer.smoke_baw(prefix, bashrc, args, toolchain=chain)
    write_receipt(prefix, args, chain, library, tools[2])
    print(f"\nGPU build complete: {prefix}/shell-rc.sh (enter it as openfoam_gpu in aXqua's profile)")
    print(f"Interactive shell: source {prefix}/activate.sh")
    print("Not yet validated on a GPU by aXqua; the first run of a case is the test.")
    print("No login files, NVIDIA software, existing OpenFOAM installations or user cases were changed.")
