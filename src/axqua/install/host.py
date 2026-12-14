"""What kind of computer this is, as far as an installation is concerned.

The installer scripts exist per operating system release, so the first thing an
installation needs to know is which release it runs on. The answer is the *base* of the
system, the release whose packages it uses: ``debian12``, ``debian13``, ``ubuntu22`` or
``ubuntu24``.
Linux Mint reports its Ubuntu base in ``UBUNTU_CODENAME`` and is mapped through it. A
derivative that is not recognized has no base, and a user who knows the base of their
system can name it (``--base``).

A release **newer** than the newest base of its family gets that base, marked as newer
(:attr:`Host.newer`): Debian 14 and Debian testing run the installer of Debian 13,
Ubuntu 26.04 and Linux Mint 23 the one of Ubuntu 24.04 (the user's order of
2026-12-09, after the installation on an Ubuntu 26.04 workstation stopped with "there
is no installer for this system"). The installer scripts check no release themselves,
so the base decides alone; a plan says that the release is newer than the installers
were tested on. A release older than the oldest base still has none.

**Debian 13 is a base of its own** (the user's order of 2026-12-14, "make sure all
installer scripts natively work with Debian 13 and later"): the Debian installer script
serves Debian 12 and 13, and TELEMAC v9.1.2 with aXqua's patch was installed with it on
Debian 13.8 and ran TELEMAC's gouttedo on two processes equal to its reference. VisIt
publishes no build for Debian 13, so that base gets the build of Debian 12
(:data:`VISIT_BUILDS`).

``ID_LIKE`` is deliberately not enough to assign a base: Ubuntu itself says it is like
Debian, and its packages are not Debian's. The rule and the three bases are the ones of
the installer scripts, so that aXqua never offers an installation the scripts refuse.

The Windows Subsystem for Linux is Linux here: the simulation programs are built and run
inside the distribution. It is reported separately because an installation must stay in
the Linux file system; a folder below ``/mnt/c`` is slow by an order of magnitude and the
OpenFOAM installer refuses it.

Standard library only.
"""

from __future__ import annotations

import os
import platform as _platform
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping

__all__ = ["BASES", "VISIT_BUILDS", "Host", "base_of", "detect", "parse_os_release",
           "release_of", "visit_build"]

#: The releases the installer scripts support, with the name a person reads.
BASES = {
    "debian12": "Debian 12",
    "debian13": "Debian 13",
    "ubuntu22": "Ubuntu 22.04",
    "ubuntu24": "Ubuntu 24.04",
}

#: The VisIt build of a base that has none of its own: VisIt 3.5.0 is published for
#: Debian 12, Ubuntu 22.04 and Ubuntu 24.04 only, and Debian 13 still has every library
#: that the build of Debian 12 needs.
VISIT_BUILDS = {"debian13": "debian12"}

_UBUNTU = {"22.04": "ubuntu22", "24.04": "ubuntu24"}
_UBUNTU_CODENAMES = {"jammy": "ubuntu22", "noble": "ubuntu24"}

#: Per family, the bases from the oldest to the newest, with the release each one is.
_DEBIAN_BASES = (((12,), "debian12"), ((13,), "debian13"))
_UBUNTU_BASES = (((22, 4), "ubuntu22"), ((24, 4), "ubuntu24"))
#: The Debian release of a codename, for Debian testing (no ``VERSION_ID``) and for
#: Linux Mint Debian Edition (``DEBIAN_CODENAME``).
_DEBIAN_CODENAMES = {"jessie": 8, "stretch": 9, "buster": 10, "bullseye": 11, "bookworm": 12,
                     "trixie": 13, "forky": 14, "duke": 15}
#: Linux Mint 22 is the first release on Ubuntu 24.04; a later Mint is built on a later
#: Ubuntu, whose codename aXqua cannot know yet.
_MINT_ON_UBUNTU24 = 22


@dataclass(frozen=True)
class Host:
    """The computer an installation would run on."""

    system: str             # linux | windows | darwin | other
    distro: str = ""        # debian | ubuntu | linuxmint | ...
    version: str = ""       # "12", "24.04"
    codename: str = ""
    base: str = ""          # a key of BASES, or "" when the system is not supported
    newer: bool = False     # the release is newer than its base (see the module text)
    wsl: bool = False
    machine: str = ""       # x86_64, aarch64, ...
    pretty: str = ""        # what the system calls itself

    @property
    def supported(self) -> bool:
        """Whether the installer scripts cover this system at all."""
        return self.system == "linux" and self.base in BASES

    @property
    def x86_64(self) -> bool:
        return self.machine.lower() in ("x86_64", "amd64")

    def describe(self) -> str:
        """One line for a person."""
        name = self.pretty or self.distro or self.system
        parts = [name]
        if self.wsl:
            parts.append("in the Windows Subsystem for Linux")
        if self.machine:
            parts.append(self.machine)
        return ", ".join(parts)

    def newer_note(self) -> str:
        """For a release newer than its base, one sentence that says so, else ``""``."""
        if not (self.newer and self.base in BASES):
            return ""
        name = self.pretty or self.distro or "this system"
        return (f"{name} is newer than the releases the installers were written for, so "
                f"the installer of {BASES[self.base]} is used; it was not tested on "
                "this release.")

    def as_dict(self) -> dict:
        return {**asdict(self), "supported": self.supported,
                "description": self.describe(),
                "base_name": BASES.get(self.base, "")}


