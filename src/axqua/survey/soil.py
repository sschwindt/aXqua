"""A survey of the soil, the rain and the runoff of a catchment, for a case in the hydrology mode.

The Green-Ampt model of the case needs per soil and land cover the saturated hydraulic conductivity Ks, the porosity (the water content at saturation), the suction at the wetting front (from the texture) and the soil moisture at the start of an event; its result is the runoff at the outlets. A survey cannot measure all of that everywhere, and nobody can afford a dense survey over square kilometers, so this plan measures each of them as often as the mean of a part of the catchment needs, from published spreads:

* **Soil moisture** with a handheld probe in the top 6 cm. The number of readings for the mean of the catchment within ``moisture_accuracy`` at 95 % is ``N = (t sigma / delta)^2`` with the standard deviation of soil moisture at the size of the catchment, after Famiglietti et al. (2008, their sampling error with Student's t): 0.036 m3/m3 over 2.5 m and 0.071 over 50 km (their abstract), about 0.040, 0.043, 0.053 and 0.060 over 16 m, 100 m, 800 m and 1.6 km (read off their figure of the standard deviation by extent). Jacobs et al. (2004) needed 3 to 32 readings per field of 800 m for 0.02 m3/m3. Loggers stay through the season (``moisture_stations``): a place whose moisture follows the mean of a field at all times exists (Vachaud et al. 1985), so a logger there gives the moisture at the start of every event.
* **Soil cores** of 100 cm3 for the bulk density, from which the porosity follows (``1 - rho_b / rho_s``), the gravimetric moisture that checks the probe, and the texture that gives the suction. Their number for the porosity within ``porosity_accuracy`` uses the coefficient of variation of the bulk density, 8.9 % at a mean of 1.413 g/cm3 (Usowicz and Lipiec 2021, 0 to 20 cm, Table 1).
* **Infiltration tests** for Ks, as many as the geometric mean needs to lie within ``ks_factor`` at 95 %: ``n = (t s / ln f)^2`` with ``s = sqrt(ln(1 + CV^2))`` the standard deviation of ln Ks for a coefficient of variation of 77.3 % (the same paper, Ks of 100 cm3 cores in the laboratory). A single-ring test after Lassabatère et al. (2006) gives the retention curve with it.
* **The rain** at one gauge or more (the rain of the model is uniform in space) and **the runoff** at the outflow lines that drain at least ``outlet_share`` of it in the hydrology run: the runoff of an event is what the model is compared with, and another event validates it.
* **Erosion**, optionally, as two terrain models before and after a season with control points on ground that cannot move.

The catchment is divided into parts by soil zone and land cover (the strata); sealed ground needs no test, parts smaller than ``min_share`` of the ground that infiltrates are left out, and at most ``max_strata`` are surveyed. Places are set at the centers of compact pieces of equal area of each part (spatial coverage sampling, Walvoort et al. 2010), keeping ``edge_distance`` from the outline where the part allows it. The round from the access point walks straight lines across the fields.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from axqua.survey import placement, walk
from axqua.survey.field import FlowField, SurveyError
from axqua.survey.rounds import clock_of, plan_round, round_numbers
from axqua.survey.schedule import fmt_clock, fmt_duration
from axqua.survey.settings import SurveySettings

#: The standard deviation of soil moisture [m3/m3] by the extent of the area [m] (Famiglietti et al. 2008: the ends from the abstract, the middle read off their figure).
MOISTURE_SPREAD = ((2.5, 0.036), (16.0, 0.040), (100.0, 0.043), (800.0, 0.053), (1600.0, 0.060), (50000.0, 0.071))
#: Coefficient of variation of Ks and of the bulk density, and the mean bulk density [g/cm3] (Usowicz and Lipiec 2021, Table 1).
KS_CV, BULK_CV, BULK_DENSITY = 0.773, 0.089, 1.413
#: The density of the mineral grains [g/cm3], the usual value for a mineral soil.
PARTICLE_DENSITY = 2.65
#: Classes of the land cover map where no rain gauge stands: under trees, beside buildings, on water.
SHELTERED = ("tree-cover", "mangroves", "shrubland", "building", "road", "railway", "built-up", "osm-water", "water", "wetland")
#: The tasks at a place of a part of the catchment, in the order they are named.
TASKS = ("moisture", "core", "infiltration", "station")
TASK_WORDS = {"moisture": "moisture", "core": "core", "infiltration": "infiltration test", "station": "moisture logger", "sealed": "control point on sealed ground", "mark": "control point: set a mark"}
#: The other places of the plan.
GAUGE, RUNOFF, CONTROL = "rain gauge", "runoff station", "control point"
PREFIX = {"place": "P", GAUGE: "R", RUNOFF: "Q", CONTROL: "K"}
#: The readings of the soil moisture of one survey fall within this many hours (Jacobs et al. 2004: 3 to 4 h each afternoon).
MOISTURE_HOURS = 4.0
#: What the plan cannot do yet.
NOT_YET = "Reading the measurements into the case (the moisture into hydrology.initial_water_content, Ks and the porosity into the soil table) is not yet available."


def moisture_spread(extent: float) -> float:
    """The standard deviation of soil moisture [m3/m3] over an area of *extent* [m], interpolated in the logarithm of the extent and held at the ends."""
    sizes, spreads = zip(*MOISTURE_SPREAD)
    return float(np.interp(math.log10(max(extent, 1e-3)), np.log10(sizes), spreads))


def sample_size(spread: float, accuracy: float, *, at_least: int = 2) -> int:
    """The number of samples whose mean lies within *accuracy* of the true mean at 95 % when one sample spreads by *spread*: the smallest n with ``n >= (t spread / accuracy)^2``, Student's t for n - 1 degrees of freedom. (Iterating the formula can swing between two numbers for ever.)"""
    from scipy.stats import t as student

    if not spread > 0 or not accuracy > 0:
        return at_least
    n = max(int(at_least), 2)
    while n < 100000 and (student.ppf(0.975, n - 1) * spread / accuracy) ** 2 > n:
        n += 1
    return n


