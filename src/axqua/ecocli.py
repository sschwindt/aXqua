"""``axqua eco``: habitat, stranding and swimming routes of fish on the results of a case, and restoration measures.

``axqua eco info [<case-file>]``       the lifestages, fish and fish regions aXqua knows, and the simulated discharges of the case
``axqua eco habitat <case-file>``      the habitat over the discharge, two flow regimes compared, the habitat of a season
``axqua eco stranding <case-file>``    pools that are cut off when the discharge falls, and the falling rate on the bars
``axqua eco passage <case-file>``      whether the fish find a way upstream at each discharge
``axqua eco event <case-file>``        write the hydrograph of a hydropeaking event for the unsteady simulation
``axqua eco variant <case-file>``      the river with restoration measures as a case of its own
``axqua eco compare <case-file>``      such a variant against the river before
``axqua eco layer <case-file>``        an empty layer to draw in: the lines of the routes, the measures, the grain of the bed, the area of the evaluation

The simulations are jobs: ``axqua submit <case-file> --kind discharge-series`` and ``--kind unsteady``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from axqua.jobcli import _common, _setup_logging, emit, fail, parse_args

ACTIONS = ("info", "habitat", "stranding", "passage", "event", "variant", "compare", "layer")
#: Where the hydrograph of an event is written, beside the case file.
EVENT = "user-sources/hydropeaking-event.csv"
#: The layers a user draws: name -> (setting or empty, geometry, columns with their type, words of the first column).
LAYERS = {
    "route-lines": ("route_lines", "LineString", {"Role": "str"}, ("start", "target")),
    "measures": ("", "Polygon", {"Name": "str", "Change (m)": "float64", "Level (m)": "float64", "Slope 1:n": "float64", "Grain size (mm)": "float64"}, ()),
    "grain-zones": ("grain_zones", "Polygon", {"Grain size (mm)": "float64"}, ()),
    "area": ("area", "Polygon", {"Name": "str"}, ()),
}


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua eco",
        description="Evaluate the habitat, the stranding risk and the swimming routes of fish on the results of a case.",
        epilog="Simulate the discharges first: axqua submit <case> --kind discharge-series. The files are written to postprocessing/ecohydraulics.")
    p.add_argument("action", choices=ACTIONS, help="info: what aXqua knows and what was simulated; habitat: suitable area over the discharge; stranding: pools and bars that fall dry; passage: the way upstream; event: hydrograph of a hydropeaking event; variant: write the case of the river with restoration measures; compare: a variant against the river before; layer: create an empty layer to draw in")
    p.add_argument("case", type=Path, nargs="?", help="the case file")
    p.add_argument("--result", default="", help="passage: evaluate this 2D result alone, for example depth-averaged.slf of an OpenFOAM model; stranding: the unsteady result (default: that of the case)")
    p.add_argument("--base", type=float, help="event: low discharge [m3/s]")
    p.add_argument("--peak", type=float, help="event: high discharge [m3/s]")
    p.add_argument("--rise", type=float, default=15.0, help="event: duration of the rise in minutes (default: 15)")
    p.add_argument("--hold", type=float, default=120.0, help="event: duration of the peak in minutes (default: 120)")
    p.add_argument("--fall", type=float, default=15.0, help="event: duration of the fall in minutes (default: 15)")
    p.add_argument("--after", type=float, default=120.0, help="event: minutes at the low discharge after the fall (default: 120)")
    p.add_argument("--name", default="", help="variant: its name, for example side-channel")
    p.add_argument("--measures", type=Path, default=None, help="variant: a polygon layer with a column Change (m) or Level (m), and if wanted Slope 1:n, Grain size (mm) and Name")
    p.add_argument("--layer", choices=tuple(LAYERS), default="route-lines", help="layer: which one")
    p.add_argument("-o", "--out", type=Path, default=None, help=f"event: the file (default: {EVENT} beside the case file)")
    return _common(p)


def _info(cfg) -> tuple[dict, list[str]]:
    from axqua.ecohydraulics import fish

    table = cfg.ecohydraulics.fish_table if cfg is not None else None
    stages = [stage.as_dict() for stage in fish.available(table).values()]
    data = {"stages": stages, "swimmers": list(fish.SWIMMERS), "regions": {name: {"min_depth": depth, "velocities": list(v)} for name, (depth, v) in fish.REGIONS.items()}, "runs": [], "case_discharge": None}
    lines = ["lifestages with habitat values:"] + [f"  {s['key']:<38} {s['kind']:<6} {s['source']}" for s in stages] + ["fish for the swimming routes: " + ", ".join(fish.SWIMMERS)]
    if cfg is not None:
        from axqua import bayescal
        from axqua.solvers.telemac import discharge_series

        runs = discharge_series.finished(cfg)
        data |= {"case_discharge": bayescal.case_discharge(cfg), "runs": [run.__dict__ for run in runs], "folder": str(Path(cfg.postprocessing_dir) / discharge_series.FOLDER), "out_of_date": discharge_series.out_of_date(cfg),
                 "open": [q for q in cfg.ecohydraulics.discharges if q not in {run.discharge for run in runs}],
                 "unsteady_result": Path(cfg.model_path(cfg.results_unsteady_slf)).is_file(),
                 "views": [str(path) for path in (Path(cfg.openfoam_case_dir) / "depth-averaged.slf",) if path.is_file()]}
        lines += [f"simulated discharges: {', '.join(f'{run.discharge:g}' for run in runs) or 'none'} m3/s"]
        if data["out_of_date"]:
            lines += [f"simulated before the last build, calibration or change of the outflow levels: {', '.join(f'{q:g}' for q in data['out_of_date'])} m3/s"]
        if data["open"]:
            lines += [f"not simulated yet: {', '.join(f'{q:g}' for q in data['open'])} m3/s (axqua submit <case> --kind discharge-series)"]
    return data, lines


def _event(case: Path, cfg, args) -> tuple[dict, list[str]]:
    from axqua import bayescal
    from axqua.core.errors import ConfigError
    from axqua.ecohydraulics import stranding

    if args.base is None or args.peak is None:
        raise ConfigError("the event needs its low and its high discharge", subject="event", remedy="Add --base and --peak in m3/s.")
    times, flow = stranding.event(args.base, args.peak, rise=60 * args.rise, hold=60 * args.hold, fall=60 * args.fall, after=60 * args.after)
    # a case without a discharge of its own takes the mean of its inflow series, which the event is about to replace
    steady = bayescal.case_discharge(cfg) if cfg.boundaries.prescribed_flowrate is None else None
    out = args.out or case.resolve().parent / EVENT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("time_s,discharge\n" + "".join(f"{t:g},{q:g}\n" for t, q in zip(times, flow)), encoding="utf-8")
    return ({"file": str(out), "duration": float(times[-1]), "fall_rate": (args.peak - args.base) / args.fall, "steady_discharge": steady},
            [f"{out}: {args.base:g} to {args.peak:g} m3/s, {times[-1] / 3600:.1f} h",
             *([f"The case takes its steady discharge of {steady:.6g} m3/s from its inflow series. Enter it as boundaries.prescribed_flowrate first, or the event changes the steady run."] if steady else []), "Enter it as the inflow series of the case (boundaries.inflow), then run: axqua submit <case> --kind unsteady --option calibrated_values=true"])


def _layer(case: Path, cfg, args) -> tuple[dict, list[str]]:
    """Create the empty layer beside the case file; one that exists is kept."""
    import geopandas as gpd
    import pandas as pd

    setting, geometry, columns, words = LAYERS[args.layer]
    path = args.out or case.resolve().parent / "user-sources" / "geodata" / f"{args.layer}.gpkg"
    created = not path.is_file()
    if created:
        path.parent.mkdir(parents=True, exist_ok=True)
        crs = f"EPSG:{int(cfg.crs_epsg)}"
        gpd.GeoDataFrame({name: pd.Series([], dtype=kind) for name, kind in columns.items()}, geometry=gpd.GeoSeries([], crs=crs), crs=crs).to_file(path, layer=args.layer, driver="GPKG", geometry_type=geometry)
    data = {"path": str(path), "created": created, "setting": setting, "layers": {args.layer: geometry}, "type_field": "Role" if words else "", "types": {args.layer: list(words)}}
    return data, [f"{path}: {'created' if created else 'exists already'}, columns {', '.join(columns)}"] + ([f"Enter it in the case as ecohydraulics.{setting}."] if setting else [])


def _lines(action: str, data: dict) -> list[str]:
    if action == "habitat":
        lines = [f"{s['stage']}: {max(s['suitable']):.0f} m2 suitable at best, most weighted usable area at {s['best_discharge']:g} m3/s" for s in data["stages"]]
        lines += [f"{c['stage']}: {c['reference']:.0f} m2 under the natural regime, {c['present']:.0f} m2 under the present one: {abs(c['loss']):.0f} % {'less' if c['loss'] > 0 else 'more'}" + (f" ({c['grade']}{' by these two discharges alone' if c['between'] < 0.95 * c['present'] else ''})" if c["grade"] else "")
                  + (f". Suitable all the time at the same place: {c['lasting_reference']:.0f} m2 and {c['lasting_present']:.0f} m2" if c["lasting_reference"] == c["lasting_reference"] and c["lasting_present"] == c["lasting_present"] else "") for c in data["regimes"]]
        lines += [f"{s['stage']}: {s['mean']:.0f} m2 on average over {s['days']} days of the season" for s in data["seasons"]]
    elif action == "stranding":
        lines = [f"{r['discharge [m3/s]']:g} m3/s: {r['pools']} pool(s), {r['area cut off [m2]'] - r['of it behind fast water [m2]']:.0f} m2 cut off"
                 + (f", and {r['of it behind fast water [m2]']:.0f} m2 behind water faster than {data['pools']['speed']:g} m/s" if r["of it behind fast water [m2]"] >= 0.5 else "") for r in (data["pools"] or {}).get("rows", [])]
        if data["fall"]:
            fall = data["fall"]
            lines += [f"{fall['dry_share']:.0f} % of the wetted area falls dry ({fall['dry_grade']}), at {fall['rate']:.2f} cm/min (" + ", ".join(f"{k}: {v}" for k, v in fall["rate_grades"].items()) + ")"]
    elif action == "compare":
        lines = ["Change of the suitable area by the measures:"]
        for stage in dict.fromkeys(r["lifestage"] for r in data["rows"]):
            lines.append(f"{stage}: " + ", ".join(f"{r['change [m2]']:+.0f} m2 at {r['discharge [m3/s]']:g} m3/s" for r in data["rows"] if r["lifestage"] == stage))
        if data["pools"]:
            lines += [f"Largest area that is cut off: {data['pools']['before']['largest']:.0f} m2 before, {data['pools']['after']['largest']:.0f} m2 after"]
    else:
        lines = [("" if r["discharge [m3/s]"] != r["discharge [m3/s]"] else f"{r['discharge [m3/s]']:g} m3/s, ") + f"{r['fish swims in the']}: " + (f"passable, {r['strength needed [%]']:.0f} % of the strength" if r["passable"] == "yes" else f"not passable: {r['reason']}") for r in data["rows"]]
        if data["region"]:
            key = f"within the limits of the {data['region']}"
            lines += [("" if r["discharge [m3/s]"] != r["discharge [m3/s]"] else f"{r['discharge [m3/s]']:g} m3/s, ") + (f"{key}" if r[key] == "yes" else f"not {key}: {r['why not']}") for r in data["rows"] if r[key]]
    return lines + data["notes"]


def run_eco(argv: list[str]) -> int:
    args = parse_args(_parser(), argv, "eco")
    _setup_logging(args)
    try:
        from axqua.config import load_config
        from axqua.core.errors import ConfigError

        cfg = load_config(args.case) if args.case is not None else None
        if args.action == "info":
            data, lines = _info(cfg)
            return emit("eco", data, as_json=args.as_json, lines=lines)
        if cfg is None:
            raise ConfigError(f"axqua eco {args.action} needs a case file", subject="case")
        if args.action in ("event", "layer"):
            data, lines = (_event if args.action == "event" else _layer)(args.case, cfg, args)
            return emit("eco", data, as_json=args.as_json, lines=lines)
        from axqua.ecohydraulics import checked, evaluation, measures

        checked(cfg)
        if args.action == "variant":
            if args.measures is None:
                raise ConfigError("the variant needs the layer with its measures", subject="measures", remedy="Add --measures <layer.gpkg>.")
            data = measures.new_variant(args.case, args.name, args.measures)
            lines = [f"{data['case']}: {len(data['measures'])} measure(s), {data['fill']:.0f} m3 of fill, {data['excavation']:.0f} m3 of excavation", *data["values"], "Build and simulate it like the original, then run: axqua eco compare " + Path(data["case"]).name]
            return emit("eco", data, as_json=args.as_json, lines=lines)
        data = {"compare": lambda: measures.compare(cfg), "habitat": lambda: evaluation.evaluate_habitat(cfg), "stranding": lambda: evaluation.evaluate_stranding(cfg, result=args.result), "passage": lambda: evaluation.evaluate_passage(cfg, result=args.result)}[args.action]()
        lines = _lines(args.action, data)
        return emit("eco", data | {"lines": lines}, as_json=args.as_json, lines=lines + [f"written: {path}" for path in data["files"]])
    except Exception as exc:  # noqa: BLE001 - every failure becomes a typed record
        return fail("eco", exc, as_json=args.as_json, verbose=args.verbose)
