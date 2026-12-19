"""A water temperature survey: fixed loggers or a mobile probe, by patches of slow, shallow and of fast, deep water.

Water temperature differs most between water that stays and water that passes: a shallow, slow margin warms in the sun within an hour, the deep, fast thalweg keeps the temperature of the river upstream, and a slow, deep pool may be stratified or fed by groundwater. A survey that is to say something about temperature therefore has to sample these kinds of water separately. The plan sorts the wetted reach into four classes by two thresholds, a velocity and a depth:

* slow and shallow (margins, backwaters);
* slow and deep (pools);
* fast and shallow (riffles);
* fast and deep (runs, the thalweg).

It gives every class that exists at least one measuring point and deals the others by wetted area, places them inside the patches and away from the inflow and outflow, and, where an access point is set, plans the walk to them like that of a wading survey. With **fixed loggers** the walk installs them (and is walked again to collect them); with a **mobile probe**, such as the temperature sensor of an acoustic Doppler velocimeter, it is one round of readings.


**What a model of the water temperature needs besides these points.** The temperature of every inflow over the whole period is an input of the model (``boundaries.inflow``), so a logger stands at every inflow, and one at the outflow shows how much the reach changes the temperature. Both lie inside the band of nodes that takes no calibration point. They stay in the river also where a mobile probe reads the other points: a round takes hours, and the river warms meanwhile. Whether loggers can tell the model anything at all depends on the reach: :func:`expected_warming` compares what the sun can do to the water on its way through the model with the accuracy of a logger. On the Isar in March 2025 the loggers of the main channel read the temperature of the inflow, and only those in the side arms told parameters apart (``axqua/heat/CLAUDE.md``).
"""

from __future__ import annotations

import numpy as np

from axqua.survey import placement, walk
from axqua.survey.field import FlowField
from axqua.survey.schedule import fmt_clock
from axqua.survey.settings import SurveySettings

#: What a point is for. The temperature at an inflow is an input of the model and no calibration target; the one at the outflow shows how much the reach changes it.
INFLOW, OUTFLOW, REACH = "inflow of the model", "outflow of the model", "inside the reach"
#: A warming below this many times the accuracy of a logger cannot be told from its error.
DETECTION = 3.0
#: Density times specific heat of water [J/m3/K].
HEAT_CAPACITY = 4.18e6
#: The warming is estimated for the hours around noon at most: later the sun is low again [s].
NOON_HOURS = 6.0 * 3600.0
CLASSES = ("slow, shallow", "slow, deep", "fast, shallow", "fast, deep")
#: Smallest depth a logger or a probe stays submerged in [m].
MIN_DEPTH = 0.05


def classify(depth, speed, slow_velocity: float, shallow_depth: float) -> np.ndarray:
    """The class of water (an index into :data:`CLASSES`) by depth and velocity."""
    return (np.asarray(speed) >= float(slow_velocity)).astype(int) * 2 + (np.asarray(depth) >= float(shallow_depth)).astype(int)


def noon_heat_flux(lat: float, lon: float, date: str = "") -> float:
    """The net heat flux into the water around noon of a clear day [W/m2], on *date* or on 21 June: the surface fluxes of the heat model (:mod:`axqua.heat.fluxes`) for water of 15 deg C under air of 20 deg C, 60 % humidity and a light wind."""
    from axqua.heat import fluxes

    day = np.datetime64(date or "2026-06-21", "s").astype(float)
    seconds = day + np.arange(0, 86400, 1800)
    elevation = np.asarray(fluxes.sun_position(seconds, lat, lon)[0])
    noon = int(np.argmax(elevation))
    solar = 0.75 * float(fluxes.extraterrestrial(seconds[noon], elevation[noon]))            # a clear sky lets about three quarters through
    share = float(fluxes.diffuse_fraction(0.75))
    vapor = 0.6 * float(fluxes.saturation_vapor_pressure(20.0))
    found = fluxes.surface_fluxes(15.0, direct=(1.0 - share) * solar, diffuse=share * solar, longwave=float(fluxes.longwave_down(20.0, vapor, 0.0)), t_air=20.0, e_hpa=vapor, wind2=2.0, pressure=950.0)
    return float(sum(float(value) for value in found.values()))


