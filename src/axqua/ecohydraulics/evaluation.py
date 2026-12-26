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
    """The simulated flows of the case by their discharge: the series of discharges, and the steady run of the case where its discharge is not in the series. The steady run has the roughness of the build, so it is left out once the case is calibrated."""
    from axqua import bayescal
    from axqua.solvers.telemac import discharge_series

    flows = {run.discharge: load_field(cfg, run.result) for run in discharge_series.finished(cfg)}
    own, calibrated = bayescal.case_discharge(cfg), bool(discharge_series._parameters(cfg))
    if own and not calibrated and not any(abs(q - own) <= 0.005 * own for q in flows) and Path(cfg.model_path(cfg.results_slf)).is_file():
        flows[float(own)] = load_field(cfg)
    if not flows:
        old = discharge_series.out_of_date(cfg)
        if old or calibrated:
            raise ConfigError("the simulated discharges are from before the last build, calibration or change of the outflow levels" if old else "the case is calibrated, and no discharge was simulated with the calibrated values", subject="ecohydraulics.discharges", remedy="Run the series of discharges (again).")
        raise ConfigError("the case has no result to evaluate", subject="ecohydraulics.discharges", remedy="Run the steady simulation, then the series of discharges.")
    return dict(sorted(flows.items()))


def left_out(cfg) -> list[str]:
    """A note on the simulated discharges that :func:`series` does not use, because the model has changed since."""
    from axqua.solvers.telemac import discharge_series

    old = discharge_series.out_of_date(cfg)
    return [f"Not evaluated: {', '.join(f'{q:g}' for q in old)} m3/s. These discharges were simulated before the last build, calibration or change of the outflow levels. Run the series of discharges again."] if old else []


def read_view(path: Path, wet_depth: float = 0.01, geometry: str = "geometry.slf") -> FlowField:
    """The flow of a 2D result with a mesh of its own, such as the view from above that aXqua writes for an OpenFOAM model (``depth-averaged.slf``). A result of TELEMAC has its coordinates in single precision, half a meter apart in UTM: those of the file *geometry* beside it are taken where it has the same nodes."""
    from axqua.core.selafin import SelafinFile, read_slf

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
    x, y = np.asarray(slf.x, dtype=float), np.asarray(slf.y, dtype=float)
    if not slf.double:
        mesh = read_slf(path.with_name(geometry), frame=0) if path.with_name(geometry).is_file() else None
        rounded = float(np.spacing(np.float32(max(np.abs(x).max(), np.abs(y).max()))))
        if mesh is not None and len(mesh["x"]) == slf.npoin and np.abs(np.asarray(mesh["x"]) - x).max() <= rounded and np.abs(np.asarray(mesh["y"]) - y).max() <= rounded:
            x, y = np.asarray(mesh["x"], dtype=float), np.asarray(mesh["y"], dtype=float)
        else:
            a, b = np.asarray(slf.ikle, dtype=int)[:, :2].T
            edge = float(np.median(np.hypot(x[a] - x[b], y[a] - y[b])))
            if rounded > 0.1 * edge:
                raise ConfigError(f"the coordinates in {path.name} are rounded to {rounded:g} m, and its cells are only {edge:.2g} m large", subject=str(path), remedy=f"Put the file {geometry} of the same model beside it: it has the exact coordinates.")
    return FlowField(x, y, np.asarray(slf.ikle, dtype=int)[:, :3], np.maximum(get("WATER DEPTH"), 0.0), get("VELOCITY U"), get("VELOCITY V"), bed, wet_depth=wet_depth, source=str(path), time=float(slf.times[-1]))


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


