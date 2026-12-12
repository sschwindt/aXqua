"""The graphics card, the compiler for it, and the wizard that installs one (axqua.install.gpu).

The user's order of 2026-12-11: TELEMAC is built for the GPU with a compiler that is
there; when none is, a wizard installs the NVIDIA HPC SDK (NVIDIA cards) or AMD's
amdflang (AMD cards) into the user's own folder, after a detector told the card. Nothing
here reads the graphics card of the test computer or reaches the internet: the card is a
folder laid out like ``/sys``, the downloads are local files.
"""
from __future__ import annotations

import hashlib
import sys
import tarfile
from pathlib import Path

import pytest

from axqua.install import gpu


def _card(sys_root: Path, name: str, vendor: str, driver: str = "",
          cls: str = "0x030000") -> None:
    device = sys_root / "bus" / "pci" / "devices" / name
    device.mkdir(parents=True)
    (device / "class").write_text(cls + "\n")
    (device / "vendor").write_text(vendor + "\n")
    if driver:
        target = sys_root / "bus" / "pci" / "drivers" / driver
        target.mkdir(parents=True, exist_ok=True)
        (device / "driver").symlink_to(target)


def _smi(tmp_path: Path, answer: str, code: int = 0) -> str:
    script = tmp_path / "nvidia-smi"
    script.write_text(f"#!/bin/sh\necho '{answer}'\nexit {code}\n")
    script.chmod(0o755)
    return str(script)


def _amd_topology(sys_root: Path, version: int) -> None:
    node = sys_root / "class" / "kfd" / "kfd" / "topology" / "nodes" / "1"
    node.mkdir(parents=True)
    (node / "properties").write_text(f"cpu_cores_count 0\ngfx_target_version {version}\n")


@pytest.fixture
def sys_root(tmp_path):
    root = tmp_path / "sys"
    root.mkdir()
    return root


@pytest.fixture
def dev(tmp_path):
    folder = tmp_path / "dev"
    folder.mkdir()
    return folder


def test_an_nvidia_card_is_told_by_nvidia_smi(sys_root, dev, tmp_path):
    _card(sys_root, "0000:01:00.0", "0x10de", "nvidia")
    smi = _smi(tmp_path, "NVIDIA GeForce RTX 3060 Laptop GPU, 8.6, 580.196.07")
    card = gpu.detect(sys_root=sys_root, smi=smi, dev=dev)
    assert (card.vendor, card.usable, card.arch, card.driver_version) == (
        "nvidia", True, "cc86", "580.196.07")
    assert card.describe() == "NVIDIA GeForce RTX 3060 Laptop GPU (cc86)"


def test_a_laptop_with_an_intel_unit_and_an_nvidia_card_builds_for_the_card(sys_root, dev,
                                                                           tmp_path):
    _card(sys_root, "0000:00:02.0", "0x8086", "i915")
    _card(sys_root, "0000:01:00.0", "0x10de", "nvidia", cls="0x030200")
    smi = _smi(tmp_path, "NVIDIA RTX A2000, 8.6, 535.54.03")
    assert gpu.detect(sys_root=sys_root, smi=smi, dev=dev).vendor == "nvidia"


def test_the_nouveau_driver_cannot_compute(sys_root, dev, tmp_path):
    _card(sys_root, "0000:01:00.0", "0x10de", "nouveau")
    card = gpu.detect(sys_root=sys_root, smi=None, dev=dev)
    assert card.vendor == "nvidia" and not card.usable and "nouveau" in card.why


def test_an_nvidia_card_without_its_driver_says_who_installs_it(sys_root, dev, tmp_path,
                                                                monkeypatch):
    _card(sys_root, "0000:01:00.0", "0x10de")
    monkeypatch.setattr(gpu, "_smi", lambda root: None)
    card = gpu.detect(sys_root=sys_root, dev=dev)
    assert not card.usable and "administrator" in card.why


def test_an_amd_card_is_told_by_its_compute_driver(sys_root, dev):
    _card(sys_root, "0000:03:00.0", "0x1002", "amdgpu")
    _amd_topology(sys_root, 110000)
    (dev / "kfd").write_text("")
    card = gpu.detect(sys_root=sys_root, smi=None, dev=dev)
    assert (card.vendor, card.usable, card.arch) == ("amd", True, "gfx1100")
    assert gpu.amd_family(card.arch) == "gfx110X"


