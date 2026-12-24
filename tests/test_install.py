"""Installing the simulation programs: detection, plan, run and profile.

No test here installs anything. The installer scripts are stood in for by a folder of
the same layout whose scripts create the files the real ones promise, which is what the
part of aXqua under test acts on: it reads the package lists out of the scripts, runs
them as a detached process, checks what they produced and enters it in the profile.
"""

from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from axqua.install import host as hosts
from axqua.install import recipes, runner

FAKES = Path(__file__).resolve().parent / "fakes"

DEBIAN12 = 'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\nID=debian\nVERSION_ID="12"\n' \
           "VERSION_CODENAME=bookworm\n"
UBUNTU24 = 'PRETTY_NAME="Ubuntu 24.04.1 LTS"\nID=ubuntu\nID_LIKE=debian\n' \
           'VERSION_ID="24.04"\nVERSION_CODENAME=noble\n'
UBUNTU22 = 'ID=ubuntu\nID_LIKE=debian\nVERSION_ID="22.04"\nVERSION_CODENAME=jammy\n'
MINT22 = 'ID=linuxmint\nID_LIKE="ubuntu debian"\nVERSION_ID="22"\n' \
         "VERSION_CODENAME=wilma\nUBUNTU_CODENAME=noble\n"
FEDORA = 'ID=fedora\nVERSION_ID="41"\nPRETTY_NAME="Fedora Linux 41"\n'

TELEMAC_SCRIPT = r'''#!/usr/bin/env bash
set -euo pipefail
apt_install_deps_telemac() {
  if [ "$SKIP_APT" -eq 1 ]; then
    return
  fi
  sudo apt-get update
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
    git git-lfs \
    build-essential gfortran g++ \
    libmed-dev \
    wget curl

  git lfs install
}

apt_install_deps_salome() {
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
    unzip python3-toml \
    || warn "SALOME runtime deps: some packages may be missing; check with sat."
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
    libboost-all-dev doxygen \
    || warn "SALOME compile deps: some packages may be missing."
}

ROOT_DIR="$HOME/opt"
SKIP_APT=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --root) shift; ROOT_DIR="$1" ;;
    --tag) shift ;;
    --skip-apt) SKIP_APT=1 ;;
  esac
  shift
done
[ "$SKIP_APT" -eq 1 ] || { echo "would have asked for a password"; exit 9; }
echo "[*] Installation root: $ROOT_DIR"
@BODY@
echo "[*] Installation finished."
'''

BUILDS = r'''
mkdir -p "$ROOT_DIR/telemac-mascaret/configs" "$ROOT_DIR/telemac-mascaret/builds/fake/bin"
mkdir -p "$ROOT_DIR/telemac-mascaret/sources" "$ROOT_DIR/telemac-mascaret/examples"
printf 'source "%s"\n' "@PYSOURCE@" > "$ROOT_DIR/telemac-mascaret/configs/@NAME@"
touch "$ROOT_DIR/telemac-mascaret/builds/fake/bin/telemac2d"
'''

INSTALLER_PY = r'''"""A stand-in for the OpenFOAM installer."""
import argparse
import json
import sys
from pathlib import Path

BUILD_PACKAGES = [
    "build-essential", "cmake", "flex", "bison",
    "libopenmpi-dev",
]
GUI_PACKAGES = [
    "paraview", "libsm6",
]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", type=Path)
    parser.add_argument("--jobs", type=int)
    parser.add_argument("--reuse-openfoam")
    parser.add_argument("--openfoam-version")
    parser.add_argument("--visit-platform")
    parser.add_argument("--skip-visualization", action="store_true")
    parser.add_argument("--examples", action="store_true")
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--install-system-packages", action="store_true")
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--nvhpc", type=Path)
    parser.add_argument("--gpu-arch")
    args = parser.parse_args(argv)
    if args.install_system_packages:
        print("would have asked for a password")
        return 9
    if args.gpu:
        if "broken" in str(args.nvhpc):
            print("nvc++: error: the GPU branch does not compile")
            return 2
        args.prefix.mkdir(parents=True)
        (args.prefix / "shell-rc.sh").write_text('source "@BASHRC@"\n')
        print("GPU build complete.")
        return 0
    for tool in ("git", "gcc"):
        pass
    prefix = args.prefix
    (prefix / "user/platforms/fake/bin").mkdir(parents=True)
    (prefix / "user/platforms/fake/bin/sediDriftFoam2").write_text("")
    (prefix / "shell-rc.sh").write_text('source "@BASHRC@"\n')
    from sediment_installer import core
    (prefix / "receipt.json").write_text(json.dumps({
        "argv": sys.argv[1:], "path": core.clean_environment().get("PATH", "")}))
    if not args.skip_visualization:
        visit = prefix / "apps" / ("visit-9.9.9-" + args.visit_platform) / "bin"
        visit.mkdir(parents=True)
        (visit / "visit").write_text("#!/bin/sh\n")
        (visit / "visit").chmod(0o755)
    print("Build complete.")
    return 0
'''

VISUALIZATION_PY = r'''from pathlib import Path


def install_visit(prefix, platform_tag, download, run):
    folder = Path(prefix) / "apps" / ("visit-9.9.9-" + platform_tag) / "bin"
    folder.mkdir(parents=True)
    launcher = folder / "visit"
    launcher.write_text("#!/bin/sh\n")
    launcher.chmod(0o755)
    return launcher
'''

CORE_PY = r'''def checked_download(url, sha, destination):
    return destination


def clean_environment():
    return {"PATH": "/usr/local/bin:/usr/bin:/bin"}


def run(argv, cwd=None, log=None, env=None):
    return None
'''


@pytest.fixture(scope="session")
def telemac_repository(tmp_path_factory) -> Path:
    """A Git repository with the tag aXqua installs, whose two routines aXqua's correction of the sediment fits."""
    import subprocess

    from test_gaia_coupling import SOURCES

    from axqua.install import TELEMAC_TAG

    root = tmp_path_factory.mktemp("telemac-repository")
    (root / "sources" / "telemac2d").mkdir(parents=True)
    (root / "scripts").mkdir()
    (root / "scripts" / "telemac2d.py").write_text("")
    (root / "CMakeLists.txt").write_text("project(telemac)\n")
    for name, text in SOURCES.items():
        (root / "sources" / "telemac2d" / name).write_text(text)
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
    for command in (["init", "-q"], ["add", "-A"], [*identity, "commit", "-q", "-m", "release"], ["tag", TELEMAC_TAG],
                    [*identity, "commit", "-q", "--allow-empty", "-m", "development"]):
        subprocess.run(["git", "-C", str(root), *command], check=True)
    return root


@pytest.fixture
def installers(tmp_path, fake_pysource, fake_bashrc, telemac_repository, monkeypatch) -> Path:
    """A folder laid out like the installer repository, with scripts that build
    nothing and leave behind the files the real ones promise."""
    monkeypatch.setenv("TELEMAC_REPO", str(telemac_repository))
    root = tmp_path / "installers"
    for folder, script, name in (
            ("debian12", "telemac_debian12_installer.sh", "pysource.debian12.sh"),
            ("ubuntu24-mint22", "telemac_ubuntu24_installer.sh", "pysource.mint22.sh")):
        (root / folder).mkdir(parents=True)
        body = BUILDS.replace("@PYSOURCE@", str(fake_pysource)).replace("@NAME@", name)
        (root / folder / script).write_text(TELEMAC_SCRIPT.replace("@BODY@", body))
    package = root / "OpenFOAM-installer" / "sediment_installer"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "installer.py").write_text(INSTALLER_PY.replace("@BASHRC@",
                                                               str(fake_bashrc)))
    (package / "visualization.py").write_text(VISUALIZATION_PY)
    (package / "core.py").write_text(CORE_PY)
    (package / "gpu.py").write_text("")
    (root / "OpenFOAM-installer" / "install.py").write_text(
        "from sediment_installer.installer import main\n"
        "raise SystemExit(main())\n")
    return root


@pytest.fixture
def debian():
    return hosts.detect(os_release=DEBIAN12, system="linux", release="6.1.0",
                        machine="x86_64")


def _script(installers: Path, body: str) -> None:
    """Replace what the stand-in TELEMAC installer does."""
    path = installers / "debian12" / "telemac_debian12_installer.sh"
    path.write_text(TELEMAC_SCRIPT.replace("@BODY@", body))


def _codes(findings) -> set[str]:
    return {f.code if hasattr(f, "code") else f["code"] for f in findings}


# ------------------------------------------------------------------------------ host


@pytest.mark.parametrize("text, base", [
    (DEBIAN12, "debian12"), (UBUNTU24, "ubuntu24"), (UBUNTU22, "ubuntu22"),
    (MINT22, "ubuntu24"), (FEDORA, ""),
    ("ID=debian\nVERSION_ID=\"11\"\n", ""),
])
def test_the_base_of_a_system_is_the_release_whose_packages_it_uses(text, base):
    here = hosts.detect(os_release=text, system="linux", release="6.1", machine="x86_64")
    assert here.base == base
    assert here.supported is bool(base)


def test_ubuntu_is_not_taken_for_debian_because_it_says_it_is_like_debian():
    here = hosts.detect(os_release='ID=ubuntu\nID_LIKE=debian\nVERSION_ID="20.04"\n',
                        system="linux", release="5.4", machine="x86_64")
    assert here.base == "" and not here.supported


UBUNTU26 = 'PRETTY_NAME="Ubuntu 26.04 LTS"\nID=ubuntu\nID_LIKE=debian\n' \
           'VERSION_ID="26.04"\nVERSION_CODENAME=resolute\nUBUNTU_CODENAME=resolute\n'


@pytest.mark.parametrize("text, base, newer", [
    # a newer release gets the newest base of its family (the user's order of
    # 2026-12-09, after "there is no installer for this system" on Ubuntu 26.04)
    (UBUNTU26, "ubuntu24", True),
    ('ID=ubuntu\nVERSION_ID="24.10"\nVERSION_CODENAME=oracular\n', "ubuntu24", True),
    ('ID=ubuntu\nVERSION_ID="23.10"\nVERSION_CODENAME=mantic\n', "ubuntu22", True),
    # Debian 13 is a base of its own since 2026-12-14; Debian 14 and testing get it
    ('ID=debian\nVERSION_ID="13"\nVERSION_CODENAME=trixie\n', "debian13", False),
    ('ID=debian\nVERSION_ID="14"\nVERSION_CODENAME=forky\n', "debian13", True),
    ('ID=debian\nVERSION_CODENAME=forky\n', "debian13", True),        # testing
    ('ID=debian\nVERSION_CODENAME=nonesuch\n', "debian13", True),     # unstable
    ('ID=linuxmint\nVERSION_ID="23"\nUBUNTU_CODENAME=resolute\n', "ubuntu24", True),
    ('ID=linuxmint\nVERSION_ID="22.2"\nUBUNTU_CODENAME=noble\n', "ubuntu24", False),
    ('ID=linuxmint\nVERSION_ID="21.3"\nUBUNTU_CODENAME=jammy\n', "ubuntu22", False),
    ('ID=linuxmint\nVERSION_ID="6"\nDEBIAN_CODENAME=bookworm\n', "debian12", False),
    ('ID=linuxmint\nVERSION_ID="7"\nDEBIAN_CODENAME=trixie\n', "debian13", False),
    # older than the oldest base: still nothing
    ('ID=linuxmint\nVERSION_ID="20.3"\nUBUNTU_CODENAME=focal\n', "", False),
    ('ID=debian\nVERSION_ID="11"\nVERSION_CODENAME=bullseye\n', "", False),
    # LMDE older than Debian 12 and an LMDE nobody knows yet: not Debian testing
    ('ID=linuxmint\nVERSION_ID="5"\nDEBIAN_CODENAME=bullseye\n', "", False),
    ('ID=linuxmint\nVERSION_ID="4"\nDEBIAN_CODENAME=buster\n', "", False),
    ('ID=linuxmint\nVERSION_ID="9"\nDEBIAN_CODENAME=nonesuch\n', "", False),
    ('ID=debian\n', "", False),
    ('ID=ubuntu\nVERSION_ID="26"\n', "", False),
])
def test_a_newer_release_gets_the_newest_base_of_its_family(text, base, newer):
    here = hosts.detect(os_release=text, system="linux", release="6.8", machine="x86_64")
    assert (here.base, here.newer) == (base, newer)
    assert here.supported is bool(base)
    assert bool(here.newer_note()) is newer


def test_a_newer_release_is_planned_with_the_newest_installer_and_says_so(
        installers, tmp_path, monkeypatch):
    from axqua.install import visit_compat

    # Not the libraries of the computer the test runs on (review of 2026-12-09: on
    # Ubuntu 26.04 itself the plan gets the step that adds libxml2.so.2 last).
    monkeypatch.setattr(visit_compat, "system_libraries", lambda: {"libxml2.so.2"})
    resolute = hosts.detect(os_release=UBUNTU26, system="linux", release="7.0",
                            machine="x86_64")
    plan = _plan("telemac", installers, resolute, tmp_path)
    assert plan.ready
    assert plan.steps[-1].argv[1].endswith("telemac_ubuntu24_installer.sh")
    assert _codes(plan.findings) == {"axqua.install.newer_system"}
    (finding,) = plan.findings
    assert finding.severity == "warning"
    assert "Ubuntu 26.04 LTS" in finding.message and "Ubuntu 24.04" in finding.message
    openfoam = _plan("openfoam", installers, resolute, tmp_path, reuse_openfoam="no")
    assert openfoam.ready
    assert openfoam.steps[-1].argv[openfoam.steps[-1].argv.index("--visit-platform") + 1] \
        == "ubuntu24"


def test_a_name_the_build_does_not_use_is_a_note_and_not_a_warning(
        installers, tmp_path, monkeypatch):
    """Debian 13 and Ubuntu 26.04 dropped ParMETIS, which both TELEMAC scripts name and
    neither configuration links: no reason to send the user to an administrator."""
    resolute = hosts.detect(os_release=UBUNTU26, system="linux", release="7.0",
                            machine="x86_64")
    monkeypatch.setattr(recipes, "packages_state",
                        lambda names: ([], ["libparmetis-dev"]))
    plan = recipes.plan("telemac", recipes.Options(
        installers=installers, folder=tmp_path / "t", telemac_examples="none"),
        host=resolute, check_packages=True)
    assert "axqua.install.packages_unavailable" not in _codes(plan.findings)
    assert any("libparmetis-dev" in note and "METIS" in note for note in plan.notes)
    monkeypatch.setattr(recipes, "packages_state",
                        lambda names: ([], ["libparmetis-dev", "libnonesuch-dev"]))
    plan = recipes.plan("telemac", recipes.Options(
        installers=installers, folder=tmp_path / "t", telemac_examples="none"),
        host=resolute, check_packages=True)
    (gone,) = [f for f in plan.findings if f.code == "axqua.install.packages_unavailable"]
    assert gone.message.endswith(": libnonesuch-dev")