def ks_tests(factor: float, cv: float = KS_CV) -> int:
    """Infiltration tests for the geometric mean of a lognormal Ks within *factor* at 95 %."""
    return sample_size(math.sqrt(math.log(1.0 + cv * cv)), math.log(factor))


def soil_cores(porosity_accuracy: float, cv: float = BULK_CV, bulk_density: float = BULK_DENSITY) -> int:
    """Soil cores for the mean porosity within *porosity_accuracy* at 95 %: the porosity is ``1 - rho_b / rho_s``, so it spreads by ``CV rho_b / rho_s``."""
    return sample_size(cv * bulk_density / PARTICLE_DENSITY, porosity_accuracy)


class StraightRouter:
    """Walking times along straight lines between the sites of a plan, as across the fields of a catchment. It answers like :class:`axqua.survey.walk.Router`, so that :func:`axqua.survey.rounds.plan_round` plans the round and the days."""

    def __init__(self, sites_xy, speed_kmh: float) -> None:
        self.xy = np.asarray([(float(x), float(y)) for x, y in sites_xy])
        self.speed = float(speed_kmh) * walk.KMH
        self.meters = np.hypot(self.xy[:, None, 0] - self.xy[None, :, 0], self.xy[:, None, 1] - self.xy[None, :, 1])
        self.seconds = self.meters / self.speed

    def reachable(self, start: int = 0) -> np.ndarray:
        return np.ones(len(self.xy), dtype=bool)

    def road_minutes(self, i: int, j: int) -> float:
        return 0.0

    def path_rows(self, i: int, j: int, start: float, **row) -> list[dict]:
        coords = [tuple(self.xy[i]), tuple(self.xy[j])]
        return [{**row, "from": i, "to": j, "start": fmt_clock(start), "minutes": round(self.seconds[i, j] / 60.0, 1), "length": round(float(self.meters[i, j]), 1), "in_water": 0.0, "coords": coords}]


def node_areas(flow: FlowField) -> np.ndarray:
    from axqua.survey.sediment import node_areas as areas

    return areas(flow)


def _geometry_values(cfg) -> dict:
    from axqua.core.selafin import read_slf

    geo = read_slf(Path(cfg.model_path(cfg.geometry_slf)), frame=0)
    return {str(name).strip().upper(): np.asarray(values) for name, values in (geo.get("values") or {}).items()}


def land_cover_names(cfg) -> dict[int, dict]:
    """``zone -> {"class", "name", "cover", "infiltration"}`` from the roughness table where it is a land cover table, else empty."""
    from axqua.hydrology import landcover

    table = cfg.geodata.roughness_table
    if table is None:
        return {}
    try:
        rows = landcover.read_table(Path(table))
    except (OSError, landcover.LandCoverError):
        return {}
    out = {}
    for row in rows:
        try:
            zone = int(float(row["zone_id"]))
        except (KeyError, TypeError, ValueError):
            continue
        known = landcover.CLASSES.get(row.get("class", ""))
        out[zone] = {"class": row.get("class", ""), "name": known.name if known else row.get("class", ""), "cover": row.get("cover", ""), "infiltration": landcover._yes(row.get("infiltration", "yes"))}
    return out