def expected_warming(flow: FlowField, where: dict | None = None) -> dict:
    """How much the sun can warm the water on its way through the model: ``{warming [deg C], residence_hours, heat_flux [W/m2], discharge [m3/s]}``, empty without an inflow.

    The estimate is the heat flux over the mean residence time and the mean depth. It decides whether loggers can see what the model computes: on a short or deep reach the main channel keeps the temperature of the inflow, and a logger there says nothing about the heat exchange.
    """
    inflow = sum(section["discharge"] for section in flow.open_sections() if section["discharge"] > 0)
    area, volume = flow.water_volume()
    if not inflow > 0 or not area > 0:
        return {}
    where = where or {}
    lat = float(where["lat"]) if where.get("lat") is not None else 48.0
    flux = noon_heat_flux(lat, float(where.get("lon") or 0.0), str(where.get("date") or ""))
    residence = volume / inflow
    return {"warming": flux * min(residence, NOON_HOURS) / (HEAT_CAPACITY * volume / area), "residence_hours": residence / 3600.0, "heat_flux": flux, "discharge": inflow}


def boundary_points(flow: FlowField, on_foot: np.ndarray) -> list[tuple[int, str, bool]]:
    """``(node, role, reached on foot)`` of one logger per inflow and outflow: where most water passes within the band of nodes that takes no calibration point, because well-mixed water stands for the whole section."""
    from scipy.spatial import cKDTree

    from axqua.bayescal import MIN_BOUNDARY_NODES

    sections = flow.open_sections()
    if not sections:
        return []
    ends = np.concatenate([section["nodes"] for section in sections])
    owner = np.concatenate([np.full(len(section["nodes"]), i) for i, section in enumerate(sections)])
    hops = np.asarray(flow.hops)
    near = np.flatnonzero(flow.wet & (flow.depth >= MIN_DEPTH) & (hops >= 1) & (hops < MIN_BOUNDARY_NODES))
    if not len(near):
        return []
    _, closest = cKDTree(np.column_stack([flow.x[ends], flow.y[ends]])).query(np.column_stack([flow.x[near], flow.y[near]]))
    passing = flow.depth * flow.speed
    out = []
    for i, section in enumerate(sections):
        own = near[owner[closest] == i]
        if not len(own):
            continue
        walked = own[on_foot[own]]
        pick = walked if len(walked) else own
        out.append((int(pick[np.argmax(passing[pick])]), INFLOW if section["discharge"] > 0 else OUTFLOW, bool(len(walked))))
    return sorted(out, key=lambda row: row[1] != INFLOW)