# ------------------------------------------------------- VisIt on a newer system


def test_visit_gets_a_step_for_a_library_the_newer_system_lacks(
        installers, tmp_path, monkeypatch):
    from axqua.install import visit_compat

    resolute = hosts.detect(os_release=UBUNTU26, system="linux", release="7.0",
                            machine="x86_64")
    monkeypatch.setattr(visit_compat, "system_libraries", lambda: {"libxml2.so.16"})
    for target, options in (("postprocessors", {}), ("openfoam", {"reuse_openfoam": "no"})):
        plan = _plan(target, installers, resolute, tmp_path, **options)
        step = plan.steps[-1]
        assert step.optional and step.argv[2:4] == ["-m", "axqua.install.visit_compat"]
        assert step.argv[-1] == "ubuntu24"
        assert any("libxml2.so.2" in note for note in plan.notes)
    monkeypatch.setattr(visit_compat, "system_libraries",
                        lambda: {"libxml2.so.2", "libxml2.so.16"})
    plan = _plan("postprocessors", installers, resolute, tmp_path)
    assert not any("visit_compat" in " ".join(s.argv) for s in plan.steps)
    # a system that cannot be asked gets no step: the loader is asked after the install
    monkeypatch.setattr(visit_compat, "system_libraries", set)
    assert visit_compat.lacking("ubuntu24") == []
    assert visit_compat.lacking("ubuntu22", known={"libc.so.6"}) == []   # nothing pinned


def test_debian_testing_gets_the_library_of_debian_12_for_visit(installers, tmp_path, monkeypatch):
    """Debian testing has only libxml2.so.16 since 2026, like Ubuntu 26.04 (review of 2026-12-09)."""
    from axqua.install import visit_compat

    forky = hosts.detect(os_release='PRETTY_NAME="Debian GNU/Linux forky/sid"\nID=debian\n'
                         'VERSION_CODENAME=forky\n', system="linux", release="7.0",
                         machine="x86_64")
    monkeypatch.setattr(visit_compat, "system_libraries", lambda: {"libxml2.so.16"})
    plan = _plan("postprocessors", installers, forky, tmp_path)
    step = plan.steps[-1]
    assert step.argv[2:4] == ["-m", "axqua.install.visit_compat"] and step.argv[-1] == "debian12"
    assert visit_compat.lacking("debian12") == ["libxml2.so.2"]


def test_the_package_ubuntu_26_04_renamed_is_a_note_where_visit_gets_its_library(
        installers, tmp_path, monkeypatch):
    resolute = hosts.detect(os_release=UBUNTU26, system="linux", release="7.0",
                            machine="x86_64")
    monkeypatch.setattr(recipes, "packages_state", lambda names: ([], ["libxml2"]))
    for target, options in (("postprocessors", {}), ("openfoam", {"reuse_openfoam": "no"})):
        plan = recipes.plan(target, recipes.Options(installers=installers,
                                                    folder=tmp_path / target, **options),
                            host=resolute, check_packages=True)
        assert "axqua.install.packages_unavailable" not in _codes(plan.findings)
        assert any("libxml2" in note and "VisIt" in note for note in plan.notes)


def test_the_visit_step_adds_what_the_loader_misses_and_checks_again(tmp_path, monkeypatch):
    from axqua.install import visit_compat

    lib = tmp_path / "apps" / "visit-3.5.0-ubuntu24" / "3.5.0" / "linux-x86_64" / "lib"
    (lib.parent / "bin").mkdir(parents=True)
    lib.mkdir()
    for program in visit_compat.PROGRAMS:
        (lib.parent / "bin" / program).write_text("")
    # a stand-in for ldd: "not found" until the library is in VisIt's folder
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "ldd").write_text(
        "#!/bin/sh\n"
        'if [ -e "${LD_LIBRARY_PATH%%:*}/libxml2.so.2" ]; then\n'
        '  echo "\tlibxml2.so.2 => ${LD_LIBRARY_PATH%%:*}/libxml2.so.2 (0x0)"\n'
        "else\n"
        '  echo "\tlibxml2.so.2 => not found"\n'
        '  echo "\tlibhwloc.so.5 => not found"\n'
        "fi\n")
    (tools / "ldd").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    fetched = []
    monkeypatch.setattr(visit_compat, "_fetch", lambda address, sha256, member, target: (
        fetched.append((address, target)), target.write_bytes(b"\x7fELF")))

    assert visit_compat.unresolved(lib) == ["libxml2.so.2", "libhwloc.so.5"]
    assert visit_compat.repair(tmp_path, "ubuntu24", log=lambda *_: None) == []
    (addresses, target), = fetched
    assert target == lib / "libxml2.so.2" and addresses[0].endswith("_amd64.deb")
    # nothing to add for a build aXqua has no package for: reported, not guessed
    (lib / "libxml2.so.2").unlink()
    assert visit_compat.repair(tmp_path, "ubuntu22", log=lambda *_: None) == \
        ["libxml2.so.2", "libhwloc.so.5"]
    assert visit_compat.repair(tmp_path / "nowhere", "ubuntu24", log=lambda *_: None) \
        == ["VisIt"]
    assert visit_compat.main(["only-one"]) == 2


def test_a_package_comes_from_the_next_address_when_one_fails(tmp_path, monkeypatch):
    from axqua.install import visit_compat

    asked = []

    def fetch_from(address, sha256, member, target):
        asked.append(address)
        if address == "https://first.example/p_amd64.deb":
            raise OSError("The read operation timed out")
        target.write_bytes(b"\x7fELF")

    monkeypatch.setattr(visit_compat, "_fetch_from", fetch_from)
    visit_compat._fetch(("https://first.example/p_amd64.deb", "https://second.example/p_amd64.deb"),
                        "0" * 64, "usr/lib/x", tmp_path / "lib.so")
    assert asked == ["https://first.example/p_amd64.deb", "https://second.example/p_amd64.deb"]
    assert (tmp_path / "lib.so").is_file()
    monkeypatch.setattr(visit_compat, "_fetch_from",
                        lambda *_: (_ for _ in ()).throw(RuntimeError("differs")))
    with pytest.raises(RuntimeError, match="could not be downloaded.*differs"):
        visit_compat._fetch(("https://a.example/p_amd64.deb",), "0" * 64, "x", tmp_path / "y")


def test_the_pinned_visit_libraries_name_a_checksum_and_a_file():
    from axqua.install import visit_compat

    for base, libraries in visit_compat.LIBRARIES.items():
        assert base in hosts.BASES
        for name, (addresses, sha256, member) in libraries.items():
            assert addresses and all(a.startswith("https://") and a.endswith("_amd64.deb")
                                     for a in addresses)
            assert len(sha256) == 64 and int(sha256, 16) >= 0
            assert Path(member).name.startswith(name.split(".so")[0] + ".so")


def test_a_user_can_name_the_base_of_a_derivative_that_is_not_recognized():
    here = hosts.detect(os_release='ID=pop\nID_LIKE="ubuntu debian"\nVERSION_ID="24.04"\n',
                        system="linux", release="6.9", machine="x86_64",
                        base="ubuntu24")
    assert here.supported and here.base == "ubuntu24"


def test_the_windows_subsystem_for_linux_is_linux_and_says_so():
    here = hosts.detect(os_release=UBUNTU24, system="linux",
                        release="5.15.153.1-microsoft-standard-WSL2", machine="x86_64")
    assert here.system == "linux" and here.wsl and here.supported
    assert "Windows Subsystem" in here.describe()


def test_windows_and_macos_are_named_and_not_supported():
    assert hosts.detect(system="win32", machine="AMD64").system == "windows"
    assert hosts.detect(system="darwin", machine="arm64").system == "darwin"
    assert not hosts.detect(system="win32", machine="AMD64").supported


# -------------------------------------------------------------------------- packages


def test_the_package_list_is_read_out_of_the_installer_script(installers, debian):
    names = recipes.packages_needed("telemac", installers, debian, recipes.Options())
    assert names == ["git", "git-lfs", "build-essential", "gfortran", "g++",
                     "libmed-dev", "wget", "curl"]


def test_the_packages_of_salome_are_added_only_when_salome_is_installed(
        installers, debian, tmp_path):
    archive = tmp_path / "SALOME.tar.gz"
    archive.write_text("")
    names = recipes.packages_needed("telemac", installers, debian,
                                    recipes.Options(salome=archive))
    # the text of the warning after '||' is not a list of packages
    assert names[-4:] == ["unzip", "python3-toml", "libboost-all-dev", "doxygen"]
    assert "SALOME" not in names and "sat." not in names


def test_the_packages_of_openfoam_come_from_the_lists_in_its_installer(
        installers, debian):
    with_gui = recipes.packages_needed("openfoam", installers, debian, recipes.Options())
    without = recipes.packages_needed("openfoam", installers, debian,
                                      recipes.Options(visualization=False))
    # cpio is aXqua's addition for VisIt's own install script (recipes.VISIT_INSTALL_PACKAGES)
    assert with_gui == ["build-essential", "cmake", "flex", "bison", "libopenmpi-dev",
                        "paraview", "libsm6", "cpio"]
    assert without == with_gui[:5]
    assert recipes.packages_needed("postprocessors", installers, debian,
                                   recipes.Options()) == ["paraview", "libsm6", "cpio"]
    assert recipes.packages_needed("postprocessors", installers, debian,
                                   recipes.Options(visit=False)) == ["paraview"]


class _Done:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_a_package_another_one_provides_is_not_missing(monkeypatch):
    """dpkg does not know a name that is only provided; apt does."""
    calls = []

    def fake_run(argv, **_kwargs):
        calls.append(list(argv))
        if argv[0] == "dpkg-query":
            return _Done(0, "git ii \ncmake ii \n", "no packages found matching ...")
        if "nowhere" in argv:
            return _Done(100, "", "E: Unable to locate package nowhere\n")
        return _Done(0, "Note, selecting 'libtiff-dev' instead of 'libtiff5-dev'\n"
                        "Inst libfoo-dev (1.0 Debian:12 [amd64])\n"
                        "Inst libtiff-dev (4.5 Debian:12 [amd64])\n")

    monkeypatch.setattr(recipes, "_run", fake_run)
    monkeypatch.setattr(recipes, "_which", lambda name: f"/usr/bin/{name}")
    missing, unavailable = recipes.packages_state(
        ["git", "cmake", "libfoo-dev", "awk", "libtiff5-dev", "nowhere"])
    # awk is provided by an installed package: apt would install nothing for it
    assert missing == ["libfoo-dev", "libtiff5-dev"]
    assert unavailable == ["nowhere"]
    assert len(calls) == 3                       # one dpkg, two apt: not one per name


def test_a_package_apt_names_twice_is_unavailable_once(monkeypatch):
    """apt's answer for a package without a candidate names it twice; the plan of
    Ubuntu 26.04 said its note about libparmetis-dev twice (2026-12-10)."""
    def fake_run(argv, **_kwargs):
        if argv[0] == "dpkg-query":
            return _Done(1, "", "dpkg-query: no packages found matching libparmetis-dev\n")
        if "libparmetis-dev" in argv:
            return _Done(100, "Package libparmetis-dev is not available, but is referred "
                              "to by another package.\n",
                         "E: Package 'libparmetis-dev' has no installation candidate\n")
        return _Done(0, "Inst libmetis-dev (5.1.0 Ubuntu:26.04 [amd64])\n")

    monkeypatch.setattr(recipes, "_run", fake_run)
    monkeypatch.setattr(recipes, "_which", lambda name: f"/usr/bin/{name}")
    missing, unavailable = recipes.packages_state(["libmetis-dev", "libparmetis-dev"])
    assert unavailable == ["libparmetis-dev"]
    assert missing == ["libmetis-dev"]


def test_the_administrator_command_names_only_packages(monkeypatch):
    command = recipes.admin_command("openfoam", ["gawk", "libmpc-dev"])
    assert command.endswith("--no-install-recommends gawk libmpc-dev")
    assert command.startswith("sudo apt-get update && sudo ")
    assert recipes.admin_command("telemac", []) == ""
    # what does not look like a package name never reaches a shell
    monkeypatch.setattr(recipes, "elevation", lambda: "pkexec")
    answer = recipes.install_packages("telemac", ["; rm -rf ~"], Path("/nonexistent"))
    assert answer == {"returncode": 0, "log": "", "message": "nothing to install"}


def test_without_a_desktop_the_command_is_handed_over_instead_of_run(monkeypatch,
                                                                    tmp_path):
    monkeypatch.setattr(recipes, "elevation", lambda: "")
    answer = recipes.install_packages("telemac", ["gfortran"], tmp_path)
    assert answer["returncode"] == 127
    assert "sudo apt-get update" in answer["message"]


# ------------------------------------------------------------------------------ plan


#: The function itself, before the fixture below replaces it for every test.
SHADOWED_TOOLS = recipes.shadowed_tools


@pytest.fixture(autouse=True)
def _no_local_compilers(monkeypatch):
    """The computer of a test may have compilers in /usr/local/bin; a plan must not
    depend on that unless the test is about it."""
    monkeypatch.setattr(recipes, "shadowed_tools", lambda: [])


@pytest.fixture(autouse=True)
def _plenty_of_space(monkeypatch):
    """A plan must not depend on the free space of the test computer either: a GitHub
    runner with 8 GiB free in /tmp added the warning little_space to every plan
    (2026-11-04) and failed the tests that expect a plan without findings."""
    monkeypatch.setattr(recipes, "_free_gb", lambda folder: 1000.0)


@pytest.fixture(autouse=True)
def _every_library_there(monkeypatch):
    """Nor on the libraries of the test computer: GitHub's runner became Ubuntu 26.04,
    which lacks the libxml2.so.2 of VisIt's builds, and every plan that installs VisIt
    gained the step of visit_compat there (2026-12-10). Tests about that step say which
    libraries the system has."""
    from axqua.install import visit_compat
    monkeypatch.setattr(visit_compat, "system_libraries", lambda: {
        name for libraries in visit_compat.LIBRARIES.values() for name in libraries})


def _plan(target, installers, host, tmp_path, **options):
    options.setdefault("folder", tmp_path / "target")
    # Most tests here are not about the example cases of TELEMAC; the step that
    # downloads them starts aXqua once more, which costs a second or two each time.
    options.setdefault("telemac_examples", "none")
    return recipes.plan(target, recipes.Options(installers=installers, **options),
                        host=host, check_packages=False)