def strata(cfg, flow: FlowField, settings: SurveySettings, area: np.ndarray) -> tuple[np.ndarray, list[dict], list[str], np.ndarray]:
    """The parts of the catchment by soil zone and land cover: ``(index of the part of every node (-1: none), parts, warnings, sealed)``. A part is ``{"soil", "texture", "ks", "cover_zone", "cover", "class", "area", "share", "label"}``, the largest first; only those that are surveyed have an index."""
    from axqua.hydrology import soil

    s = settings.soil
    if cfg.hydrology.infiltration == "none":
        raise SurveyError("the case lets no water infiltrate (hydrology.infiltration: none): there is no soil to survey", remedy="Choose the Green-Ampt infiltration of the case, or plan another kind of survey.")
    zones = soil.case_zones(cfg)
    ids, sealed = soil.node_zones(cfg, flow.x, flow.y, zones)
    ks = np.array([zones[int(i)].ks_mm_h for i in ids], dtype=float)
    sealed = sealed | (ks <= 0.0)
    cover = np.zeros(len(flow.x), dtype=int)
    if cfg.geodata.roughness_zones is not None:
        stored = _geometry_values(cfg).get("FRIC_ID")
        if stored is not None and len(stored) == len(cover):
            cover = np.rint(stored.astype(float)).astype(int)
    names = land_cover_names(cfg)
    for zone, entry in names.items():
        if not entry["infiltration"]:
            sealed |= cover == zone
    ground = ~sealed
    total = float(area[ground].sum())
    if not total > 0:
        raise SurveyError("every node of the case lies under a sealed surface or in a soil with Ks = 0: there is no soil to survey", remedy="Check the sealed surfaces and the soil table of the case.")
    keys = sorted({(int(a), int(b)) for a, b in zip(ids[ground], cover[ground])})
    several_soils = len({k[0] for k in keys}) > 1
    parts = []
    for soil_zone, cover_zone in keys:
        inside = ground & (ids == soil_zone) & (cover == cover_zone)
        z = zones[soil_zone]
        entry = names.get(cover_zone, {})
        texture = z.texture or f"soil zone {soil_zone}"
        what = entry.get("name") or (f"land cover zone {cover_zone}" if cover_zone else "")
        label = ", ".join(text for text in ((texture if several_soils or not what else texture), what.lower() if what else "") if text)
        parts.append({"soil": soil_zone, "texture": z.texture, "ks": round(float(z.ks_mm_h), 3), "cover_zone": cover_zone, "cover": entry.get("cover", ""), "class": entry.get("class", ""),
                      "area": round(float(area[inside].sum()), 1), "share": round(float(area[inside].sum()) / total, 3), "label": label})
    parts.sort(key=lambda p: -p["area"])
    warnings = []
    kept = [p for p in parts if p["share"] >= s.min_share][:max(int(s.max_strata), 1)]
    if not kept:
        kept = parts[:1]
    left = [p for p in parts if p not in kept]
    small = [p for p in left if p["share"] < s.min_share]
    beyond = [p for p in left if p["share"] >= s.min_share]
    if beyond:
        named = ", ".join(f"{p['label']}: {100 * p['share']:.0f} %" for p in beyond)
        warnings.append(f"{len(beyond)} more part{'s' if len(beyond) > 1 else ''} of the catchment ({named}) would need a survey of {'their' if len(beyond) > 1 else 'its'} own, and at most {s.max_strata} are planned: take {'their' if len(beyond) > 1 else 'its'} values from the part of the same soil or land cover, or raise the number of parts")
    if small:
        warnings.append(f"{len(small)} small part{'s' if len(small) > 1 else ''} of the catchment, together {100 * sum(p['share'] for p in small):.0f} % of the ground that lets water infiltrate, {'are' if len(small) > 1 else 'is'} not surveyed")
    index = np.full(len(flow.x), -1, dtype=int)
    for k, p in enumerate(kept):
        index[ground & (ids == p["soil"]) & (cover == p["cover_zone"])] = k
    return index, kept, warnings, sealed


def outflow_lines(cfg, flow: FlowField) -> list[dict]:
    """The liquid lines of the outline in TELEMAC's numbering, read from the ``.cli`` of the build: ``[{"index", "kind", "nodes"}]``. Lines on the outline of an island are not numbered here."""
    from axqua.solvers.telemac.boundary import _front2_runs, row_kind

    cli = Path(cfg.model_path(cfg.boundary_cli))
    if not cli.is_file():
        return []
    rows = []
    for line in cli.read_text().splitlines():
        tokens = line.partition("#")[0].split()
        if len(tokens) >= 12:
            rows.append((int(float(tokens[11])) - 1, row_kind(line)))
    if not rows:
        return []
    edges = {(int(min(a, b)), int(max(a, b))) for a, b in flow.outline_edges()}
    end = len(rows)
    for k in range(1, len(rows)):                     # the outer loop comes first; an island begins where the walk jumps
        a, b = rows[k - 1][0], rows[k][0]
        if (min(a, b), max(a, b)) not in edges:
            end = k
            break
    nodes = [n for n, _ in rows[:end]]
    kinds = [kind for _, kind in rows[:end]]
    out = []
    for kind, members in _front2_runs(nodes, kinds, flow.x, flow.y):
        if kind in ("inflow", "outflow"):
            out.append({"index": len(out) + 1, "kind": kind, "nodes": list(members)})
    return out


