"""The sources of TELEMAC before the installer compiles them: download and aXqua's own correction.

The installer scripts download TELEMAC, apply the changes they are given and compile it in one go. aXqua's correction of the suspended sediment (:func:`axqua.install.recipes.telemac_sediment_patch`) shall not depend on them: this step runs before them, downloads the sources as they would and applies the correction, and the scripts then find the folder and compile what is in it. In an installation that exists, only the correction is applied and the scripts compile it again.

A correction that does not fit is said and left out, and TELEMAC is built without it: aXqua then corrects every run in the folder of its case (:mod:`axqua.solvers.telemac.gaia_coupling`).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

#: Where TELEMAC comes from, unless the variable ``TELEMAC_REPO`` of the installer scripts names a copy.
REPOSITORY = "https://gitlab.pam-retd.fr/otm/telemac-mascaret.git"


def complete(home: Path) -> bool:
    """Whether *home* has the source code of TELEMAC."""
    return (home / "CMakeLists.txt").is_file() and (home / "sources").is_dir() and (home / "scripts").is_dir()


def apply_patch(git: str | None, home: Path, patch: Path, env: dict | None = None) -> int:
    """Apply *patch* to the sources in *home*: changes that are there already are kept, and a patch that does not fit leaves the sources as they are, with a message, because TELEMAC builds and runs without it."""
    if git is None or not Path(patch).is_file():
        print(f"{Path(patch).name} was not applied to TELEMAC: {'no Git' if git is None else patch} is missing. TELEMAC is built without it.", flush=True)
        return 0
    base = [git, "-c", "core.autocrlf=false", "apply"]

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([*base, *args, str(patch)], cwd=home, env=env, capture_output=True, text=True)

    if run("-R", "--check").returncode == 0:
        print(f"The changes of {patch.name} are in the sources of TELEMAC already.", flush=True)
        return 0
    if run("--check").returncode != 0:
        print(f"{patch.name} does not fit the sources in {home}; TELEMAC is built without it.", flush=True)
        return 0
    done = run("--whitespace=nowarn")
    if done.returncode:
        print(done.stderr, flush=True)
        return done.returncode
    print(f"Changes applied to TELEMAC: {patch.name}", flush=True)
    return 0


def fetch(git: str, home: Path, tag: str) -> int:
    """Download the sources of *tag* into *home*, as the installer scripts do (all versions, so that they can change to another one), unless they are there."""
    if complete(home):
        print(f"The source code of TELEMAC is in {home} already and is kept.", flush=True)
        return 0
    if home.exists():
        left = {p.name for p in home.iterdir()}
        if left - {".git"}:
            print(f"{home} exists and is not the source code of TELEMAC; aXqua does not write into it. Select another folder, or remove this one.", flush=True)
            return 2
        shutil.rmtree(home)                       # an interrupted download
    home.parent.mkdir(parents=True, exist_ok=True)
    for argv in ([git, "clone", "--no-checkout", os.environ.get("TELEMAC_REPO") or REPOSITORY, str(home)], [git, "-C", str(home), "checkout", tag]):
        print("$ " + " ".join(argv), flush=True)
        code = subprocess.run(argv).returncode
        if code:
            print("The download failed. When the server of TELEMAC does not answer (HTTP 502 or 504), start the installation again later.", flush=True)
            return code
    return 0


def at_tag(git: str, home: Path, tag: str) -> bool:
    """Whether the sources in *home* are those of *tag*, whatever was changed in them since."""
    def commit(name: str) -> str:
        return subprocess.run([git, "-C", str(home), "rev-parse", "--verify", "--quiet", name], capture_output=True, text=True).stdout.strip()

    return bool(commit("HEAD^{commit}")) and commit("HEAD^{commit}") == commit(f"{tag}^{{commit}}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m axqua.install.telemac_source", description=__doc__.split("\n")[0])
    p.add_argument("--home", type=Path, required=True, help="the folder telemac-mascaret")
    p.add_argument("--tag", required=True)
    p.add_argument("--patch", type=Path, action="append", default=[], help="changes to apply")
    args = p.parse_args(argv)
    git = shutil.which("git")
    if git is None:
        print("Git is not installed.", flush=True)
        return 2
    code = fetch(git, args.home, args.tag)
    if code:
        return code
    if not at_tag(git, args.home, args.tag):
        # an installation of another version: the scripts change to the tag too, and Git refuses where a file with changes differs between the two
        subprocess.run([git, "-C", str(args.home), "fetch", "--tags"])
        subprocess.run([git, "-C", str(args.home), "checkout", args.tag])
        if not at_tag(git, args.home, args.tag):
            print(f"The sources in {args.home} are not those of {args.tag}; aXqua's correction is not applied to them. Remove the folder to install {args.tag} with it.", flush=True)
            return 0
    for patch in args.patch:
        code = apply_patch(git, args.home, patch)
        if code:
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
