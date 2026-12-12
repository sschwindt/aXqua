"""``install.py --gpu`` without a GPU, an NVIDIA SDK, OpenFOAM or the network.

Added by aXqua (VENDORED.md). What runs here: the compiler rule written for the GPU,
the NVIDIA HPC SDK found in its folders, the GPU read from a stand-in nvidia-smi, the
build command and the launchers of the GPU stack executed with a stand-in OpenFOAM, and
the pinned checkout of OpenFOAM's GPU branch fetched from a local repository.
"""
from __future__ import annotations

import argparse
import io
import os
from contextlib import redirect_stdout
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from sediment_installer import core, gpu, installer  # noqa: E402

BASH = shutil.which("bash") if os.name != "nt" else None
GIT = shutil.which("git")
ABI = gpu.OPENFOAM_GPU_ABI

BRANCH_RULE = """#------------------------------------------------------------------------------
# Nvidia compiler
#------------------------------------------------------------------------------
SUFFIXES   += .C .cc .cpp .cxx

CC         := nvc++$(COMPILER_VERSION) -std=c++17 -stdpar=multicore  -gpu=cc90,cuda12.6,mem:unified,managed -DFOAM_OFFLOAD -DFOAM_USE_UMPIRE -DHAVE_NTX

c++ARCH    :=
c++OPT     := -O2
"""

FAKE_BASHRC = r'''# A stand-in for the bashrc of the GPU branch: no OpenFOAM.
export WM_PROJECT_DIR="${BASH_SOURCE[0]%/etc/bashrc}"
export WM_PROJECT_VERSION=v2606
export WM_OPTIONS=linux64Nvidia-gpuDPInt32Opt
export FOAM_TEST_COMPILER_SEEN="$(command -v nvc++ || echo none)"
foamEtcFile() { printf '2606\n'; }
export -f foamEtcFile
'''


def _args(**kw):
    defaults = dict(prefix=installer.parser().get_default("prefix"), jobs=2,
                    install_system_packages=False, reuse_openfoam=None, source_cache=None,
                    rebuild_core=False, visit_platform=None, skip_visualization=False,
                    examples=False, smoke_test=False, dry_run=False, gpu=True, nvhpc=None,
                    gpu_arch=None, gpu_memory=None)
    defaults.update(kw)
    return argparse.Namespace(**defaults)


class CompilerRuleTests(unittest.TestCase):
    def test_the_one_cc_line_compiles_for_this_gpu_and_nothing_else_changes(self):
        rule = gpu.compiler_rule(BRANCH_RULE, "cc86", "managed")
        before, after = BRANCH_RULE.splitlines(), rule.splitlines()
        changed = [(a, b) for a, b in zip(before, after) if a != b]
        self.assertEqual(len(before), len(after))
        self.assertEqual(len(changed), 1)
        line = changed[0][1]
        for flag in ("-stdpar=gpu", "-gpu=cc86,mem:managed", "-DFOAM_OFFLOAD", "-DFOAM_USE_UMPIRE"):
            self.assertIn(flag, line)
        self.assertNotIn("multicore", line)
        self.assertNotIn("cc90", line)
        self.assertIn("mem:unified", gpu.compiler_rule(BRANCH_RULE, "cc90", "unified"))

    def test_an_unknown_gpu_or_rule_is_refused(self):
        for arch, memory in (("86", "managed"), ("sm_86", "managed"), ("cc86", "pinned"), (None, "managed")):
            with self.subTest(arch=arch, memory=memory), self.assertRaises(core.InstallError):
                gpu.compiler_rule(BRANCH_RULE, arch, memory)
        with self.assertRaises(core.InstallError):
            gpu.compiler_rule(BRANCH_RULE + "CC := g++\n", "cc86", "managed")
        with self.assertRaises(core.InstallError):
            gpu.compiler_rule("c++OPT := -O2\n", "cc86", "managed")


class SdkTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / "hpc_sdk"

    def make(self, version="24.9", nvcc="compilers"):
        base = self.root / "Linux_x86_64" / version
        (base / "compilers/bin").mkdir(parents=True)
        (base / "compilers/lib").mkdir()
        (base / "compilers/bin/nvc++").touch()
        folder = base / ("compilers/bin" if nvcc == "compilers" else "cuda/12.6/bin")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "nvcc").touch()
        return base

    def test_the_sdk_is_found_from_any_of_its_folders(self):
        base = self.make()
        for start in (self.root, base, base / "compilers", base / "compilers/bin"):
            with self.subTest(start=start):
                binary, library, nvcc = gpu.nvhpc_tools(start)
                self.assertEqual(binary, base / "compilers/bin")
                self.assertEqual(library, base / "compilers/lib")
                self.assertEqual(nvcc, base / "compilers/bin/nvcc")

    def test_nvcc_of_the_cuda_of_the_sdk_serves_too(self):
        base = self.make(nvcc="cuda")
        self.assertEqual(gpu.nvhpc_tools(self.root)[2], base / "cuda/12.6/bin/nvcc")

    def test_two_versions_are_a_choice_the_installer_does_not_make(self):
        self.make("24.9")
        self.make("25.1")
        with self.assertRaisesRegex(core.InstallError, "Several nvc"):
            gpu.nvhpc_tools(self.root)
        self.assertEqual(gpu.nvhpc_tools(self.root / "Linux_x86_64/25.1")[0].parent.parent.name, "25.1")

    def test_the_year_link_of_the_sdk_is_one_version(self):
        """NVIDIA's installer links Linux_x86_64/2025 to 25.11 (the SDK 25.11, 2026-12-11)."""
        base = self.make("25.11")
        (self.root / "Linux_x86_64" / "2025").symlink_to("25.11")
        binary, _, nvcc = gpu.nvhpc_tools(self.root)
        self.assertEqual(binary, base / "compilers/bin")
        self.assertEqual(nvcc, base / "compilers/bin/nvcc")

    def test_no_sdk_and_no_cuda_are_said(self):
        with self.assertRaisesRegex(core.InstallError, "not found"):
            gpu.nvhpc_tools(self.root)
        self.root.mkdir()
        with self.assertRaisesRegex(core.InstallError, "No nvc"):
            gpu.nvhpc_tools(self.root)
        base = self.make()
        (base / "compilers/bin/nvcc").unlink()
        with self.assertRaisesRegex(core.InstallError, "No nvcc"):
            gpu.nvhpc_tools(self.root)


@unittest.skipUnless(BASH, "needs bash for the stand-in nvidia-smi")
class DetectGpuTests(unittest.TestCase):
    def smi(self, mode):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        program = Path(directory) / "nvidia-smi"
        program.write_text(
            "#!/bin/bash\n"
            'if [[ "$1" == -q ]]; then printf "    Addressing Mode                    : %s\\n" ' + mode + "\n"
            'else printf "NVIDIA GeForce RTX 3060 Laptop GPU, 8.6\\n"; fi\n')
        program.chmod(0o755)
        return str(program)

    def test_the_laptop_gpu_needs_managed_memory(self):
        self.assertEqual(gpu.detect_gpu(self.smi("None")),
                         ("cc86", "managed", "NVIDIA GeForce RTX 3060 Laptop GPU"))

    def test_hmm_and_ats_allow_unified_memory(self):
        for mode in ("HMM", "ATS"):
            with self.subTest(mode=mode):
                self.assertEqual(gpu.detect_gpu(self.smi(mode))[:2], ("cc86", "unified"))

    def test_without_nvidia_smi_the_gpu_must_be_named(self):
        with mock.patch.object(gpu.shutil, "which", return_value=None):
            self.assertEqual(gpu.detect_gpu()[:2], (None, None))
            args = _args(nvhpc=Path("/sdk"))
            with self.assertRaisesRegex(core.InstallError, "--gpu-arch"):
                gpu._settle(args)
            args = _args(gpu_arch="cc75")
            gpu._settle(args)
            self.assertEqual((args.gpu_arch, args.gpu_memory, args.prefix), ("cc75", "managed", gpu.PREFIX))


