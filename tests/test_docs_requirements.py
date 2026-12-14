"""The package lists of the page Requirements are the lists the installers install.

An administrator copies these commands (the IT of an institute asked for exact lists, 2026-12-14), so a list that drifts from the installer is worse than none. Each command on the page follows a comment ``.. packages: <name>`` and is compared here with its source: the vendored OpenFOAM installer, the step of the CI workflow that installs what the gmsh wheel links against, and, where a clone of the installer repository is named by ``AXQUA_INSTALLERS``, the TELEMAC scripts at the pinned commit (no test reaches the internet).
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from axqua.install import recipes

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "installation" / "requirements.rst"
INSTALLER = (ROOT / "src" / "axqua" / "install" / "vendor" / "OpenFOAM-installer"
             / "sediment_installer" / "installer.py")


def _documented() -> dict[str, list[str]]:
    """``name -> packages`` of every command marked ``.. packages: <name>`` on the page."""
    lists: dict[str, list[str]] = {}
    name = None
    for line in PAGE.read_text(encoding="utf-8").splitlines():
        marked = re.match(r"\s*\.\. packages: (\S+)", line)
        if marked:
            name = marked.group(1)
        elif name and "apt-get install" in line:
            words = line.split("apt-get install", 1)[1].split()
            lists[name] = [w for w in words if not w.startswith("-")]
            name = None
    return lists


def _workflow_gmsh() -> list[str]:
    text = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    block = re.search(r"apt-get install -y -q((?:[^\n]*\\\n)*[^\n]*)", text)
    assert block, "the step that installs the libraries of gmsh is gone from tests.yml"
    return [w for w in block.group(1).replace("\\\n", " ").split() if not w.startswith("-")]


def test_every_marked_command_is_on_the_page():
    assert set(_documented()) == {"gmsh", "telemac-debian12", "telemac-ubuntu24",
                                  "openfoam-build", "postprocessors"}


def test_the_openfoam_and_postprocessor_lists_are_those_of_the_installer():
    text = INSTALLER.read_text(encoding="utf-8")
    documented = _documented()
    assert documented["openfoam-build"] == recipes._python_list(text, "BUILD_PACKAGES")
    assert documented["postprocessors"] == (recipes._python_list(text, "GUI_PACKAGES")
                                         + list(recipes.VISIT_INSTALL_PACKAGES))


def test_the_gmsh_libraries_are_those_the_ci_installs():
    assert _documented()["gmsh"] == _workflow_gmsh()


@pytest.mark.parametrize("name, base", [("telemac-debian12", "debian12"),
                                        ("telemac-ubuntu24", "ubuntu24")])
def test_the_telemac_lists_are_those_of_the_pinned_scripts(name, base):
    clone = os.environ.get("AXQUA_INSTALLERS")
    if not clone or not (Path(clone) / ".git").exists():
        pytest.skip("AXQUA_INSTALLERS names no clone of the installer repository")
    script = recipes.TELEMAC_SCRIPTS[base][0]
    shown = subprocess.run(["git", "-C", clone, "show", f"{recipes.PINNED}:{script}"],
                           capture_output=True, text=True)
    if shown.returncode:
        pytest.skip(f"the clone lacks the pinned commit {recipes.PINNED[:7]}")
    assert _documented()[name] == recipes._script_packages(shown.stdout,
                                                           "apt_install_deps_telemac")
