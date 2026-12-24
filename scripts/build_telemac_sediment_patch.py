#!/usr/bin/env python3
"""Write aXqua's patch of the suspended sediment in TELEMAC-2D's finite volumes from the lines of :mod:`axqua.solvers.telemac.gaia_coupling`.

The same lines go into a case whose TELEMAC does not have the patch, so they are written once, there, and this script makes the patch from them::

    python scripts/build_telemac_sediment_patch.py ~/opt/telemac-fv

The argument is a Git clone of TELEMAC that has the tag. Nothing in it is changed.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from axqua.install import TELEMAC_TAG  # noqa: E402
from axqua.install.recipes import telemac_sediment_patch  # noqa: E402
from axqua.solvers.telemac import gaia_coupling  # noqa: E402

HEAD = """\
aXqua's correction of the suspended sediment in the finite volumes of TELEMAC-2D,
coupled with GAIA.

Up to {tag}, INIT_TRAC applies the erosion and the settling of a suspended class
explicitly. Where the class settles through more than the water depth in one time step,
more is deposited than the water contains: the concentration becomes negative, changes
its sign from step to step and grows until the run stops. Below HMIN, nothing settles at
all, so a film that soaks into the soil concentrates its sediment without a limit. And
FV_BALANCE gives the bed the settling velocity times the concentration at the end of the
step, while the water lost that at its start.

The correction divides both terms by 1 + W*DT/H, the implicit form, lets the sediment
settle below HMIN and stay at the surface where the water soaks in, and gives the bed
what the water loses.

Base: TELEMAC {tag} (https://gitlab.pam-retd.fr/otm/telemac-mascaret, tag {tag})
Made by scripts/build_telemac_sediment_patch.py of aXqua from
axqua.solvers.telemac.gaia_coupling. It does not depend on axqua-fv-{tag}.patch and
fits with it and without it, in any order.
Apply in the folder of a {tag} checkout with:  git apply <this file>

TELEMAC is free software under the GNU General Public License v3 (GPL-3.0); so is this
change. No warranty.
"""


def _blob(text: str) -> str:
    data = text.encode("latin-1")
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("telemac", type=Path, help="a Git clone of TELEMAC")
    p.add_argument("--tag", default=TELEMAC_TAG)
    args = p.parse_args(argv)
    parts = [HEAD.format(tag=args.tag)]
    for name, folder in sorted(gaia_coupling.SOURCES.items()):
        path = f"sources/{folder}/{name}"
        before = subprocess.run(["git", "-C", str(args.telemac), "show", f"{args.tag}:{path}"], check=True, capture_output=True).stdout.decode("latin-1")
        after = gaia_coupling.patched(name, before)
        if after is None:
            print(f"{path} of {args.tag} does not have the lines the correction looks for", file=sys.stderr)
            return 1
        lines = difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True), f"a/{path}", f"b/{path}")
        parts.append(f"diff --git a/{path} b/{path}\nindex {_blob(before)}..{_blob(after)} 100644\n" + "".join(lines))
    out = telemac_sediment_patch(args.tag)
    out.write_text("\n".join([parts[0], "".join(parts[1:])]), encoding="latin-1", newline="\n")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
