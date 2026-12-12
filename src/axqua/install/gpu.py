"""The graphics card of this computer, and the compiler that TELEMAC's GPU kernels need.

The user's order of 2026-12-11: the TELEMAC installation builds aXqua's finite volumes for
the GPU whenever a compiler for the graphics card is there; when it is missing, a wizard
walks the user through installing one, the NVIDIA HPC SDK for an NVIDIA card and AMD's
amdflang for an AMD card. Both go into a folder of the user's own: nothing here installs
anything for all users, and nothing touches the driver of the card, which is an
administrator's matter (the open ``nouveau`` driver of an NVIDIA card cannot compute).

:func:`detect` reads the card from ``/sys`` (PCI display devices, their kernel driver, the
KFD topology of AMD) and from ``nvidia-smi``; inside WSL 2, which shows no PCI devices,
``/dev/dxg`` and the ``nvidia-smi`` of Windows tell an NVIDIA card. ``python -m
axqua.install.gpu install ...`` is the step of an installation plan that downloads,
checks and unpacks a compiler (:func:`install`).

The downloads are pinned to the versions the GPU kernels were built and run with on
2026-12-10 (the NVIDIA HPC SDK 25.11, AMD's drop 23.2.1), with the MD5 sums their
publishers list. Standard library only, like the rest of :mod:`axqua.install`.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

__all__ = ["AMD", "AMD_DROP", "Card", "NVHPC_LICENSE", "NVHPC_VERSION", "NVIDIA", "Download",
           "amd_family", "compiler_download", "default_folder", "detect", "find_compiler",
           "install"]

NVIDIA = "nvidia"
AMD = "amd"
#: PCI vendor ids of the cards aXqua tells apart.
VENDORS = {"0x10de": NVIDIA, "0x1002": AMD, "0x8086": "intel"}
#: PCI classes of display devices: VGA, 3D controller, other display controller.
DISPLAY_CLASSES = ("0x0300", "0x0302", "0x0380")
#: The order in which several cards count: an NVIDIA card first, the graphics unit of the
#: processor last.
_RANK = {NVIDIA: 0, AMD: 1, "intel": 2, "other": 3}

#: The NVIDIA HPC SDK the kernels were built with (nvfortran ``-mp=gpu``).
NVHPC_VERSION = "25.11"
NVHPC_LICENSE = "https://docs.nvidia.com/hpc-sdk/eula/index.html"
_NVHPC_URL = ("https://developer.download.nvidia.com/hpc-sdk/25.11/"
              "nvhpc_2025_2511_Linux_x86_64_{cuda}.tar.gz")
#: ``CUDA it brings -> (url, md5, bytes)``; the md5 sums of NVIDIA's ``md5sum.txt``.
NVHPC_DOWNLOADS = {
    "cuda_13.0": (_NVHPC_URL.format(cuda="cuda_13.0"), "2601954ba94355aea67d32043aaa3263",
                  6_173_837_709),
    "cuda_multi": (_NVHPC_URL.format(cuda="cuda_multi"), "eac1746f76b86a4bf1e574997c4d002b",
                   14_642_007_741),
}
#: The oldest NVIDIA drivers that run CUDA 13 and CUDA 12: a driver from 580 on takes the
#: smaller download with CUDA 13 only, one from 525 on the one that also has CUDA 12.
CUDA13_DRIVER = 580
CUDA12_DRIVER = 525

#: AMD's drop of amdflang the kernels were compiled with (``--offload-arch``): one archive
#: per family of graphics processors. AMD calls these drops pre-production software.
AMD_DROP = "23.2.1"
AMD_NOTICE = "https://repo.radeon.com/rocm/misc/flang/README.txt"
_AMD_URL = ("https://repo.radeon.com/rocm/misc/flang/"
            "therock-afar-23.2.1-{family}-7.13.0-7357b5084b.tar.bz2")
#: ``family -> md5`` (``therock-afar-23.2.1-gfxX-7.13.0-7357b5084b.txt``).
AMD_MD5 = {
    "gfx103X": "72630c8dfd434a31d86b84f0c38a7c94",
    "gfx110X": "8ceeae589466b59daf52b863e41e13e8",
    "gfx1150": "2b2e1d50c406285b27bb8ca98a92b1b7",
    "gfx1151": "687017c282583aec17eff127cf28a63f",
    "gfx120X": "fbc8c37da38e27b34cfb2d87ac2a80f7",
    "gfx90a": "32c9a853ebd9b5b43342024784e7242c",
    "gfx94X": "64614af26c4a3c10d15b9383537576c0",
    "gfx950": "9b73768461f148a5d2f787ee9cf54095",
}
#: The size of the archive of gfx110X; the others are of the same order.
AMD_BYTES = 2_356_613_834
#: ``pattern of the architecture -> family of the drop``.
AMD_FAMILIES = ((r"gfx103[0-6]", "gfx103X"), (r"gfx110[0-3]", "gfx110X"),
                (r"gfx1150", "gfx1150"), (r"gfx1151", "gfx1151"),
                (r"gfx120[01]", "gfx120X"), (r"gfx90a", "gfx90a"),
                (r"gfx94[0-2]", "gfx94X"), (r"gfx950", "gfx950"))

#: Where a compiler is looked for when no folder is named, and installed by default.
NVHPC_ROOTS = ("~/opt/nvidia/hpc_sdk", "~/nvidia/hpc_sdk", "/opt/nvidia/hpc_sdk")
AMD_ROOTS = ("~/opt/amd", "/opt/rocm")
#: Where below a named folder the compilers sit, relative to it.
_NVFORTRAN = ("compilers/bin/nvfortran", "*/compilers/bin/nvfortran",
              "Linux_x86_64/*/compilers/bin/nvfortran",
              "hpc_sdk/Linux_x86_64/*/compilers/bin/nvfortran",
              "*/hpc_sdk/Linux_x86_64/*/compilers/bin/nvfortran")
_AMDFLANG = ("bin/amdflang", "*/bin/amdflang", "llvm/bin/amdflang", "*/llvm/bin/amdflang")


@dataclass
class Card:
    """The graphics card that counts for a build for the GPU (:func:`detect`)."""
    vendor: str = "none"          # nvidia, amd, intel, other, none
    name: str = ""
    driver: str = ""              # the kernel driver bound to it (nvidia, nouveau, amdgpu, ...)
    usable: bool = False          # its driver can compute
    arch: str = ""                # cc86 (NVIDIA), gfx1100 (AMD)
    driver_version: str = ""      # NVIDIA: 580.95.05
    why: str = ""                 # what keeps it from computing, for the user

    def as_dict(self) -> dict:
        return asdict(self)

    def describe(self) -> str:
        if self.vendor == "none":
            return "no graphics card found"
        what = self.name or f"{self.vendor} graphics card"
        return what + (f" ({self.arch})" if self.arch else "")


@dataclass
class Download:
    """What installing the compiler for *vendor* downloads."""
    vendor: str
    url: str
    md5: str
    size: int
    what: str

    @property
    def gigabytes(self) -> float:
        return self.size / 1e9


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii", errors="replace").strip()
    except OSError:
        return ""


def _smi(sys_root: Path) -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    wsl = Path("/usr/lib/wsl/lib/nvidia-smi")
    return str(wsl) if sys_root == Path("/sys") and wsl.is_file() else None


def _amd_arch(sys_root: Path) -> str:
    """``gfx1100`` from the KFD topology (``gfx_target_version 110000``)."""
    for props in sorted((sys_root / "class" / "kfd" / "kfd" / "topology" / "nodes").glob(
            "*/properties")):
        for line in _read(props).splitlines():
            key, _, value = line.partition(" ")
            if key == "gfx_target_version" and value.strip().isdigit() and int(value) > 0:
                v = int(value)
                return f"gfx{v // 10000}{v // 100 % 100}{v % 100:x}"
    return ""


def detect(*, sys_root: Path | str = "/sys", smi: str | None = None, dev: Path | str = "/dev",
           timeout: float = 20.0) -> Card:
    """The graphics card of this computer that a build for the GPU would be for."""
    sys_root, dev = Path(sys_root), Path(dev)
    found: list[tuple[str, str]] = []
    for device in sorted((sys_root / "bus" / "pci" / "devices").glob("*")):
        if not _read(device / "class").startswith(DISPLAY_CLASSES):
            continue
        vendor = VENDORS.get(_read(device / "vendor"), "other")
        link = device / "driver"
        found.append((vendor, os.path.basename(os.readlink(link)) if link.is_symlink() else ""))
    smi = smi or _smi(sys_root)
    if not found and (dev / "dxg").exists():
        # WSL 2: the cards of Windows, no PCI devices; only an NVIDIA card can be told
        found.append((NVIDIA if smi else "other", "wsl"))
    if not found:
        return Card(why="no graphics card found")
    vendor, driver = min(found, key=lambda item: _RANK[item[0]])
    card = Card(vendor=vendor, driver=driver)
    if vendor == NVIDIA:
        card.name = "NVIDIA graphics card"
        if driver == "nouveau":
            card.why = ("the NVIDIA graphics card runs the open nouveau driver, which cannot "
                        "compute; NVIDIA's own driver is installed by an administrator")
            return card
        if not smi:
            card.why = ("nvidia-smi, which comes with NVIDIA's driver, is missing; the driver "
                        "is installed by an administrator")
            return card
        try:
            done = subprocess.run([smi, "--query-gpu=name,compute_cap,driver_version",
                                   "--format=csv,noheader"], capture_output=True, text=True,
                                  timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            card.why = f"nvidia-smi did not answer ({exc})"
            return card
        first = done.stdout.strip().splitlines()[0] if done.stdout.strip() else ""
        parts = [part.strip() for part in first.split(",")]
        if done.returncode != 0 or len(parts) < 3:
            said = (done.stderr or done.stdout).strip().splitlines()
            card.why = "NVIDIA's driver does not work" + (f": {said[0]}" if said else "")
            return card
        card.name, card.driver_version = parts[0], parts[2]
        card.arch = "cc" + parts[1].replace(".", "")
        card.usable = True
    elif vendor == AMD:
        card.name = "AMD graphics card"
        card.arch = _amd_arch(sys_root)
        if driver and driver != "amdgpu":
            card.why = f"the AMD graphics card runs the {driver} driver, which cannot compute"
        elif not (dev / "kfd").exists():
            card.why = ("the AMD graphics card cannot compute: /dev/kfd, the compute part of "
                        "the amdgpu driver, is missing")
        elif not card.arch:
            card.why = "the architecture of the AMD graphics card cannot be read"
        else:
            card.usable = True
    else:
        card.name = {"intel": "Intel graphics unit"}.get(vendor, "graphics card")
        card.why = ("TELEMAC's GPU kernels are built for NVIDIA and AMD graphics cards; "
                    f"this computer has {'an Intel graphics unit' if vendor == 'intel' else 'another one'}")
    return card


def amd_family(arch: str) -> str | None:
    """The family of AMD's drop for *arch* (``gfx1100`` -> ``gfx110X``), None if none."""
    for pattern, family in AMD_FAMILIES:
        if re.fullmatch(pattern, arch or ""):
            return family
    return None


