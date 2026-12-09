"""Libraries that VisIt's build needs and a newer release of its system no longer has.

VisIt 3.5.0 is published as one build per base system (``debian12``, ``ubuntu22``,
``ubuntu24``), which brings most of its libraries along and takes a few from the system.
On a release newer than the base, one of those may be gone: Ubuntu 26.04 replaced
``libxml2.so.2`` by ``libxml2.so.16``, and VisIt's own MPI library (``libmpi.so.12``),
which ``mdserver`` and ``engine_ser`` load at their start, needs the first. Without it
neither program starts, VisIt cannot open any file, and ``visit -cli -nowin`` waits
forever instead of failing (measured on 2026-12-09 with the build for Ubuntu 24.04 on a
Linux Mint 22 laptop, the system's copy hidden in a private mount namespace; with the
library of Ubuntu 24.04 in VisIt's folder the same run rendered its picture). The ICU 74
that this ``libxml2.so.2`` needs is part of VisIt's build already.

Debian testing went the same way (``libxml2-16``, 2.15, since 2026), so the build for
Debian 12, which a newer Debian runs, gets the library of Debian 12; that build brings the
ICU 72 it needs along.

The repair puts the library of the base system into VisIt's own ``lib`` folder, which
VisIt's launcher puts first on the library path: the operating system is not touched and
no administrator is needed. The package is the latest security build of the base when it
was pinned (the review of 2026-12-09: the build of the release pocket lacked two years of
fixes, and VisIt parses XML input with it), taken from an address that keeps every build
(Launchpad's librarian, snapshot.debian.org) instead of a mirror that drops a build once
it is superseded; the mirror of the distribution is asked first while it still has the
build, because Launchpad's librarian answered with a 502 and a read timeout on the day
the pins were set. Its SHA-256 equals the one in the signed package index of its release,
and is checked before ``dpkg-deb -x`` unpacks it (``dpkg-deb`` needs no rights and is on
every Debian, Ubuntu and Linux Mint system). Move the pins when the base publishes a fix.

Standard library only, like the rest of :mod:`axqua.install`. Run as
``python -m axqua.install.visit_compat <installation folder> <base>``.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

__all__ = ["LIBRARIES", "PROGRAMS", "lacking", "library_folders", "main", "repair",
           "system_libraries", "unresolved"]

#: Per VisIt build, the libraries of the system that a newer release may lack, each with
#: the package of the base system that has it: (addresses in the order they are tried,
#: SHA-256, the file in it).
LIBRARIES: dict[str, dict[str, tuple[tuple[str, ...], str, str]]] = {
    "debian12": {
        "libxml2.so.2": (     # bookworm, 2.9.14+dfsg-1.3~deb12u6 (2026-06-09)
            ("https://deb.debian.org/debian/pool/main/libx/libxml2/"
             "libxml2_2.9.14+dfsg-1.3~deb12u6_amd64.deb",
             "https://snapshot.debian.org/archive/debian/20260609T203938Z/pool/main/libx/"
             "libxml2/libxml2_2.9.14%2Bdfsg-1.3~deb12u6_amd64.deb"),
            "4460e39dda10a815881374217cde08474747cfa018358cd8612c14b390eff53b",
            "usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14"),
    },
    "ubuntu24": {
        "libxml2.so.2": (     # noble-security, 2.9.14+dfsg-1.3ubuntu3.10 (2026-10-06)
            ("https://archive.ubuntu.com/ubuntu/pool/main/libx/libxml2/"
             "libxml2_2.9.14+dfsg-1.3ubuntu3.10_amd64.deb",
             "https://launchpadlibrarian.net/879954005/"
             "libxml2_2.9.14+dfsg-1.3ubuntu3.10_amd64.deb"),
            "c5a065f85c1e6f605741e365e40cad71c3ceb0e85e2791400bd35b8896e12ad1",
            "usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14"),
    },
}

#: The programs of VisIt that read and render every file: an aXqua figure needs both.
PROGRAMS = ("mdserver", "engine_ser")

_NOT_FOUND = re.compile(r"^\s*(\S+)\s+=>\s+not found", re.MULTILINE)


def system_libraries() -> set[str]:
    """The libraries the dynamic loader of this system knows (``ldconfig -p``).

    ``ldconfig`` is called with its folder: ``/sbin`` is not on the search path of an
    ordinary user on Debian. An empty set means that the question could not be asked.
    """
    for tool in ("/sbin/ldconfig", "/usr/sbin/ldconfig", "ldconfig"):
        try:
            done = subprocess.run([tool, "-p"], capture_output=True, text=True,
                                  timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            return {line.split()[0] for line in done.stdout.splitlines()[1:]
                    if line.strip()}
    return set()


def lacking(base: str, known: set[str] | None = None) -> list[str]:
    """The libraries VisIt's build for *base* takes from the system and this one lacks.

    Nothing when the system cannot be asked: the step after the installation asks the
    dynamic loader itself.
    """
    wanted = LIBRARIES.get(base, {})
    if not wanted:
        return []
    known = system_libraries() if known is None else known
    if not known:
        return []
    return [name for name in wanted if name not in known]


def library_folders(prefix: Path | str) -> list[Path]:
    """The ``lib`` folders of the VisIt installations below *prefix* (``apps/visit-*``)."""
    return sorted(path for path in Path(prefix).glob("apps/visit-*/*/linux-x86_64/lib")
                  if path.is_dir())


def unresolved(lib: Path) -> list[str]:
    """What the dynamic loader cannot find for :data:`PROGRAMS`, with *lib* first on the
    library path as VisIt's launcher puts it."""
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = os.pathsep.join(
        [str(lib)] + ([env["LD_LIBRARY_PATH"]] if env.get("LD_LIBRARY_PATH") else []))
    found: list[str] = []
    for program in PROGRAMS:
        path = lib.parent / "bin" / program
        if not path.is_file():
            continue
        try:
            done = subprocess.run(["ldd", str(path)], capture_output=True, text=True,
                                  env=env, timeout=120, check=False)
        except (OSError, subprocess.SubprocessError):
            continue
        for name in _NOT_FOUND.findall(done.stdout):
            if name not in found:
                found.append(name)
    return found