def outlet_volumes(cfg) -> dict[int, dict]:
    """``boundary -> {"volume", "outlet"}`` from ``boundary-volumes.csv`` of the hydrology report, or empty."""
    import csv

    path = Path(cfg.postprocessing_dir) / "hydrology" / "boundary-volumes.csv"
    if not path.is_file():
        return {}
    out = {}
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                out[int(row["boundary"])] = {"volume": float(row["volume_m3"]), "outlet": row.get("outlet", ""), "kind": row.get("kind", "")}
            except (KeyError, TypeError, ValueError):
                continue
    return out


def highest_depth(path) -> np.ndarray | None:
    """The highest water depth of every node over all printouts of a result, or None where it cannot be read."""
    from axqua.core.selafin import SelafinFile

    try:
        slf = SelafinFile(Path(path))
        names = {name.upper(): name for name in slf.var_names}
        if "WATER DEPTH" not in names:
            return None
        top = None
        for i in range(slf.n_frames):
            depth = np.nan_to_num(np.asarray(slf.frame(i, [names["WATER DEPTH"]])[names["WATER DEPTH"]], dtype=float))
            top = depth if top is None else np.maximum(top, depth)
        return top
    except (OSError, ValueError, KeyError, IndexError):
        return None


def _polygons(flow: FlowField, index: np.ndarray, part: int, tolerance: float):
    """The ground of the nodes whose *index* is *part*, as one (multi)polygon: the share of every triangle nearest to each of its nodes (the median dual cell), so that two parts meet halfway between their nodes."""
    import shapely

    tri = flow.triangles
    xy = np.column_stack([flow.x, flow.y])
    centroid = xy[tri].mean(axis=1)
    pieces = []
    for k in range(3):
        mine = index[tri[:, k]] == part
        if not mine.any():
            continue
        a, b, c = xy[tri[mine, k]], xy[tri[mine, (k + 1) % 3]], xy[tri[mine, (k + 2) % 3]]
        quad = np.stack([a, 0.5 * (a + b), centroid[mine], 0.5 * (a + c), a], axis=1)
        pieces.append(shapely.polygons(quad))
    if not pieces:
        return None
    union = shapely.union_all(np.concatenate(pieces))
    return union.simplify(tolerance) if tolerance > 0 else union


def coverage(xy: np.ndarray, weights: np.ndarray, n: int, *, iterations: int = 100) -> list[int]:
    """Spatial coverage sampling (Walvoort et al. 2010): *n* compact pieces of the nodes *xy* by k-means weighted by their area, and the node nearest the center of each. The first is the piece nearest the center of all, the place of a logger.

    Farthest-point sampling had put the places at the edges of every part, where a soil is least like the rest of it.
    """
    from scipy.spatial import cKDTree

    n = min(int(n), len(xy))
    if n <= 0:
        return []
    weights = np.maximum(np.asarray(weights, dtype=float), 1e-12)
    centers = xy[placement.spread(xy, n)].astype(float)            # a start that does not depend on chance
    for _ in range(iterations):
        nearest = cKDTree(centers).query(xy)[1]
        moved = np.array([np.average(xy[nearest == k], axis=0, weights=weights[nearest == k]) if (nearest == k).any() else centers[k] for k in range(n)])
        if np.allclose(moved, centers, atol=1e-3):
            break
        centers = moved
    middle = np.average(xy, axis=0, weights=weights)
    tree, picks = cKDTree(xy), []
    for center in centers[np.argsort(np.hypot(*(centers - middle).T))]:
        for j in np.atleast_1d(tree.query(center, k=min(len(xy), n + 1))[1]):
            if int(j) not in picks:
                picks.append(int(j))
                break
    return picks


def _deal(shares: list[float], total: int, least: int) -> list[int]:
    """*total* places dealt by *shares*, at least *least* each, by the largest remainders."""
    n = len(shares)
    counts = [least] * n
    left = max(total - least * n, 0)
    if left and sum(shares) > 0:
        raw = [left * s / sum(shares) for s in shares]
        counts = [c + int(r) for c, r in zip(counts, raw)]
        rest = left - sum(int(r) for r in raw)
        for k in sorted(range(n), key=lambda k: -(raw[k] - int(raw[k])))[:rest]:
            counts[k] += 1
    return counts