def test_debian_13_is_a_base_of_its_own_with_the_debian_script_and_visit_of_debian_12(
        installers, tmp_path):
    """The user's order of 2026-12-14, "make sure all installer scripts natively work with
    Debian 13 and later": the Debian script installed TELEMAC v9.1.2 with aXqua's patch on
    Debian 13.8, so Debian 13 is no newer release that borrows a base. VisIt publishes no
    build for it and gets the one of Debian 12."""
    trixie = hosts.detect(os_release='PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nID=debian\n'
                          'VERSION_ID="13"\nVERSION_CODENAME=trixie\n', system="linux",
                          release="6.12.0", machine="x86_64")
    assert (trixie.base, trixie.newer) == ("debian13", False)
    plan = _plan("telemac", installers, trixie, tmp_path)
    assert plan.ready and not plan.findings
    assert plan.steps[-1].argv[:2] == ["/bin/bash", str(installers / "debian12"
                                                        / "telemac_debian12_installer.sh")]
    visit = _plan("postprocessors", installers, trixie, tmp_path)
    assert "axqua.install.newer_system" not in _codes(visit.findings)
    assert visit.steps[0].argv[-1] == "debian12"
    assert visit.outputs["postprocessors.visit"].endswith("visit-*-debian12/bin/visit")


def test_a_telemac_plan_never_asks_for_a_password(installers, debian, tmp_path):
    plan = _plan("telemac", installers, debian, tmp_path)
    assert plan.ready and not plan.findings
    build = plan.steps[-1]
    assert build.argv[:2] == ["/bin/bash", str(installers / "debian12"
                                               / "telemac_debian12_installer.sh")]
    assert "--skip-apt" in build.argv and "--root" in build.argv
    assert not any("sudo" in word for step in plan.steps for word in step.argv)
    assert plan.outputs == {"solvers.telemac.setup_script": str(
        tmp_path / "target" / "telemac-mascaret" / "configs" / "pysource.debian12.sh")}


def test_the_scripts_build_the_telemac_version_axqua_names_and_not_their_own(installers, debian, tmp_path):
    """The scripts' own default is v9.1.1; aXqua installs v9.1.2 (the user, 2026-12-09), on Linux and in Windows alike."""
    from axqua.install import TELEMAC_TAG, windows_telemac
    assert TELEMAC_TAG == "v9.1.2" and windows_telemac.TAG == TELEMAC_TAG
    for tag, expected in (("", TELEMAC_TAG), ("v9.1.1", "v9.1.1")):
        build = _plan("telemac", installers, debian, tmp_path, tag=tag).steps[-1]
        assert build.argv[build.argv.index("--tag") + 1] == expected


def test_a_plan_warns_when_the_drive_is_too_small(installers, debian, tmp_path, monkeypatch):
    monkeypatch.setattr(recipes, "_free_gb", lambda folder: 2.0)
    plan = _plan("telemac", installers, debian, tmp_path)
    assert _codes(plan.findings) == {"axqua.install.little_space"}
    assert plan.ready and plan.steps    # a warning, not a reason to refuse


def test_of_the_examples_of_telemac_only_what_a_run_reads_is_downloaded(
        installers, debian, tmp_path):
    """1,500 files in Git LFS, fetched one by one at the checkout: on the development
    computer more than an hour of an installation whose build takes minutes. A third
    of the files is what a run reads; the rest are reference results and manuals."""
    home = tmp_path / "target" / "telemac-mascaret"
    default = recipes.plan("telemac", recipes.Options(
        installers=installers, folder=tmp_path / "target"), host=debian,
        check_packages=False)                             # no choice made: the default
    assert default.options.telemac_examples == "inputs"
    build, examples = default.steps[-2], default.steps[-1]
    assert build.env == {"GIT_LFS_SKIP_SMUDGE": "1"}      # the checkout fetches nothing
    assert build.as_dict()["command"].startswith("GIT_LFS_SKIP_SMUDGE=1 /bin/bash ")
    assert examples.argv[1:] == ["-B", "-m", "axqua", "install", "telemac-examples",
                                str(home)]
    assert examples.optional and not build.optional
    assert "minutes" in default.estimate
    assert any("files that a run reads" in note for note in default.notes)

    everything = _plan("telemac", installers, debian, tmp_path, telemac_examples="all")
    assert everything.steps[-1].env == {} and "hours" in everything.estimate
    assert everything.steps[-1].argv == build.argv        # the installer is the same
    assert len(everything.steps) == len(default.steps) - 1

    nothing = _plan("telemac", installers, debian, tmp_path, telemac_examples="none")
    assert nothing.steps[-1].env == {"GIT_LFS_SKIP_SMUDGE": "1"}
    assert len(nothing.steps) == len(default.steps) - 1
    assert any("axqua install telemac-examples" in note for note in nothing.notes)

    # the switch this setting once was is still understood
    assert recipes.Options.from_dict({"telemac_examples": False}).telemac_examples == "none"
    assert recipes.Options.from_dict({"telemac_examples": True}).telemac_examples == \
        "inputs"
    from axqua.core.errors import ConfigError
    with pytest.raises(ConfigError, match="inputs, all, none"):
        recipes.Options.from_dict({"telemac_examples": "some"})


def test_the_setting_reaches_the_installer_where_git_reads_it(installers, debian,
                                                             tmp_path):
    _script(installers, 'echo "skip=${GIT_LFS_SKIP_SMUDGE:-unset}"\n' + BUILDS.replace(
        "@PYSOURCE@", str(FAKES / "fake_pysource.sh")).replace(
            "@NAME@", "pysource.debian12.sh"))
    lean = _plan("telemac", installers, debian, tmp_path, telemac_examples="none")
    status = runner.start(lean, detach=False)
    assert status["state"] == "succeeded", status
    assert "skip=1" in Path(status["log"]).read_text()


def test_examples_that_could_not_be_downloaded_do_not_fail_the_installation(
        installers, debian, tmp_path):
    """TELEMAC is built by then. Its download server limits requests, and an
    installation must not be lost to that."""
    # an installation without an examples folder: the step has nothing to work on and
    # ends with an error, as a refused download would
    _script(installers, BUILDS.replace("@PYSOURCE@", str(FAKES / "fake_pysource.sh"))
            .replace("@NAME@", "pysource.debian12.sh")
            .replace('mkdir -p "$ROOT_DIR/telemac-mascaret/sources" '
                     '"$ROOT_DIR/telemac-mascaret/examples"\n', ""))
    plan = _plan("telemac", installers, debian, tmp_path, telemac_examples="inputs")
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    (finding,) = status["findings"]
    assert finding["code"] == "axqua.install.step_incomplete"
    assert finding["severity"] == "warning"
    assert "axqua install telemac-examples" in finding["remedy"]
    assert status["bound"]                                # and it is in the profile


def test_linux_mint_gets_the_ubuntu_installer_and_its_environment_script(
        installers, tmp_path):
    mint = hosts.detect(os_release=MINT22, system="linux", release="6.8",
                        machine="x86_64")
    plan = _plan("telemac", installers, mint, tmp_path)
    assert plan.ready
    assert plan.steps[-1].argv[1].endswith("telemac_ubuntu24_installer.sh")
    assert plan.outputs["solvers.telemac.setup_script"].endswith("pysource.mint22.sh")


@pytest.mark.parametrize("target, expected", [
    ("telemac", "axqua.install.unsupported_system"),      # no script for Ubuntu 22.04
])
def test_a_system_without_an_installer_gets_a_finding_and_no_steps(
        installers, tmp_path, target, expected):
    jammy = hosts.detect(os_release=UBUNTU22, system="linux", release="5.15",
                         machine="x86_64")
    plan = _plan(target, installers, jammy, tmp_path)
    assert expected in _codes(plan.findings)
    assert not plan.ready and plan.steps == []
    # the OpenFOAM installer does cover that release
    assert _plan("openfoam", installers, jammy, tmp_path,
                 reuse_openfoam="no").ready


def test_on_windows_the_plan_points_to_the_subsystem_for_linux(installers, tmp_path):
    windows = hosts.detect(system="win32", machine="AMD64")
    plan = _plan("openfoam", installers, windows, tmp_path)
    assert _codes(plan.findings) == {"axqua.install.windows_needs_wsl"}
    assert not plan.ready
    assert "wsl --install" in plan.findings[0].remedy


def test_a_folder_of_windows_or_with_a_space_is_an_error(installers, tmp_path):
    wsl = hosts.detect(os_release=UBUNTU24, system="linux",
                       release="5.15-microsoft-standard-WSL2", machine="x86_64")
    plan = _plan("telemac", installers, wsl, tmp_path,
                 folder=Path("/mnt/c/Users/me/opt"))
    assert "axqua.install.windows_folder" in _codes(plan.findings)
    spaced = _plan("telemac", installers, wsl, tmp_path, folder=tmp_path / "my opt")
    assert "axqua.install.folder_with_space" in _codes(spaced.findings)
    assert not spaced.ready
    assert any(f.subject == "install.telemac.folder" for f in spaced.findings)


def test_an_existing_telemac_folder_is_a_warning_and_the_plan_stays_ready(
        installers, debian, tmp_path):
    (tmp_path / "target" / "telemac-mascaret").mkdir(parents=True)
    plan = _plan("telemac", installers, debian, tmp_path)
    assert _codes(plan.findings) == {"axqua.install.folder_exists"}
    assert plan.ready


def test_a_salome_archive_that_does_not_exist_is_an_error_at_its_field(
        installers, debian, tmp_path):
    plan = _plan("telemac", installers, debian, tmp_path,
                 salome=tmp_path / "nowhere.tar.gz")
    finding = next(f for f in plan.findings if f.code == "axqua.install.file_missing")
    assert finding.subject == "install.telemac.salome"


def test_openfoam_builds_on_an_installed_release_or_says_that_it_compiles(
        installers, debian, tmp_path):
    bashrc = tmp_path / "openfoam2406" / "etc" / "bashrc"
    bashrc.parent.mkdir(parents=True)
    bashrc.write_text("")
    (bashrc.parent.parent / "META-INFO").mkdir()
    (bashrc.parent.parent / "META-INFO" / "api-info").write_text("api=2406\npatch=0\n")
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam=str(bashrc))
    argv = plan.steps[0].argv
    assert plan.ready
    assert argv[argv.index("--reuse-openfoam") + 1] == str(bashrc)
    assert "--install-system-packages" not in argv
    assert argv[argv.index("--visit-platform") + 1] == "debian12"
    assert plan.outputs["solvers.openfoam.setup_script"].endswith("shell-rc.sh")
    assert set(plan.outputs) == {"solvers.openfoam.setup_script",
                                 "postprocessors.paraview", "postprocessors.visit"}

    compiled = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no")
    assert "--reuse-openfoam" not in compiled.steps[0].argv
    assert "axqua.install.compiles_openfoam" in _codes(compiled.findings)
    assert compiled.ready                        # a warning, the user may want it
    assert "hours" in compiled.estimate


def test_another_release_of_openfoam_is_refused_before_anything_runs(
        installers, debian, tmp_path):
    bashrc = tmp_path / "openfoam2312" / "etc" / "bashrc"
    bashrc.parent.mkdir(parents=True)
    bashrc.write_text("")
    (bashrc.parent.parent / "META-INFO").mkdir()
    (bashrc.parent.parent / "META-INFO" / "api-info").write_text("api=2312\n")
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam=str(bashrc))
    assert "axqua.install.wrong_openfoam" in _codes(plan.findings)
    assert not plan.ready
    missing = _plan("openfoam", installers, debian, tmp_path,
                    reuse_openfoam=str(tmp_path / "none" / "etc" / "bashrc"))
    assert "axqua.install.file_missing" in _codes(missing.findings)


def _openfoam_of(tmp_path, api: str) -> Path:
    """An OpenFOAM as OpenCFD's packages lay it out, of release *api*."""
    bashrc = tmp_path / f"openfoam{api}" / "etc" / "bashrc"
    bashrc.parent.mkdir(parents=True)
    bashrc.write_text("")
    (bashrc.parent.parent / "META-INFO").mkdir()
    (bashrc.parent.parent / "META-INFO" / "api-info").write_text(f"api={api}\npatch=0\n")
    return bashrc


def test_openfoam_v2606_is_the_release_of_an_existing_v2606_or_the_one_asked_for(
        installers, debian, tmp_path):
    """Since 1.8.1 the sediment stack builds on v2606 too: the release is passed to
    the installer only where it is not the default, which every installer knows."""
    v2606 = _openfoam_of(tmp_path, "2606")
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam=str(v2606))
    argv = plan.steps[0].argv
    assert plan.ready
    assert argv[argv.index("--openfoam-version") + 1] == "v2606"
    assert any("OpenFOAM v2606" in note for note in plan.notes)

    v2406 = _openfoam_of(tmp_path, "2406")
    default = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam=str(v2406))
    assert default.ready and "--openfoam-version" not in default.steps[0].argv

    compiled = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                     openfoam_version="v2606")
    assert "--openfoam-version" in compiled.steps[0].argv
    warning = next(f for f in compiled.findings if f.code == "axqua.install.compiles_openfoam")
    assert "v2606" in warning.message

    mixed = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam=str(v2606),
                  openfoam_version="v2406")
    assert "axqua.install.wrong_openfoam" in _codes(mixed.findings) and not mixed.ready


def test_an_installer_that_knows_only_v2406_is_not_asked_for_v2606(installers, debian, tmp_path):
    script = installers / "OpenFOAM-installer" / "sediment_installer" / "installer.py"
    script.write_text(script.read_text().replace('    parser.add_argument("--openfoam-version")\n', ""))
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                 openfoam_version="v2606")
    assert _codes(plan.findings) == {"axqua.install.openfoam_release_unknown"}
    assert not plan.ready and not plan.steps
    assert _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no").ready