class CommandTests(unittest.TestCase):
    def chain(self):
        return gpu.toolchain(_args(gpu_arch="cc86", gpu_memory="managed"),
                             (Path("/sdk/$(x) bin"), Path("/sdk/lib"), Path("/sdk/bin/nvcc")))

    def test_the_build_command_of_the_gpu_takes_the_sdk_as_arguments(self):
        with mock.patch.object(installer, "capture", return_value="") as capture:
            installer.foam_command(Path("/p/etc/bashrc"), Path("/x"), ["wmake"], 4,
                                   capture_output=True, toolchain=self.chain())
        command = capture.call_args.args[0]
        script = command[4]
        self.assertIn("WM_COMPILER=Nvidia-gpu", script)
        self.assertIn("== 2606 ]]", script)
        self.assertIn(f"== {ABI} ]]", script)
        self.assertIn("shift 5", script)
        self.assertNotIn("/sdk", script)                     # user paths only as arguments
        self.assertLess(script.index('export PATH="$toolbin'), script.index('source "$bashrc"'))
        self.assertEqual(command[5:], ["foam-build", "/p/etc/bashrc", "/x", "4", "/sdk/$(x) bin",
                                       "/sdk/lib", "wmake"])

    def test_the_build_command_of_the_cores_is_unchanged(self):
        with mock.patch.object(installer, "capture", return_value="") as capture:
            installer.foam_command(Path("/p/etc/bashrc"), Path("/x"), ["wmake"], 4, capture_output=True)
        script = capture.call_args.args[0][4]
        self.assertIn("WM_COMPILER=Gcc", script)
        self.assertIn("shift 3", script)
        self.assertNotIn("toolbin", script)

    def test_another_gpu_or_sdk_is_another_installation(self):
        cpu = installer.identity(_args(gpu=False))
        one = installer.identity(_args(gpu_arch="cc86", gpu_memory="managed", nvhpc=Path("/a")))
        self.assertNotEqual(cpu, one)
        self.assertNotEqual(one, installer.identity(_args(gpu_arch="cc89", gpu_memory="managed",
                                                          nvhpc=Path("/a"))))
        self.assertNotEqual(one, installer.identity(_args(gpu_arch="cc86", gpu_memory="managed",
                                                          nvhpc=Path("/b"))))

    def test_the_options_and_the_plan_of_the_gpu(self):
        args = installer.parser().parse_args(["--gpu", "--nvhpc", "/sdk", "--gpu-arch", "cc86", "--dry-run"])
        self.assertTrue(args.gpu)
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(core, "run") as run:
            self.assertEqual(installer.main(["--gpu", "--nvhpc", "/sdk", "--dry-run"]), 0)
        run.assert_not_called()
        self.assertIn("Plan (GPU)", out.getvalue())
        self.assertIn(str(gpu.PREFIX), out.getvalue())
        self.assertIn("nothing of NVIDIA is installed", out.getvalue())

    @unittest.skipUnless(sys.platform == "linux" and hasattr(os, "geteuid") and os.geteuid() != 0,
                         "the checks before the SDK run on Linux as a user")
    def test_the_gpu_build_needs_the_sdk_and_its_own_openfoam(self):
        with self.assertRaisesRegex(core.InstallError, "--nvhpc"):
            installer.install(_args())
        with self.assertRaisesRegex(core.InstallError, "--reuse-openfoam"):
            installer.install(_args(reuse_openfoam=Path("/opt/openfoam/etc/bashrc")))