def plan_temperature(flow: FlowField, settings: SurveySettings, access=None, *, sun=None, walkable=None, more_access=(), crossings=(), where=None, porous=False) -> dict:
    from axqua.survey.ground import CHANGE, timetable

    t = settings.temperature
    loggers = t.method == "loggers"
    count = max(int(t.loggers if loggers else t.points), 1)
    warnings: list[str] = []
    cls = classify(flow.depth, flow.speed, t.slow_velocity, t.shallow_depth)
    allowed = placement.reachable_mask(flow, MIN_DEPTH)
    wadeable = settings.ground.wadeable(flow.depth, flow.speed)
    grid = None
    if access is not None:
        by_road = walk.transfers([tuple(access), *more_access], settings.ground)
        grid = walk.build_grid(flow, settings.ground, [tuple(access)], walkable=walkable, crossings=[*crossings, *by_road])
        warnings += walk.link_warnings(grid, several=bool(more_access or crossings))
        on_foot = wadeable & walk.reachable_nodes(grid, flow, access[0], access[1])
    else:
        on_foot = wadeable
        warnings.append("no access point is set: the points are placed, but no walk and no timetable are planned")

    present = [c for c in range(4) if (allowed & (cls == c)).any()]
    if not present:
        return {"points": [], "patches": [], "paths": [], "events": [], "timeline": [], "warnings": warnings + ["the model has no water away from the inflow and outflow to measure a temperature in"], "summary": {"points": 0}}
    area = np.array([(flow.wet & (cls == c)).sum() for c in present], dtype=float)
    heat = expected_warming(flow, where)
    if heat and heat["warming"] < DETECTION * t.logger_accuracy:
        slow = np.array([CLASSES[c].startswith("slow") for c in present])
        text = (f"the water warms by at most about {heat['warming']:.2g} °C on its way through the model around noon of a clear day, and a logger is accurate to {t.logger_accuracy:g} °C. "
                "Points in the main channel will therefore read the temperature of the inflow and say little about the heat exchange")
        if slow.any() and not slow.all():
            area = np.where(slow, area, 0.0)                # one point for each kind of fast water, the others where the sun shows
            text += ": the plan puts only one point into each kind of fast water and the others into slow water"
        warnings.append(text + ". A longer reach or a lower discharge gives a stronger signal")
    share = _deal(area, count)
    adjacency = flow.neighbors()
    degree = np.asarray(adjacency.sum(axis=1)).ravel()
    nodes, classes, by_foot = [], [], []
    spacing = 2.0 * flow.edge_length
    for c, n in zip(present, share):
        if n <= 0:
            warnings.append(f"the class '{CLASSES[c]}' gets no point: there are fewer points than classes of water")
            continue
        inside = allowed & (cls == c)
        candidates = inside & on_foot
        reach_on_foot = True
        if not candidates.any():
            candidates, reach_on_foot = inside, False
            warnings.append(f"the '{CLASSES[c]}' water cannot be waded from the access point: its point needs a boat, or a logger on a line from the bank")
        core = candidates & (np.asarray(adjacency.dot((cls == c).astype(np.int32))).ravel() == degree)
        if core.sum() >= n:
            candidates = core
        index = np.flatnonzero(candidates)
        xy = np.column_stack([flow.x[index], flow.y[index]])
        taken = np.column_stack([flow.x[nodes], flow.y[nodes]]) if nodes else None
        for pick in placement.spread(xy, int(n), taken, xy=xy, spacing=spacing):
            nodes.append(int(index[pick]))
            classes.append(c)
            by_foot.append(reach_on_foot)

    roles = [REACH] * len(nodes)
    if t.boundary_loggers:
        for node, role, reach_on_foot in boundary_points(flow, on_foot):
            nodes.append(node)
            classes.append(int(cls[node]))
            by_foot.append(reach_on_foot)
            roles.append(role)
            if not reach_on_foot:
                warnings.append(f"the {role} cannot be waded at a place with well-mixed water: hang its logger from a bridge or a line from the bank, or fix it from a boat")
        if INFLOW not in roles:
            warnings.append("no inflow with water was found in the result, so no logger is planned for the temperature of the inflow: the model needs it as an input for the whole period")
    # a probe is carried around, and the water changes over the day: the loggers at the boundaries stay in any case
    fixed = [loggers or role != REACH for role in roles]
    sensors = [2 if f and classes[i] == CLASSES.index("slow, deep") and flow.depth[nodes[i]] >= t.two_sensors_depth else 1 for i, f in enumerate(fixed)]
    sites = [tuple(access) if access is not None else (float(flow.x[nodes[0]]), float(flow.y[nodes[0]]))] + [(float(flow.x[n]), float(flow.y[n])) for n in nodes]
    order = list(range(1, len(sites)))
    events, paths, timeline, marks, when = [], [], [], [], {}
    if grid is not None:
        router = walk.Router(grid, sites)
        ok = router.reachable()
        # a point that needs a boat is not walked to: the router would lead to the nearest water that can be waded
        walkable = [i for i in order if ok[i] and by_foot[i - 1]]
        order = walk.order_sites(router.seconds, walkable) + [i for i in order if i not in walkable]
        service = np.array([0.0] + [t.install_minutes * 60.0 if f else t.reading_seconds for f in fixed])
        events = timetable(router, walkable and order[:len(walkable)], service, settings, sun, 1, warnings)
        label = {site: f"T{position:02d}" for position, site in enumerate(order, start=1)}
        for event in events:
            if event["kind"] == "measure":
                when[event["site"]] = event
            if event["kind"] in ("walk", "return"):
                for path in router.path_rows(event["from"], event["site"], event["start"], who="temperature", number=1, day=event["day"] + 1, order=event["order"], kind=event["kind"]):
                    paths.append({**path, "from": "access" if path["from"] == 0 else label[path["from"]], "to": "access" if path["to"] == 0 else label[path["to"]]})
            if event["kind"] in ("break", "long break"):
                marks.append({"kind": event["kind"], "survey": "temperature", "day": event["day"] + 1, "at": "access" if event["site"] == 0 else label[event["site"]], "start": fmt_clock(event["start"]), "end": fmt_clock(event["end"]), "minutes": round(event["end"] - event["start"], 1), "x": sites[event["site"]][0], "y": sites[event["site"]][1]})
        names = {"start": "Start at the access point", "break": "Break", "long break": "Long break", "end": "Back at the access point", "return": "Walk back to the access point"}
        for event in sorted(events, key=lambda e: (e["day"], e["start"], e["end"])):
            by_road = event.get("by_road", 0.0)
            if event["kind"] == "walk" and not by_road:
                continue
            what = CHANGE if event["kind"] == "walk" else (f"{'Install logger' if fixed[event['site'] - 1] else 'Reading'} {label[event['site']]}" if event["kind"] == "measure" else names[event["kind"]])
            timeline.append({"day": event["day"] + 1, "start": fmt_clock(event["start"]), "end": fmt_clock(event["end"]), "what": what, "kind": "transfer" if event["kind"] == "walk" else event["kind"]})

    rows = []
    for position, site in enumerate(order, start=1):
        node = nodes[site - 1]
        event = when.get(site)
        rows.append({
            "label": f"T{position:02d}", "order": position, "method": "logger" if fixed[site - 1] else "probe", "role": roles[site - 1], "sensors": sensors[site - 1], "water": CLASSES[classes[site - 1]],
            "x": sites[site][0], "y": sites[site][1], "depth": round(float(flow.depth[node]), 2), "velocity": round(float(flow.speed[node]), 2),
            "reach": "wading" if by_foot[site - 1] and (event is not None or grid is None) else "boat, or a line from the bank",
            "day": event["day"] + 1 if event else 0, "start": fmt_clock(event["start"]) if event else "", "end": fmt_clock(event["end"]) if event else "",
        })
    patches = class_patches(flow, t.slow_velocity, t.shallow_depth)
    total = lambda kinds: float(sum(e["end"] - e["start"] for e in events if e["kind"] in kinds))  # noqa: E731
    road = float(sum(e.get("by_road", 0.0) for e in events))
    wet_nodes = max(int(flow.wet.sum()), 1)
    summary = {
        "points": roles.count(REACH), "boundary_points": len(roles) - roles.count(REACH), "loggers": int(sum(n for n, f in zip(sensors, fixed) if f)), "method": t.method,
        "by_class": {CLASSES[c]: int(sum(k == c and role == REACH for k, role in zip(classes, roles))) for c in range(4)},
        "warming": round(heat["warming"], 2) if heat else None, "residence_hours": round(heat["residence_hours"], 2) if heat else None, "heat_flux": round(heat["heat_flux"]) if heat else None,
        "readings": int(round(t.campaign_days * 1440.0 / t.interval_minutes)), "returning_water": bool(porous),
        "area_share": {CLASSES[c]: round(float((flow.wet & (cls == c)).sum() / wet_nodes), 2) for c in range(4)},
        "slow_velocity": float(t.slow_velocity), "shallow_depth": float(t.shallow_depth),
        "days": (max(e["day"] for e in events) + 1) if events else 0,
        "start": fmt_clock(min(e["start"] for e in events)) if events else "", "end": fmt_clock(max(e["end"] for e in events)) if events else "",
        "walking_minutes": round(total(("walk", "return")) - road, 1), "road_minutes": round(road, 1), "bank_changes": sum(bool(e.get("by_road")) for e in events), "working_minutes": round(total(("measure",)), 1), "break_minutes": round(total(("break", "long break")), 1),
        "walk_length": round(sum(p["length"] for p in paths if p["kind"] != "road")), "not_on_foot": int(sum(r["reach"] != "wading" for r in rows)),
    }
    if grid is not None:
        summary.update(bank_strip=grid.strip_walked, cell=grid.cell)
    return {"points": rows, "patches": patches, "paths": paths, "events": marks, "timeline": timeline, "warnings": warnings, "summary": summary}