def test_other_installer_scripts_look_only_for_an_openfoam_v2406(
        installers, debian, tmp_path, monkeypatch):
    """Code review of 2026-12-14: with installer scripts named by the user, which may know
    v2406 only, a packaged v2606 found by the search refused a plan that used to compile
    v2406. The search looks for v2406 there; the installer of aXqua takes the v2606."""
    monkeypatch.delenv(recipes.ENV_INSTALLERS, raising=False)
    script = installers / "OpenFOAM-installer" / "sediment_installer" / "installer.py"
    script.write_text(script.read_text().replace('    parser.add_argument("--openfoam-version")\n', ""))
    v2606 = _openfoam_of(tmp_path, "2606")
    monkeypatch.setattr(recipes, "find_openfoam",
                        lambda release="": None if release == "v2406" else v2606)
    plan = _plan("openfoam", installers, debian, tmp_path)
    assert plan.ready, _codes(plan.findings)
    assert "axqua.install.openfoam_release_unknown" not in _codes(plan.findings)
    assert "axqua.install.compiles_openfoam" in _codes(plan.findings)
    argv = plan.steps[0].argv
    assert "--reuse-openfoam" not in argv and "--openfoam-version" not in argv
    assert plan.folder.name == "target"
    shipped = recipes.plan("openfoam", recipes.Options(folder=tmp_path / "shipped"),
                           host=debian, check_packages=False)
    argv = shipped.steps[0].argv
    assert argv[argv.index("--reuse-openfoam") + 1] == str(v2606)
    assert argv[argv.index("--openfoam-version") + 1] == "v2606"


def test_replacing_an_openfoam_of_another_release_installs_the_new_one_in_its_own_folder(
        debian, tmp_path):
    """Installing v2606 again over a v2406 of the wizard: the default removes the v2406
    folder (the user, 2026-12-14: a computer must not fill up with stale installations)
    and installs v2606 into the folder named for it, not into the one named v2406."""
    old = tmp_path / "openfoam-sediment-v2406"
    old.mkdir()
    (old / ".sediment-installer.json").write_text('{"identity": "an older one"}')
    new = tmp_path / "openfoam-sediment-v2606"
    options = dict(folder=new, reuse_openfoam="no", openfoam_version="v2606",
                   reinstall="replace")
    plan = recipes.plan("openfoam", recipes.Options(replaces=old, **options), host=debian,
                        check_packages=False)
    assert plan.ready, _codes(plan.findings)
    assert plan.steps[0].argv == ["/bin/rm", "-rf", "--", str(old)]
    argv = plan.steps[1].argv
    assert argv[argv.index("--prefix") + 1] == str(new)
    assert any(str(old) in note and str(new) in note for note in plan.notes)
    foreign = tmp_path / "someone-elses"
    foreign.mkdir()
    (foreign / "data.txt").write_text("")
    refused = recipes.plan("openfoam", recipes.Options(replaces=foreign, **options),
                           host=debian, check_packages=False)
    assert "axqua.install.nothing_to_replace" in _codes(refused.findings)
    assert not refused.ready and not refused.steps
    assert recipes.Options.from_dict({"replaces": str(old)}).replaces == old
    from axqua import installcli
    args = installcli._parser().parse_args(
        ["start", "openfoam", "--reinstall", "replace", "--replaces", str(old)])
    assert installcli._options(args).replaces == old


def test_the_release_of_an_existing_openfoam_stack_is_read_from_its_files(tmp_path):
    bashrc = _openfoam_of(tmp_path, "2606")
    stack = tmp_path / "stack"
    stack.mkdir()
    (stack / ".sediment-installer.json").write_text("{}")
    (stack / "shell-rc.sh").write_text(f"#!/bin/bash\nsource {bashrc}\n")
    found = recipes.existing_installation("openfoam", {"openfoam": str(stack / "shell-rc.sh")})
    assert found["release"] == "v2606" and found["removable"]
    receipt = tmp_path / "receipt-only"
    receipt.mkdir()
    (receipt / "receipt.json").write_text('{"openfoam_release": "v2606"}')
    assert recipes.stack_release(receipt) == "v2606"
    assert recipes.stack_release(tmp_path / "nothing") == ""
    assert recipes.existing_installation(
        "openfoam", {"openfoam": str(bashrc)})["release"] == "v2606"

def test_the_release_of_openfoam_is_an_option_with_a_folder_of_its_own(tmp_path, monkeypatch):
    from axqua.core.errors import ConfigError
    assert recipes.Options.from_dict({"openfoam_version": "2606"}).openfoam_version == "v2606"
    assert recipes.Options.from_dict({"openfoam_version": ""}).openfoam_version == ""
    with pytest.raises(ConfigError, match="v2406, v2606"):
        recipes.Options.from_dict({"openfoam_version": "v2512"})
    assert recipes.default_folder("openfoam").name == "openfoam-sediment-v2406"
    assert recipes.default_folder("openfoam", "user", "v2606").name == "openfoam-sediment-v2606"
    assert recipes.default_folder("openfoam", "system", "2606") == Path("/opt/openfoam-sediment-v2606")
    monkeypatch.setattr(recipes.Path, "home", classmethod(lambda cls: tmp_path))
    found = tmp_path / "OpenFOAM" / "OpenFOAM-v2606" / "etc" / "bashrc"
    found.parent.mkdir(parents=True)
    found.write_text("")
    (found.parent.parent / "META-INFO").mkdir()
    (found.parent.parent / "META-INFO" / "api-info").write_text("api=2606\n")
    assert recipes._api(recipes.find_openfoam("v2606")) == "2606"


def test_the_openfoam_installer_only_takes_a_new_folder_or_its_own(
        installers, debian, tmp_path):
    (tmp_path / "target").mkdir()
    # an empty folder is as good as a new one: an administrator may have made it
    empty = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no")
    assert _codes(empty.findings) == {"axqua.install.compiles_openfoam"}
    (tmp_path / "target" / "notes.txt").write_text("someone else's")
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no")
    assert "axqua.install.folder_in_use" in _codes(plan.findings)
    assert not plan.ready
    (tmp_path / "target" / ".sediment-installer.json").write_text("{}")
    again = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no")
    assert "axqua.install.folder_exists" in _codes(again.findings)
    assert again.ready


def test_an_openfoam_folder_of_another_installer_version_is_replaced_not_continued(
        debian, tmp_path):
    """The installer refuses to continue a folder another version of it started; the
    plan says so before anything runs, and offers to remove it and install anew."""
    folder = tmp_path / "target"
    folder.mkdir()
    (folder / ".sediment-installer.json").write_text('{"identity": "an older one"}')
    options = dict(folder=folder, reuse_openfoam="no")
    plan = recipes.plan("openfoam", recipes.Options(**options), host=debian,
                        check_packages=False)
    assert "axqua.install.installer_changed" in _codes(plan.findings)
    assert not plan.ready and not plan.steps
    replace = recipes.plan("openfoam", recipes.Options(reinstall="replace", **options),
                           host=debian, check_packages=False)
    assert "axqua.install.installer_changed" not in _codes(replace.findings)
    assert replace.steps[0].argv == ["/bin/rm", "-rf", "--", str(folder)]
    assert not replace.steps[0].admin
    assert "--prefix" in replace.steps[1].argv
    # the identity the plan computes is the one the installer itself writes
    current = recipes.installer_identity(recipes.BUNDLED, sys.executable, None)
    (folder / ".sediment-installer.json").write_text(json.dumps({"identity": current}))
    same = recipes.plan("openfoam", recipes.Options(**options), host=debian,
                        check_packages=False)
    assert "axqua.install.folder_exists" in _codes(same.findings) and same.ready


def test_replacing_removes_only_what_an_installer_made(installers, debian, tmp_path):
    root = tmp_path / "target"
    (root / "telemac-mascaret" / "sources").mkdir(parents=True)
    (root / "other-work").mkdir()
    looks_wrong = _plan("telemac", installers, debian, tmp_path, reinstall="replace")
    assert "axqua.install.nothing_to_replace" in _codes(looks_wrong.findings)
    assert not looks_wrong.ready
    (root / "telemac-mascaret" / "configs").mkdir()
    plan = _plan("telemac", installers, debian, tmp_path, reinstall="replace")
    assert plan.ready and "axqua.install.folder_exists" not in _codes(plan.findings)
    assert plan.steps[0].argv == ["/bin/rm", "-rf", "--", str(root / "telemac-mascaret")]
    home = _plan("telemac", installers, debian, tmp_path, reinstall="replace",
                 folder=Path.home())
    assert "axqua.install.nothing_to_replace" in _codes(home.findings)
    foreign = tmp_path / "foreign"
    (foreign / "apps").mkdir(parents=True)
    assert recipes._removal("openfoam", foreign)[0] == []
    (foreign / "apps" / "visit3_5_0.linux-x86_64").mkdir()
    assert recipes._removal("postprocessors", foreign)[0] == \
        [foreign / "apps" / "visit3_5_0.linux-x86_64"]


def test_the_folder_of_an_existing_installation_is_told_from_its_program(tmp_path):
    home = tmp_path / "opt" / "telemac-mascaret"
    (home / "sources").mkdir(parents=True)
    (home / "configs").mkdir()
    found = recipes.existing_installation(
        "telemac", {"telemac": str(home / "configs" / "pysource.debian12.sh")})
    assert found == {"folder": str(tmp_path / "opt"), "removable": True,
                     "removes": str(home), "release": ""}
    stack = tmp_path / "openfoam-sediment"
    stack.mkdir()
    (stack / ".sediment-installer.json").write_text("{}")
    assert recipes.existing_installation(
        "openfoam", {"openfoam": str(stack / "shell-rc.sh")})["removable"]
    system = recipes.existing_installation(
        "openfoam", {"openfoam": "/usr/lib/openfoam/openfoam2406/etc/bashrc"})
    assert system.pop("release") in ("", "v2406")    # "" where this computer has none
    assert system == {"folder": "/usr/lib/openfoam/openfoam2406", "removable": False,
                      "removes": ""}
    visit = tmp_path / "pp" / "apps" / "visit-3.5.0-debian12" / "bin" / "visit"
    assert recipes.existing_installation("postprocessors", {"visit": str(visit)}) == {
        "folder": str(tmp_path / "pp"), "removable": True,
        "removes": str(visit.parents[1]), "release": ""}
    assert not recipes.existing_installation(
        "postprocessors", {"visit": "/usr/bin/visit"})["removable"]
    assert recipes.Options.from_dict({"reinstall": "replace"}).reinstall == "replace"


def test_a_compiler_in_usr_local_does_not_decide_what_openfoam_is_built_with(
        installers, debian, tmp_path, monkeypatch):
    """Found on the development computer: a GCC 9.4 of 2021 in /usr/local/bin came
    first on the installer's search path, and no solver could be linked against the
    packaged OpenFOAM, which is built with the system's GCC 12."""
    local, system = tmp_path / "local-bin", tmp_path / "bin"
    for folder, names in ((local, ("gcc", "gfortran", "htop")),
                          (system, ("gcc", "gfortran", "make"))):
        folder.mkdir()
        for name in names:
            (folder / name).write_text("")
    assert SHADOWED_TOOLS(local, system) == ["gcc", "gfortran"]
    assert SHADOWED_TOOLS(tmp_path / "none", system) == []
    assert recipes.clean_environment()["PATH"].startswith("/usr/bin:/bin:")

    monkeypatch.setattr(recipes, "shadowed_tools", lambda: [])
    plain = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                  visualization=False)
    assert plain.steps[0].argv[2].endswith("install.py")     # the installer as it is
    status = runner.start(plain, detach=False)
    assert status["state"] == "succeeded", status
    receipt = json.loads((tmp_path / "target" / "receipt.json").read_text())
    assert receipt["path"].startswith("/usr/local/bin:")

    monkeypatch.setattr(recipes, "shadowed_tools", lambda: ["gcc", "g++"])
    guarded = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                    visualization=False, folder=tmp_path / "guarded")
    assert guarded.steps[0].argv[1:4] == ["-I", "-B", "-c"]
    assert any("gcc, g++" in note for note in guarded.notes)
    # handled, and therefore a note and not a warning the user would have to act on
    assert guarded.ready
    assert _codes(guarded.findings) == {"axqua.install.compiles_openfoam"}
    status = runner.start(guarded, detach=False)
    assert status["state"] == "succeeded", status
    receipt = json.loads((tmp_path / "guarded" / "receipt.json").read_text())
    assert receipt["path"] == "/usr/bin:/bin"
    assert "--prefix" in receipt["argv"] and "-c" not in receipt["argv"]


def test_without_visualization_no_postprocessor_is_promised(installers, debian,
                                                            tmp_path):
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                 visualization=False)
    assert "--skip-visualization" in plan.steps[0].argv
    assert set(plan.outputs) == {"solvers.openfoam.setup_script"}


def test_visit_is_a_choice_and_the_plan_says_why_it_is_recommended(installers, debian,
                                                                   tmp_path):
    """Users may leave VisIt out; aXqua installs it unless told otherwise and says
    what it is for where somebody decides against it."""
    assert recipes.Options().visit is True
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                 visit=False)
    argv = plan.steps[0].argv
    # the installer has one switch for both programs; ParaView is a system package
    assert "--skip-visualization" in argv and "--visit-platform" not in argv
    assert set(plan.outputs) == {"solvers.openfoam.setup_script",
                                 "postprocessors.paraview"}
    assert plan.optional_outputs == ["postprocessors.paraview"]
    assert sum("recommends VisIt" in note for note in plan.notes) == 1
    assert plan.as_dict()["options"]["visit"] is False
    assert recipes.Options.from_dict(plan.as_dict()["options"]).visit is False
    # of the system packages of the postprocessors, only ParaView itself is left
    names = recipes.packages_needed("openfoam", installers, debian,
                                    recipes.Options(visit=False))
    assert names == ["build-essential", "cmake", "flex", "bison", "libopenmpi-dev",
                     "paraview"]
    # with VisIt, nothing recommends what is being installed anyway
    both = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no")
    assert not any("recommends VisIt" in note for note in both.notes)


def test_the_command_can_leave_visit_out():
    from axqua import installcli

    parser = installcli._parser()
    assert installcli._options(parser.parse_args(["plan", "openfoam"])).visit is True
    assert installcli._options(
        parser.parse_args(["plan", "openfoam", "--no-visit"])).visit is False


def test_an_installer_no_python_here_can_read_is_reported_not_started(
        installers, debian, tmp_path):
    """One version of the OpenFOAM installer needs Python 3.12; a plan finds out by
    trying, so a newer version of the installer needs no change here."""
    assert recipes.installer_python(installers) == sys.executable
    broken = installers / "OpenFOAM-installer" / "sediment_installer" / "installer.py"
    broken.write_text(broken.read_text() + "\nthis is not python (\n")
    assert recipes.installer_python(installers) is None
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no")
    assert _codes(plan.findings) >= {"axqua.install.python_too_old"}
    assert not plan.ready