@unittest.skipUnless(BASH and os.name != "nt", "needs a Linux bash")
class GpuShellTests(unittest.TestCase):
    """The build command and the launchers, run with a stand-in OpenFOAM and SDK."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = Path(self.directory.name)
        self.prefix = base / "prefix"
        self.bashrc = base / "OpenFOAM-gpu/etc/bashrc"
        self.bashrc.parent.mkdir(parents=True)
        self.bashrc.write_text(FAKE_BASHRC, encoding="utf-8", newline="\n")
        self.sdk = base / "sdk/compilers/bin"
        self.sdk.mkdir(parents=True)
        (self.sdk / "nvc++").write_text("#!/bin/bash\necho nvc++ 24.9\n")
        (self.sdk / "nvc++").chmod(0o755)
        self.chain = gpu.toolchain(_args(gpu_arch="cc86", gpu_memory="managed"),
                                   (self.sdk, self.sdk.parent / "lib", self.sdk / "nvcc"))

    def run_bash(self, command, env=None):
        environment = {"HOME": os.environ.get("HOME", "/tmp"), "PATH": "/usr/bin:/bin"}
        environment.update(env or {})
        return subprocess.run(command, env=environment, capture_output=True, text=True, timeout=20)

    def test_the_build_command_enters_openfoam_with_the_compiler_of_the_gpu_on_the_path(self):
        def through_bash(command, env=None, cwd=None, log=None):
            result = self.run_bash([BASH, *command[1:]])
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        with mock.patch.object(installer, "capture", side_effect=through_bash):
            out = installer.foam_command(self.bashrc, self.prefix, [
                "/bin/bash", "-c", 'printf "%s|%s|%s\\n" "$FOAM_TEST_COMPILER_SEEN" '
                                   '"${LD_LIBRARY_PATH%%:*}" "$FOAM_USER_LIBBIN"'],
                2, capture_output=True, toolchain=self.chain)
        seen, library, user = out.split("|")
        self.assertEqual(seen, str(self.sdk / "nvc++"))     # found while OpenFOAM was entered
        self.assertEqual(user, str(self.prefix / "user/platforms" / ABI / "lib"))
        self.assertTrue(library)

    def solver(self):
        installer.write_launchers(self.prefix, self.bashrc, None, 2, toolchain=self.chain)
        binary = self.prefix / "user/platforms" / ABI / "bin/sediDriftFoam2"
        binary.parent.mkdir(parents=True)
        binary.write_text('#!/bin/bash\nprintf "cvd=%s pool=%s\\n" "${CUDA_VISIBLE_DEVICES-unset}" '
                          '"$FOAM_MEMORY_POOL"\n')
        binary.chmod(0o755)
        return str(self.prefix / "bin/sediDriftFoam2")

    def test_the_launcher_passes_the_gpu_and_the_pool_of_the_caller(self):
        launcher = self.solver()
        result = self.run_bash([BASH, launcher],
                               {"CUDA_VISIBLE_DEVICES": "1", "FOAM_MEMORY_POOL": "device; size=64"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "cvd=1 pool=device; size=64")

    def test_without_a_choice_every_gpu_is_visible_and_the_pool_is_managed(self):
        launcher = self.solver()
        result = self.run_bash([BASH, launcher])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"cvd=unset pool={gpu.MEMORY_POOL}")

    def test_the_startup_script_names_the_gpu_build(self):
        installer.write_launchers(self.prefix, self.bashrc, None, 2, toolchain=self.chain)
        result = self.run_bash([BASH, "--noprofile", "--norc", "-c",
                                'source "$1" && printf "%s\\n" "$WM_OPTIONS" "$FOAM_MEMORY_POOL"',
                                "startup", str(self.prefix / "shell-rc.sh")])
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.strip().splitlines()
        self.assertIn("for the GPU (cc86, mem:managed)", lines[0])
        self.assertEqual(lines[1:], [ABI, gpu.MEMORY_POOL])


@unittest.skipUnless(GIT and os.name != "nt", "needs git")
class CheckoutTests(unittest.TestCase):
    """The pinned checkout, fetched from a local repository instead of GitLab."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = Path(self.directory.name)
        env = {"HOME": str(base), "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"}
        work = base / "upstream"
        (work / "wmake/rules/General/Nvidia-gpu").mkdir(parents=True)
        (work / "etc").mkdir()
        (work / gpu.RULE).write_text(BRANCH_RULE)
        (work / "etc/bashrc").write_text("# bashrc\n")

        def git(*argv, cwd=work):
            return subprocess.run(["git", *argv], cwd=cwd, env=env, check=True,
                                  capture_output=True, text=True).stdout.strip()

        git("init", "-q")
        git("-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "branch")
        sha = git("rev-parse", "HEAD")
        bare = base / "remote.git"
        git("clone", "-q", "--bare", str(work), str(bare), cwd=base)
        git("config", "uploadpack.allowReachableSHA1InWant", "true", cwd=bare)
        self.prefix = base / "prefix"
        for name, value in (("OPENFOAM_GPU_REPO", "file://" + str(bare)), ("OPENFOAM_GPU_SHA", sha)):
            patcher = mock.patch.object(gpu, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(gpu, "clean_environment", return_value=env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fetch(self, arch="cc86"):
        with redirect_stdout(io.StringIO()):
            return gpu.fetch_openfoam(self.prefix, arch, "managed")

    def test_the_branch_is_checked_out_with_the_rule_of_this_gpu(self):
        bashrc = self.fetch()
        source = bashrc.parent.parent
        self.assertEqual(source, self.prefix / "src/OpenFOAM-gpu")
        self.assertIn("-gpu=cc86,mem:managed", (source / gpu.RULE).read_text())
        self.assertIn("WM_COMPILER=Nvidia-gpu", (source / "etc/prefs.sh").read_text())
        self.assertEqual(self.fetch(), bashrc)                    # resumes

    def test_a_checkout_for_another_gpu_or_with_edits_is_preserved(self):
        bashrc = self.fetch()
        with self.assertRaisesRegex(core.InstallError, "another GPU"):
            self.fetch("cc89")
        (bashrc.parent / "bashrc").write_text("# edited\n")
        with self.assertRaisesRegex(core.InstallError, "Edited OpenFOAM sources"):
            self.fetch()


if __name__ == "__main__":
    unittest.main()