def compiler_download(card: Card) -> tuple[Download | None, str]:
    """What to download for *card*, or ``(None, why not)``."""
    if card.vendor == NVIDIA:
        try:
            major = int(card.driver_version.split(".")[0])
        except ValueError:
            major = 0
        if major >= CUDA13_DRIVER:
            key = "cuda_13.0"
        elif major >= CUDA12_DRIVER:
            key = "cuda_multi"
        else:
            return None, (f"NVIDIA's driver {card.driver_version or '(unknown version)'} is "
                          f"older than {CUDA12_DRIVER}, the oldest that runs the CUDA of the "
                          f"NVIDIA HPC SDK {NVHPC_VERSION}; an administrator updates it")
        url, md5, size = NVHPC_DOWNLOADS[key]
        return Download(NVIDIA, url, md5, size,
                        f"the NVIDIA HPC SDK {NVHPC_VERSION} ({key.replace('_', ' ')})"), ""
    if card.vendor == AMD:
        family = amd_family(card.arch)
        if family is None:
            return None, (f"AMD's drop {AMD_DROP} of amdflang has no build for {card.arch or 'this card'}; "
                          "it covers " + ", ".join(f for _, f in AMD_FAMILIES))
        return Download(AMD, _AMD_URL.format(family=family), AMD_MD5[family], AMD_BYTES,
                        f"AMD's amdflang, drop {AMD_DROP} for {family}"), ""
    return None, card.why or "no NVIDIA or AMD graphics card"