def test_running_the_installers_leaves_no_files_in_their_folder(installers, debian,
                                                               tmp_path, monkeypatch):
    """A local copy of the scripts is somebody's working folder."""
    monkeypatch.setattr(recipes, "PARAVIEW", tmp_path / "none")
    before = sorted(str(path.relative_to(installers))
                    for path in installers.rglob("*"))
    for target in ("openfoam", "postprocessors"):
        plan = _plan(target, installers, debian, tmp_path, reuse_openfoam="no",
                     visualization=False, folder=tmp_path / target)
        assert runner.start(plan, detach=False)["state"] == "succeeded"
    after = sorted(str(path.relative_to(installers)) for path in installers.rglob("*"))
    assert after == before                       # no __pycache__, nothing else
    assert recipes.clean_environment()["PYTHONDONTWRITEBYTECODE"] == "1"


def test_the_installers_are_not_downloaded_twice(tmp_path, monkeypatch):
    """A commit is fetched once: the marker of a complete download is enough."""
    monkeypatch.delenv(recipes.ENV_INSTALLERS, raising=False)
    root = tmp_path / "installers"
    done = root / recipes.PINNED
    done.mkdir(parents=True)
    (done / ".axqua-installers").write_text(recipes.PINNED + "\n")
    monkeypatch.setattr(recipes, "_clone", lambda *a: pytest.fail("downloaded again"))
    monkeypatch.setattr(recipes, "_download_archive",
                        lambda *a: pytest.fail("downloaded again"))
    assert recipes.fetch_installers(recipes.Options(), root=root) == done


def test_a_failed_download_is_a_finding_with_the_way_around_it(tmp_path, monkeypatch,
                                                               debian):
    monkeypatch.delenv(recipes.ENV_INSTALLERS, raising=False)

    def offline(*_args):
        raise RuntimeError("could not resolve host")

    monkeypatch.setattr(recipes, "_clone", offline)
    monkeypatch.setattr(recipes, "_download_archive", offline)
    plan = recipes.plan("telemac", recipes.Options(folder=tmp_path / "t"), host=debian,
                        check_packages=False)
    finding = next(f for f in plan.findings if f.code == "axqua.install.no_installer")
    assert recipes.ENV_INSTALLERS in finding.remedy
    assert not plan.ready


@pytest.mark.parametrize("target", ["openfoam", "postprocessors"])
def test_openfoam_and_the_postprocessors_use_the_installer_shipped_with_axqua(
        target, tmp_path, monkeypatch, debian):
    """Reported by two users in October 2026: Olsen's site answered HTTP 502 and the
    installation stopped. The installer and Olsen's sources are shipped with aXqua, so
    neither the repository nor his site is needed."""
    monkeypatch.delenv(recipes.ENV_INSTALLERS, raising=False)
    monkeypatch.setattr(recipes, "fetch_installers",
                        lambda *a, **k: pytest.fail("the installers were downloaded"))
    plan = recipes.plan(target, recipes.Options(folder=tmp_path / "t",
                                                reuse_openfoam="no"),
                        host=debian, check_packages=False)
    assert plan.installers == recipes.BUNDLED
    assert plan.steps and all(str(recipes.BUNDLED) in " ".join(map(str, step.argv))
                              for step in plan.steps)
    assert "paraview" in plan.needed
    assert plan.as_dict()["installers"]["repository"] == "bundled with aXqua"


def test_the_shipped_installer_passes_its_own_tests():
    """Among them: every source file of Olsen is shipped with its pinned bytes and is
    taken from there without a download."""
    folder = recipes.BUNDLED / recipes.OPENFOAM_DIR
    done = subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-s",
                           "tests", "-p", "test_*.py"], cwd=folder, capture_output=True,
                          text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]


def test_the_shipped_installer_runs_with_the_python_of_debian_12():
    """Up to commit 12fcb7e the installer used an f-string that needs Python 3.12."""
    folder = recipes.BUNDLED / recipes.OPENFOAM_DIR
    old = [p for p in (shutil.which("python3.10"), shutil.which("python3.11")) if p]
    if not old:
        pytest.skip("no Python 3.10 or 3.11 on this computer")
    files = [str(f) for f in sorted(folder.rglob("*.py"))]
    probe = ("import sys\nfor name in sys.argv[1:]:\n"
             "    compile(open(name, encoding='utf-8').read(), name, 'exec')\n")
    for python in old:
        done = subprocess.run([python, "-I", "-c", probe, *files], capture_output=True,
                              text=True, timeout=120)
        assert done.returncode == 0, done.stderr


def test_a_plan_is_a_document_a_window_can_show(installers, debian, tmp_path):
    data = _plan("telemac", installers, debian, tmp_path).as_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["ready"] is True and data["title"] == "TELEMAC"
    # the command as a person would type it, with the one variable it is run with
    assert data["steps"][-1]["command"].startswith("GIT_LFS_SKIP_SMUDGE=1 /bin/bash ")
    assert data["steps"][-1]["optional"] is False
    assert data["installers"]["repository"] == recipes.REPOSITORY
    assert set(data["packages"]) == {"needed", "missing", "unavailable", "command",
                                     "elevation", "note"}


# ------------------------------------------------------------------------------- run


def test_an_installation_never_reaches_the_folders_of_the_developer(tmp_path):
    """These tests write profiles and installation records. Where they write them is
    decided by the isolation of the suite, and a test must not be able to lift it."""
    from axqua.core import profile as profiles

    home = Path.home()
    for folder in (profiles.default_path(), runner.installs_root()):
        assert home / ".config" not in folder.parents
        assert home / ".local" not in folder.parents


def test_the_isolation_survives_a_test_that_undoes_its_own_patches(monkeypatch):
    from axqua.core import profile as profiles

    before = profiles.default_path()
    monkeypatch.undo()
    assert profiles.default_path() == before


def test_an_installation_ends_in_the_profile_of_this_computer(installers, debian,
                                                              tmp_path):
    from axqua.core import profile as profiles

    assert profiles.active_path() is None       # this computer has no profile yet
    plan = _plan("telemac", installers, debian, tmp_path)
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    script = tmp_path / "target" / "telemac-mascaret" / "configs" / "pysource.debian12.sh"
    assert status["outputs"] == {"solvers.telemac.setup_script": str(script)}
    assert status["steps"] == [step.name for step in plan.steps]

    profile = profiles.load_active(strict=True)
    assert str(profile.path) == status["bound"]
    assert profile.solvers["telemac"].setup_script == script
    # the folder TELEMAC is installed in is entered with it
    assert profile.installations["telemac"] == tmp_path / "target" / "telemac-mascaret"
    # the environment was entered once: a path that merely exists would have a finding
    assert status["findings"] == []
    log = Path(status["log"]).read_text()
    assert "=== " in log and "[*] Installation finished." in log
    # each step says when it started and how long it took
    assert re.search(r"=== 1/\d+: .* \(started \d{4}-\d\d-\d\d \d\d:\d\d:\d\d\) ===", log)
    assert len(re.findall(r"^--- \d+/\d+: .*: done after \d+ s ---$", log, re.M)) == len(plan.steps)
    assert all(runner.FOOTER.match(line) for line in log.splitlines() if line.startswith("--- "))
    assert not runner.FOOTER.match("--- a/sources/telemac2d.f")       # a line of a tool stays in the message


def test_an_installation_can_leave_the_profile_alone(installers, debian, tmp_path):
    from axqua.core import profile as profiles

    plan = _plan("telemac", installers, debian, tmp_path, bind=False)
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded" and status["bound"] == ""
    assert profiles.active_path() is None


def test_a_profile_with_an_error_is_not_written_over(installers, debian, tmp_path):
    from axqua.core import profile as profiles

    path = profiles.default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("solvers: [this is not a profile\n")
    plan = _plan("telemac", installers, debian, tmp_path)
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded"       # TELEMAC is installed all the same
    assert _codes(status["findings"]) == {"axqua.install.not_bound"}
    assert "solvers.telemac.setup_script" in status["findings"][0]["remedy"]
    assert path.read_text() == "solvers: [this is not a profile\n"


def test_a_failed_installer_reports_the_end_of_its_log(installers, debian, tmp_path):
    _script(installers, 'echo "CMake Error: could not find MED"; exit 3')
    status = runner.start(_plan("telemac", installers, debian, tmp_path), detach=False)
    assert status["state"] == "failed"
    finding = status["findings"][0]
    assert finding["code"] == "axqua.install.failed"
    assert "could not find MED" in finding["message"]
    assert "exit code 3" in finding["message"]
    assert status["log"] in finding["remedy"]


def test_a_download_that_failed_after_the_retries_has_a_code_of_its_own(installers, debian, tmp_path):
    """On Windows the first OpenFOAM installation stopped after approximately 2 minutes, the read timeout of a download, and the second passed (the user, 2026-11-19)."""
    import dataclasses

    _script(installers, 'echo "Downloading OpenFOAM-v2406.tgz: 40 MiB"; '
                        'echo "ERROR: Download failed after 4 attempts: ThirdParty-v2406.tgz from '
                        'https://dl.openfoam.com/source/v2406/ThirdParty-v2406.tgz (timed out)." >&2; exit 75')
    # the OpenFOAM installer's status after its retries; the stand-in script is TELEMAC's
    plan = dataclasses.replace(_plan("telemac", installers, debian, tmp_path), target="openfoam")
    status = runner.start(plan, detach=False)
    assert status["state"] == "failed" and "could not download" in status["message"]
    finding = status["findings"][0]
    assert finding["code"] == "axqua.install.download_failed"
    assert "ThirdParty-v2406.tgz" in finding["message"] and "40 MiB" not in finding["message"]
    assert "same folder" in finding["remedy"] and status["log"] in finding["remedy"]
    # the same status of another installer, or the same words with another status, is an ordinary failure
    other = runner.start(_plan("telemac", installers, debian, tmp_path / "other"), detach=False)
    assert _codes(other["findings"]) == {"axqua.install.failed"}
    _script(installers, 'echo "ERROR: Download failed after 4 attempts: x" >&2; exit 1')
    other = runner.start(dataclasses.replace(_plan("telemac", installers, debian, tmp_path / "third"), target="openfoam"),
                         detach=False)
    assert _codes(other["findings"]) == {"axqua.install.failed"}


def test_the_runner_knows_the_exit_status_of_a_failed_download():
    vendored = (Path(__file__).resolve().parents[1] / "src" / "axqua" / "install" / "vendor" / "OpenFOAM-installer"
                / "sediment_installer" / "core.py").read_text(encoding="utf-8")
    assert f"DOWNLOAD_EXIT = {runner.DOWNLOAD_EXIT}\n" in vendored


def test_an_installer_that_claims_success_without_a_build_is_not_believed(
        installers, debian, tmp_path):
    """The TELEMAC script ends with exit code 0 when its own check of the build
    failed; it only prints a warning."""
    _script(installers, 'mkdir -p "$ROOT_DIR/telemac-mascaret/configs"\n'
                        'touch "$ROOT_DIR/telemac-mascaret/configs/pysource.debian12.sh"')
    status = runner.start(_plan("telemac", installers, debian, tmp_path), detach=False)
    assert status["state"] == "failed"
    assert _codes(status["findings"]) == {"axqua.install.output_missing"}
    assert "telemac2d" in status["findings"][0]["message"]


def test_openfoam_enters_its_own_environment_script_and_both_postprocessors(
        installers, debian, tmp_path, monkeypatch):
    from axqua.core import profile as profiles

    paraview = tmp_path / "paraview"
    paraview.write_text("#!/bin/sh\n")
    paraview.chmod(0o755)
    monkeypatch.setattr(recipes, "PARAVIEW", paraview)
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no")
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    profile = profiles.load_active(strict=True)
    target = tmp_path / "target"
    assert profile.solvers["openfoam"].setup_script == target / "shell-rc.sh"
    assert profile.postprocessors["paraview"] == paraview
    assert profile.postprocessors["visit"] == \
        target / "apps" / "visit-9.9.9-debian12" / "bin" / "visit"
    assert profile.installations["openfoam"] == target
    assert profile.installations["visit"] == target / "apps" / "visit-9.9.9-debian12"
    assert "paraview" not in profile.installations      # a program of the system
    receipt = json.loads((target / "receipt.json").read_text())
    assert "--install-system-packages" not in receipt["argv"]


def _nvhpc(root: Path) -> Path:
    """A folder laid out like the NVIDIA HPC SDK: nvc++ and the nvcc of its CUDA."""
    version = root / "Linux_x86_64" / "26.1"
    for tool in (version / "compilers" / "bin" / "nvc++", version / "cuda" / "12.9" / "bin" / "nvcc"):
        tool.parent.mkdir(parents=True, exist_ok=True)
        tool.write_text("")
    return root


def _a_gpu(monkeypatch, visible=True):
    monkeypatch.setattr(recipes, "gpu_visible", lambda timeout=15.0: (
        (True, "GPU 0: NVIDIA GeForce RTX 3060 Laptop GPU") if visible
        else (False, "nvidia-smi, which comes with the driver of the GPU, is not installed")))


def test_openfoam_is_built_for_the_gpu_only_when_asked(tmp_path, monkeypatch, debian):
    """The processor cores are the default; --gpu adds a build of its own, after the
    one for the cores, into the folder gpu of the installation (2026-12-09)."""
    monkeypatch.delenv(recipes.ENV_INSTALLERS, raising=False)
    _a_gpu(monkeypatch)
    folder = tmp_path / "openfoam-sediment-v2406"
    cores = recipes.plan("openfoam", recipes.Options(folder=folder, reuse_openfoam="no"),
                         host=debian, check_packages=False)
    assert not any("--gpu" in step.argv for step in cores.steps)
    assert "solvers.openfoam_gpu.setup_script" not in cores.outputs

    sdk = _nvhpc(tmp_path / "nvidia" / "hpc_sdk")
    plan = recipes.plan("openfoam", recipes.Options(folder=folder, reuse_openfoam="no", gpu=True,
                                                    nvhpc=sdk, jobs=4),
                        host=debian, check_packages=False)
    assert plan.ready, plan.findings
    assert [step.name for step in plan.steps] == ["Build the OpenFOAM sediment stack",
                                                  "Build OpenFOAM for the GPU"]
    build = plan.steps[1]
    assert build.optional                                   # the build for the cores stays
    assert build.argv[0] == plan.steps[0].argv[0]           # the same installer
    assert build.argv[build.argv.index("--nvhpc") + 1] == str(sdk)
    assert build.argv[build.argv.index("--prefix") + 1] == str(folder / "gpu")
    assert "--gpu-arch" not in build.argv                   # nvidia-smi tells it
    assert plan.outputs["solvers.openfoam_gpu.setup_script"] == str(folder / "gpu" / "shell-rc.sh")
    assert "solvers.openfoam_gpu.setup_script" in plan.optional_outputs
    assert "GPU" in plan.estimate and any("RTX 3060" in note for note in plan.notes)
    assert recipes.Options.from_dict(plan.options.as_dict()) == plan.options


