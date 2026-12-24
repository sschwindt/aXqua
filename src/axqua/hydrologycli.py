"""``axqua hydrology``: the data of a hydrology case, and its checkup.

``info``      where the catchment is, its countries and what the case has so far ``portals``   where rain, soil and weather data come from: national agencies, then global ``textures``  the Green-Ampt parameters of the USDA texture classes (Rawls et al., 1983) ``rainfall``  turn a rain record into the series the case reads ``design``    a design storm from a depth-duration table (Euler II, alternating, block) ``fetch``     download ``event`` (rain and weather), ``moisture``, ``soil``, ``sealed`` or ``landcover`` ``check``     the hydrology checkup, the terrain analysis included ``lines``     the liquid-boundary lines (a river through the catchment); with ``--set`` a copy with their discharge and outlet changed ``sediment``  the GAIA setup for the soil and the slope of the catchment (sediment transport) ``landcover`` the covers and their Manning n, the land cover table of the case (``--set`` changes it), or one cover for a whole field (``--cover``)

The data wizard of the plugin is a form over these commands. Each command that writes a file answers with ``settings``: the case keys that point at it, which the wizard puts into the case file through ``axqua case write``. Files go into ``<case folder>/user-sources/hydrology`` unless ``--out`` says otherwise.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from axqua.jobcli import _common, _setup_logging, emit, fail, parse_args

ACTIONS = ("info", "portals", "textures", "rainfall", "design", "fetch", "check",
           "lines", "sediment", "landcover", "storm")
FETCHES = ("event", "moisture", "soil", "sealed", "landcover")


def _relative(path: Path, case: Path) -> str:
    try:
        return os.path.relpath(Path(path).resolve(), Path(case).resolve().parent)
    except ValueError:
        return str(path)


def _out_dir(args) -> Path:
    if args.out is not None:
        return Path(args.out)
    return Path(args.case).resolve().parent / "user-sources" / "hydrology"


def run_hydrology(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="axqua hydrology",
        description="The data of a hydrology case (rain, weather, soil) and its "
                    "checkup. Ask the national meteorological agency first; the "
                    "downloads are global data sets that fit any catchment roughly.")
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("case", nargs="?", type=Path, help="the case file")
    parser.add_argument("what", nargs="?", default="",
                        help="fetch: one of " + ", ".join(FETCHES))
    parser.add_argument("--out", type=Path, default=None,
                        help="folder for the files written (default: "
                             "user-sources/hydrology beside the case file)")
    parser.add_argument("--country", action="append", default=[],
                        help="portals: ISO code of a country (repeatable)")
    parser.add_argument("--file", type=Path, help="rainfall, design: the input table; "
                        "landcover: the land cover table (default: the case's)")
    parser.add_argument("--units", default="mm/h", choices=("mm/h", "mm"))
    parser.add_argument("--stamp", default="end", choices=("start", "end"))
    parser.add_argument("--start", default=None,
                        help="rainfall: time zero (date and time); fetch event: start")
    parser.add_argument("--end", default=None, help="fetch event: end (date and time)")
    parser.add_argument("--at", default=None, help="fetch moisture: date and time (UTC)")
    parser.add_argument("--pairs", default="",
                        help="design: duration:depth pairs in min:mm, e.g. 5:9.8,60:30.6")
    parser.add_argument("--duration", type=float, default=60.0,
                        help="design: storm duration [min]")
    parser.add_argument("--step", type=float, default=5.0,
                        help="design: block length [min]")
    parser.add_argument("--distribution", default="euler2",
                        choices=("euler2", "alternating", "block"))
    parser.add_argument("--peak", type=float, default=None,
                        help="design, alternating: position of the peak (0 to 1)")
    parser.add_argument("--set", dest="set_lines", default=None,
                        help="lines: the changes as JSON, a list of {row, kind, "
                             "discharge, outlet}; landcover: the changes as JSON, "
                             "{class: cover, n or {cover, n, calibration, infiltration}}")
    parser.add_argument("--cover", default=None,
                        help="landcover: one cover for the whole case (a field), e.g. "
                             "cultivated; see axqua hydrology landcover for the covers")
    parser.add_argument("--no-osm", action="store_true",
                        help="fetch landcover: ESA WorldCover only, without OpenStreetMap")
    parser.add_argument("--soil", default="texture",
                        choices=("texture", "clay", "sand", "shares", "grain", "zones"),
                        help="sediment: how the soil is described (zones: the soil zones "
                             "of the case)")
    parser.add_argument("--texture", default=None,
                        help="sediment: a USDA texture class (default: the case's)")
    parser.add_argument("--sand", type=float, default=None, help="sediment: sand [%%]")
    parser.add_argument("--silt", type=float, default=None, help="sediment: silt [%%]")
    parser.add_argument("--clay", type=float, default=None, help="sediment: clay [%%]")
    parser.add_argument("--d50", type=float, default=None,
                        help="sediment: median grain size [mm]")
    parser.add_argument("--slope", type=float, default=None,
                        help="sediment: the median slope of the catchment [-], when it is "
                             "known already (else it is read from the terrain model)")
    parser.add_argument("--thickness", type=float, default=None,
                        help="sediment: thickness of the soil that can erode [m] "
                             "(default 0.3, the plough layer)")
    parser.add_argument("--name", default="",
                        help="storm: the name of the other storm, for example its date")
    parser.add_argument("--no-terrain", action="store_true",
                        help="check: leave out the analysis of the terrain model")
    args = parse_args(_common(parser), argv, "hydrology")
    _setup_logging(args)
    command = f"hydrology.{args.action}"
    try:
        data, lines = _dispatch(args)
        return emit(command, data, as_json=args.as_json, lines=lines)
    except BaseException as exc:  # noqa: BLE001
        return fail(command, exc, as_json=args.as_json, verbose=args.verbose)


def _need_case(args):
    if args.case is None:
        raise ValueError(f"axqua hydrology {args.action} needs the case file")
    from axqua.config import load_config

    return load_config(args.case)


def _dispatch(args) -> tuple[dict, list[str]]:
    from axqua.hydrology import portals

    if args.action == "textures":
        from axqua.hydrology import soil

        rows = [{"texture": t.name, "ks_mm_h": round(t.ks_mm_h, 3),
                 "suction_m": round(t.suction_m, 4), "theta_s": t.porosity,
                 "theta_r": round(t.theta_r, 3)} for t in soil.RAWLS_1983.values()]
        return ({"source": "Rawls, Brakensiek and Miller (1983), J. Hydraulic Eng. "
                           "109(1), Table 2", "textures": rows},
                [f"{r['texture']:<16} Ks {r['ks_mm_h']:>7} mm/h  psi {r['suction_m']} m"
                 f"  theta_s {r['theta_s']}" for r in rows])
    if args.action == "portals":
        countries = list(args.country)
        if not countries and args.case is not None:
            countries = _countries(_need_case(args))
        data = portals.portals(countries)
        lines = [data["advice"], ""]
        for item in data["national"] + data["global"]:
            lines.append(f"{item['name']}: {item['url']}")
        return data, lines
    if args.action == "info":
        return _info(args)
    if args.action == "rainfall":
        return _rainfall(args)
    if args.action == "design":
        return _design(args)
    if args.action == "fetch":
        return _fetch(args)
    if args.action == "lines":
        return _lines(args)
    if args.action == "sediment":
        return _sediment(args)
    if args.action == "storm":
        return _storm(args)
    if args.action == "landcover":
        return _landcover(args)
    return _check(args)


def _countries(cfg) -> list[str]:
    from axqua.hydrology import fetch, portals

    lon, lat = fetch.catchment_lonlat(cfg)
    return portals.countries_at(lon, lat)


def _info(args) -> tuple[dict, list[str]]:
    from axqua.hydrology import fetch, portals
    from axqua.solvers.telemac.mesh import roi_polygon

    cfg = _need_case(args)
    lon, lat = fetch.catchment_lonlat(cfg)
    area = roi_polygon(cfg).area
    h = cfg.hydrology
    files = {name: (str(getattr(h, name)) if getattr(h, name) is not None else "")
             for name in ("rainfall", "weather", "soil_zones", "soil_table",
                          "sealed_surfaces")}
    data = {"enabled": cfg.hydrology_mode, "longitude": lon, "latitude": lat,
            "area_m2": area, "countries": portals.countries_at(lon, lat),
            "files": files, "outlet_condition": h.outlet_condition,
            "infiltration": h.infiltration, "green_ampt": h.green_ampt,
            "evaporation": h.evaporation, "wind": bool(h.wind),
            "initial_water_content": h.initial_water_content,
            "soil_texture": h.soil_texture or "",
            "soil_zones": _soil_zone_count(cfg),
            "sediment": _sediment_state(cfg),
            "out_dir": str(_out_dir(args))}
    lines = [f"catchment at {lat:.4f} N {lon:.4f} E, {area / 1e6:.3f} km2, "
             f"countries {', '.join(data['countries']) or 'none listed'}"]
    lines += [f"{k}: {v or '(not set)'}" for k, v in files.items()]
    return data, lines


def _soil_zone_count(cfg) -> int:
    """How many soil zones of the case say what they are made of (texture class or shares), 0 for a case of one soil; what the Sediment transport wizard offers the zones for."""
    from axqua.hydrology import sediment

    try:
        found = sediment.case_zone_soils(cfg)
    except Exception:  # noqa: BLE001 - the checkup names a soil that cannot be read
        return 0
    return 0 if found is None else len(found.shares)


def _sediment_state(cfg) -> dict:
    """What the case says about sediment transport, for the box and the wizard."""
    m = cfg.morphodynamics
    return {"decided": "morphodynamics" in (cfg.declared_blocks or ()) or m.enabled,
            "enabled": bool(m.enabled), "soil": m.soil or "",
            "layer_thickness": m.layer_thickness,
            "classes": len(m.sediment_classes or []),
            "bedload_formula": m.bedload_formula if m.bedload else None,
            "suspension": bool(m.suspended_load)}


def _rainfall(args) -> tuple[dict, list[str]]:
    from axqua.hydrology import rainfall

    if args.file is None:
        raise ValueError("axqua hydrology rainfall needs --file, the rain record")
    series = rainfall.read_series(args.file, units=args.units, stamp=args.stamp,
                                  start=args.start)
    problems = series.problems()
    if problems:
        raise ValueError(f"{args.file.name}: {'; '.join(problems)}")
    path = series.write(_out_dir(args) / "rainfall.csv")
    # a record without dates clears the time zero of an earlier event: it would
    # otherwise date this rain, and put the weather of that event under it
    settings = {"hydrology.rainfall": _relative(path, args.case) if args.case
                else str(path),
                "hydrology.rainfall_units": "mm/h",
                "hydrology.rainfall_start": (series.origin.isoformat()
                                             if series.origin is not None else None)}
    data = {"rainfall": str(path), "total_mm": series.total_mm,
            "peak_mm_h": series.peak_mm_h, "duration_s": series.end,
            "settings": settings, "notes": series.notes}
    # what the wizard shows beside "done"; the notes stay in the answer
    caution = []
    if series.gaps:
        caution.append(f"{series.gaps} intervals ({series.gap_hours:g} h) have no value; "
                       "they stay gaps in the file and are simulated as dry.")
    if series.step_s >= 86400.0:
        caution.append("The record has daily values: a day is far too coarse to resolve "
                       "a storm. Use hourly or 10-minute data.")
    if caution:
        data["caution"] = " ".join(caution)
    return data, [f"{path}: {series.total_mm:.1f} mm, peak {series.peak_mm_h:.1f} mm/h"]


def _design(args) -> tuple[dict, list[str]]:
    from axqua.hydrology import rainfall

    if args.file is not None:
        durations, depths = rainfall.read_depth_duration(args.file)
    elif args.pairs:
        pairs = [p.split(":") for p in args.pairs.replace(" ", "").split(",") if p]
        durations = [float(a) for a, _ in pairs]
        depths = [float(b) for _, b in pairs]
    else:
        raise ValueError("a design storm needs --file (a depth-duration table) or "
                         "--pairs")
    storm = rainfall.design_storm(durations, depths, duration_min=args.duration,
                                  step_min=args.step, distribution=args.distribution,
                                  peak=args.peak)
    path = storm.write(_out_dir(args) / "design-storm.csv")
    # a design storm has no date: the time zero of an earlier event goes
    settings = {"hydrology.rainfall": _relative(path, args.case) if args.case
                else str(path),
                "hydrology.rainfall_units": "mm/h",
                "hydrology.rainfall_start": None}
    data = {"rainfall": str(path), "total_mm": storm.total_mm,
            "peak_mm_h": storm.peak_mm_h, "settings": settings,
            "blocks": storm.to_frame().to_dict(orient="list")}
    return data, [f"{path}: {storm.notes[-1]}, peak {storm.peak_mm_h:.1f} mm/h"]


def _fetch(args) -> tuple[dict, list[str]]:
    from axqua.hydrology import fetch

    cfg = _need_case(args)
    what = args.what
    if what not in FETCHES:
        raise ValueError(f"fetch one of {', '.join(FETCHES)}, not {what!r}")
    out = _out_dir(args)

    def rel(path) -> str:
        return _relative(Path(path), args.case)

    if what == "event":
        if not (args.start and args.end):
            raise ValueError("fetch event needs --start and --end (UTC)")
        event = fetch.fetch_event(cfg, args.start, args.end, out)
        settings = {"hydrology.rainfall": rel(event.rainfall),
                    "hydrology.rainfall_units": "mm/h",
                    "hydrology.rainfall_start": event.origin,
                    "hydrology.weather": rel(event.weather)}
        data = {"rainfall": str(event.rainfall), "weather": str(event.weather),
                "total_mm": event.total_mm, "peak_mm_h": event.peak_mm_h,
                "origin": event.origin, "settings": settings,
                "caution": "Reanalysis underestimates short rain intensities; prefer "
                           "gauge or radar data of the national agency."}
        return data, [f"rain {event.total_mm:.1f} mm (peak {event.peak_mm_h:.1f} mm/h) "
                      f"-> {event.rainfall}", f"weather -> {event.weather}"]
    if what == "moisture":
        at = args.at or args.start
        if not at:
            raise ValueError("fetch moisture needs --at (date and time, UTC)")
        data = fetch.fetch_moisture(cfg, at)
        data["settings"] = {"hydrology.initial_water_content":
                            data["initial_water_content"]}
        return data, [f"soil moisture {data['initial_water_content']} m3/m3 at "
                      f"{data['at_utc']}"]
    if what == "soil":
        data = fetch.fetch_soil(cfg, out)
        data["settings"] = {"hydrology.soil_zones": rel(data["soil_zones"]),
                            "hydrology.soil_zone_field": "Zone ID",
                            "hydrology.soil_table": rel(data["soil_table"])}
        return data, [f"soil zones -> {data['soil_zones']}: "
                      + ", ".join(f"{k} {100 * v:.0f} %"
                                  for k, v in data["textures"].items())]
    if what == "landcover":
        from axqua.hydrology import landcover

        data = landcover.fetch_land_cover(cfg, out, osm=not args.no_osm)
        data["settings"] = landcover.settings(data["zones"], data["table"], data["sealed"], rel)
        if not cfg.hydrology_mode:
            data["notes"].append(landcover.SHEET_FLOW_NOTE)
        return data, [f"land cover -> {data['zones']}, roughness -> {data['table']}",
                      *_cover_rows(data["rows"]), *(f"note: {n}" for n in data["notes"])]
    data = fetch.fetch_sealed(cfg, out)
    data["settings"] = {"hydrology.sealed_surfaces": rel(data["sealed_surfaces"])}
    return data, [f"sealed surfaces -> {data['sealed_surfaces']}: "
                  f"{100 * data['sealed_share']:.1f} % of the catchment"]


def _record(record, case) -> dict:
    """A measured runoff of the case as the case file has it: its files relative to the case, and only what is set."""
    from dataclasses import asdict

    data = {key: value for key, value in asdict(record).items() if value is not None}
    return {key: _relative(value, case) if isinstance(value, Path) else value for key, value in data.items()}


def _lines(args) -> tuple[dict, list[str]]:
    import json

    from axqua.hydrology import river

    cfg = _need_case(args)
    data: dict = {"outlet_condition": cfg.outflow_condition,
                  "outlets": list(river.HYDROLOGY_OUTLETS)}
    if args.set_lines is not None:
        changes = json.loads(args.set_lines)
        if not isinstance(changes, list):
            raise ValueError("--set takes a JSON list of changes, one per line")
        path = river.write_lines(cfg, changes, _out_dir(args))
        data["layer"] = str(path)
        data["settings"] = {"boundaries.liquid_boundaries": _relative(path, args.case)}
        # what the layer says now: the copy, read back as the case will read it
        cfg.boundaries.liquid_boundaries = path
        cfg.__dict__.pop("_geodata", None)      # the layer read before is the old one
    data["lines"] = river.lines(cfg)
    data["runoff_records"] = [_record(record, args.case) for record in cfg.hydrology.runoff_records]
    rows = [f"{line['row']:>3} {line['kind']:<8} {line['length']:>9.1f} m"
            + (f"  Q {line['discharge']:g} m3/s" if line["discharge"] is not None else "")
            + (f"  outlet {line['outlet']}" if line["outlet"] else "")
            for line in data["lines"]]
    if "layer" in data:
        rows.append(f"-> {data['layer']}")
    return data, rows


def _storm(args) -> tuple[dict, list[str]]:
    """The calibrated catchment under another storm: a case file of its own."""
    from axqua.hydrology import storms

    if args.case is None:
        raise ValueError("storm needs the calibrated case file")
    data = storms.new_storm(args.case, args.name)
    return data, [f"wrote {data['case']}", *data["values"], "to enter: " + ", ".join(data["to_enter"])]


def _sediment(args) -> tuple[dict, list[str]]:
    from axqua.hydrology import sediment

    options: dict = {"soil": args.soil}
    if args.texture:
        options["texture"] = args.texture
    if args.soil == "zones" and not args.case:
        raise ValueError("--soil zones needs a case: the soil zones are those of its "
                         "soil table")
    if args.soil == "shares":
        if None in (args.sand, args.silt, args.clay):
            raise ValueError("--soil shares needs --sand, --silt and --clay (in %)")
        options["shares"] = (args.sand, args.silt, args.clay)
    if args.d50 is not None:
        options["d50"] = args.d50 / 1000.0
    options["layer_thickness"] = (args.thickness if args.thickness is not None
                                  else sediment.LAYER_THICKNESS)
    found = (sediment.recommend_for_case(_need_case(args), slope=args.slope, **options)
             if args.case else sediment.recommend(slope=args.slope, **options))
    data = found.as_dict()
    lines = [found.title, *found.reasons, *(f"note: {w}" for w in found.warnings)]
    return data, lines


def _cover_rows(rows: list[dict]) -> list[str]:
    return [f"{row['zone_id']:>4} {row['class']:<12} {float(row['share']) * 100:5.1f} %  "
            f"n {float(row['roughness']):<6g} ({row['cover']})  "
            f"infiltration {row['infiltration']}  calibration {row['calibration']}"
            for row in rows]


def _landcover(args) -> tuple[dict, list[str]]:
    """The covers and their Manning n; with a case, its land cover table, changed by ``--set``; with ``--cover``, one roughness for a whole field."""
    import json

    from axqua.hydrology import landcover

    covers = [{"cover": c.key, "name": c.name, "n": c.n, "source": c.source}
              for c in landcover.COVERS.values()]
    classes = [{"class": c.key, "zone_id": c.zone, "name": c.name, "cover": c.cover,
                "infiltration": c.infiltration, "source": c.source}
               for c in landcover.CLASSES.values()]
    data: dict = {"covers": covers, "classes": classes}
    if args.cover:
        data["settings"] = landcover.field_settings(args.cover)
        cover = landcover.COVERS[args.cover]
        return data, [f"{cover.name}: Manning n {cover.n} ({cover.source}) for the whole case"]
    lines = [f"{c['cover']:<19} n {c['n']:<6g} {c['name']} ({c['source']})" for c in covers]
    if args.case is None:
        return data, lines
    # --file: a table the case does not name yet (the wizard edits it before Save)
    table = args.file or _need_case(args).geodata.roughness_table
    if table is None or not Path(table).is_file():
        data["rows"] = []
        return data, [*lines, "the case has no land cover yet: axqua hydrology fetch <case> landcover"]
    table = Path(table)
    if args.set_lines is not None:
        changes = json.loads(args.set_lines)
        if not isinstance(changes, dict):
            raise ValueError("--set takes a JSON object, one entry per class")
        rows = landcover.edit(table, changes)
        # beside the table, never into hydrology.sealed_surfaces, which may be the user's own layer
        sealed = landcover.write_sealed(table.with_name(landcover.ZONES), rows, table.with_name(landcover.SEALED))
        data["settings"] = {"hydrology.sealed_surfaces": _relative(sealed, args.case)}
    else:
        try:
            rows = landcover.read_table(table)
        except landcover.LandCoverError:
            if args.file is not None:
                raise
            # a roughness table of the user's own: the covers are still an answer
            data["rows"] = []
            data["notes"] = [f"The roughness of the case comes from {table.name}, which is no land cover table. A cover for the whole field or a downloaded land cover replaces it."]
            return data, [*lines, "", *data["notes"]]
    data["rows"] = rows
    return data, [*lines, "", *_cover_rows(rows)]


def _check(args) -> tuple[dict, list[str]]:
    from axqua.hydrology.checks import run_checks

    cfg = _need_case(args)
    findings = run_checks(cfg, terrain=not args.no_terrain)
    data = {"path": str(args.case), "enabled": cfg.hydrology_mode,
            "findings": [f.as_dict() for f in findings]}
    lines = [f.line() for f in findings] or [
        f"{args.case}: no findings" if cfg.hydrology_mode
        else f"{args.case}: the case is not in hydrology mode"]
    return data, lines
