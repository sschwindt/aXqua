"""``axqua structures``: the layer of the structures of a case, ready to draw in.

``axqua structures <case-file>``      create the GeoPackage with its two empty layers

The button *Draw* of the plugin beside the setting *Structures* calls it with ``--json``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from axqua.jobcli import _common, _setup_logging, emit, fail, parse_args


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua structures",
        description="Create the GeoPackage for the dams, weirs, walls, buildings, bridges and "
                    "culverts of a case, with one empty layer for polygons and one for lines and "
                    "with all columns. An existing file keeps its features and only gets what it "
                    "lacks.")
    p.add_argument("case", type=Path, help="the case file")
    p.add_argument("-o", "--out", type=Path, default=None,
                   help="the GeoPackage (default: geodata.structures of the case, else "
                        "user-sources/geodata/structure.gpkg beside the case file)")
    return _common(p)


def run_structures(argv: list[str]) -> int:
    args = parse_args(_parser(), argv, "structures")
    _setup_logging(args)
    try:
        from axqua.config import load_config
        from axqua.core import structures

        case = args.case.expanduser().resolve()
        cfg = load_config(case)
        path = args.out or cfg.geodata.structures or case.parent / structures.TEMPLATE
        created = structures.write_layers(path, cfg.crs_epsg, cfg.structures)
        data = {"path": str(Path(path).resolve()), "created": created,
                "layers": {structures.AREAS: "Polygon", structures.LINES: "LineString"},
                "type_field": cfg.structures.type_field,
                "types": {structures.AREAS: list(structures.AREA_TYPES),
                          structures.LINES: list(structures.LINE_TYPES)}}
        lines = [f"{data['path']}: " + (f"created {', '.join(created)}" if created
                                        else "has both layers already")]
        if cfg.geodata.structures is None:
            lines.append("enter it as geodata.structures in the case file")
        return emit("structures", data, as_json=args.as_json, lines=lines)
    except Exception as exc:  # noqa: BLE001
        return fail("structures", exc, as_json=args.as_json, verbose=args.verbose)