def default_folder(vendor: str) -> Path:
    """Where the compiler for *vendor* goes when the user names no folder: their own."""
    return Path(NVHPC_ROOTS[0] if vendor == NVIDIA else AMD_ROOTS[0]).expanduser()


def _version_key(path: Path) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", str(path))]


def _amd_root(folder: Path) -> Path:
    if folder.name == "llvm":
        folder = folder.parent
    return folder.parent if folder.name == "lib" else folder


def find_compiler(vendor: str, folder: Path | str | None = None) -> Path | None:
    """The folder of the compiler for *vendor*: for NVIDIA the version folder of the SDK
    (``.../Linux_x86_64/25.11``, holding ``compilers/bin/nvfortran``), for AMD the folder
    holding ``bin/amdflang``. Only *folder* is searched when it is named."""
    if folder:
        roots = [Path(folder).expanduser()]
    elif vendor == NVIDIA:
        roots = ([Path(os.environ["NVHPC_ROOT"])] if os.environ.get("NVHPC_ROOT") else []) + \
                [Path(r).expanduser() for r in NVHPC_ROOTS]
    else:
        roots = [Path(r).expanduser() for r in AMD_ROOTS]
    patterns, up = (_NVFORTRAN, 3) if vendor == NVIDIA else (_AMDFLANG, 2)
    for root in roots:
        # the real folders: the SDK links its year (2025) to its version (25.11)
        found = {hit.parents[up - 1].resolve() for pattern in patterns
                 for hit in root.glob(pattern) if hit.is_file()}
        if vendor == AMD:       # ROCm's llvm/bin and the drop's lib/llvm/bin are inner copies
            found = {_amd_root(f) for f in found}
        if found:
            return max(found, key=_version_key)
    return None