def boundary_rows(flow: FlowField) -> int:
    """How many rows of nodes at the inflows and outflows are not evaluated, because the flow there is that of the boundary condition: as many as for measurement points, fewer in a model that is only a few times as long; 0 where the boundaries are not known."""
    from axqua.bayescal import MIN_BOUNDARY_NODES

    return 0 if flow.hops is None else min(MIN_BOUNDARY_NODES, int(flow.hops[flow.wet].max(initial=0)) // 4)


def inside_area(cfg, flow: FlowField) -> np.ndarray | None:
    """The nodes that are evaluated: those in the polygons of ``ecohydraulics.area``, without the rows at the inflows and outflows (:func:`boundary_rows`). None where that is the whole mesh."""
    import shapely

    inside, rows = None, boundary_rows(flow)
    if cfg.ecohydraulics.area is not None:
        inside = np.asarray(shapely.contains_xy(_layer(cfg, cfg.ecohydraulics.area).union_all(), flow.x, flow.y))
        if not inside.any():
            raise ConfigError("the area of the evaluation contains no node of the mesh", subject="ecohydraulics.area")
    if rows:
        away = ~((np.asarray(flow.hops) >= 0) & (np.asarray(flow.hops) < rows))
        inside = away if inside is None else inside & away
        if not inside.any():
            raise ConfigError(f"the area of the evaluation lies within {rows} mesh nodes of an inflow or outflow, where the flow is that of the boundary condition", subject="ecohydraulics.area", remedy="Draw the area farther inside of the model, or make the model longer.")
    return inside


def _boundary_note(flow: FlowField) -> list[str]:
    """What the evaluation leaves out at the ends of the model, in words."""
    rows = boundary_rows(flow)
    return [f"The {rows} rows of mesh nodes at the inflows and outflows (about {rows * flow.edge_length:.0f} m) are not evaluated, because the flow there is that of the boundary condition."] if rows else []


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


def friction_zones(cfg) -> dict[int, tuple[int, float]]:
    """``zone -> (law, coefficient)`` of the built model from its friction table, with the calibrated coefficients where the case was calibrated."""
    from axqua.solvers.telemac import discharge_series, steering

    laws = {name: law for law, name in steering.LAW_NAMES.items()}
    zones: dict[int, tuple[int, float]] = {}
    table = Path(cfg.model_path(cfg.friction_tbl))
    for line in table.read_text(encoding="utf-8").splitlines() if table.is_file() else ():
        parts = line.split()
        if len(parts) >= 3 and parts[0].isdigit() and parts[1] in laws:
            zones[int(parts[0])] = (laws[parts[1]], float(parts[2]))
    for name, value in discharge_series._parameters(cfg).items():
        zone = re.fullmatch(r"zone\s*(\d+)", name.strip(), flags=re.IGNORECASE)
        if zone and int(zone[1]) in zones:
            zones[int(zone[1])] = (zones[int(zone[1])][0], value)
    return zones


def roughness(cfg, flow: FlowField) -> np.ndarray | None:
    """The roughness ks [m] at every node: that of the friction zone of the node (:func:`friction_zones`). None where the friction law of a zone has no ks (Chezy, Haaland)."""
    from axqua.core.selafin import read_slf
    from axqua.rating import ks_from_friction

    zones, geometry = friction_zones(cfg), Path(cfg.model_path(cfg.geometry_slf))
    default = (cfg.friction.default_law, cfg.friction.default_coefficient)
    built = read_slf(geometry, frame=0) if geometry.is_file() else None
    stored = {str(name).strip().upper(): v for name, v in built["values"].items()}.get("FRIC_ID") if built else None
    if stored is None or not zones:
        ks = ks_from_friction(*default)
        return None if ks is None else np.full(len(flow.x), ks)
    ids, place = np.unique(np.rint(np.asarray(stored, dtype=float)).astype(int), return_inverse=True)
    each = [ks_from_friction(*zones.get(int(number), default)) for number in ids]
    if None in each:
        return None
    values = np.array(each, dtype=float)[place]
    if len(values) == len(flow.x):
        return values
    from scipy.spatial import cKDTree

    return values[cKDTree(np.column_stack([built["x"], built["y"]])).query(np.column_stack([flow.x, flow.y]))[1]]


def ends(cfg, flow: FlowField) -> tuple[np.ndarray, np.ndarray, str]:
    """The nodes where the fish start and where they want to go, and where these lie in words.

    The lines of ``ecohydraulics.route_lines``, else from the outflow to the inflow of the model, some cells inside of it: the velocity right at a boundary is that of its condition. Of several inflows and outflows, those with the largest discharge count, or a fish that turns into a tributary would have passed.
    """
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
    outlets = sorted((s for s in sections if s["discharge"] < 0), key=lambda s: s["discharge"])
    inlets = sorted((s for s in sections if s["discharge"] > 0), key=lambda s: -s["discharge"])
    if flow.hops is None or not outlets or not inlets:
        raise ConfigError("the result has no inflow and outflow between which the fish could swim", subject="ecohydraulics.route_lines", remedy="Draw two lines with a column Role (start, target) and select them in the case settings.")
    # a strip of several rows of nodes: a single row can lie on a shallow place that the fish does not have to cross
    row = boundary_rows(flow)
    band = np.flatnonzero((flow.hops >= row) & (flow.hops <= 2 * row) & flow.wet)
    parts = [outlets[0], inlets[0], *outlets[1:], *inlets[1:]]
    apart = np.array([np.hypot(flow.x[band][:, None] - flow.x[part["nodes"]], flow.y[band][:, None] - flow.y[part["nodes"]]).min(axis=1) for part in parts])
    nearest = apart.argmin(axis=0)
    names = ["the outflow" if len(outlets) == 1 else f"the main one of the {len(outlets)} outflows", "the inflow" if len(inlets) == 1 else f"the main one of the {len(inlets)} inflows ({100 * inlets[0]['discharge'] / sum(s['discharge'] for s in inlets):.0f} % of the water)"]
    inset = max((float(apart[i][nearest == i].max()) for i in (0, 1) if (nearest == i).any()), default=0.0)
    words = f"from {names[0]} to {names[1]} of the model. They begin and end up to {inset:.0f} m inside of it, because the velocities near a boundary are those of its condition"
    return band[nearest == 0], band[nearest == 1], words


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

    return write_geometry(path, flow.x, flow.y, flow.triangles + 1, np.zeros(len(flow.x), dtype=np.int32), flow.bed, extra=[(name[:16], unit, np.nan_to_num(values)) for name, unit, values in variables], title="axqua ecohydraulics")


def _remove(path: Path) -> Path:
    path.unlink(missing_ok=True)
    return path


# --------------------------------------------------------------------------- #
# habitat
# --------------------------------------------------------------------------- #


def reach_length(cfg, flow: FlowField, inside: np.ndarray | None) -> float | None:
    """The length [km] of the channel centerline in the part of the mesh that is evaluated (the nodes *inside*); None without a centerline."""
    import shapely
    from scipy.spatial import cKDTree

    from axqua.core.geodata import dataset

    if cfg.geodata.channel_centerline is None:
        return None
    data = dataset(cfg)
    line = data.centerline()
    if line is None:
        return None
    line = line.intersection(data.roi_polygon())
    if line.is_empty:
        return None
    # the share of its points whose nearest node is evaluated
    points = shapely.get_coordinates(shapely.segmentize(line, max(flow.edge_length, 0.1)))
    share = 1.0 if inside is None else float(np.mean(inside[cKDTree(np.column_stack([flow.x, flow.y])).query(points)[1]]))
    return float(line.length) * share / 1000.0 or None


def habitat_curves(cfg, flows: dict[float, FlowField] | None = None) -> list[habitat.HabitatCurve]:
    """The habitat of the lifestages of the case at its discharges."""
    eco = cfg.ecohydraulics
    if not eco.species:
        raise ConfigError("the case names no fish", subject="ecohydraulics.species", remedy="Choose the lifestages in the case settings, page Ecohydraulics.")
    flows = flows or series(cfg)
    first = next(iter(flows.values()))
    grain, inside = grain_sizes(cfg, first), inside_area(cfg, first)
    return [habitat.curve(stage, flows, grain=grain, combine=eco.combine, threshold=eco.threshold, inside=inside) for stage in fish.choose(eco.species, eco.fish_table)]


def evaluate_habitat(cfg) -> dict:
    """The habitat over the discharge, the comparison of two flow regimes and the habitat of a season, as far as the case names them."""
    eco, out = cfg.ecohydraulics, folder(cfg)
    flows = series(cfg)
    curves = habitat_curves(cfg, flows)
    first = next(iter(flows.values()))
    length, notes = reach_length(cfg, first, inside_area(cfg, first)), left_out(cfg) + _boundary_note(first)
    if any(c.stage.grain is not None for c in curves) and eco.grain_zones is None:
        notes.append("The spawning grounds are judged by depth and velocity only, because the case has no grain sizes of the bed.")
    if any(c.stage.kind == "range" for c in curves):
        notes.append("For lifestages with a range instead of a curve, a place is suitable or not. Outside of an optimal range fish live as well, so these areas are a lower limit.")
    rows = [{"lifestage": c.stage.key, "discharge [m3/s]": float(q), "wetted area [m2]": float(w), "weighted usable area [m2]": float(u), "suitable area [m2]": float(s), "suitable area [% of the wetted]": float(100 * s / w) if w > 0 else 0.0, **({"suitable area [m2/km]": float(s / length)} if length else {})}
            for c in curves for q, w, u, s in zip(c.discharge, c.wetted, c.weighted, c.suitable)]
    files = [_table(out / "habitat.csv", rows)]
    for c in curves:
        files.append(_map(out / f"habitat-{slug(c.stage.key)}.slf", first, [(f"Q {q:g} M3/S", "", c.maps[q]) for q in c.discharge]))
    changes = []
    if eco.reference_regime and eco.present_regime:
        compared = [habitat.compare_regimes(c, tuple(eco.reference_regime), tuple(eco.present_regime)) for c in curves]
        changes = [c.__dict__ for c in compared]
        _table(out / "habitat-regimes.csv", [{"lifestage": c["stage"], "natural regime [m2]": c["reference"], "present regime [m2]": c["present"], "loss [%]": c["loss"], "grade": c["grade"], "limiting discharge": c["limiting"], "smallest between the present discharges [m2]": c["between"], "suitable all the time, natural [m2]": c["lasting_reference"], "suitable all the time, present [m2]": c["lasting_present"]} for c in changes])
        files.append(out / "habitat-regimes.csv")
        if any(c["grade"] for c in changes):
            notes.append("The grades were proposed in Switzerland for brown trout (Tonolla 2023).")
        dips = [c for c in compared if c.dips]
        if dips:
            notes.append("The comparison looks at the low and the high discharge only, and can be too favorable here: between the two present discharges, less is suitable (" + ", ".join(f"{c.stage}: {c.between:.0f} m2 at {c.between_at:g} m3/s" for c in dips) + "). It can still be right for a lifestage that makes few demands on the depth and the velocity.")
    seasons = []
    if eco.flow_record is not None:
        dates, discharge = read_flow_record(eco.flow_record)
        seasons = [habitat.over_season(c, dates, discharge, eco.season_start or None, eco.season_end or None).__dict__ for c in curves]
        _table(out / "habitat-season.csv", [{"lifestage": s["stage"], "days": s["days"], "days outside of the simulated discharges [%]": 100 * s["outside"], "mean [m2]": s["mean"], "10 % of the days below [m2]": s["low"], "median [m2]": s["median"], "10 % of the days above [m2]": s["high"]} for s in seasons])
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
    """Dates and discharges [m3/s] of a table: the date in the first column, the discharge in the second. Reads the exports of the Bavarian gauges (semicolons, decimal commas, lines above the header) too. What stands behind the first date separates the columns, whatever the lines above it contain."""
    import pandas as pd

    path = Path(path)
    day = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4})(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?"
    delimiter = ""
    if path.suffix.lower() in (".xlsx", ".xls"):
        rows = pd.read_excel(path, header=None, dtype=str).fillna("").values.tolist()
    else:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        first = re.search(rf'^\s*"?{day}"?\s*([;,\t])', text, flags=re.M)
        delimiter = first[1] if first else ";"
        rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    dates, values = [], []
    for row in rows:
        cells = [str(cell).strip().strip('"') for cell in row]
        if len(cells) < 2 or not re.fullmatch(day, cells[0]):
            continue
        date = pd.to_datetime(cells[0], errors="coerce", dayfirst="." in cells[0][:5])
        try:
            value = _discharge(cells[1], thousands=delimiter == ",")
        except ValueError:
            continue
        if pd.notna(date) and value >= 0:
            dates.append(date)
            values.append(value)
    if not dates:
        raise ConfigError(f"{path.name} has no rows of date and discharge", subject="ecohydraulics.flow_record", remedy="The first column is the date (2024-05-31 or 31.05.2024), the second the discharge in m3/s.")
    return pd.Series(dates), np.array(values)


def _discharge(text: str, *, thousands: bool) -> float:
    """A number with a decimal point or a decimal comma. Of a point and a comma, the first one separates the thousands; a comma alone does so with *thousands* (a table whose columns commas separate) where three digits follow."""
    if "," in text and "." in text:
        text = text.replace("," if text.index(",") < text.index(".") else ".", "")
    elif thousands and re.fullmatch(r"\d{1,3}(,\d{3})+", text):
        text = text.replace(",", "")
    return float(text.replace(",", "."))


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
    """The places of the series of discharges that are cut off from the main channel, and the fall of the water in the unsteady result where the case has one (*result* names another file)."""
    import geopandas as gpd

    eco, out = cfg.ecohydraulics, folder(cfg)
    notes, files, data = left_out(cfg), [], {"pools": None, "fall": None}
    flows = series(cfg)
    flow = next(iter(flows.values()))
    inside = inside_area(cfg, flow)
    notes += _boundary_note(flow)
    if len(flows) > 1:
        found = stranding.traps(flows, eco.stranding_depth, inside, eco.stranding_speed or None)
        rows = [{"discharge [m3/s]": float(q), "area deep enough [m2]": float(w), "area cut off [m2]": float(c), "of it behind fast water [m2]": float(b), "pools": sum(p.discharge == q and not p.fast for p in found.pools)} for q, w, c, b in zip(found.discharge, found.wetted, found.cut_off, found.behind)]
        files.append(_table(out / "stranding-pools.csv", rows))
        path = _remove(out / "stranding-pools.gpkg")
        if found.pools:
            gpd.GeoDataFrame({"Discharge (m3/s)": [p.discharge for p in found.pools], "Area (m2)": [round(p.area, 1) for p in found.pools], "Largest depth (m)": [round(p.depth, 2) for p in found.pools], "Cut off by": ["fast water" if p.fast else "shallow water" for p in found.pools]}, geometry=_pool_shapes(flow, found), crs=int(cfg.crs_epsg)).to_file(path, layer="pools", driver="GPKG")
            files.append(path)
        files.append(_map(out / "stranding.slf", flow, [("CUT OFF AT", "M3/S", found.first)]))
        data["pools"] = {"min_depth": eco.stranding_depth, "speed": eco.stranding_speed, "rows": rows, "worst": found.worst, "count": len(found.pools)}
        if not found.pools:
            notes.append(f"No place is cut off at the simulated discharges, for fish that need {100 * eco.stranding_depth:.0f} cm of water" + (f" and swim {eco.stranding_speed:g} m/s." if eco.stranding_speed else "."))
    else:
        found = None
        notes.append("The search for pools needs the series of discharges with at least two of them.")
    unsteady = Path(cfg.model_path(result or cfg.results_unsteady_slf))
    fall = None
    if unsteady.is_file() or result:
        try:
            times, depths = _depths_over_time(unsteady, len(flow.x))
            fall = stranding.falling_water(times, depths, flow, rate_depth=eco.rate_depth, inside=inside)
        except ConfigError as exc:                      # the pools do not depend on it
            if result:
                raise
            notes.append(f"The falling rate was not evaluated: {exc.message}. {exc.remedy or ''}".strip())
    if fall is not None and not result and (missing := _uncalibrated(cfg)):
        notes.append(missing)
    if fall is not None:
        files.append(_map(out / "falling-water.slf", flow, [("FALLING RATE", "CM/MIN", fall.rates), ("WAY TO WATER", "M", fall.ways)]))
        data["fall"] = {"result": unsteady.name, "wetted_area": fall.wetted, "dry_area": fall.dry, "dry_share": fall.dry_share, "dry_grade": fall.dry_grade, "rate": fall.rate, "rate_grades": fall.rate_grades, "rate_depth": eco.rate_depth, "way": fall.way, "longest_way": fall.longest_way}
        _table(out / "falling-water.csv", [{"quantity": q, "value": v, "grade (Swiss guideline)": g} for q, v, g in (
            ("wetted area at the highest level [m2]", fall.wetted, ""), ("area that falls dry [m2]", fall.dry, ""), ("share that falls dry [%]", fall.dry_share, fall.dry_grade),
            ("falling rate [cm/min]", fall.rate, "; ".join(f"{k}: {v}" for k, v in fall.rate_grades.items())), ("mean way to the water [m]", fall.way, ""), ("longest way to the water [m]", fall.longest_way, ""))])
        files.append(out / "falling-water.csv")
        step = float(np.median(np.diff(times))) if len(times) > 1 else 0.0
        if step > 300:
            notes.append(f"The unsteady result has a printout every {step / 60:.0f} minutes. Falling rates of single places need one every few minutes.")
        held = None if result else _level_held(cfg)
        if held is not None:
            notes.append(f"The outflow level stayed at {held:.2f} m during the event. Where the river goes on freely there, the falling rate near the outflow is wrong: enter an outflow level for each discharge, and simulate the event again.")
    elif not unsteady.is_file():
        notes.append("The falling rate needs the unsteady simulation of an event: enter its hydrograph as the inflow series of the case and run the unsteady simulation.")
    from axqua.ecohydraulics import figures

    if found is not None or fall is not None:
        files.append(figures.stranding_figure(flow, flows, found, fall, out / "stranding.png"))
    data |= {"notes": notes, "files": [str(f) for f in files]}
    _summary(out / "stranding.json", data)
    return data


def _uncalibrated(cfg) -> str:
    """A note where the last unsteady run had other calibrated values than the case has now; empty where they are the same."""
    from axqua.solvers.telemac import discharge_series, unsteady

    wanted, had = discharge_series._parameters(cfg), unsteady.calibrated_values(cfg)
    if had is None or (wanted.keys() == had.keys() and all(abs(had[name] - value) <= 1e-6 * max(abs(value), 1e-9) for name, value in wanted.items())):
        return ""
    return ("The event was simulated " + ("with other calibrated values than the case has now" if had else "without the calibrated values") + ", so the area that falls dry and the falling rate do not belong to the calibrated model. Simulate the event again: button Simulate the event in the window Ecohydraulics, or the option calibrated_values=true.")


def _level_held(cfg) -> float | None:
    """The outflow level [m] that the last unsteady run kept while its discharge changed, from its liquid-boundaries file; None where the level changed too, or the file does not say."""
    path = Path(cfg.model_path(cfg.liquid_boundaries_file))
    try:
        names, _units, *lines = [line.split() for line in path.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
        table = np.array(lines, dtype=float)
        spread = {kind: [np.ptp(table[:, i]) / max(np.abs(table[:, i]).max(), 1e-9) for i, name in enumerate(names) if name.startswith(kind)] for kind in ("Q(", "SL(")}
    except (OSError, ValueError, IndexError):
        return None
    if not spread["SL("] or max(spread["Q("], default=0.0) <= 0.05 or max(spread["SL("]) > 1e-6:
        return None
    return float(table[0, next(i for i, name in enumerate(names) if name.startswith("SL("))])


def _depths_over_time(path: Path, n: int):
    """The times of an unsteady result, and a function that reads the depths of one of them."""
    from axqua.core.selafin import SelafinFile

    if not path.is_file():
        raise ConfigError(f"there is no result {path}", subject=str(path))
    slf = SelafinFile(path)
    if slf.npoin != n or slf.n_frames < 3:
        raise ConfigError(f"{path.name} does not belong to the built mesh, or has fewer than three printouts", subject=str(path), remedy="Run the unsteady simulation again after the last build.")
    name = next(v for v in slf.var_names if v.upper() == "WATER DEPTH")

    def row(i: int) -> np.ndarray:
        return np.maximum(np.nan_to_num(np.asarray(slf.frame(i, [name])[name], dtype=float)), 0.0)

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
        flows = {float("nan"): read_view(path, cfg.wet_depth, cfg.geometry_slf)}
    else:
        flows = series(cfg)
    rows, shapes, marks, found = [], [], [], {}
    where = ""
    for q, flow in flows.items():
        start, target, where = ends(cfg, flow)
        ks = roughness(cfg, flow)
        modes = MODES if ks is not None else MODES[:1]
        for mode in modes:
            field = flow if mode == MODES[0] else routes.near_bed(flow, ks, 0.5 * height * swimmer.length)
            route = routes.find_route(field, start, target, swimmer, depth)
            found[(q, mode)] = route
            hardest = route.hardest
            row = {"discharge [m3/s]": q, "fish swims in the": mode, "passable": "yes" if route.passable else "no", "strength needed [%]": 100 * route.effort if np.isfinite(route.effort) else float("nan"), "length of the route [m]": route.length,
                   "hardest stretch [m]": hardest.length if hardest else float("nan"), "its highest velocity [m/s]": hardest.velocity if hardest else float("nan"), "its smallest depth [m]": hardest.depth if hardest else float("nan"),
                   "depth of the deepest way [m]": route.limiting_depth, "reason": route.reason}
            if eco.fish_region:
                fits, why = routes.within_limits(flow, start, target, eco.fish_region) if mode == MODES[0] else (None, "")
                row |= {f"within the limits of the {eco.fish_region}": {True: "yes", False: "no", None: ""}[fits], "why not": why}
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
    notes = [*([] if result else left_out(cfg)), f"The routes lead {where}.",
             f"{eco.fish_share} % of the fish of {100 * swimmer.length:.0f} cm hold at least {swimmer.fastest:.1f} m/s for 3 seconds and {swimmer.speed(fish.LONGEST):.2f} m/s for 30 minutes (Katopodis and Gervais 2016). They recover where the water is slower than {swimmer.resting:.2f} m/s, an assumption of aXqua."]
    if len(modes) < len(MODES):
        notes.append("The fish that swims near the bed was not evaluated, because the friction law of the model has no roughness height ks. Laws with one are Nikuradse, Strickler and Manning.")
    data = {"fish": eco.fish, "length": swimmer.length, "share": swimmer.share, "min_depth": depth, "region": eco.fish_region, "rows": rows, "notes": notes, "files": [str(f) for f in files],
            "passable": {mode: [q for q in flows if found[(q, mode)].passable] for mode in modes}}
    _summary(out / f"{name}.json", data)
    return data


__all__ = ["FOLDER", "ends", "evaluate_habitat", "evaluate_passage", "evaluate_stranding", "habitat_curves", "left_out", "read_flow_record", "read_view", "series"]
