"""The OpenCFD release of an installation (--openfoam-version); no network, no OpenFOAM."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sediment_installer import core, installer  # noqa: E402


def _openfoam(base: Path, api: str) -> Path:
    """An OpenCFD installation as its packages lay it out: etc/bashrc and META-INFO/api-info."""
    root = base / f"openfoam{api}"
    (root / "etc").mkdir(parents=True)
    (root / "etc/bashrc").write_text("# stand-in\n")
    (root / "META-INFO").mkdir()
    (root / "META-INFO/api-info").write_text(f"api={api}\npatch=0\n")
    return root / "etc/bashrc"


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.base = Path(self.scratch.name)

    def args(self, *argv):
        return installer.parser().parse_args(list(argv))

    def test_the_default_is_v2406_in_its_own_folder(self):
        args = self.args()
        self.assertEqual(installer.resolve_release(args), "v2406")
        self.assertEqual(args.prefix, Path.home() / ".local/openfoam-sediment-v2406")
        self.assertIs(installer.toolchain_for("v2406"), installer.CPU)

    def test_v2606_has_its_own_folder_archives_and_api(self):
        args = self.args("--openfoam-version", "v2606")
        self.assertEqual(installer.resolve_release(args), "v2606")
        self.assertEqual(args.prefix, Path.home() / ".local/openfoam-sediment-v2606")
        self.assertEqual(set(installer.RELEASES["v2606"]), {"OpenFOAM-v2606", "ThirdParty-v2606"})
        chain = installer.toolchain_for("v2606")
        self.assertEqual((chain.api, chain.compiler, chain.abi), ("2606", "Gcc", installer.CPU.abi))
        self.assertIn("== 2606 ]]", installer._foam_script(chain))
        self.assertIn("== 2406 ]]", installer._foam_script(installer.CPU))

    def test_a_named_prefix_is_kept(self):
        args = self.args("--openfoam-version", "v2606", "--prefix", str(self.base / "here"))
        installer.resolve_release(args)
        self.assertEqual(args.prefix, self.base / "here")

    def test_the_release_of_an_existing_openfoam_is_read_from_it(self):
        bashrc = _openfoam(self.base, "2606")
        self.assertEqual(installer.release_of(bashrc), "v2606")
        args = self.args("--reuse-openfoam", str(bashrc))
        self.assertEqual(installer.resolve_release(args), "v2606")
        self.assertEqual(args.prefix, Path.home() / ".local/openfoam-sediment-v2606")

    def test_an_existing_openfoam_without_api_info_is_the_default_release(self):
        bashrc = self.base / "OpenFOAM-v2406/etc/bashrc"
        bashrc.parent.mkdir(parents=True)
        bashrc.write_text("# stand-in\n")
        self.assertIsNone(installer.release_of(bashrc))
        self.assertEqual(installer.resolve_release(self.args("--reuse-openfoam", str(bashrc))), "v2406")

    def test_an_existing_openfoam_of_another_release_than_asked_is_refused(self):
        bashrc = _openfoam(self.base, "2606")
        args = self.args("--reuse-openfoam", str(bashrc), "--openfoam-version", "v2406")
        with self.assertRaisesRegex(core.InstallError, "names OpenFOAM v2606, not v2406"):
            installer.resolve_release(args)

    def test_an_existing_openfoam_of_an_unknown_release_is_refused(self):
        bashrc = _openfoam(self.base, "2512")
        with self.assertRaisesRegex(core.InstallError, "v2512 is not supported; supported are v2406, v2606"):
            installer.resolve_release(self.args("--reuse-openfoam", str(bashrc)))

    def test_main_reports_a_refused_release_without_a_traceback(self):
        bashrc = _openfoam(self.base, "2512")
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(installer.main(["--reuse-openfoam", str(bashrc), "--dry-run"]), 1)
        self.assertIn("ERROR: OpenFOAM v2512 is not supported", err.getvalue())

    def test_another_release_is_another_installation(self):
        def identity(*argv):
            return installer.identity(self.args("--prefix", str(self.base / "p"), *argv))
        self.assertNotEqual(identity(), identity("--openfoam-version", "v2606"))
        self.assertEqual(identity(), identity("--openfoam-version", "v2406"))

    def test_the_gpu_build_keeps_its_own_prefix(self):
        args = self.args("--gpu")
        installer.resolve_release(args)
        self.assertIsNone(args.prefix)

    def test_the_sources_of_v2606_unpack_to_their_own_folder(self):
        prefix = self.base / "stack"
        artifacts, payloads = {}, {}
        for root in installer.RELEASES["v2606"]:
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w:gz") as tar:
                member = tarfile.TarInfo(root + "/etc/bashrc")
                member.size = 3
                tar.addfile(member, io.BytesIO(b"x\n\n"))
            payloads[root] = stream.getvalue()
            artifacts[root] = ("https://example.invalid/" + root, hashlib.sha256(payloads[root]).hexdigest())

        def download(url, digest, destination):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payloads[destination.name.removesuffix(".tgz")])
            return destination

        with mock.patch.object(installer, "checked_download", side_effect=download):
            bashrc = installer.acquire_core(prefix, None, artifacts)
        self.assertEqual(bashrc, prefix / "src/OpenFOAM-v2606/etc/bashrc")
        self.assertTrue((prefix / "src/ThirdParty-v2606/etc/bashrc").is_file())

    def test_third_party_alone_has_no_bashrc(self):
        prefix = self.base / "stack"
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w:gz") as tar:
            member = tarfile.TarInfo("ThirdParty-v2606/README")
            member.size = 0
            tar.addfile(member, io.BytesIO(b""))
        payload = stream.getvalue()

        def download(url, digest, destination):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)
            return destination

        artifacts = {"ThirdParty-v2606": ("https://example.invalid/tp", hashlib.sha256(payload).hexdigest())}
        with mock.patch.object(installer, "checked_download", side_effect=download):
            self.assertIsNone(installer.acquire_core(prefix, None, artifacts))


if __name__ == "__main__":
    unittest.main()