def test_an_amd_card_without_kfd_cannot_compute(sys_root, dev):
    _card(sys_root, "0000:03:00.0", "0x1002", "amdgpu")
    _amd_topology(sys_root, 90010)
    card = gpu.detect(sys_root=sys_root, smi=None, dev=dev)
    assert card.arch == "gfx90a" and not card.usable and "/dev/kfd" in card.why


def test_a_computer_with_an_intel_unit_only_gets_no_build_for_the_gpu(sys_root, dev):
    _card(sys_root, "0000:00:02.0", "0x8086", "i915")
    card = gpu.detect(sys_root=sys_root, smi=None, dev=dev)
    assert card.vendor == "intel" and not card.usable and "NVIDIA and AMD" in card.why
    assert gpu.compiler_download(card)[0] is None


def test_no_card_at_all(sys_root, dev):
    card = gpu.detect(sys_root=sys_root, smi=None, dev=dev)
    assert card.vendor == "none" and not card.usable and card.why == "no graphics card found"


def test_wsl_has_the_nvidia_card_of_windows(sys_root, dev, tmp_path):
    (dev / "dxg").write_text("")
    smi = _smi(tmp_path, "NVIDIA GeForce RTX 4070, 8.9, 581.42")
    card = gpu.detect(sys_root=sys_root, smi=smi, dev=dev)
    assert (card.vendor, card.driver, card.arch, card.usable) == ("nvidia", "wsl", "cc89", True)


@pytest.mark.parametrize("arch, family", [("gfx1030", "gfx103X"), ("gfx1101", "gfx110X"),
                                          ("gfx1151", "gfx1151"), ("gfx1201", "gfx120X"),
                                          ("gfx942", "gfx94X"), ("gfx906", None), ("", None)])
def test_amds_drop_covers_its_families_only(arch, family):
    assert gpu.amd_family(arch) == family


@pytest.mark.parametrize("driver, key", [("580.196.07", "cuda_13.0"), ("535.54.03", "cuda_multi"),
                                         ("470.239.06", None)])
def test_the_sdk_follows_the_driver(driver, key):
    card = gpu.Card(vendor="nvidia", name="x", usable=True, arch="cc86", driver_version=driver)
    download, why = gpu.compiler_download(card)
    if key is None:
        assert download is None and "525" in why
    else:
        assert download.url == gpu.NVHPC_DOWNLOADS[key][0]
        assert download.url.startswith("https://developer.download.nvidia.com/hpc-sdk/25.11/")


def test_the_amd_download_is_the_drop_of_the_family():
    card = gpu.Card(vendor="amd", name="x", usable=True, arch="gfx1100")
    download, _ = gpu.compiler_download(card)
    assert "gfx110X" in download.url and download.md5 == gpu.AMD_MD5["gfx110X"]
    assert download.url.startswith("https://repo.radeon.com/rocm/misc/flang/")


def _file(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def test_the_sdk_is_found_in_its_version_folder_not_its_year_link(tmp_path):
    """NVIDIA links Linux_x86_64/2025 to 25.11; the build bakes the folder into the
    environment script, so it must be the version, and the newest."""
    platform = tmp_path / "hpc_sdk" / "Linux_x86_64"
    _file(platform / "24.9" / "compilers" / "bin" / "nvfortran")
    _file(platform / "25.11" / "compilers" / "bin" / "nvfortran")
    (platform / "2025").symlink_to(platform / "25.11")
    for named in (tmp_path, tmp_path / "hpc_sdk", platform, platform / "25.11"):
        assert gpu.find_compiler("nvidia", named) == (platform / "25.11").resolve()


def test_amdflang_is_found_in_the_folder_of_the_drop(tmp_path):
    drop = tmp_path / "amd" / "therock-afar-23.2.1-gfx110X-7.13.0-7357b5084b"
    _file(drop / "bin" / "amdflang")
    _file(drop / "lib" / "llvm" / "bin" / "amdflang")
    (drop / "llvm").symlink_to(drop / "lib" / "llvm")
    assert gpu.find_compiler("amd", tmp_path / "amd") == drop.resolve()
    assert gpu.find_compiler("amd", drop) == drop.resolve()


def test_a_named_folder_is_the_only_place_searched(tmp_path, monkeypatch):
    _file(tmp_path / "sdk" / "Linux_x86_64" / "25.11" / "compilers" / "bin" / "nvfortran")
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(gpu, "NVHPC_ROOTS", (str(tmp_path / "sdk"),))
    assert gpu.find_compiler("nvidia", empty) is None
    assert gpu.find_compiler("nvidia") is not None


def _archive(tmp_path: Path, name: str, files: dict[str, str]) -> tuple[str, str, int]:
    source = tmp_path / "archive-source"
    for relative, text in files.items():
        path = source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)
    archive = tmp_path / "served" / name
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "w:gz") as bundle:
        for relative in files:
            bundle.add(source / relative, arcname=relative)
    data = archive.read_bytes()
    return archive.as_uri(), hashlib.md5(data).hexdigest(), len(data)


