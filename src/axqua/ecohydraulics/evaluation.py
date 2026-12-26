"""The three evaluations of a case (``axqua eco habitat|stranding|passage``): read the results of the model, evaluate them, and write tables, map layers and figures into ``postprocessing/ecohydraulics``."""

from __future__ import annotations

import csv
import json
import logging
import re
from pathlib import Path

import numpy as np

from axqua.core.errors import ConfigError
from axqua.ecohydraulics import fish, habitat, routes, stranding
from axqua.survey.field import FlowField, load_field

log = logging.getLogger("axqua")

FOLDER = "ecohydraulics"
#: Column names under which a user may give the grain size of a polygon, and the role of a line.
GRAIN_COLUMNS = ("grain size (mm)", "grain size", "grain_size_mm", "grain_mm", "d50 (mm)", "d50")
ROLE_COLUMNS = ("role", "type")
MODES = ("mean flow", "near the bed")


def folder(cfg) -> Path:
    path = Path(cfg.postprocessing_dir) / FOLDER
    path.mkdir(parents=True, exist_ok=True)
    return path


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower().replace("+", " plus")).strip("-")


# --------------------------------------------------------------------------- #
# what the evaluations read
# --------------------------------------------------------------------------- #


def series(cfg) -> dict[float, FlowField]:
    """The simulated flows of the case by their discharge: the series of discharges, and the steady run of the case where its discharge is not in the series and the case has no calibrated values that the steady run does not know."""
    from axqua import bayescal
    from axqua.solvers.telemac import discharge_series

    runs = discharge_series.finished(cfg)
    flows = {run.discharge: load_field(cfg, run.result) for run in runs}
    own = bayescal.case_discharge(cfg)
    calibrated = bool(discharge_series.read_record(cfg).get("parameters")) if runs else False
    if own and not calibrated and not any(abs(q - own) <= 0.005 * own for q in flows) and Path(cfg.model_path(cfg.results_slf)).is_file():
        flows[float(own)] = load_field(cfg)
    if not flows:
        raise ConfigError("the case has no result to evaluate", subject="ecohydraulics.discharges", remedy="Run the steady simulation, then the series of discharges.")
    return dict(sorted(flows.items()))


def read_view(path: Path, wet_depth: float = 0.01) -> FlowField:
    """The flow of a 2D result with a mesh of its own, such as the view from above that aXqua writes for an OpenFOAM model (``depth-averaged.slf``)."""
    from axqua.core.selafin import SelafinFile

    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"there is no result {path}", subject=str(path), remedy="Name a result of TELEMAC-2D or the file depth-averaged.slf of an OpenFOAM model.")
    slf = SelafinFile(path)
    names = {name.upper(): name for name in slf.var_names}
    missing = [name for name in ("WATER DEPTH", "VELOCITY U", "VELOCITY V") if name not in names]
    if missing or slf.nplan > 1:
        raise ConfigError(f"{path.name} is no 2D result with depth and velocity", subject=str(path))
    frame = slf.frame(-1)
    get = lambda name: np.nan_to_num(np.asarray(frame[names[name]], dtype=float))  # noqa: E731
    bed = get("BOTTOM") if "BOTTOM" in names else np.zeros(slf.npoin)
    return FlowField(np.asarray(slf.x, dtype=float), np.asarray(slf.y, dtype=float), np.asarray(slf.ikle, dtype=int)[:, :3], np.maximum(get("WATER DEPTH"), 0.0), get("VELOCITY U"), get("VELOCITY V"), bed, wet_depth=wet_depth, source=str(path), time=float(slf.times[-1]))


def _layer(cfg, path: Path):
    import geopandas as gpd

    frame = gpd.read_file(path)
    if frame.crs is None:
        raise ConfigError(f"{Path(path).name} has no coordinate reference system", subject=str(path), remedy="Set it in QGIS and save the layer again.")
    frame = frame.to_crs(int(cfg.crs_epsg))
    return frame[~(frame.geometry.is_empty | frame.geometry.isna())]