def test_a_build_for_the_gpu_needs_the_sdk_and_a_gpu(tmp_path, monkeypatch, debian):
    monkeypatch.delenv(recipes.ENV_INSTALLERS, raising=False)
    _a_gpu(monkeypatch)
    options = dict(folder=tmp_path / "t", reuse_openfoam="no", gpu=True)

    def plan(**more):
        return recipes.plan("openfoam", recipes.Options(**{**options, **more}),
                            host=debian, check_packages=False)

    def gpu(made):          # what the plan says about the GPU (compiling v2406 aside)
        return [f for f in made.findings if f.code != "axqua.install.compiles_openfoam"]

    nothing = plan()
    assert [f.code for f in gpu(nothing)] == ["axqua.install.nvhpc_missing"]
    assert gpu(nothing)[0].subject == "install.openfoam.nvhpc" and not nothing.steps
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "no nvc++" in gpu(plan(nvhpc=empty))[0].message
    sdk = _nvhpc(tmp_path / "sdk")
    (sdk / "Linux_x86_64" / "26.1" / "cuda" / "12.9" / "bin" / "nvcc").unlink()
    assert "nvcc" in gpu(plan(nvhpc=sdk))[0].message
    twice = _nvhpc(tmp_path / "two")
    (twice / "Linux_x86_64" / "25.9" / "compilers" / "bin").mkdir(parents=True)
    (twice / "Linux_x86_64" / "25.9" / "compilers" / "bin" / "nvc++").write_text("")
    assert "several versions" in gpu(plan(nvhpc=twice))[0].message

    _a_gpu(monkeypatch, visible=False)
    good = _nvhpc(tmp_path / "good")
    blind = plan(nvhpc=good)
    assert [f.code for f in gpu(blind)] == ["axqua.install.no_gpu"] and not blind.ready
    named = plan(nvhpc=good, gpu_arch="cc86")              # a build for another computer
    assert named.ready and [f.code for f in gpu(named)] == ["axqua.install.no_gpu"]
    assert named.steps[1].argv[-2:] == ["--gpu-arch", "cc86"]
    with pytest.raises(Exception, match="compute capability"):
        recipes.Options.from_dict({"gpu_arch": "8.6"})


def test_the_build_for_the_gpu_is_entered_as_its_own_installation(
        installers, debian, tmp_path, monkeypatch):
    from axqua.core import profile as profiles

    _a_gpu(monkeypatch)
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no", gpu=True,
                 nvhpc=_nvhpc(tmp_path / "sdk"))
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    profile = profiles.load_active(strict=True)
    target = tmp_path / "target"
    assert profile.solvers["openfoam"].setup_script == target / "shell-rc.sh"
    assert profile.solvers["openfoam_gpu"].setup_script == target / "gpu" / "shell-rc.sh"
    assert profile.installations["openfoam_gpu"] == target / "gpu"


def test_a_failed_build_for_the_gpu_keeps_the_installation_for_the_cores(
        installers, debian, tmp_path, monkeypatch):
    from axqua.core import profile as profiles

    _a_gpu(monkeypatch)
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no", gpu=True,
                 nvhpc=_nvhpc(tmp_path / "broken-sdk"))
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    assert "axqua.install.step_incomplete" in _codes(status["findings"])
    profile = profiles.load_active(strict=True)
    assert profile.solvers["openfoam"].setup_script == tmp_path / "target" / "shell-rc.sh"
    assert profile.script("openfoam_gpu") is None


def test_openfoam_without_visit_enters_paraview_alone(installers, debian, tmp_path,
                                                      monkeypatch):
    from axqua.core import machine
    from axqua.core import profile as profiles

    paraview = tmp_path / "paraview"
    paraview.write_text("#!/bin/sh\n")
    paraview.chmod(0o755)
    monkeypatch.setattr(recipes, "PARAVIEW", paraview)
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                 visit=False)
    # the computer of a test may have a VisIt of its own, which a new profile would name
    monkeypatch.setattr(machine, "DISCOVERY", {})
    monkeypatch.setattr(profiles.shutil, "which", lambda _name, **_how: None)
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    assert "axqua.install.visit_missing" not in _codes(status["findings"])
    profile = profiles.load_active(strict=True)
    assert profile.postprocessors == {"paraview": paraview}
    assert not (tmp_path / "target" / "apps").exists()


def test_the_postprocessors_without_visit_are_paraview_alone(installers, debian, tmp_path,
                                                             monkeypatch):
    """ParaView is a package of the operating system. Without VisIt nothing is
    downloaded, and the installation consists of entering ParaView in the profile."""
    from axqua.core import machine
    from axqua.core import profile as profiles

    monkeypatch.setattr(recipes, "PARAVIEW", tmp_path / "no-paraview-here")
    plan = _plan("postprocessors", installers, debian, tmp_path, visit=False)
    assert plan.steps == [] and not plan.ready
    assert _codes(plan.findings) == {"axqua.install.packages_required"}
    with pytest.raises(Exception, match="system package of ParaView"):
        runner.start(plan, detach=False)

    paraview = tmp_path / "paraview"
    paraview.write_text("#!/bin/sh\n")
    paraview.chmod(0o755)
    monkeypatch.setattr(recipes, "PARAVIEW", paraview)
    plan = _plan("postprocessors", installers, debian, tmp_path, visit=False)
    assert plan.steps == [] and plan.ready and plan.findings == []
    assert plan.outputs == {"postprocessors.paraview": str(paraview)}
    assert plan.optional_outputs == []
    assert sum("recommends VisIt" in note for note in plan.notes) == 1
    assert recipes.packages_needed("postprocessors", installers, debian,
                                   recipes.Options(visit=False)) == ["paraview"]

    monkeypatch.setattr(machine, "DISCOVERY", {})
    monkeypatch.setattr(profiles.shutil, "which", lambda _name, **_how: None)
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    assert status["steps"] == [] and status["findings"] == []
    assert profiles.load_active(strict=True).postprocessors == {"paraview": paraview}
    assert not (tmp_path / "target").exists()            # nothing was installed


def test_a_program_of_a_system_package_that_is_gone_is_not_blamed_on_a_build(tmp_path):
    folder = tmp_path / "install"
    folder.mkdir()
    (folder / "plan.json").write_text(json.dumps({
        "target": "postprocessors", "steps": [], "options": {"bind": False},
        "optional_outputs": [],
        "outputs": {"postprocessors.paraview": str(tmp_path / "no-paraview-here")}}))
    (folder / "status.json").write_text(json.dumps({"id": "later", "state": "queued"}))
    assert runner.execute(folder) == 1
    status = json.loads((folder / "status.json").read_text())
    assert status["state"] == "failed"
    assert _codes(status["findings"]) == {"axqua.install.output_missing"}
    assert "system packages" in status["findings"][0]["remedy"]


def test_visit_is_installed_alone_for_a_computer_that_only_runs_telemac(
        installers, debian, tmp_path, monkeypatch):
    """The postprocessors without OpenFOAM: the installer's own VisIt download, and
    ParaView only if the system package is there."""
    from axqua.core import profile as profiles

    monkeypatch.setattr(recipes, "PARAVIEW", tmp_path / "no-paraview-here")
    # the computer of a test may have a ParaView of its own on the search path
    monkeypatch.setattr(profiles.shutil, "which", lambda _name: None)
    plan = _plan("postprocessors", installers, debian, tmp_path)
    assert "axqua.install.paraview_missing" in _codes(plan.findings)
    assert plan.ready
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    assert _codes(status["findings"]) == {"axqua.install.paraview_missing"}
    profile = profiles.load_active(strict=True)
    assert profile.postprocessors["visit"].name == "visit"
    assert "paraview" not in profile.postprocessors
    assert "VisIt launcher:" in Path(status["log"]).read_text()


def test_a_missing_visit_does_not_cost_the_build_of_openfoam(installers, debian, tmp_path,
                                                             monkeypatch):
    """VisIt is an addition to the solvers. When it did not arrive where it was
    expected, the build of hours before it counted as failed and was not entered in
    the profile."""
    from axqua.core import machine
    from axqua.core import profile as profiles

    monkeypatch.setattr(recipes, "PARAVIEW", tmp_path / "no-paraview-here")
    script = installers / "OpenFOAM-installer" / "sediment_installer" / "installer.py"
    renamed = script.read_text().replace('"visit-9.9.9-"', '"VisIt_9.9.9-"')
    assert renamed != script.read_text()
    script.write_text(renamed)              # VisIt lands in a folder of another name

    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no")
    assert plan.optional_outputs == ["postprocessors.paraview", "postprocessors.visit"]
    # the computer of a test may have a ParaView or a VisIt of its own, which the new
    # profile would name
    monkeypatch.setattr(machine, "DISCOVERY", {})
    monkeypatch.setattr(profiles.shutil, "which", lambda _name, **_how: None)
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    # (the stand-in environment script is no OpenFOAM v2406, which the check also says)
    assert _codes(status["findings"]) >= {"axqua.install.paraview_missing",
                                          "axqua.install.visit_missing"}
    assert "axqua.install.output_missing" not in _codes(status["findings"])
    profile = profiles.load_active(strict=True)
    assert profile.solvers["openfoam"].setup_script == tmp_path / "target" / "shell-rc.sh"
    assert profile.postprocessors == {}


def test_for_the_postprocessors_alone_visit_is_what_has_to_arrive(installers, debian,
                                                                  tmp_path):
    package = installers / "OpenFOAM-installer" / "sediment_installer"
    (package / "visualization.py").write_text(
        "def install_visit(prefix, platform_tag, download, run):\n    return None\n")
    plan = _plan("postprocessors", installers, debian, tmp_path)
    assert plan.optional_outputs == ["postprocessors.paraview"]
    status = runner.start(plan, detach=False)
    assert status["state"] == "failed"
    assert _codes(status["findings"]) == {"axqua.install.output_missing"}
    assert "visit" in status["findings"][0]["message"]


def test_a_plan_of_an_earlier_version_keeps_its_one_addition(tmp_path):
    """A plan that does not name its additions was written before plans did, and may
    be running while aXqua is updated under it."""
    folder = tmp_path / "install"
    folder.mkdir()
    (folder / "plan.json").write_text(json.dumps({
        "target": "postprocessors", "steps": [], "options": {"bind": False},
        "outputs": {"postprocessors.paraview": str(tmp_path / "no-paraview-here")}}))
    (folder / "status.json").write_text(json.dumps({"id": "earlier", "state": "queued"}))
    assert runner.execute(folder) == 0
    status = json.loads((folder / "status.json").read_text())
    assert status["state"] == "succeeded"
    assert _codes(status["findings"]) == {"axqua.install.paraview_missing"}


def test_two_installations_that_end_together_both_reach_the_profile(
        tmp_path, fake_pysource, fake_bashrc, monkeypatch):
    """TELEMAC and OpenFOAM may be installed at once. Each ends by reading the profile,
    adding its entry and writing the profile back, and the one that wrote last
    discarded the entry of the other."""
    import threading

    from axqua.core import profile as profiles

    profiles.save(profiles.AxquaProfile(name="bench"), profiles.default_path())
    has_read, may_write = threading.Event(), threading.Event()
    load = profiles.load

    def load_and_linger(path):
        profile = load(path)
        if threading.current_thread().name == "first":
            has_read.set()
            may_write.wait(10)
        return profile

    monkeypatch.setattr(profiles, "load", load_and_linger)
    first = threading.Thread(name="first", target=runner.bind, kwargs={"probe": False},
                             args=({"solvers.telemac.setup_script": str(fake_pysource)},))
    second = threading.Thread(name="second", target=runner.bind, kwargs={"probe": False},
                              args=({"solvers.openfoam.setup_script": str(fake_bashrc)},))
    first.start()
    assert has_read.wait(10)                # the first has read the profile ...
    second.start()
    second.join(0.5)
    assert second.is_alive()                # ... so the second waits for it to write
    may_write.set()
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive()
    profile = profiles.load_active(strict=True)
    assert profile.solvers["telemac"].setup_script == fake_pysource
    assert profile.solvers["openfoam"].setup_script == fake_bashrc


def test_a_profile_that_stays_locked_is_reported_and_not_waited_for_forever(tmp_path):
    from axqua.core import profile as profiles
    from axqua.core.errors import EnvironmentError as AxquaEnvironmentError

    path = profiles.default_path()
    with runner._writing_profile(path):
        with pytest.raises(AxquaEnvironmentError, match="another process is writing"):
            with runner._writing_profile(path, wait=0.3):
                pass
    assert list(path.parent.glob(".*.lock")) == []      # released, nothing left behind


def _wait(condition, seconds=20.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.1)
    return condition()


def test_a_detached_installation_can_be_followed_and_cancelled(installers, debian,
                                                               tmp_path):
    from axqua.core.errors import EnvironmentError as AxquaEnvironmentError
    from axqua.jobs import procs

    _script(installers, 'echo "[*] compiling"; sleep 120')
    plan = _plan("telemac", installers, debian, tmp_path)
    status = runner.start(plan, detach=True)
    assert status["state"] in ("queued", "running")
    ident = status["id"]
    try:
        running = _wait(lambda: (s := runner.read(ident, lines=5)).get("child_pid")
                        and "compiling" in s.get("log_tail", "") and s)
        assert running and running["state"] == "running"
        assert running["step_name"] == plan.steps[-1].name
        assert running["pid"] != os.getpid()
        child = int(running["child_pid"])

        with pytest.raises(AxquaEnvironmentError, match="already running"):
            runner.start(plan, detach=True)     # one installation per program
        assert runner.latest("telemac", active_only=True)["id"] == ident

        done = runner.cancel(ident)
        assert done["state"] == "cancelled"
        assert _wait(lambda: not procs.pid_alive(child))
        assert runner.latest("telemac", active_only=True) is None
        # the cancelled step says so in the log, with its duration
        log = Path(runner.read(ident)["log"])
        assert _wait(lambda: re.search(r"^--- \d+/\d+: .*: cancelled after \d+ s ---$", log.read_text(), re.M))
    finally:
        runner.cancel(ident)


def test_an_installation_whose_process_is_gone_does_not_stay_running(tmp_path):
    """After a restart of the computer the status file still says "running"."""
    from axqua.jobs import procs

    folder = runner.installs_root() / "20260101-000000-telemac"
    folder.mkdir(parents=True)
    (folder / "status.json").write_text(json.dumps({
        "id": folder.name, "target": "telemac", "state": "running",
        "created": time.time() - 500, "started": time.time() - 400,
        "host": procs.host_id(), "pid": 2 ** 22 + 12345, "proc_started": 1.0,
        "steps": ["Download and build TELEMAC"], "step": 1}))
    status = runner.read(folder.name)
    assert status["state"] == "failed"
    assert _codes(status["findings"]) == {"axqua.install.interrupted"}
    # and the correction was written down, so it is found once
    assert json.loads((folder / "status.json").read_text())["state"] == "failed"
    assert runner.list_all()[0]["id"] == folder.name


