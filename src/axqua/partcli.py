"""``axqua part``: the outline of an OpenFOAM model that computes a part of the reach.

``axqua part <case-file>``            cut a part of the reach out around the structures
``axqua part <case-file> --show``     where the water crosses the outline the case names already

The button *Around structures* of the plugin beside the setting *Outline of the OpenFOAM model* calls it with ``--json``.
"""

from __future__ import annotations

import argparse
import copy
from pathlib import Path

from axqua.jobcli import _common, _setup_logging, emit, fail, parse_args

#: Where the outline is written, beside the case file.
OUTLINE = "user-sources/geodata/openfoam-outline.gpkg"
#: The layer of the outline, and its column with the checksum of what aXqua drew (:func:`_mark`).
LAYER, MARK = "outline", "Drawn by aXqua"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua part",
        description="Cut a part of the reach out around the structures of a case for its OpenFOAM model, and list where "
                    "the water of the steady 2D result enters and leaves it. The case file is not changed.")
    p.add_argument("case", type=Path, help="the case file")
    p.add_argument("--upstream", type=float, default=None, help="length above the structures in meters, along the centerline (default: 20 water depths or twice the width of the channel)")
    p.add_argument("--downstream", type=float, default=None, help="length below the structures in meters")
    p.add_argument("-o", "--out", type=Path, default=None, help=f"the GeoPackage of the outline (default: {OUTLINE} beside the case file)")
    p.add_argument("--show", action="store_true", help="evaluate the outline that the case names (openfoam.roi) and write nothing")
    return _common(p)


def _mark(outline) -> str:
    """What tells an outline that aXqua drew from one that was changed since: a checksum of its corners to the millimeter."""
    import hashlib

    import shapely

    return hashlib.sha256(shapely.set_precision(outline, 0.001).normalize().wkb).hexdigest()[:16]


def write_outline(path: Path, outline, epsg: int) -> Path | None:
    """Write *outline* as the only layer of the GeoPackage *path*. An outline there that aXqua did not draw, or that was changed in QGIS since, is copied beside it first; returns that copy. A file with other layers is refused, because aXqua reads the first layer of the file (``openfoam.roi``)."""
    import shutil
    from datetime import datetime

    import geopandas as gpd

    from axqua.core.errors import ConfigError
    from axqua.core.structures import _list_layers

    kept = None
    if path.suffix.lower() != ".gpkg":
        raise ConfigError(f"{path.name} is no GeoPackage", subject=str(path), remedy="Choose a file name that ends with .gpkg.")
    if path.is_file():
        layers = _list_layers(path)
        others = [name for name in layers if name != LAYER]
        if others:
            raise ConfigError(f"{path.name} has layers of its own ({', '.join(others)})", subject=str(path), remedy="Name a file of its own for the outline.")
        old = gpd.read_file(path, layer=LAYER) if layers else []
        drawn = len(old) == 1 and MARK in old.columns and old.geometry[0] is not None and old[MARK][0] == _mark(old.geometry[0])
        if len(old) and not drawn:
            kept = path.with_name(f"{path.stem}-{datetime.now():%Y-%m-%d-%H%M%S}{path.suffix}")
            shutil.copy2(path, kept)
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    gpd.GeoDataFrame({"Name": ["OpenFOAM model"], MARK: [_mark(outline)]}, geometry=[outline], crs=f"EPSG:{epsg}").to_file(path, driver="GPKG", layer=LAYER)
    return kept


def run_part(argv: list[str]) -> int:
    args = parse_args(_parser(), argv, "part")
    _setup_logging(args)
    kept = None
    try:
        from axqua.config import load_config
        from axqua.core.errors import ConfigError
        from axqua.solvers.openfoam import case as of_case, part
        from axqua.solvers.openfoam.hotstart import load_hotstart

        case = args.case.expanduser().resolve()
        cfg = load_config(case)
        state = load_hotstart(cfg)
        if args.show:
            if not cfg.openfoam.roi:
                raise ConfigError("the OpenFOAM model of this case is the whole reach", subject="openfoam.roi",
                                  remedy="Leave out --show to draw an outline around the structures.")
            own = copy.copy(cfg)
            own.openfoam = copy.copy(cfg.openfoam)
            own.openfoam.liquid_boundaries = None
            shown = part.find(own, state)
            if shown is None:
                raise ConfigError("the outline ends at the inflow and outflow lines of the case, or the case has no 2D result", subject="openfoam.roi")
            path = Path(cfg.openfoam.roi)
        else:
            shown = part.around_structures(cfg, state, upstream=args.upstream, downstream=args.downstream)
            path = (args.out.expanduser() if args.out else case.parent / OUTLINE).resolve()
            kept = write_outline(path, shown.outline, cfg.crs_epsg)
        own = copy.copy(cfg)
        own.openfoam = copy.copy(cfg.openfoam)
        own.openfoam.roi = path
        cells = of_case.estimate_cells(own, state=state)
        crossings = [[{"kind": c.kind, "discharge": c.discharge, "level": c.level, "depth": c.depth, "width": c.width} for c in found]
                     for found in (shown.crossings, shown.left_out)]
        data = {"path": str(path), "area": float(shown.outline.area), "upstream": shown.upstream, "downstream": shown.downstream, "cells": cells,
                "crossings": crossings[0], "left_out": crossings[1], "eddy": shown.cuts_an_eddy, "entered": bool(cfg.openfoam.roi) and Path(cfg.openfoam.roi).resolve() == path,
                "kept": str(kept) if kept else ""}
        lines = [f"{path}: {shown.outline.area:,.0f} m2"
                 + (f", from {shown.upstream:g} m above to {shown.downstream:g} m below the structures" if shown.upstream is not None else ""),
                 *part.describe(shown.crossings), *(f"not in the model, behind dry ground: {text}" for text in part.describe(shown.left_out)), f"about {cells:,} cells"]
        if kept:
            lines.append(f"the outline that was changed by hand is kept in {kept.name}")
        if data["eddy"]:
            lines.append("water enters and leaves side by side: change --upstream or --downstream so that the outline does not cut through an eddy")
        if not data["entered"]:
            lines.append("enter it as openfoam.roi in the case file")
        return emit("part", data, as_json=args.as_json, lines=lines)
    except Exception as exc:  # noqa: BLE001
        return fail("part", exc, as_json=args.as_json, verbose=args.verbose)


__all__ = ["OUTLINE", "run_part", "write_outline"]