def _column(frame, names, path) -> str:
    found = {str(name).strip().lower(): name for name in frame.columns}
    for name in names:
        if name in found:
            return found[name]
    raise ConfigError(f"{Path(path).name} has no column {names[0].capitalize()}", subject=str(path), remedy="Its columns: " + ", ".join(str(c) for c in frame.columns if c != "geometry"))


def inside_area(cfg, flow: FlowField) -> np.ndarray | None:
    """The nodes in the polygons of ``ecohydraulics.area``; None without them."""
    import shapely

    if cfg.ecohydraulics.area is None:
        return None
    inside = np.asarray(shapely.contains_xy(_layer(cfg, cfg.ecohydraulics.area).union_all(), flow.x, flow.y))
    if not inside.any():
        raise ConfigError("the area of the evaluation contains no node of the mesh", subject="ecohydraulics.area")
    return inside


def grain_sizes(cfg, flow: FlowField) -> np.ndarray | None:
    """The grain size [mm] of the bed at every node from the polygons of ``ecohydraulics.grain_zones``, NaN outside of them; None without the layer."""
    import shapely

    path = cfg.ecohydraulics.grain_zones
    if path is None:
        return None
    frame = _layer(cfg, path)
    column = _column(frame, GRAIN_COLUMNS, path)
    out = np.full(len(flow.x), np.nan)
    for shape, value in zip(frame.geometry, frame[column]):
        try:
            size = float(value)
        except (TypeError, ValueError):
            raise ConfigError(f"{Path(path).name}: {value!r} is no grain size in mm", subject="ecohydraulics.grain_zones") from None
        out[shapely.contains_xy(shape, flow.x, flow.y)] = size
    return out


def roughness(cfg, flow: FlowField) -> np.ndarray:
    """The roughness ks [m] at every node: that of the built mesh, else of the default friction."""
    from axqua.core.selafin import read_slf
    from axqua.rating import ks_from_friction

    default = ks_from_friction(cfg.friction.default_law, cfg.friction.default_coefficient) or 0.05
    geometry = Path(cfg.model_path(cfg.geometry_slf))
    if not geometry.is_file():
        return np.full(len(flow.x), default)
    built = read_slf(geometry, frame=0)
    values = {str(name).strip().upper(): v for name, v in built["values"].items()}.get("BOTTOM FRICTION")
    if values is None:
        return np.full(len(flow.x), default)
    values = np.asarray(values, dtype=float)
    law = int(getattr(cfg.friction, "roughness_law", 5) or 5)
    if law != 5:
        values = np.array([ks_from_friction(law, v) if v > 0 else default for v in np.unique(values)])[np.unique(values, return_inverse=True)[1]]
    if len(values) == len(flow.x):
        return values
    from scipy.spatial import cKDTree

    return values[cKDTree(np.column_stack([built["x"], built["y"]])).query(np.column_stack([flow.x, flow.y]))[1]]