def test_the_end_of_a_log_shows_what_a_progress_bar_showed_last(tmp_path):
    log = tmp_path / "install.log"
    log.write_bytes(b"line 1\n[ 10%] Building\r[ 55%] Building\r[100%] Built\nlast\n")
    assert runner.tail(log, 2) == "[100%] Built\nlast"
    assert runner.tail(tmp_path / "missing.log") == ""


# ------------------------------------------------------------------------------- CLI


def test_the_command_answers_with_one_document(installers, tmp_path, capsys,
                                               monkeypatch):
    from axqua.installcli import run_install

    monkeypatch.setenv(recipes.ENV_INSTALLERS, str(installers))
    monkeypatch.setattr(hosts, "detect", lambda **_kw: hosts.Host(
        system="linux", distro="debian", version="12", base="debian12",
        machine="x86_64", pretty="Debian GNU/Linux 12 (bookworm)"))
    monkeypatch.setattr(recipes, "packages_state", lambda names: (["gfortran"], []))

    assert run_install(["plan", "telemac", "--folder", str(tmp_path / "t"),
                        "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["ok"] and answer["command"] == "install.plan"
    assert answer["data"]["packages"]["missing"] == ["gfortran"]
    assert "gfortran" in answer["data"]["packages"]["command"]
    assert [f["code"] for f in answer["data"]["findings"]] == \
        ["axqua.install.packages_missing"]
    assert answer["data"]["ready"] is True      # a warning does not prevent starting

    assert run_install(["overview", "--json"]) == 0
    overview = json.loads(capsys.readouterr().out)["data"]
    assert [t["target"] for t in overview["targets"]] == list(recipes.TARGETS)
    assert overview["host"]["base"] == "debian12"

    assert run_install(["start", "nonsense", "--json"]) != 0
    refused = json.loads(capsys.readouterr().out)
    assert not refused["ok"] and "telemac" in refused["error"]["message"]

    assert run_install(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"] == {"installs": []}


def test_every_code_of_an_installation_is_explained_in_the_documentation():
    """A triangle in the wizard opens the documentation at the anchor of its code."""
    import re

    root = Path(__file__).resolve().parent.parent
    source = "".join(path.read_text(encoding="utf-8")
                     for path in (root / "src" / "axqua" / "install").glob("*.py"))
    codes = set(re.findall(r'"(axqua\.install\.[a-z_]+)"', source))
    assert len(codes) >= 20
    pages = "".join((root / "docs" / "troubleshooting" / name).read_text(encoding="utf-8")
                    for name in ("warnings.rst", "errors.rst"))
    missing = sorted(code for code in codes
                     if f".. _{code.replace('.', '-').replace('_', '-')}:" not in pages)
    assert missing == []


# --------------------------------------------------- the example cases of TELEMAC


DICO = """/ a dictionary in the form of TELEMAC's
NOM = 'FICHIER DE GEOMETRIE'
NOM1 = 'GEOMETRY FILE'
TYPE = CARACTERE
SUBMIT = 'T2DGEO-READ;T2DGEO;OBLIG;BIN;LIT;SELAFIN-GEOM'
/
NOM = 'FICHIER DES RESULTATS'
NOM1 = 'RESULTS FILE'
SUBMIT = 'T2DRES-READWRITE;T2DRES;OBLIG;BIN;ECR;SELAFIN'
/
NOM = 'FICHIER DU CALCUL PRECEDENT'
NOM1 = 'PREVIOUS COMPUTATION FILE'
SUBMIT = 'T2DPRE-READ;T2DPRE;FACUL;BIN;LIT;
SELAFIN'
/
NOM = 'TITRE'
NOM1 = 'TITLE'
"""


def _pointer(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("version https://git-lfs.github.com/spec/v1\n"
                    f"oid sha256:{'0' * 64}\nsize {size}\n")


@pytest.fixture
def telemac_tree(tmp_path) -> Path:
    """A TELEMAC folder after a checkout without LFS: every binary file is a pointer."""
    home = tmp_path / "telemac-mascaret"
    (home / "sources" / "telemac2d").mkdir(parents=True)
    (home / "sources" / "telemac2d" / "telemac2d.dico").write_text(DICO)
    case = home / "examples" / "telemac2d" / "gouttedo"
    for name, size in (("geo_gouttedo.slf", 4_000_000), ("ini_gouttedo.slf", 2_000_000),
                       ("f2d_gouttedo.slf", 30_000_000), ("r2d_gouttedo.slf", 9_000_000)):
        _pointer(case / name, size)
    (case / "t2d_gouttedo.cas").write_text(
        "/ a comment : GEOMETRY FILE = f2d_gouttedo.slf\n"
        "TITLE = 'gouttedo'\n"
        "GEOMETRY FILE = geo_gouttedo.slf\n"
        "RESULTS FILE = r2d_gouttedo.slf\n")
    (case / "t2d_gouttedo_suite.cas").write_text(
        "FICHIER DE GEOMETRIE : 'geo_gouttedo.slf'\n"
        "PREVIOUS COMPUTATION FILE : ini_gouttedo.slf\n"
        "RESULTS FILE : r2d_suite.slf\n")
    other = home / "examples" / "telemac2d" / "small"
    other.mkdir(parents=True)
    (other / "geo_small.slf").write_bytes(b"\x00" * 1000)        # a real file already
    (other / "t2d_small.cas").write_text("GEOMETRY FILE = geo_small.slf\n")
    _pointer(home / "documentation" / "manual.pdf", 5_000_000)
    return home


def test_telemac_itself_says_which_files_a_run_reads(telemac_tree):
    from axqua.install import telemac_examples as examples

    assert examples.read_keywords(telemac_tree) == {
        "GEOMETRY FILE", "FICHIER DE GEOMETRIE", "PREVIOUS COMPUTATION FILE",
        "FICHIER DU CALCUL PRECEDENT"}                    # not the results file
    needed = [str(path) for path in examples.needed_inputs(telemac_tree)]
    # the mesh and the state a run continues from; not the reference result, not the
    # result a run writes, not a file that is there already, not the manual
    assert needed == ["examples/telemac2d/gouttedo/geo_gouttedo.slf",
                      "examples/telemac2d/gouttedo/ini_gouttedo.slf"]
    assert examples.is_pointer(telemac_tree / needed[0])
    assert examples.pointer_size(telemac_tree / needed[0]) == 4_000_000
    assert not examples.is_pointer(telemac_tree / "examples/telemac2d/small/geo_small.slf")


def test_the_input_files_are_asked_for_as_lists_and_what_is_missing_is_named(
        telemac_tree):
    from axqua.install import telemac_examples as examples

    said, asked = [], []

    def deliver(home, paths):
        asked.append([str(path) for path in paths])
        for path in paths:
            (home / path).write_bytes(b"\x01" * 500)             # the file itself
        return None

    done = examples.fetch_inputs(telemac_tree, pull=deliver, say=said.append)
    assert done == {"wanted": 2, "fetched": 2, "megabytes": 6.0, "missing": []}
    assert len(asked) == 1 and len(asked[0]) == 2          # one request for both
    assert "2 input files of the example cases are to be downloaded (6 MB)" in said[0]
    # nothing is left to do, and the reference result is still a pointer
    assert examples.fetch_inputs(telemac_tree, pull=deliver, say=said.append)["wanted"] == 0
    assert examples.is_pointer(
        telemac_tree / "examples/telemac2d/gouttedo/f2d_gouttedo.slf")


def test_a_refused_download_is_repeated_and_then_reported(telemac_tree, monkeypatch):
    from axqua.install import telemac_examples as examples

    monkeypatch.setattr(examples.time, "sleep", lambda seconds: None)
    calls = []

    class Refused:
        stderr = "batch response: Rate limit exceeded\nerror: failed to fetch some objects"
        stdout = ""

    def refuse(home, paths):
        calls.append(len(paths))
        if len(calls) == 2:                                # the second try delivers one
            (home / paths[0]).write_bytes(b"\x01" * 500)
        return Refused()

    said = []
    done = examples.fetch_inputs(telemac_tree, pull=refuse, say=said.append, retries=2)
    assert calls == [2, 2, 1]                              # only what is still missing
    assert done["fetched"] == 1 and len(done["missing"]) == 1
    assert any("failed to fetch some objects" in line and "trying again" in line
               for line in said)


def test_the_command_tells_a_telemac_folder_from_another_one(tmp_path, capsys):
    from axqua.installcli import run_install

    assert run_install(["telemac-examples", str(tmp_path), "--json"]) != 0
    answer = json.loads(capsys.readouterr().out)
    assert "not the folder of a TELEMAC installation" in answer["error"]["message"]


# ---------------------------------------------------------- for me, or for all users


def _admin(plan) -> list[str]:
    return [step.name for step in plan.steps if step.admin]


def test_an_installation_for_me_alone_never_needs_an_administrator(installers, debian,
                                                                   tmp_path):
    for target in recipes.TARGETS:
        plan = _plan(target, installers, debian, tmp_path, reuse_openfoam="no")
        assert plan.options.scope == "user" and not _admin(plan)
        assert not any(word in ("sudo", "pkexec") for step in plan.steps
                       for word in step.argv)
    assert recipes.default_folder("openfoam") == \
        Path.home() / ".local" / "openfoam-sediment-v2406"


def test_for_all_users_an_administrator_creates_the_folder_and_takes_it_over(
        installers, debian, tmp_path):
    folder = tmp_path / "shared" / "openfoam"
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                 visualization=False, scope="system", folder=folder)
    assert plan.ready, plan.findings
    first, build, last = plan.steps
    assert first.admin and first.argv[:2] == ["/usr/bin/install", "-d"]
    assert first.argv[-1] == str(folder)
    assert not build.admin and "--prefix" in build.argv      # the build runs as the user
    assert last.admin and "chown -R root:root" in last.argv[2] and last.argv[-1] == str(folder)
    assert first.as_dict()["command"].startswith("sudo ")
    assert any("all users" in note for note in plan.notes)
    data = plan.as_dict()
    assert data["options"]["scope"] == "system"
    assert recipes.Step.from_dict(data["steps"][0]).admin
    assert recipes.default_folder("openfoam", "system") == \
        Path("/opt/openfoam-sediment-v2406")


def test_a_folder_for_all_users_must_be_one_of_its_own(installers, debian, tmp_path):
    plan = _plan("telemac", installers, debian, tmp_path, scope="system",
                 folder=Path("/opt"))
    assert "axqua.install.folder_for_all_users" in _codes(plan.findings)
    assert not plan.ready

    foreign = tmp_path / "foreign"
    (foreign / "something").mkdir(parents=True)
    foreign.chmod(0o555)
    try:
        plan = _plan("telemac", installers, debian, tmp_path, scope="system",
                     folder=foreign)
        assert "axqua.install.folder_not_writable" in _codes(plan.findings)
        # the marker of an earlier installation for all users makes it ours to take back
        foreign.chmod(0o755)
        (foreign / recipes.SYSTEM_MARKER).write_text("")
        foreign.chmod(0o555)
        plan = _plan("telemac", installers, debian, tmp_path, scope="system",
                     folder=foreign)
        assert plan.ready and plan.steps[0].argv[:2] == ["/bin/chown", "-R"]
    finally:
        foreign.chmod(0o755)


def test_the_administrator_steps_run_before_and_after_the_build(
        installers, debian, tmp_path, monkeypatch):
    calls = tmp_path / "elevated.txt"
    record = ("import json, sys\n"
              f"open({str(calls)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n")
    monkeypatch.setattr(runner, "elevated",
                        lambda argv, interactive: [sys.executable, "-c", record, *argv])
    folder = tmp_path / "shared" / "openfoam"
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                 visualization=False, scope="system", folder=folder, bind=False)
    status = runner.start(plan, detach=False)
    assert status["state"] == "succeeded", status
    done = [json.loads(line) for line in calls.read_text().splitlines()]
    assert [argv[0] for argv in done] == ["/usr/bin/install", "/bin/sh"]
    assert (folder / "receipt.json").is_file()                # built in between


def test_without_a_way_to_ask_for_the_password_nothing_is_built(
        installers, debian, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "elevated", lambda argv, interactive: None)
    folder = tmp_path / "shared" / "openfoam"
    plan = _plan("openfoam", installers, debian, tmp_path, reuse_openfoam="no",
                 visualization=False, scope="system", folder=folder, bind=False)
    status = runner.start(plan, detach=False)
    assert status["state"] == "failed"
    finding = next(f for f in status["findings"] if f["code"] == "axqua.install.needs_admin")
    assert "--foreground" in finding["remedy"] and str(folder) in finding["remedy"]
    assert not (folder / "receipt.json").exists()


def test_a_terminal_asks_with_sudo_and_the_desktop_with_pkexec(monkeypatch):
    monkeypatch.setattr(runner.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(recipes, "elevation", lambda: "pkexec")
    assert runner.elevated(["/bin/true"], interactive=True) == ["sudo", "--", "/bin/true"]
    assert runner.elevated(["/bin/true"], interactive=False) == ["pkexec", "/bin/true"]
    monkeypatch.setattr(recipes, "elevation", lambda: "")
    assert runner.elevated(["/bin/true"], interactive=False) is None


def test_installer_steps_run_in_english_whatever_the_computer_is_set_to(monkeypatch):
    """apt's answers are parsed in English, and a German system writes them in German (review of 2026-11-06)."""
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    monkeypatch.setenv("LANGUAGE", "de_DE:de")
    env = recipes.clean_environment()
    assert env["LANG"] == env["LC_ALL"] == "C.UTF-8"
    assert "LANGUAGE" not in env


# ---- aXqua's changes to TELEMAC and its build for the GPU (2026-12-11) ----------------
@pytest.fixture
def helper(installers):
    """The installer repository since 2026-12-11: both TELEMAC installers source
    telemac-axqua/axqua_telemac.sh, which applies aXqua's changes and builds for the GPU."""
    (installers / "telemac-axqua").mkdir()
    (installers / "telemac-axqua" / "axqua_telemac.sh").write_text("# sourced\n")
    return installers


def _graphics(monkeypatch, vendor="nvidia", usable=True, arch="cc86", compiler=None):
    from axqua.install import gpu
    card = gpu.Card(vendor=vendor, name="Test GPU", driver="nvidia" if vendor == "nvidia" else "amdgpu",
                    usable=usable, arch=arch, driver_version="580.82.07",
                    why="" if usable else "it cannot compute")
    monkeypatch.setattr(gpu, "detect", lambda **kw: card)
    monkeypatch.setattr(gpu, "find_compiler",
                        lambda vendor, folder=None: Path(compiler) if compiler else None)
    return card


def test_aXquas_changes_to_telemac_ship_with_axqua():
    """The patch is aXqua's (GPL-3.0, as TELEMAC), made for the TELEMAC it installs."""
    from axqua.install import TELEMAC_TAG
    patch = recipes.telemac_patch(TELEMAC_TAG)
    head = patch.read_text(encoding="utf-8")[:3000]
    assert patch.is_file() and "v9.1.2" in head and "GPL" in head
    assert (patch.parent / "LICENSE.txt").is_file()


def test_telemac_is_installed_with_axquas_changes_and_tells_where_it_computes(
        helper, debian, tmp_path, monkeypatch):
    _graphics(monkeypatch, vendor="none", usable=False)
    plan = _plan("telemac", helper, debian, tmp_path)
    build = plan.steps[-1].argv
    assert plan.ready and not plan.findings
    assert build[build.index("--fv-patch") + 1] == str(recipes.telemac_patch("v9.1.2"))
    assert build[build.index("--gpu") + 1] == "off"
    assert not any(step.name == "Build TELEMAC for the GPU" for step in plan.steps)
    assert recipes.TELEMAC_DEFAULT_NOTE in plan.notes
    assert any("not built for the GPU" in note for note in plan.notes)


def test_telemac_is_built_for_the_gpu_when_a_card_and_a_compiler_are_there(
        helper, debian, tmp_path, monkeypatch):
    sdk = tmp_path / "hpc_sdk" / "Linux_x86_64" / "25.11"
    _graphics(monkeypatch, compiler=sdk)
    plan = _plan("telemac", helper, debian, tmp_path)
    step = plan.steps[-1]
    assert step.name == "Build TELEMAC for the GPU" and step.optional
    assert step.argv[step.argv.index("--gpu-only"):] == [
        "--gpu-only", "--gpu", "nvidia", "--nvhpc", str(sdk), "--gpu-arch", "cc86"]
    script = tmp_path / "target" / "telemac-mascaret" / "configs" / "pysource.debian12-gpu.sh"
    assert plan.outputs["solvers.telemac_gpu.setup_script"] == str(script)
    assert "solvers.telemac_gpu.setup_script" in plan.optional_outputs
    assert recipes.TELEMAC_DEFAULT_NOTE in plan.notes


def test_an_amd_build_is_said_to_run_on_one_process(helper, debian, tmp_path, monkeypatch):
    _graphics(monkeypatch, vendor="amd", arch="gfx1100", compiler=tmp_path / "amd" / "drop")
    plan = _plan("telemac", helper, debian, tmp_path)
    step = plan.steps[-1]
    assert step.argv[step.argv.index("--gpu-only"):] == [
        "--gpu-only", "--gpu", "amd", "--amdflang", str(tmp_path / "amd" / "drop"),
        "--gpu-arch", "gfx1100"]
    assert any("one process" in note for note in plan.notes)


def test_without_a_compiler_the_plan_names_the_wizard_and_with_yes_it_refuses(
        helper, debian, tmp_path, monkeypatch):
    _graphics(monkeypatch)
    plan = _plan("telemac", helper, debian, tmp_path)
    assert plan.ready and any("gpu-compiler" in note for note in plan.notes)
    plan = _plan("telemac", helper, debian, tmp_path, telemac_gpu="yes")
    assert not plan.ready and [f.code for f in plan.findings] == ["axqua.install.no_gpu"]


def test_no_gpu_and_stock_leave_the_card_alone(helper, debian, tmp_path, monkeypatch):
    from axqua.install import gpu
    monkeypatch.setattr(gpu, "detect", lambda **kw: pytest.fail("the card was asked"))
    plan = _plan("telemac", helper, debian, tmp_path, telemac_gpu="no")
    assert "--fv-patch" in plan.steps[-1].argv and plan.ready
    plan = _plan("telemac", helper, debian, tmp_path, stock=True)
    assert "--stock" in plan.steps[-1].argv and "--fv-patch" not in plan.steps[-1].argv
    assert plan.ready and any("as released" in note for note in plan.notes)


def test_a_gpu_build_that_cannot_be_made_is_an_error_when_asked_for(
        helper, debian, tmp_path, monkeypatch):
    """--gpu with --stock, or with a version that has no patch of aXqua, installed the
    build for the cores and dropped the one for the GPU without a word (review of
    2026-12-12)."""
    _graphics(monkeypatch, compiler=tmp_path / "sdk")
    plan = _plan("telemac", helper, debian, tmp_path, stock=True, telemac_gpu="yes")
    assert not plan.ready and [f.code for f in plan.findings] == ["axqua.install.no_gpu"]
    assert "--stock" in plan.findings[0].remedy
    plan = _plan("telemac", helper, debian, tmp_path, tag="v9.1.1", telemac_gpu="yes")
    assert not plan.ready and [f.code for f in plan.findings] == ["axqua.install.no_gpu"]
    plan = _plan("telemac", helper, debian, tmp_path, tag="v9.1.1")
    assert plan.ready                                   # auto: as released, as before


def test_the_build_for_the_gpu_alone_needs_the_space_of_that_build(
        helper, debian, tmp_path, monkeypatch):
    _graphics(monkeypatch, compiler=tmp_path / "sdk")
    home = tmp_path / "target" / "telemac-mascaret"
    (home / "sources" / "telemac2d").mkdir(parents=True)
    (home / "sources" / "telemac2d" / "fv_gpu.f").write_text("")
    monkeypatch.setattr(recipes, "_free_gb", lambda folder: 8.0)
    plan = _plan("telemac", helper, debian, tmp_path, gpu_only=True)
    assert plan.ready and not plan.findings
    monkeypatch.setattr(recipes, "_free_gb", lambda folder: 2.0)
    plan = _plan("telemac", helper, debian, tmp_path, gpu_only=True)
    assert [f.code for f in plan.findings] == ["axqua.install.little_space"]
    assert "about 4 GiB" in plan.findings[0].message


def test_scripts_without_the_helper_install_telemac_as_released(installers, debian, tmp_path):
    plan = _plan("telemac", installers, debian, tmp_path)
    assert plan.ready and "--fv-patch" not in plan.steps[-1].argv
    plan = _plan("telemac", installers, debian, tmp_path, telemac_gpu="yes")
    assert not plan.ready and plan.findings[0].code == "axqua.install.no_installer"


def test_the_build_for_the_gpu_is_added_to_an_installation_with_axquas_changes(
        helper, debian, tmp_path, monkeypatch):
    sdk = tmp_path / "sdk"
    _graphics(monkeypatch, compiler=sdk)
    home = tmp_path / "target" / "telemac-mascaret"
    (home / "sources" / "telemac2d").mkdir(parents=True)
    plan = _plan("telemac", helper, debian, tmp_path, gpu_only=True)
    assert not plan.ready and "without aXqua's changes" in plan.findings[0].message
    (home / "sources" / "telemac2d" / "fv_gpu.f").write_text("")
    plan = _plan("telemac", helper, debian, tmp_path, gpu_only=True)
    assert plan.ready and [s.name for s in plan.steps] == ["Build TELEMAC for the GPU"]
    assert not plan.steps[0].optional and plan.expects == [
        str(home / "builds" / "*-gpu" / "bin" / "telemac2d")]
    plan = _plan("telemac", helper, debian, tmp_path, gpu_only=True, reinstall="replace")
    assert plan.findings[0].code == "axqua.install.gpu_only_replace"


def test_the_compiler_wizard_installs_into_the_users_folder_after_the_license(
        debian, tmp_path, monkeypatch):
    _graphics(monkeypatch)
    folder = tmp_path / "sdk"
    plan = _plan("gpu-compiler", None, debian, tmp_path, nvhpc=folder)
    assert not plan.ready and [f.code for f in plan.findings] == ["axqua.install.license"]
    assert "docs.nvidia.com/hpc-sdk/eula" in plan.findings[0].message
    plan = _plan("gpu-compiler", None, debian, tmp_path, nvhpc=folder, accept_license=True)
    assert plan.ready
    argv = plan.steps[0].argv
    assert argv[1:6] == ["-B", "-m", "axqua.install.gpu", "install", "nvidia"]
    assert argv[argv.index("--folder") + 1] == str(folder)
    assert "cuda_13.0" in argv[argv.index("--url") + 1]
    assert not any("sudo" in word or "pkexec" in word for word in argv)


def test_the_compiler_wizard_refuses_what_it_cannot_do(debian, tmp_path, monkeypatch):
    _graphics(monkeypatch)
    plan = _plan("gpu-compiler", None, debian, tmp_path, scope="system", accept_license=True)
    assert plan.findings[0].code == "axqua.install.compiler_for_you"
    _graphics(monkeypatch, vendor="intel", usable=False)
    plan = _plan("gpu-compiler", None, debian, tmp_path, accept_license=True)
    assert not plan.ready and plan.findings[0].code == "axqua.install.no_gpu"
    _graphics(monkeypatch, usable=False)
    plan = _plan("gpu-compiler", None, debian, tmp_path, accept_license=True)
    assert plan.findings[0].code == "axqua.install.gpu_driver"


def test_a_compiler_that_is_there_is_not_downloaded_again(debian, tmp_path, monkeypatch):
    _graphics(monkeypatch, compiler=tmp_path / "hpc_sdk" / "Linux_x86_64" / "25.11")
    plan = _plan("gpu-compiler", None, debian, tmp_path)
    assert not plan.steps and not plan.findings          # nothing to do, and no error
    assert any("there already" in note for note in plan.notes)


def test_the_command_chooses_the_build_for_the_gpu_and_the_changes():
    from axqua import installcli

    parser = installcli._parser()

    def options(*words):
        return installcli._options(parser.parse_args(["plan", "telemac", *words]))

    assert (options().telemac_gpu, options().stock) == ("auto", False)
    assert options("--no-gpu").telemac_gpu == "no"
    assert options("--gpu").telemac_gpu == "yes"
    assert options("--stock").stock is True
    assert options("--gpu-only").gpu_only is True
    assert str(options("--amdflang", "/opt/amd").amdflang) == "/opt/amd"
    assert installcli._options(parser.parse_args(
        ["plan", "gpu-compiler", "--accept-license"])).accept_license is True


# ---- aXqua's own correction of the suspended sediment (2026-12-24) ---------------------
def test_the_sediment_is_corrected_before_the_scripts_and_without_them(installers, helper, debian, tmp_path, monkeypatch):
    """The patch does not depend on the installer scripts: a step of aXqua's own before them, also for scripts that know no patches."""
    from axqua.install import TELEMAC_TAG
    _graphics(monkeypatch, vendor="none", usable=False)
    patch = str(recipes.telemac_sediment_patch(TELEMAC_TAG))
    for older in (False, True):
        if older:
            (installers / "telemac-axqua" / "axqua_telemac.sh").unlink()
        plan = _plan("telemac", installers, debian, tmp_path)
        names = [" ".join(step.argv) for step in plan.steps]
        own = next(i for i, argv in enumerate(names) if "axqua.install.telemac_source" in argv)
        assert patch in names[own] and own < next(i for i, argv in enumerate(names) if "telemac_debian12_installer.sh" in argv)
        assert patch not in " ".join(names[own + 1:]) and any("axqua-sediment" in note for note in plan.notes)
    plan = _plan("telemac", installers, debian, tmp_path, stock=True)
    assert not any("telemac_source" in " ".join(step.argv) for step in plan.steps) and recipes.SEDIMENT_STOCK_NOTE in plan.notes
    plan = _plan("telemac", installers, debian, tmp_path, tag="v9.0.0")          # no patch for it: aXqua corrects each run
    assert not any("telemac_source" in " ".join(step.argv) for step in plan.steps) and recipes.SEDIMENT_STOCK_NOTE in plan.notes


def test_the_sources_are_downloaded_and_corrected_once(telemac_repository, tmp_path, monkeypatch, capfd):
    import subprocess

    from axqua.install import TELEMAC_TAG, telemac_source
    from axqua.solvers.telemac import gaia_coupling
    from test_gaia_coupling import SOURCES

    monkeypatch.setenv("TELEMAC_REPO", str(telemac_repository))
    home, patch = tmp_path / "opt" / "telemac-mascaret", tmp_path / "sediment.patch"
    folder = home / "sources" / "telemac2d"
    corrected = {name: gaia_coupling.patched(name, text) for name, text in SOURCES.items()}
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(telemac_repository), str(work)], check=True)
    for name, text in corrected.items():
        (work / "sources" / "telemac2d" / name).write_text(text)
    patch.write_text(subprocess.run(["git", "-C", str(work), "diff"], check=True, capture_output=True, text=True).stdout)
    arguments = ["--home", str(home), "--tag", TELEMAC_TAG, "--patch", str(patch)]

    (home / ".git").mkdir(parents=True)                                           # what an interrupted download leaves
    for message in ("Changes applied", "already"):
        assert telemac_source.main(arguments) == 0 and message in capfd.readouterr().out
        assert {name: (folder / name).read_text() for name in SOURCES} == corrected
    # an installation of another version is brought to this one first
    subprocess.run(["git", "-C", str(home), "checkout", "-q", "--", "."], check=True)
    subprocess.run(["git", "-C", str(home), "checkout", "-q", "HEAD~0", "--detach"], check=True)
    subprocess.run(["git", "-C", str(home), "checkout", "-q", "origin/HEAD"], check=True)
    assert not telemac_source.at_tag("git", home, TELEMAC_TAG)
    assert telemac_source.main(arguments) == 0 and telemac_source.at_tag("git", home, TELEMAC_TAG)
    assert (folder / gaia_coupling.BALANCE).read_text() == corrected[gaia_coupling.BALANCE]
    # a file that somebody else changed there: TELEMAC is built without the correction
    (folder / gaia_coupling.BALANCE).write_text("      END\n")
    assert telemac_source.main(arguments) == 0 and "does not fit" in capfd.readouterr().out
    assert (folder / gaia_coupling.BALANCE).read_text() == "      END\n"
    other = tmp_path / "documents"
    other.mkdir()
    (other / "thesis.txt").write_text("mine")
    assert telemac_source.main(["--home", str(other), "--tag", TELEMAC_TAG]) == 2 and (other / "thesis.txt").is_file()