def parse_os_release(text: str) -> dict[str, str]:
    """The ``KEY=value`` lines of ``/etc/os-release`` as a dictionary."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def _numbers(version: str) -> tuple[int, ...]:
    """``"24.04"`` -> ``(24, 4)``, ``"13"`` -> ``(13,)``; ``()`` for anything else."""
    try:
        return tuple(int(part) for part in version.strip().split("."))
    except ValueError:
        return ()


def visit_build(base: str) -> str:
    """The VisIt build that a computer of *base* gets (:data:`VISIT_BUILDS`)."""
    return VISIT_BUILDS.get(base, base)


def _newest_at_most(release: tuple[int, ...], bases) -> tuple[str, bool]:
    """The newest base not newer than *release*, and whether *release* is newer."""
    found, newer = "", False
    for number, base in bases:
        if release >= number:
            found, newer = base, release != number
    return found, newer


def _debian(release: str, codename: str, *, testing: bool) -> tuple[str, bool]:
    """The base of a Debian release, given by its number or else by its codename.

    *testing*: an unknown codename is Debian testing or unstable (``sid``), which name no
    version and are newer than every stable release. That holds for Debian itself only:
    an unknown codename in Linux Mint Debian Edition may be older than Debian 12 (the
    review of 2026-12-09 found LMDE 5 on bullseye given the Debian 12 installer).
    """
    number = _numbers(release)
    if not number:
        known = _DEBIAN_CODENAMES.get(codename)
        if known is None:
            return (_DEBIAN_BASES[-1][1], True) if codename and testing else ("", False)
        number = (known,)
    return _newest_at_most(number[:1], _DEBIAN_BASES)


def release_of(os_release: Mapping[str, str]) -> tuple[str, bool]:
    """The base of this system and whether the system is newer than it."""
    distro = os_release.get("ID", "").lower()
    version = os_release.get("VERSION_ID", "")
    if distro == "debian":
        return _debian(version, os_release.get("VERSION_CODENAME", "").lower(), testing=True)
    if distro == "ubuntu":
        if version in _UBUNTU:
            return _UBUNTU[version], False
        number = _numbers(version)
        return _newest_at_most(number[:2], _UBUNTU_BASES) if len(number) >= 2 else ("", False)
    if distro == "linuxmint":
        ubuntu = os_release.get("UBUNTU_CODENAME", "").lower()
        if ubuntu in _UBUNTU_CODENAMES:
            return _UBUNTU_CODENAMES[ubuntu], False
        debian = os_release.get("DEBIAN_CODENAME", "").lower()
        if debian:                                # Linux Mint Debian Edition
            return _debian("", debian, testing=False)
        number = _numbers(version)
        if ubuntu and number and number[0] >= _MINT_ON_UBUNTU24:
            return _UBUNTU_BASES[-1][1], True
    return "", False


def base_of(os_release: Mapping[str, str]) -> str:
    """The supported release this system is built on, or ``""``."""
    return release_of(os_release)[0]


def detect(*, os_release: str | None = None, system: str | None = None,
           release: str | None = None, machine: str | None = None,
           base: str | None = None) -> Host:
    """Describe this computer. Every argument replaces what would be read, for tests.

    *base* is the user's own statement about an unrecognized derivative and wins over
    what the system reports.
    """
    system = (system or sys.platform).lower()
    machine = machine if machine is not None else _platform.machine()
    if system.startswith("win") or system in ("cygwin", "msys"):
        return Host(system="windows", machine=machine,
                    pretty=f"Windows {_platform.release()}".strip())
    if system == "darwin":
        return Host(system="darwin", machine=machine,
                    pretty=f"macOS {_platform.mac_ver()[0]}".strip())
    if not system.startswith("linux"):
        return Host(system="other", machine=machine, pretty=system)

    if os_release is None:
        try:
            os_release = Path("/etc/os-release").read_text(encoding="utf-8")
        except OSError:
            os_release = ""
    fields = parse_os_release(os_release)
    kernel = (release if release is not None else _platform.release()).lower()
    found, newer = (base, False) if base in BASES else release_of(fields)
    return Host(
        system="linux",
        distro=fields.get("ID", "").lower(),
        version=fields.get("VERSION_ID", ""),
        codename=(fields.get("VERSION_CODENAME") or fields.get("UBUNTU_CODENAME")
                  or "").lower(),
        base=found,
        newer=newer,
        wsl="microsoft" in kernel or bool(os.environ.get("WSL_DISTRO_NAME")),
        machine=machine,
        pretty=fields.get("PRETTY_NAME") or fields.get("NAME", ""),
    )
