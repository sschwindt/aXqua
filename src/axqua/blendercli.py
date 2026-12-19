"""``axqua blender``: the objects of a Blender model as the geometry of a case (:mod:`axqua.blender`).

``axqua blender <case-file> <model.blend>``            write the parts and show the role of each object
``axqua blender <case-file> <model.blend> --apply``    also enter them in the case file

The button *Blender* of the plugin beside the setting *Parts* calls it with ``--json``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from axqua.jobcli import _common, _setup_logging, emit, fail, parse_args


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua blender",
        description="Read a Blender model with Blender and write each object as a part of the "
                    "geometry of a case (STL files under user-sources/cad/). The name of an "
                    "object or of its collection says what it is: bed, wall, pier, abutment, "
                    "deck, inflow, outflow, roi or ignore.")
    p.add_argument("case", type=Path, help="the case file")
    p.add_argument("model", type=Path, help="the Blender file (.blend)")
    p.add_argument("-o", "--out", type=Path, default=None,
                   help="the folder of the parts (default: user-sources/cad/<name of the model> "
                        "beside the case file)")
    p.add_argument("--blender", type=Path, default=None, help="the program, where aXqua does not find it")
    p.add_argument("--apply", action="store_true", help="enter the parts in the case file")
    return _common(p)


def run_blender(argv: list[str]) -> int:
    args = parse_args(_parser(), argv, "blender")
    _setup_logging(args)
    try:
        from axqua import blender
        from axqua.core.casecheck import read_raw

        case = args.case.expanduser().resolve()
        epsg = (read_raw(case).get("project") or {}).get("crs_epsg")
        folder = args.out or case.parent / blender.FOLDER / args.model.stem
        model = blender.read_model(args.model, folder, program=args.blender, epsg=int(epsg) if epsg else None)
        data = {"model": str(model.path), "folder": str(Path(folder).resolve()), "parts": blender.case_parts(model, case.parent),
                "dx": model.dx, "dy": model.dy, "epsg": model.epsg, "notes": model.notes, "applied": bool(args.apply),
                "objects": [{key: item.get(key) for key in ("name", "role", "role_from", "collections", "triangles", "low", "high")} for item in model.objects]}
        lines = model.lines()
        if args.apply:
            backup = blender.enter_in_case(case, model)
            data["backup"] = str(backup) if backup else ""
            lines.append(f"entered in {case}" + (f"; the file from before is {backup}" if backup else ""))
        else:
            lines.append("add --apply to enter the parts in the case file")
        return emit("blender", data, as_json=args.as_json, lines=lines)
    except Exception as exc:  # noqa: BLE001
        return fail("blender", exc, as_json=args.as_json, verbose=args.verbose)