# ---- the step of an installation plan ------------------------------------------------
def _say(text: str) -> None:
    print(text, flush=True)


def _download(url: str, target: Path, md5: str, size: int) -> None:
    """Download *url* to *target* (kept when it is complete and checks out)."""
    if target.is_file() and target.stat().st_size == size and _md5(target) == md5:
        _say(f"{target.name} is downloaded already.")
        return
    partial = target.with_name(target.name + ".part")
    _say(f"Downloading {url} ({size / 1e9:.1f} GB) ...")
    request = urllib.request.Request(url, headers={"User-Agent": "aXqua installer"})
    done, shown, start = 0, -1, time.monotonic()
    with urllib.request.urlopen(request, timeout=60) as answer, open(partial, "wb") as out:
        while True:
            block = answer.read(1 << 22)
            if not block:
                break
            out.write(block)
            done += len(block)
            percent = int(100 * done / size) if size else 0
            if percent // 5 != shown:
                shown = percent // 5
                rate = done / max(time.monotonic() - start, 1e-3) / 1e6
                _say(f"  {percent:3d} %  {done / 1e9:.2f} of {size / 1e9:.2f} GB, {rate:.0f} MB/s")
    if size and done != size:
        raise RuntimeError(f"the download stopped after {done} of {size} bytes")
    _say("Checking the download (MD5) ...")
    if _md5(partial) != md5:
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"the download of {url} does not match its published MD5 sum")
    partial.replace(target)


def _md5(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False) if sys.version_info >= (3, 9) else hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 24), b""):
            digest.update(block)
    return digest.hexdigest()


def _unpack(archive: Path, into: Path) -> None:
    into.mkdir(parents=True, exist_ok=True)
    _say(f"Unpacking {archive.name} into {into} ...")
    tar = shutil.which("tar")
    if tar:
        subprocess.run([tar, "-xf", str(archive), "-C", str(into)], check=True)
        return
    with tarfile.open(archive) as bundle:
        if sys.version_info >= (3, 12):
            bundle.extractall(into, filter="data")
        else:                                           # pragma: no cover - older Python
            bundle.extractall(into)


def install(vendor: str, folder: Path, url: str, md5: str, size: int) -> Path:
    """Download, check and unpack the compiler for *vendor* into *folder*; its folder.

    NVIDIA's archive brings its own installer, which is run without questions
    (``NVHPC_SILENT``) into *folder*, for this user (``single``). AMD's archive is the
    compiler itself. The archive is removed afterwards: 6 to 15 GB.
    """
    folder = Path(folder).expanduser().resolve()
    downloads = folder.parent / ".axqua-downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    archive = downloads / url.rsplit("/", 1)[-1]
    _download(url, archive, md5, size)
    if vendor == NVIDIA:
        staging = downloads / "nvhpc-installer"
        shutil.rmtree(staging, ignore_errors=True)
        _unpack(archive, staging)
        installers = sorted(staging.glob("*/install")) or sorted(staging.glob("install"))
        if not installers:
            raise RuntimeError(f"NVIDIA's archive {archive.name} has no install script")
        _say(f"Running NVIDIA's installer into {folder} (for this user, without questions) ...")
        env = dict(os.environ, NVHPC_SILENT="true", NVHPC_INSTALL_DIR=str(folder),
                   NVHPC_INSTALL_TYPE="single")
        subprocess.run([str(installers[0])], cwd=installers[0].parent, env=env, check=True)
        shutil.rmtree(staging, ignore_errors=True)
    else:
        _unpack(archive, folder)
    archive.unlink(missing_ok=True)
    found = find_compiler(vendor, folder)
    if found is None:
        raise RuntimeError(f"after the installation, no compiler is found in {folder}")
    _say(f"The compiler is installed: {found}")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m axqua.install.gpu")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("detect", help="the graphics card and the compiler found for it")
    step = sub.add_parser("install", help="download and install a compiler")
    step.add_argument("vendor", choices=(NVIDIA, AMD))
    step.add_argument("--folder", type=Path, required=True)
    step.add_argument("--url", required=True)
    step.add_argument("--md5", required=True)
    step.add_argument("--size", type=int, required=True)
    args = parser.parse_args(argv)
    if args.action == "detect":
        card = detect()
        _say(card.describe() + ("" if card.usable else f": {card.why}"))
        compiler = find_compiler(card.vendor) if card.vendor in (NVIDIA, AMD) else None
        _say(f"compiler: {compiler or 'none found'}")
        return 0
    try:
        install(args.vendor, args.folder, args.url, args.md5, args.size)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":                              # pragma: no cover
    sys.exit(main())