def erosion_survey(cfg, settings: SurveySettings) -> str:
    """``dem`` or ``none``: what the setting ``soil.erosion`` means for the case."""
    choice = settings.soil.erosion
    if choice == "auto":
        return "dem" if cfg.morphodynamics.enabled else "none"
    return choice


def plan_soil(cfg, flow: FlowField, settings: SurveySettings, access=None, *, sun=None) -> dict:
    """Plan the survey of the soil, the rain and the runoff of a catchment from the access point ``(x, y)``.

    *flow* is the hydrology result of the case on its mesh. Refused for a case that is not in the hydrology mode.
    """
    from axqua.survey.sediment import level_of_detection

    if not getattr(cfg, "hydrology_mode", False):
        raise SurveyError("the survey of the soil, the rain and the runoff is planned for a case in the hydrology mode", remedy="Switch on the hydrology mode of the case (Mesh generation, check box Hydrology mode), build it and run the hydrology simulation.")
    s = settings.soil
    warnings: list[str] = []
    area = node_areas(flow)
    index, parts, more, sealed = strata(cfg, flow, settings, area)
    warnings += more
    ground_area = float(area[~sealed].sum())
    extent = math.sqrt(ground_area)
    spread = moisture_spread(extent)
    needed = int(s.moisture_points) if s.moisture_points > 0 else sample_size(spread, s.moisture_accuracy)
    shares = [p["share"] for p in parts]
    moisture = _deal(shares, needed, int(s.min_points))
    n_ks, n_core = ks_tests(s.ks_factor), soil_cores(s.porosity_accuracy)
    edge = flow.edge_length
    spacing = float(settings.min_spacing) if settings.min_spacing > 0 else 2.0 * edge

    import shapely

    outline = shapely.MultiLineString([[(flow.x[a], flow.y[a]), (flow.x[b], flow.y[b])] for a, b in flow.outline_edges()])
    inside_edge = shapely.distance(shapely.points(flow.x, flow.y), outline) >= s.edge_distance
    z = np.asarray(flow.bed, dtype=float)
    zspan = float(np.ptp(z)) or 1.0
    features = np.column_stack([(flow.x - flow.x.min()) / extent, (flow.y - flow.y.min()) / extent, 0.5 * (z - z.min()) / zspan])

    nodes: list[int] = []
    what: list[str] = []
    tasks: list[list[str]] = []
    part_of: list[int] = []
    for k, p in enumerate(parts):
        count = max(moisture[k], n_core, n_ks)
        inside = index == k
        candidates = inside & inside_edge
        if candidates.sum() < count:
            candidates = inside
        rows = np.flatnonzero(candidates)
        picks = coverage(np.column_stack([flow.x[rows], flow.y[rows]]), area[rows], count)
        if len(picks) < count:
            warnings.append(f"only {len(picks)} of {count} places fit into the part '{p['label']}': it has fewer nodes than places")
        p.update(places=len(picks), moisture=len(picks), cores=min(n_core, len(picks)), tests=min(n_ks, len(picks)), stations=0)
        for position, i in enumerate(picks):
            nodes.append(int(rows[i]))
            what.append("place")
            part_of.append(k)
            own = ["moisture"] + (["core"] if position < n_core else []) + (["infiltration"] if position < n_ks else [])
            tasks.append(own)
    for k in range(min(int(s.moisture_stations), len(parts))):         # the first place of a part is the one nearest its center
        first = part_of.index(k) if k in part_of else None
        if first is not None:
            tasks[first].append("station")
            parts[k]["stations"] = 1

    names = land_cover_names(cfg)
    if s.rain_gauges > 0:
        cover = np.zeros(len(flow.x), dtype=int)
        stored = _geometry_values(cfg).get("FRIC_ID") if cfg.geodata.roughness_zones is not None else None
        if stored is not None and len(stored) == len(cover):
            cover = np.rint(stored.astype(float)).astype(int)
        open_ground = ~sealed & ~np.isin(cover, [zone for zone, entry in names.items() if entry["class"] in SHELTERED])
        if not open_ground.any():
            open_ground = ~sealed
            warnings.append("the land cover leaves no open ground for the rain gauge: set it up in the open, away from trees and buildings")
        cx, cy = float(np.average(flow.x, weights=area)), float(np.average(flow.y, weights=area))
        rows = np.flatnonzero(open_ground)
        middle = int(rows[np.argmin(np.hypot(flow.x[rows] - cx, flow.y[rows] - cy))])
        gauges = [middle]
        if s.rain_gauges > 1:
            more_rows = placement.spread(features[rows], int(s.rain_gauges), features[[middle]], xy=np.column_stack([flow.x[rows], flow.y[rows]]), spacing=spacing)
            gauges += [int(rows[i]) for i in more_rows][: int(s.rain_gauges) - 1]
        for node in gauges:
            nodes.append(node)
            what.append(GAUGE)
            tasks.append([])
            part_of.append(-1)

    top = highest_depth(flow.source) if flow.source else None
    top = top if top is not None and len(top) == len(flow.x) else np.asarray(flow.depth, dtype=float)
    lines = [line for line in outflow_lines(cfg, flow) if line["kind"] == "outflow"]
    volumes = outlet_volumes(cfg)
    known = {line["index"]: volumes[line["index"]] for line in lines if line["index"] in volumes}
    out_total = sum(max(-v["volume"], 0.0) for v in known.values())
    runoff_lines = []
    if not lines:
        warnings.append("the case has no outflow line: the catchment keeps all of its rain, and no runoff can be measured")
    elif not known or not out_total > 0:
        warnings.append("the volumes through the outflow lines are not known (boundary-volumes.csv of the hydrology report is missing or empty): every outflow line gets a runoff station. Run the hydrology simulation, then plan again")
        runoff_lines = [dict(line, share=None) for line in lines]
    else:
        runoff_lines = [dict(line, share=max(-known[line["index"]]["volume"], 0.0) / out_total) for line in lines if line["index"] in known]
        runoff_lines = [line for line in runoff_lines if line["share"] >= s.outlet_share] or [max(runoff_lines, key=lambda line: line["share"])]
    conditions = _line_conditions(cfg)
    for line in runoff_lines:
        members = np.asarray(line["nodes"], dtype=int)
        node = int(members[np.argmax(top[members])]) if top[members].max() > 0 else int(members[len(members) // 2])
        line["outlet"] = conditions.get(line["index"]) or cfg.outflow_condition
        nodes.append(node)
        what.append(RUNOFF)
        tasks.append([])
        part_of.append(-1)
    edges = [line for line in runoff_lines if line["outlet"] == "overfall"]
    if edges:
        warnings.append(f"{'the outflow lines' if len(edges) > 1 else 'the outflow line'} {', '.join(str(line['index']) for line in edges)} {'are edges' if len(edges) > 1 else 'is an edge'} of the field over which the water leaves along the whole length: such an edge cannot be gauged as a whole. Collect the runoff in a ditch or a gutter along a part of it, or gauge a plot at the edge, and compare the model at that part")

    erosion = erosion_survey(cfg, settings)
    detectable = level_of_detection(s.dem_accuracy, s.dem_accuracy) if erosion == "dem" else None
    checks = int(s.control_points) if erosion == "dem" else 0
    if checks:
        # spread over the catchment: on sealed ground where there is some, the others as marks set for the survey
        apart = max(spacing, 0.5 * extent / math.sqrt(checks))
        chosen: list[int] = []
        for ground_kind in ("sealed", "mark"):
            rows = np.flatnonzero((sealed if ground_kind == "sealed" else ~sealed) & ~np.isin(np.arange(len(flow.x)), nodes + chosen))
            if not len(rows) or len(chosen) >= checks:
                continue
            picks = placement.spread(features[rows], checks - len(chosen), features[chosen] if chosen else None, xy=np.column_stack([flow.x[rows], flow.y[rows]]), spacing=apart)
            for i in picks:
                chosen.append(int(rows[i]))
                nodes.append(int(rows[i]))
                what.append(CONTROL)
                tasks.append(["sealed"] if ground_kind == "sealed" else ["mark"])
                part_of.append(-1)
        marks = sum(task == ["mark"] for task in tasks)
        if marks:
            warnings.append(f"{'all' if marks == len(chosen) else marks} of the {len(chosen)} control points of the terrain models lie on ground that is not sealed: set a mark there that cannot move, a stone or a peg set in concrete, before the first survey, or move the point onto a paved road or the corner of a building nearby")
    sites = [tuple(access) if access is not None else (float(flow.x[nodes[0]]), float(flow.y[nodes[0]]))] + [(float(flow.x[n]), float(flow.y[n])) for n in nodes]
    places = [i for i, kind in enumerate(what) if kind == "place"]
    rest = [i for i in range(len(nodes)) if what[i] != "place" or set(tasks[i]) - {"moisture"}]
    # one round: the soil moisture of every place first, read within a few hours, then the cores, tests and stations
    stops = [places[k] for k in range(len(places))] + rest
    reading = len(places)
    router = StraightRouter([sites[0]] + [sites[i + 1] for i in stops], settings.ground.speed_land)
    if access is None:
        warnings.append("no access point is set: the places are chosen, but no walk and no timetable are planned")
        first = list(range(1, reading + 1))
    else:
        first = walk.order_sites(router.seconds, range(1, reading + 1))
    labels = _labels(what, [stops[site - 1] for site in first])
    # the soil work follows the places in the order of their labels, with the stations where they lengthen the walk least, so that a range of labels in the timetable is a stretch of the round
    by_place = {stops[site - 1]: site for site in range(reading + 1, len(stops) + 1)}
    first = first + _insert([by_place[stops[site - 1]] for site in first if stops[site - 1] in by_place], [site for site in range(reading + 1, len(stops) + 1) if what[stops[site - 1]] != "place"], router.seconds)
    service = [0.0] + [60.0 * (s.moisture_minutes if site <= reading else _soil_minutes(what[stops[site - 1]], tasks[stops[site - 1]], s)) for site in range(1, len(stops) + 1)]
    found = plan_round(None, router.xy, [True] * len(stops), service, settings, sun, warnings, survey="soil", first=first,
                       name=lambda position, site: labels[stops[site - 1]], doing=lambda site: "Soil moisture" if site <= reading else _doing(what[stops[site - 1]], tasks[stops[site - 1]]),
                       router=router if access is not None else None)
    read_at = {stops[site - 1]: event for site, event in found["when"].items() if site <= reading}
    worked_at = {stops[site - 1]: event for site, event in found["when"].items() if site > reading}
    if read_at:
        late, early = max(read_at.values(), key=lambda e: (e["day"], e["end"])), min(read_at.values(), key=lambda e: (e["day"], e["start"]))
        if late["day"] > early["day"] or late["end"] - early["start"] > 60.0 * MOISTURE_HOURS:
            warnings.append(f"the readings of the soil moisture take {'more than a day' if late['day'] > early['day'] else fmt_duration(late['end'] - early['start'])}: the moisture of one survey is read within a few hours, because the soil dries from one hour to the next (Jacobs et al. 2004 read each field in 3 to 4 h in the afternoon). Send several surveyors, or read fewer places")
    order = [stops[site - 1] for site in found["order"] if site <= reading]
    order += [stops[site - 1] for site in found["order"] if site > reading and stops[site - 1] not in order]
    line_of, runoff_iter = {}, iter(runoff_lines)
    for i, kind in enumerate(what):
        if kind == RUNOFF:
            line_of[i] = next(runoff_iter)
    rows = []
    for position, i in enumerate(order, start=1):
        node, part = nodes[i], parts[part_of[i]] if part_of[i] >= 0 else None
        line, reading_event = line_of.get(i), read_at.get(i)
        rows.append({
            "label": labels[i], "order": position, "what": what[i], "tasks": ", ".join(TASK_WORDS[t] for t in tasks[i]) if tasks[i] else what[i],
            "x": sites[i + 1][0], "y": sites[i + 1][1], "part": part["label"] if part else "", "soil": part["soil"] if part else 0, "cover": part["cover"] if part else "",
            "ks": part["ks"] if part else None, "line": line["index"] if line else 0, "outlet": line["outlet"] if line else "", "share": round(line["share"], 3) if line and line.get("share") is not None else None,
            "elevation": round(float(flow.bed[node]), 2), **clock_of(worked_at.get(i) or reading_event),
            "moisture_day": reading_event["day"] + 1 if reading_event else 0, "moisture_start": clock_of(reading_event)["start"],
        })
    tolerance = 0.5 * edge
    polygons = []
    for k, p in enumerate(parts):
        geometry = _polygons(flow, index, k, tolerance)
        if geometry is not None and not geometry.is_empty:
            polygons.append({"geometry": geometry, "part": p["label"], "soil": p["soil"], "cover": p["cover"], "area": p["area"], "share": p["share"], "places": p["places"], "cores": p["cores"], "tests": p["tests"]})
    runoff = _polygons(flow, np.where(top >= s.runoff_depth, 0, -1), 0, tolerance)
    low = [p for p in parts if p["ks"] < 5.0]
    if low:
        where, values = ", ".join(repr(p["label"]) for p in low), ", ".join(f"{p['ks']:g}" for p in low)
        warnings.append(f"{'the soils' if len(low) > 1 else 'the soil'} of {where} {'have' if len(low) > 1 else 'has'} a Ks of {values} mm/h in the soil table: an infiltration test there takes hours rather than {s.infiltration_minutes:g} min. Plan the test time from the first test in the field")
    count = lambda task: sum(task in t for t in tasks)  # noqa: E731
    summary = {
        "points": len(rows), "places": what.count("place"), "moisture": count("moisture"), "moisture_needed": needed, "cores": count("core"), "tests": count("infiltration"), "stations": count("station"),
        "gauges": what.count(GAUGE), "runoff_stations": what.count(RUNOFF), "control_points": what.count(CONTROL), "marks": sum(task == ["mark"] for task in tasks),
        "parts": [{key: p[key] for key in ("label", "soil", "texture", "ks", "cover", "class", "area", "share", "places", "cores", "tests", "stations")} for p in parts],
        "ground_area": round(ground_area, 1), "sealed_share": round(float(area[sealed].sum()) / max(float(area.sum()), 1e-9), 3), "extent": round(extent, 1), "spread": round(spread, 4),
        "moisture_accuracy": float(s.moisture_accuracy), "ks_factor": float(s.ks_factor), "ks_cv": KS_CV, "tests_per_part": n_ks, "cores_per_part": n_core, "bulk_cv": BULK_CV, "porosity_accuracy": float(s.porosity_accuracy),
        "outflow_lines": len(lines), "runoff_lines": [{"line": line["index"], "share": None if line.get("share") is None else round(line["share"], 3), "outlet": line["outlet"]} for line in runoff_lines],
        "erosion": erosion, "detectable": round(detectable, 3) if detectable is not None else None, "check_limit": round(detectable / math.sqrt(checks), 3) if detectable is not None and checks else None,
        "infiltration_method": s.infiltration_method, "rings": int(s.rings), **round_numbers(found),
        "moisture_hours": round((max(e["end"] + 1440.0 * e["day"] for e in read_at.values()) - min(e["start"] + 1440.0 * e["day"] for e in read_at.values())) / 60.0, 2) if read_at else None,
    }
    return {"points": rows, "parts": polygons, "runoff": [{"geometry": runoff, "depth": float(s.runoff_depth)}] if runoff is not None and not runoff.is_empty else [], "paths": found["paths"], "events": found["marks"], "timeline": found["timeline"], "warnings": warnings, "summary": summary, "not_yet": NOT_YET}


def _soil_minutes(kind: str, tasks: list[str], s) -> float:
    """The time at a place of the soil round: a core with a reading of the probe beside it (which calibrates the probe), a share of a test, a logger; or a station."""
    if kind != "place":
        return float({GAUGE: s.gauge_minutes, RUNOFF: s.outlet_minutes, CONTROL: s.control_minutes}[kind])
    minutes = {"core": s.core_minutes + s.moisture_minutes, "infiltration": s.infiltration_minutes / max(int(s.rings), 1), "station": s.station_minutes}
    return float(sum(minutes.get(task, 0.0) for task in tasks))


def _insert(sequence: list[int], extra: list[int], seconds: np.ndarray) -> list[int]:
    """*sequence* with every site of *extra* put where it lengthens the round from and back to site 0 least."""
    out = list(sequence)
    for site in extra:
        ends = [0] + out + [0]
        cost = [seconds[a, site] + seconds[site, b] - seconds[a, b] for a, b in zip(ends[:-1], ends[1:])]
        out.insert(int(np.argmin(cost)), site)
    return out


def _labels(what: list[str], first: list[int]) -> dict[int, str]:
    """``P01`` and on for the places in the order they are read (*first*), then ``R1``, ``Q1`` and ``K01`` in the order of the list."""
    counters: dict[str, int] = {}
    out: dict[int, str] = {}
    for i in list(first) + [i for i in range(len(what)) if i not in first]:
        counters[what[i]] = counters.get(what[i], 0) + 1
        out[i] = f"{PREFIX[what[i]]}{counters[what[i]]:02d}" if what[i] in ("place", CONTROL) else f"{PREFIX[what[i]]}{counters[what[i]]}"
    return out

def _line_conditions(cfg) -> dict[int, str]:
    """The outlet of every liquid line as the build wrote it into ``liquid-boundaries.json``."""
    path = Path(cfg.model_path(cfg.liquid_boundaries_json))
    try:
        return {int(entry["index"]): entry.get("condition") or "" for entry in json.loads(path.read_text())}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _doing(kind: str, tasks: list[str]) -> str:
    """What is done at a place, for the timetable: ``Moisture, core and infiltration test`` or ``Rain gauge``."""
    if kind != "place":
        return {GAUGE: "Rain gauge", RUNOFF: "Runoff station", CONTROL: "Control point"}[kind]
    words = [TASK_WORDS[t] for t in tasks if t != "moisture"] or [TASK_WORDS["moisture"]]   # the moisture of the place was read in the first part of the round
    text = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
    return text[:1].upper() + text[1:]


__all__ = ["BULK_CV", "BULK_DENSITY", "CONTROL", "GAUGE", "KS_CV", "MOISTURE_SPREAD", "NOT_YET", "PARTICLE_DENSITY", "RUNOFF", "StraightRouter", "coverage", "erosion_survey", "highest_depth", "ks_tests", "land_cover_names", "moisture_spread", "outflow_lines", "outlet_volumes", "plan_soil", "sample_size", "soil_cores", "strata"]
