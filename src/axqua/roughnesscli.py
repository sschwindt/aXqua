"""``axqua roughness``: a first value of the bed roughness ks from a grain size (:mod:`axqua.roughness`).

``axqua roughness --grain-size 32`` only computes; with a case file it also reads the edge length of the channel cells, and with ``--apply`` it enters the value for all roughness zones of the case.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from axqua.jobcli import _common, _setup_logging, emit, fail, parse_args
from axqua.roughness import BEDS, SIZES


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua roughness",
        description="Estimate the roughness ks of a riverbed from one representative grain size, with an allowance for bedforms that the model does not resolve. The value is a start for a model without measurements; the calibration replaces it.")
    p.add_argument("case", type=Path, nargs="?", default=None, help="the case file (needed for --apply; its mesh settings decide which bedforms the model resolves)")
    p.add_argument("--grain-size", type=float, required=True, help="the representative grain size in MILLIMETERS")
    p.add_argument("--size", choices=tuple(SIZES), default="dm", help="which grain size it is (default: dm, the mean diameter)")
    p.add_argument("--bed", choices=("auto", *BEDS), default="auto", help="the state of the bed: plane, ripples or dunes (sand), riffle-pool or step-pool (gravel and coarser); auto: plane for gravel, dunes or ripples for sand")
    p.add_argument("--depth", type=float, default=None, help="the mean water depth in meters (needed for dunes)")
    p.add_argument("--velocity", type=float, default=None, help="the mean flow velocity in m/s (refines the estimate for sand)")
    p.add_argument("--width", type=float, default=None, help="the channel width in meters, from which the spacing of riffles follows")
    p.add_argument("--form-height", type=float, default=None, help="the height of the steps, riffles or other forms in meters, where it is known")
    p.add_argument("--form-length", type=float, default=None, help="their spacing in meters")
    p.add_argument("--forms-resolved", choices=("yes", "no"), default=None, help="whether the terrain model and the mesh show the forms; a resolved form adds no roughness (default: forms longer than ten channel cells are resolved)")
    p.add_argument("--apply", action="store_true", help="enter the value in the case: the same range for every roughness zone, or one value for the whole bed")
    return _common(p)


def run_roughness(argv: list[str]) -> int:
    args = parse_args(_parser(), argv, "roughness")
    _setup_logging(args)
    try:
        from axqua import roughness

        cfg, edge, case = None, None, None
        if args.case is not None:
            from axqua.config import load_config
            from axqua.core.geodata import nominal_channel_size

            case = args.case.expanduser().resolve()
            cfg = load_config(case)
            edge = nominal_channel_size(cfg)
        elif args.apply:
            raise roughness.RoughnessError("--apply needs a case file", subject="case")
        resolved = None if args.forms_resolved is None else args.forms_resolved == "yes"
        result = roughness.estimate(args.grain_size, args.size, args.bed, depth=args.depth, velocity=args.velocity, width=args.width,
                                    form_height=args.form_height, form_length=args.form_length, edge=edge, resolved=resolved)
        data = {**result.as_dict(), "applied": None}
        lines = [*result.steps, f"estimate: ks = {result.ks:g} m, range for the calibration {result.ks_min:g} to {result.ks_max:g} m", *(f"note: {note}" for note in result.notes)]
        if args.apply:
            data["applied"] = roughness.apply(cfg, case, result)
            zones = data["applied"]["zones"]
            lines.append(("entered for the roughness zones " + ", ".join(map(str, zones)) if zones else "entered for the whole bed") + ": " + ", ".join(Path(path).name for path in data["applied"]["written"]))
            lines += [f"the file from before is kept as {Path(path).name}" for path in data["applied"]["kept"]]
        return emit("roughness", data, as_json=args.as_json, lines=lines)
    except BaseException as exc:  # noqa: BLE001
        return fail("roughness", exc, as_json=args.as_json, verbose=args.verbose)


__all__ = ["run_roughness"]