def _deal(area: np.ndarray, count: int) -> list[int]:
    """*count* points over classes of *area*: one each where there are enough, the others by area (largest remainder)."""
    k = len(area)
    if count <= k:
        out = [0] * k
        for i in np.argsort(-area)[:count]:
            out[int(i)] = 1
        return out
    rest = count - k
    ideal = area / area.sum() * rest
    extra = np.floor(ideal).astype(int)
    for i in np.argsort(-(ideal - extra))[:rest - int(extra.sum())]:
        extra[i] += 1
    return [1 + int(e) for e in extra]


def class_patches(flow: FlowField, slow_velocity: float, shallow_depth: float, *, max_cells: int = 250_000, min_cells: int = 6) -> list[dict]:
    """The patches of every class of water as polygons ``{"geometry", "water", "area"}``, from a raster of the reach classified with the same two limits as the nodes."""
    from rasterio import features
    from rasterio.transform import from_origin
    from shapely.geometry import shape

    wet = flow.wet
    if not wet.any():
        return []
    x0, x1, y0, y1 = flow.x[wet].min(), flow.x[wet].max(), flow.y[wet].min(), flow.y[wet].max()
    cell = max(1.0, flow.edge_length, float(np.sqrt((x1 - x0) * (y1 - y0) / max_cells)))
    nx, ny = int(np.ceil((x1 - x0) / cell)) + 1, int(np.ceil((y1 - y0) / cell)) + 1
    gx, gy = np.meshgrid(x0 + (np.arange(nx) + 0.5) * cell, y1 - (np.arange(ny) + 0.5) * cell + cell)
    depth, u, v, inside = flow.sample(gx.ravel(), gy.ravel())
    speed = np.hypot(u, v)
    grid = np.full(nx * ny, 255, dtype=np.uint8)
    water = inside & (depth > flow.wet_depth)
    grid[water] = classify(depth[water], speed[water], slow_velocity, shallow_depth).astype(np.uint8)
    grid = grid.reshape(ny, nx)
    grid = features.sieve(grid, size=min_cells, connectivity=4)
    transform = from_origin(x0, y1 + cell, cell, cell)
    out = []
    for geometry, value in features.shapes(grid, mask=grid != 255, transform=transform, connectivity=4):
        polygon = shape(geometry).simplify(0.5 * cell)
        if not polygon.is_empty:
            out.append({"geometry": polygon, "water": CLASSES[int(value)], "area": round(float(polygon.area), 1)})
    return out


__all__ = ["CLASSES", "INFLOW", "OUTFLOW", "REACH", "boundary_points", "class_patches", "classify", "expected_warming", "noon_heat_flux", "plan_temperature"]