def ends(cfg, flow: FlowField) -> tuple[np.ndarray, np.ndarray, str]:
    """The nodes where the fish start and where they want to go, and where these lie in words.

    The lines of ``ecohydraulics.route_lines``, else from the outflow to the inflow of the model, a few cells inside of it: the velocity right at a boundary is that of its condition.
    """
    from axqua.bayescal import MIN_BOUNDARY_NODES

    path = cfg.ecohydraulics.route_lines
    if path is not None:
        import shapely
        from scipy.spatial import cKDTree

        frame = _layer(cfg, path)
        role = frame[_column(frame, ROLE_COLUMNS, path)].astype(str).str.strip().str.lower()
        tree, spacing, found = cKDTree(np.column_stack([flow.x, flow.y])), flow.edge_length, []
        for name in ("start", "target"):
            lines = frame.geometry[role == name]
            if not len(lines):
                raise ConfigError(f"{Path(path).name} has no line with the role {name}", subject="ecohydraulics.route_lines", remedy="Give one line the role start (where the fish come from) and one the role target.")
            points = np.vstack([shapely.get_coordinates(shapely.segmentize(line, max(0.5 * spacing, 0.05))) for line in lines])
            distance, nodes = tree.query(points)
            nodes = np.unique(nodes[distance <= 2.0 * spacing])
            if not len(nodes):
                raise ConfigError(f"the line {name} of {Path(path).name} lies outside of the mesh", subject="ecohydraulics.route_lines")
            found.append(nodes)
        return found[0], found[1], "between the lines of the layer"
    sections = flow.open_sections()
    outlets = [s["nodes"] for s in sections if s["discharge"] < 0]
    inlets = [s["nodes"] for s in sections if s["discharge"] > 0]
    if flow.hops is None or not outlets or not inlets:
        raise ConfigError("the result has no inflow and outflow between which the fish could swim", subject="ecohydraulics.route_lines", remedy="Draw two lines with a column Role (start, target) and select them in the case settings.")
    # a strip of several rows of nodes: a single row can lie on a shallow place that the fish does not have to cross
    row = min(MIN_BOUNDARY_NODES, int(flow.hops[flow.wet].max()) // 4)
    band = np.flatnonzero((flow.hops >= row) & (flow.hops <= 2 * row) & flow.wet)
    apart = [np.hypot(flow.x[band][:, None] - flow.x[np.concatenate(part)], flow.y[band][:, None] - flow.y[np.concatenate(part)]).min(axis=1) for part in (outlets, inlets)]
    return band[apart[0] < apart[1]], band[apart[0] >= apart[1]], "from the outflow to the inflow of the model"


# --------------------------------------------------------------------------- #
# writing
# --------------------------------------------------------------------------- #


def _table(path: Path, rows: list[dict]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({key: (f"{value:.6g}" if isinstance(value, float) else value) for key, value in row.items()} for row in rows)
    return path


def _summary(path: Path, data: dict) -> Path:
    def plain(value):
        if isinstance(value, float) and not np.isfinite(value):
            return None                                 # JSON has no infinity
        if isinstance(value, dict):
            return {str(k): plain(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [plain(v) for v in value]
        return value.item() if isinstance(value, np.generic) else value

    path.write_text(json.dumps(plain(data), indent=2) + "\n", encoding="utf-8")
    return path


def _map(path: Path, flow: FlowField, variables: list[tuple[str, str, np.ndarray]]) -> Path:
    """A mesh layer for QGIS with the bed and *variables*."""
    from axqua.core.selafin import write_geometry

    return write_geometry(path, flow.x, flow.y, flow.triangles, np.zeros(len(flow.x), dtype=np.int32), flow.bed, extra=[(name[:16], unit, np.nan_to_num(values)) for name, unit, values in variables], title="axqua ecohydraulics")


def _remove(path: Path) -> Path:
    path.unlink(missing_ok=True)
    return path


# --------------------------------------------------------------------------- #
# habitat
# --------------------------------------------------------------------------- #


def reach_length(cfg) -> float | None:
    """The length [km] of the channel centerline of the evaluated part; None without a centerline."""
    from axqua.core.geodata import dataset

    if cfg.geodata.channel_centerline is None:
        return None
    data = dataset(cfg)
    line = data.centerline()
    if line is None:
        return None
    outline = _layer(cfg, cfg.ecohydraulics.area).union_all() if cfg.ecohydraulics.area is not None else data.roi_polygon()
    length = float(line.intersection(outline).length) / 1000.0
    return length or None


def habitat_curves(cfg, flows: dict[float, FlowField] | None = None) -> list[habitat.HabitatCurve]:
    """The habitat of the life stages of the case at its discharges."""
    eco = cfg.ecohydraulics
    if not eco.species:
        raise ConfigError("the case names no fish", subject="ecohydraulics.species", remedy="Choose the life stages in the case settings, page Ecohydraulics.")
    flows = flows or series(cfg)
    first = next(iter(flows.values()))
    grain, inside = grain_sizes(cfg, first), inside_area(cfg, first)
    return [habitat.curve(stage, flows, grain=grain, combine=eco.combine, threshold=eco.threshold, inside=inside) for stage in fish.choose(eco.species, eco.fish_table)]


def evaluate_habitat(cfg) -> dict:
    """The habitat over the discharge, the comparison of two flow regimes and the habitat of a season, as far as the case names them."""
    eco, out = cfg.ecohydraulics, folder(cfg)
    flows = series(cfg)
    curves = habitat_curves(cfg, flows)
    length, first = reach_length(cfg), next(iter(flows.values()))
    notes = []
    if any(c.stage.grain is not None for c in curves) and eco.grain_zones is None:
        notes.append("The spawning grounds are judged by depth and velocity only, because the case has no grain sizes of the bed.")
    if any(c.stage.kind == "range" for c in curves):
        notes.append("For life stages with a range instead of a curve, a place is suitable or not. Outside of an optimal range fish live as well, so these areas are a lower limit.")
    rows = [{"life stage": c.stage.key, "discharge [m3/s]": float(q), "wetted area [m2]": float(w), "weighted usable area [m2]": float(u), "suitable area [m2]": float(s), "suitable area [% of the wetted]": float(100 * s / w) if w > 0 else 0.0, **({"suitable area [m2/km]": float(s / length)} if length else {})}
            for c in curves for q, w, u, s in zip(c.discharge, c.wetted, c.weighted, c.suitable)]
    files = [_table(out / "habitat.csv", rows)]
    for c in curves:
        files.append(_map(out / f"habitat-{slug(c.stage.key)}.slf", first, [(f"Q {q:g} M3/S", "", c.maps[q]) for q in c.discharge]))
    changes = []
    if eco.reference_regime and eco.present_regime:
        changes = [habitat.compare_regimes(c, tuple(eco.reference_regime), tuple(eco.present_regime)).__dict__ for c in curves]
        _table(out / "habitat-regimes.csv", [{"life stage": c["stage"], "natural regime [m2]": c["reference"], "present regime [m2]": c["present"], "loss [%]": c["loss"], "grade": c["grade"], "limiting discharge": c["limiting"]} for c in changes])
        files.append(out / "habitat-regimes.csv")
        if any(c["grade"] for c in changes):
            notes.append("The grades were proposed in Switzerland for brown trout (Tonolla 2023).")
    seasons = []
    if eco.flow_record is not None:
        dates, discharge = read_flow_record(eco.flow_record)
        seasons = [habitat.over_season(c, dates, discharge, eco.season_start or None, eco.season_end or None).__dict__ for c in curves]
        _table(out / "habitat-season.csv", [{"life stage": s["stage"], "days": s["days"], "days outside of the simulated discharges [%]": 100 * s["outside"], "mean [m2]": s["mean"], "10 % of the days below [m2]": s["low"], "median [m2]": s["median"], "10 % of the days above [m2]": s["high"]} for s in seasons])
        files.append(out / "habitat-season.csv")
        if seasons and seasons[0]["outside"] > 0.05:
            notes.append(f"{100 * seasons[0]['outside']:.0f} % of the days have a discharge outside of the simulated ones and are not counted.")
    from axqua.ecohydraulics import figures

    files.append(figures.habitat_figure(curves, out / "habitat.png", regimes=(eco.reference_regime, eco.present_regime)))
    data = {"discharges": list(flows), "stages": [{"stage": c.stage.key, "source": c.stage.source, "kind": c.stage.kind, "best_discharge": c.best, "suitable": list(c.suitable), "weighted": list(c.weighted), "wetted": list(c.wetted)} for c in curves],
            "threshold": eco.threshold, "combine": eco.combine, "length_km": length, "regimes": changes, "seasons": seasons, "notes": notes, "files": [str(f) for f in files]}
    _summary(out / "habitat.json", data)
    return data


def read_flow_record(path: Path):
    """Dates and discharges [m3/s] of a table: the first column that reads as dates and the first one after it that reads as numbers. Reads the exports of the Bavarian gauges (semicolons, decimal commas, lines above the header) too."""
    import pandas as pd

    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xls"):
        rows = pd.read_excel(path, header=None, dtype=str).fillna("").values.tolist()
    else:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        rows = [line.split(";" if text.count(";") > text.count(",") else ",") for line in text.splitlines()]
    decimal_comma = path.suffix.lower() not in (".xlsx", ".xls") and any(len(r) > 1 and ";" not in ",".join(r) and re.fullmatch(r"-?\d+,\d+", r[1].strip().strip('"')) for r in rows)
    dates, values = [], []
    for row in rows:
        cells = [str(cell).strip().strip('"') for cell in row]
        if len(cells) < 2 or not re.match(r"^\d{4}-\d{2}-\d{2}|^\d{1,2}\.\d{1,2}\.\d{4}", cells[0]):
            continue
        date = pd.to_datetime(cells[0], errors="coerce", dayfirst="." in cells[0][:5])
        number = cells[1].replace(",", ".") if decimal_comma else cells[1]
        try:
            value = float(number)
        except ValueError:
            continue
        if pd.notna(date) and value >= 0:
            dates.append(date)
            values.append(value)
    if not dates:
        raise ConfigError(f"{path.name} has no rows of date and discharge", subject="ecohydraulics.flow_record", remedy="The first column is the date (2024-05-31 or 31.05.2024), the second the discharge in m3/s.")
    return pd.Series(dates), np.array(values)


# --------------------------------------------------------------------------- #
# stranding
# --------------------------------------------------------------------------- #


def _pool_shapes(flow: FlowField, found: stranding.Traps):
    import shapely

    out = []
    for pool in found.pools:
        nodes = np.zeros(len(flow.x), dtype=bool)
        nodes[pool.nodes] = True
        full = flow.triangles[nodes[flow.triangles].all(axis=1)]
        if len(full):
            shape = shapely.union_all(shapely.polygons(np.stack([flow.x[full], flow.y[full]], axis=-1)))
        else:                                           # a pool of single nodes has no triangle of its own
            shape = shapely.union_all(shapely.buffer(shapely.points(flow.x[pool.nodes], flow.y[pool.nodes]), 0.5 * flow.edge_length))
        out.append(shape)
    return out


def evaluate_stranding(cfg, *, result: str = "") -> dict:
    """The pools of the series of discharges, and the fall of the water in the unsteady result where the case has one (*result* names another file)."""
    import geopandas as gpd

    eco, out = cfg.ecohydraulics, folder(cfg)
    notes, files, data = [], [], {"pools": None, "fall": None}
    flows = series(cfg)
    flow = next(iter(flows.values()))
    inside = inside_area(cfg, flow)
    if len(flows) > 1:
        found = stranding.traps(flows, eco.stranding_depth)
        if inside is not None:
            found.pools = [pool for pool in found.pools if inside[pool.nodes].mean() > 0.5]
            found.cut_off = np.array([sum(p.area for p in found.pools if p.discharge == q) for q in found.discharge])
        rows = [{"discharge [m3/s]": float(q), "area deep enough [m2]": float(w), "area cut off [m2]": float(c), "pools": sum(p.discharge == q for p in found.pools)} for q, w, c in zip(found.discharge, found.wetted, found.cut_off)]
        files.append(_table(out / "stranding-pools.csv", rows))
        path = _remove(out / "stranding-pools.gpkg")
        if found.pools:
            gpd.GeoDataFrame({"Discharge (m3/s)": [p.discharge for p in found.pools], "Area (m2)": [round(p.area, 1) for p in found.pools], "Largest depth (m)": [round(p.depth, 2) for p in found.pools]}, geometry=_pool_shapes(flow, found), crs=int(cfg.crs_epsg)).to_file(path, layer="pools", driver="GPKG")
            files.append(path)
        files.append(_map(out / "stranding.slf", flow, [("CUT OFF AT", "M3/S", found.first)]))
        data["pools"] = {"min_depth": eco.stranding_depth, "rows": rows, "worst": found.worst, "count": len(found.pools)}
        if not found.pools:
            notes.append(f"No pool is cut off at the simulated discharges, for fish that need {100 * eco.stranding_depth:.0f} cm of water.")
    else:
        found = None
        notes.append("The search for pools needs the series of discharges with at least two of them.")
    unsteady = Path(cfg.model_path(result or cfg.results_unsteady_slf))
    fall = None
    if unsteady.is_file():
        times, depths = _depths_over_time(unsteady, len(flow.x), inside)
        fall = stranding.falling_water(times, depths, flow, rate_depth=eco.rate_depth)
        files.append(_map(out / "falling-water.slf", flow, [("FALLING RATE", "CM/MIN", fall.rates), ("WAY TO WATER", "M", fall.ways)]))
        data["fall"] = {"result": unsteady.name, "wetted_area": fall.wetted, "dry_area": fall.dry, "dry_share": fall.dry_share, "dry_grade": fall.dry_grade, "rate": fall.rate, "rate_grades": fall.rate_grades, "rate_depth": eco.rate_depth, "way": fall.way, "longest_way": fall.longest_way}
        _table(out / "falling-water.csv", [{"quantity": q, "value": v, "grade (Swiss guideline)": g} for q, v, g in (
            ("wetted area at the highest level [m2]", fall.wetted, ""), ("area that falls dry [m2]", fall.dry, ""), ("share that falls dry [%]", fall.dry_share, fall.dry_grade),
            ("falling rate [cm/min]", fall.rate, "; ".join(f"{k}: {v}" for k, v in fall.rate_grades.items())), ("mean way to the water [m]", fall.way, ""), ("longest way to the water [m]", fall.longest_way, ""))])
        files.append(out / "falling-water.csv")
        step = float(np.median(np.diff(times))) if len(times) > 1 else 0.0
        if step > 300:
            notes.append(f"The unsteady result has a printout every {step / 60:.0f} minutes. Falling rates of single places need one every few minutes.")
    else:
        notes.append("The falling rate needs the unsteady simulation of an event: enter its hydrograph as the inflow series of the case and run the unsteady simulation.")
    from axqua.ecohydraulics import figures

    if found is not None or fall is not None:
        files.append(figures.stranding_figure(flow, flows, found, fall, out / "stranding.png"))
    data |= {"notes": notes, "files": [str(f) for f in files]}
    _summary(out / "stranding.json", data)
    return data


def _depths_over_time(path: Path, n: int, inside: np.ndarray | None = None):
    """The times of an unsteady result, and a function that reads the depths of one of them, zero outside of *inside*."""
    from axqua.core.selafin import SelafinFile

    slf = SelafinFile(path)
    if slf.npoin != n or slf.n_frames < 3:
        raise ConfigError(f"{path.name} does not belong to the built mesh, or has fewer than three printouts", subject=str(path), remedy="Run the unsteady simulation again after the last build.")
    name = next(v for v in slf.var_names if v.upper() == "WATER DEPTH")

    def row(i: int) -> np.ndarray:
        depth = np.maximum(np.nan_to_num(np.asarray(slf.frame(i, [name])[name], dtype=float)), 0.0)
        return depth if inside is None else np.where(inside, depth, 0.0)

    return np.asarray(slf.times, dtype=float), row


# --------------------------------------------------------------------------- #
# passage
# --------------------------------------------------------------------------- #


def evaluate_passage(cfg, *, result: str = "") -> dict:
    """The best route of the fish upstream at every simulated discharge, or in one *result* (a file, for example ``depth-averaged.slf`` of an OpenFOAM model), for the mean flow and for a fish that keeps to the bed."""
    import geopandas as gpd
    import shapely

    eco, out = cfg.ecohydraulics, folder(cfg)
    group, height, _width = fish.SWIMMERS[eco.fish]
    swimmer = fish.Swimmer(group, float(eco.fish_length), int(eco.fish_share))
    depth = float(eco.passage_depth or fish.passage_depth(eco.fish, eco.fish_length))
    if result:
        path = Path(result).expanduser()
        path = path if path.is_absolute() else Path(cfg.config_dir or ".") / path
        flows = {float("nan"): read_view(path, cfg.wet_depth)}
    else:
        flows = series(cfg)
    rows, shapes, marks, found = [], [], [], {}
    limits = fish.REGIONS.get(eco.fish_region)
    where = ""
    for q, flow in flows.items():
        start, target, where = ends(cfg, flow)
        ks = roughness(cfg, flow)
        for mode in MODES:
            field = flow if mode == MODES[0] else routes.near_bed(flow, ks, 0.5 * height * swimmer.length)
            route = routes.find_route(field, start, target, swimmer, depth, region=eco.fish_region)
            found[(q, mode)] = route
            hardest = route.hardest
            row = {"discharge [m3/s]": q, "fish swims in the": mode, "passable": "yes" if route.passable else "no", "strength needed [%]": 100 * route.effort if np.isfinite(route.effort) else float("nan"), "length of the route [m]": route.length,
                   "hardest stretch [m]": hardest.length if hardest else float("nan"), "its highest velocity [m/s]": hardest.velocity if hardest else float("nan"), "its smallest depth [m]": hardest.depth if hardest else float("nan"),
                   "depth of the deepest way [m]": route.limiting_depth, "reason": route.reason}
            if limits:
                fits = bool(len(route.nodes)) and mode == MODES[0] and flow.depth[route.nodes].min() >= limits[0] and all(s.velocity <= s.allowed for s in route.stretches)
                row[f"within the limits of the {eco.fish_region}"] = ("yes" if fits else "no") if mode == MODES[0] else ""
            rows.append(row)
            if len(route.nodes) > 1:
                shapes.append({"Discharge (m3/s)": q, "Fish swims in the": mode, "Passable": route.passable, "Strength needed (%)": round(100 * route.effort, 1), "geometry": shapely.LineString(np.column_stack([flow.x[route.nodes], flow.y[route.nodes]]))})
            marks += [{"Discharge (m3/s)": q, "Fish swims in the": mode, "Length (m)": round(s.length, 1), "Highest velocity (m/s)": round(s.velocity, 2), "Smallest depth (m)": round(s.depth, 2), "Strength needed (%)": round(100 * s.effort, 1), "geometry": shapely.Point(s.x, s.y)} for s in route.stretches if s.effort > 0.1]
    name = "passage" + (f"-{slug(Path(result).parent.name + '-' + Path(result).stem)}" if result else "")
    files = [_table(out / f"{name}.csv", rows)]
    path = _remove(out / f"{name}.gpkg")
    for layer, items in (("routes", shapes), ("stretches", marks)):
        if items:
            gpd.GeoDataFrame(items, crs=int(cfg.crs_epsg)).to_file(path, layer=layer, driver="GPKG")
    if path.is_file():
        files.append(path)
    from axqua.ecohydraulics import figures

    files.append(figures.passage_figure(flows, found, out / f"{name}.png"))
    notes = [f"The routes lead {where}.",
             f"{eco.fish_share} % of the fish of {100 * swimmer.length:.0f} cm hold at least {swimmer.fastest:.1f} m/s for 3 seconds and {swimmer.speed(fish.LONGEST):.2f} m/s for 30 minutes (Katopodis and Gervais 2016). They recover where the water is slower than {swimmer.resting:.2f} m/s, an assumption of aXqua."]
    data = {"fish": eco.fish, "length": swimmer.length, "share": swimmer.share, "min_depth": depth, "region": eco.fish_region, "rows": rows, "notes": notes, "files": [str(f) for f in files],
            "passable": {mode: [q for q in flows if found[(q, mode)].passable] for mode in MODES}}
    _summary(out / f"{name}.json", data)
    return data


__all__ = ["FOLDER", "ends", "evaluate_habitat", "evaluate_passage", "evaluate_stranding", "habitat_curves", "read_flow_record", "read_view", "series"]