def _fetch(addresses: tuple[str, ...], sha256: str, member: str, target: Path) -> None:
    """Download a package from the first address that serves it, check it, and copy one
    of its files to *target*."""
    errors: list[str] = []
    for address in addresses:
        try:
            _fetch_from(address, sha256, member, target)
            return
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            errors.append(f"{address}: {error}")
    raise RuntimeError("the package could not be downloaded (" + "; ".join(errors) + ")")


def _fetch_from(address: str, sha256: str, member: str, target: Path) -> None:
    """Download a package from *address*, check it, and copy one of its files to *target*."""
    with tempfile.TemporaryDirectory(prefix="axqua-visit-") as tmp:
        package = Path(tmp) / "package.deb"
        with urllib.request.urlopen(address, timeout=120) as response, \
                package.open("wb") as out:
            shutil.copyfileobj(response, out)
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        if digest != sha256:
            raise RuntimeError(f"{address} does not have the expected content "
                               f"(SHA-256 {digest}, expected {sha256})")
        unpacked = Path(tmp) / "unpacked"
        subprocess.run(["dpkg-deb", "-x", str(package), str(unpacked)],
                       capture_output=True, check=True, timeout=300)
        source = unpacked / member
        if not source.is_file():
            raise RuntimeError(f"{address} does not contain {member}")
        partial = target.with_name(target.name + ".part")
        shutil.copy2(source, partial)
        os.replace(partial, target)


def repair(prefix: Path | str, base: str, *, log=print) -> list[str]:
    """Add what VisIt below *prefix* lacks; return what is still missing afterwards."""
    folders = library_folders(prefix)
    if not folders:
        log(f"No VisIt installation was found below {prefix}.")
        return ["VisIt"]
    still: list[str] = []
    for lib in folders:
        missing = unresolved(lib)
        if not missing:
            log(f"VisIt in {lib.parent.parent.parent} finds every library it needs.")
            continue
        for name in missing:
            source = LIBRARIES.get(base, {}).get(name)
            if source is None:
                continue
            log(f"Adding {name} of {base} to {lib} ...")
            _fetch(*source, lib / name)
        for name in unresolved(lib):
            log(f"VisIt in {lib.parent.parent.parent} still lacks {name}.")
            if name not in still:
                still.append(name)
        if not still:
            log(f"VisIt in {lib.parent.parent.parent} now finds every library it needs.")
    return still


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("usage: python -m axqua.install.visit_compat <installation folder> <base>",
              file=sys.stderr)
        return 2
    try:
        still = repair(Path(args[0]).expanduser(), args[1])
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"The libraries of VisIt could not be added: {error}", file=sys.stderr)
        return 1
    return 1 if still else 0


if __name__ == "__main__":
    raise SystemExit(main())