def test_amdflang_is_unpacked_into_its_folder_and_the_archive_removed(tmp_path):
    url, md5, size = _archive(tmp_path, "therock-afar-x.tar.gz", {
        "therock-afar-x/bin/amdflang": "#!/bin/sh\n",
        "therock-afar-x/lib/llvm/bin/amdflang": "#!/bin/sh\n"})
    folder = tmp_path / "opt" / "amd"
    found = gpu.install("amd", folder, url, md5, size)
    assert found == (folder / "therock-afar-x").resolve()
    assert not list((tmp_path / "opt" / ".axqua-downloads").glob("*.tar.gz"))


def test_the_sdk_is_installed_by_nvidias_installer_for_this_user_without_questions(tmp_path):
    install = ('#!/bin/sh\n'
               'test "$NVHPC_SILENT" = true && test "$NVHPC_INSTALL_TYPE" = single || exit 3\n'
               'bin="$NVHPC_INSTALL_DIR/Linux_x86_64/25.11/compilers/bin"\n'
               'mkdir -p "$bin" && printf "#!/bin/sh\\n" > "$bin/nvfortran" && chmod +x "$bin/nvfortran"\n')
    url, md5, size = _archive(tmp_path, "nvhpc_2025_2511_Linux_x86_64_cuda_13.0.tar.gz",
                              {"nvhpc_2025_2511_Linux_x86_64_cuda_13.0/install": install})
    folder = tmp_path / "opt" / "nvidia" / "hpc_sdk"
    found = gpu.install("nvidia", folder, url, md5, size)
    assert found == (folder / "Linux_x86_64" / "25.11").resolve()
    assert not (tmp_path / "opt" / "nvidia" / ".axqua-downloads" / "nvhpc-installer").exists()


def test_a_download_that_does_not_match_its_sum_is_refused(tmp_path):
    url, md5, size = _archive(tmp_path, "drop.tar.gz", {"drop/bin/amdflang": "x"})
    with pytest.raises(RuntimeError, match="MD5"):
        gpu.install("amd", tmp_path / "opt" / "amd", url, "0" * 32, size)
    assert not (tmp_path / "opt" / "amd").exists()


def test_the_step_reports_a_failure_as_its_exit_status(tmp_path, capsys):
    url, md5, size = _archive(tmp_path, "drop.tar.gz", {"drop/README": "no compiler"})
    code = gpu.main(["install", "amd", "--folder", str(tmp_path / "amd"), "--url", url,
                     "--md5", md5, "--size", str(size)])
    assert code == 1 and "no compiler is found" in capsys.readouterr().err


def test_the_detector_needs_nothing_but_the_standard_library():
    """It runs inside WSL from the Windows folder of aXqua (see install/CLAUDE.md)."""
    import ast

    tree = ast.parse(Path(gpu.__file__).read_text(encoding="utf-8"))
    modules = {alias.name.split(".")[0] for node in ast.walk(tree)
               if isinstance(node, ast.Import) for alias in node.names}
    modules |= {node.module.split(".")[0] for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module and node.level == 0}
    assert modules - set(sys.stdlib_module_names) - {"__future__"} == set()
