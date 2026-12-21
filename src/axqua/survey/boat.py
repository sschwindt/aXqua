"""A boat survey with an acoustic Doppler current profiler (ADCP): stations where the boat holds its place and averages the velocity profile, and transects across the inflows and outflows of the model.

Lakes, reservoirs and estuaries cannot be waded, and neither can the deep channel of a large river. An ADCP on a small boat looks down from the water surface with acoustic beams and measures the velocity over most of the depth, so a station gives the whole velocity profile where a wading survey gives one to three readings. The plan answers where the stations are, how long the boat stays at each, which transects measure the discharge, and when the survey is done.

**What the ADCP does not see.** Near the surface, the depth of its transducer and the blanking distance below it (``boat.draft``, ``boat.blanking``); near the bed, the last ``1 - cos`` of the beam angle of the depth, where the echo of the side lobes from the bed hides the water (about 6 % of the depth for beams 20 degrees from the vertical). aXqua compares the velocity at 0.6 h above the bed with the model, which lies 0.4 h under the water surface, so a station measures it where 0.4 h is more than draft and blanking distance together (:func:`target_depth`: 0.75 m with the defaults).

**How long at a station.** One ping has a large random error (``boat.ping_noise``, given for the size of its cells by the specification of the instrument or its planning software). The mean of n pings has 1 / sqrt(n) of it, so the boat stays until the mean has ``boat.relative_error`` of the velocity of the model, and at least ``boat.station_minutes``. Where that takes longer than ``boat.max_station_minutes`` the water is too slow for a velocity target (:func:`slowest_resolved`, 0.029 m/s with the defaults). In most of a lake the throughflow moves the water by millimeters per second, so the stations there gather at the inflows and outflows, and the plan says which parameters get none.

**Transects.** Across every inflow and outflow of the model the boat measures the discharge, a few cells inside the model where the line is not the wall of a dam. Mueller et al. (2013) ask for at least two transects in opposite directions and at least 720 s of measuring at one section in all (``boat.transect_pairs``, ``boat.min_exposure``); the plan takes as many pairs as that needs at ``boat.transect_speed``, plus a minute to turn the boat between two transects.

**The route.** The boat is launched at the access point and goes over water at least ``boat.min_depth`` deep (:class:`BoatWater`, a raster of the water of the model), at ``boat.cruise_speed``. The order of the places is the shortest round, and the days, breaks and the way back are those of a round on foot (:func:`axqua.survey.ground.timetable`), with ``boat.launch_minutes`` at the start of every day.

Mueller, D.S., Wagner, C.R., Rehmel, M.S., Oberg, K.A., Rainville, F. (2013). Measuring discharge with acoustic Doppler current profilers from a moving boat (version 2.0). U.S. Geological Survey Techniques and Methods 3-A22. https://doi.org/10.3133/tm3A22
"""

from __future__ import annotations

import math

import numpy as np

from axqua.survey import placement, walk
from axqua.survey.field import FlowField, SurveyError
from axqua.survey.ground import PROFILE, timetable
from axqua.survey.schedule import fmt_clock
from axqua.survey.settings import BoatSettings, ParameterNeed, SurveySettings

#: aXqua compares the velocity at this share of the depth above the bed with the model.
TARGET_HEIGHT = 0.6
#: Turning the boat at the end of a transect [min]; an assumption, not from a source.
TURN_MINUTES = 1.0
#: How far inside the model a transect runs, in edge lengths of the mesh.
INSET_EDGES = 5
#: Most cells of the raster the route of the boat is found on.
MAX_CELLS = 250_000
#: The purpose of a station that serves calibration parameters.
CALIBRATION = "calibration"
INFLOW, OUTFLOW = "inflow", "outflow"
_NAMES = {"start": "Start at the access point", "pressure": "Launch the boat, calibrate the compass and test the ADCP", "break": "Break", "long break": "Long break", "end": "Boat out of the water at the access point", "return": "Back to the access point"}


def unmeasured(depth, boat: BoatSettings) -> tuple[np.ndarray, np.ndarray]:
    """The water an ADCP does not measure at *depth* [m]: ``(top, bottom)``, the draft of the transducer with the blanking distance, and the share ``1 - cos(beam angle)`` of the depth above the bed that the echo of the side lobes hides."""
    depth = np.asarray(depth, dtype=float)
    return np.full_like(depth, boat.draft + boat.blanking), depth * (1.0 - math.cos(math.radians(boat.beam_angle)))


def target_depth(boat: BoatSettings) -> float:
    """The shallowest water in which the ADCP measures the velocity at 0.6 h above the bed [m]: the depth of 0.4 h under the water surface lies beyond the water it does not measure."""
    return (boat.draft + boat.blanking) / (1.0 - TARGET_HEIGHT)


def station_minutes(velocity, boat: BoatSettings) -> np.ndarray:
    """How long the boat holds its place for the mean velocity to have ``relative_error`` of *velocity* [min]: n pings divide the error of one by sqrt(n). At least ``station_minutes``; infinite in water at rest."""
    v = np.asarray(velocity, dtype=float)
    with np.errstate(divide="ignore"):
        pings = (boat.ping_noise / (boat.relative_error * v)) ** 2
    return np.maximum(float(boat.station_minutes), pings / boat.ping_rate / 60.0)


def slowest_resolved(boat: BoatSettings) -> float:
    """The slowest velocity whose mean reaches ``relative_error`` within ``max_station_minutes`` [m/s]."""
    return boat.ping_noise / (boat.relative_error * math.sqrt(boat.ping_rate * 60.0 * boat.max_station_minutes))


class BoatWater:
    """The water the boat can go on: a raster of the model, its cells deeper than ``boat.min_depth``, joined to their eight neighbors as a graph whose weights are seconds at the cruise speed."""

    def __init__(self, flow: FlowField, boat: BoatSettings, *, max_cells: int = MAX_CELLS) -> None:
        from scipy.sparse import coo_matrix
        from scipy.spatial import cKDTree

        deep = flow.wet & (flow.depth >= boat.min_depth)
        if not deep.any():
            raise SurveyError(f"the model has no water deeper than {boat.min_depth:g} m for the boat", remedy="Plan with the result of a higher discharge, or lower the shallowest water of the boat (boat.min_depth).")
        pad = 2.0 * flow.edge_length
        x0, x1 = float(flow.x[deep].min()) - pad, float(flow.x[deep].max()) + pad
        y0, y1 = float(flow.y[deep].min()) - pad, float(flow.y[deep].max()) + pad
        self.cell = cell = max(float(flow.edge_length), math.sqrt((x1 - x0) * (y1 - y0) / max_cells), 0.5)
        nx, ny = int(math.ceil((x1 - x0) / cell)) + 1, int(math.ceil((y1 - y0) / cell)) + 1
        gx, gy = np.meshgrid(x0 + np.arange(nx) * cell, y0 + np.arange(ny) * cell)
        depth, _, _, inside = flow.sample(gx.ravel(), gy.ravel())
        water = np.flatnonzero(inside & (depth >= boat.min_depth))
        if not len(water):
            raise SurveyError(f"the model has no water deeper than {boat.min_depth:g} m that is wider than a cell of {cell:.1f} m", remedy="Lower the shallowest water of the boat (boat.min_depth).")
        row_of = np.full(nx * ny, -1, dtype=np.int64)
        row_of[water] = np.arange(len(water))
        jj, ii = np.divmod(water, nx)
        rows, cols, weights = [], [], []
        speed = boat.cruise_speed / 3.6
        for dj, di in ((0, 1), (1, 0), (1, 1), (1, -1)):
            j2, i2 = jj + dj, ii + di
            inside_grid = (j2 < ny) & (i2 >= 0) & (i2 < nx)
            other = np.full(len(water), -1, dtype=np.int64)
            other[inside_grid] = row_of[j2[inside_grid] * nx + i2[inside_grid]]
            ok = other >= 0
            mine = np.flatnonzero(ok)
            seconds = cell * math.hypot(dj, di) / speed
            rows += [mine, other[ok]]
            cols += [other[ok], mine]
            weights += [np.full(2 * len(mine), seconds)]
        n = len(water)
        self.x0, self.y0, self.nx, self.ny = x0, y0, nx, ny
        self._water = row_of >= 0
        self.graph = coo_matrix((np.concatenate(weights), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n)).tocsr()
        self.cx, self.cy = gx.ravel()[water], gy.ravel()[water]
        self.speed = speed
        self._tree = cKDTree(np.column_stack([self.cx, self.cy]))

    def clear(self, a, b) -> bool:
        """Whether the straight line from *a* to *b* stays on the water of the boat (sampled every half cell)."""
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        t = np.linspace(0.0, 1.0, max(2, int(math.ceil(length / (0.5 * self.cell))) + 1))
        i = np.rint((a[0] + t * (b[0] - a[0]) - self.x0) / self.cell).astype(np.int64)
        j = np.rint((a[1] + t * (b[1] - a[1]) - self.y0) / self.cell).astype(np.int64)
        if (i < 0).any() or (i >= self.nx).any() or (j < 0).any() or (j >= self.ny).any():
            return False
        return bool(self._water[j * self.nx + i].all())

    def nearest(self, x: float, y: float) -> tuple[int, float]:
        """The cell of the water nearest to ``(x, y)`` and the distance to its center [m]."""
        distance, row = self._tree.query([float(x), float(y)])
        return int(row), float(distance)

    def reachable_nodes(self, flow: FlowField, x: float, y: float) -> np.ndarray:
        """The nodes of the model the boat reaches from ``(x, y)``: those within a cell of the water connected to it."""
        from scipy.sparse.csgraph import dijkstra

        start, _ = self.nearest(x, y)
        reached = np.isfinite(dijkstra(self.graph, directed=False, indices=start, unweighted=True))
        distance, rows = self._tree.query(np.column_stack([flow.x, flow.y]))
        return reached[rows] & (distance <= 1.5 * self.cell)


class BoatRouter:
    """The times of the boat between the sites of a plan and the lines of its route; site 0 is the access point, where the boat is launched. It answers like :class:`axqua.survey.walk.Router`, so that :func:`axqua.survey.ground.timetable` plans its days."""

    def __init__(self, water: BoatWater, sites_xy) -> None:
        from scipy.sparse.csgraph import dijkstra

        self.water = water
        self.xy = [(float(x), float(y)) for x, y in sites_xy]
        found = [water.nearest(x, y) for x, y in self.xy]
        self.cells = [row for row, _ in found]
        offset = np.array([distance for _, distance in found]) / water.speed      # from the site to its cell: the slipway, or a place inside a cell
        n = len(self.cells)
        self.seconds = np.full((n, n), np.inf)
        self._previous: list[np.ndarray] = []
        for i, cell in enumerate(self.cells):
            distance, previous = dijkstra(water.graph, directed=False, indices=cell, return_predecessors=True)
            self.seconds[i] = distance[self.cells] + offset[i] + offset
            self._previous.append(previous.astype(np.int64))
        np.fill_diagonal(self.seconds, 0.0)

    def reachable(self, start: int = 0) -> np.ndarray:
        """The sites the boat reaches from *start* and back."""
        return np.isfinite(self.seconds[start]) & np.isfinite(self.seconds[:, start])

    def line(self, i: int, j: int) -> list[tuple[float, float]]:
        """The route from site *i* to site *j* as coordinates: the shortest way through the cells, straightened wherever the straight line stays on the water. The times count the steps between the cells, up to 8 % longer than the straight line, which leaves the boat time for its turns."""
        previous, rows = self._previous[i], [self.cells[j]]
        while rows[-1] != self.cells[i]:
            before = int(previous[rows[-1]])
            if before < 0:
                return [self.xy[i], self.xy[j]]
            rows.append(before)
        rows = np.asarray(rows[::-1])
        coords = [self.xy[i], *zip(self.water.cx[rows].tolist(), self.water.cy[rows].tolist()), self.xy[j]]
        return self._straightened(coords)

    def _straightened(self, coords: list) -> list:
        """Each corner left out that the boat can cut over the water, from the start on (the site itself may lie on land, as a slipway does)."""
        out, k = [coords[0]], 0
        while k < len(coords) - 1:
            far = k + 1
            while far + 1 < len(coords) and self.water.clear(coords[k], coords[far + 1]):
                far += 1
            out.append(coords[far])
            k = far
        return out

    def road_minutes(self, i: int, j: int) -> float:
        """A boat changes to no other access point by road."""
        return 0.0

    def path_rows(self, i: int, j: int, start: float, **row) -> list[dict]:
        """The route from *i* to *j* as one row of the layer ``boat_route``, beginning at *start* [min]."""
        coords = self.line(i, j)
        return [{**row, "from": i, "to": j, "start": fmt_clock(start), "minutes": round(self.seconds[i, j] / 60.0, 1), "length": round(walk.length(coords), 1), "coords": coords}]


def transects(flow: FlowField, boat: BoatSettings) -> tuple[list[dict], list[str]]:
    """One transect across every inflow and outflow of the model, ``INSET_EDGES`` edges inside it and over the water at least ``boat.min_depth`` deep, with the number of transects that the exposure needs. Returns ``(transects, warnings)``."""
    out, warnings = [], []
    hops = None if flow.hops is None else np.asarray(flow.hops)
    sections = flow.open_sections()
    if hops is None or not sections:
        return out, ["the model has no inflow or outflow with water in the result, so no transect measures a discharge"]
    inner = np.flatnonzero(flow.wet & (hops >= 1) & (hops <= INSET_EDGES))
    for section in sorted(sections, key=lambda s: s["discharge"] <= 0):
        role = INFLOW if section["discharge"] > 0 else OUTFLOW
        nodes = section["nodes"]
        xy = np.column_stack([flow.x[nodes], flow.y[nodes]])
        if len(nodes) < 2:
            continue
        center = xy.mean(axis=0)
        along = np.linalg.svd(xy - center)[2][0]
        normal = np.array([-along[1], along[0]])
        span = (xy - center) @ along
        near = inner[np.hypot(flow.x[inner] - center[0], flow.y[inner] - center[1]) <= max(float(np.ptp(span)), 10.0 * flow.edge_length)]
        if len(near) and (np.column_stack([flow.x[near], flow.y[near]]).mean(axis=0) - center) @ normal < 0:
            normal = -normal
        a = center + span.min() * along + INSET_EDGES * flow.edge_length * normal
        b = center + span.max() * along + INSET_EDGES * flow.edge_length * normal
        count = max(int(np.hypot(*(b - a)) / (0.5 * flow.edge_length)), 2)
        t = np.linspace(0.0, 1.0, count)
        px, py = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        depth, u, v, inside = flow.sample(px, py)
        ok = inside & (depth >= boat.min_depth)
        if not ok.any():
            warnings.append(f"the {role} with {abs(section['discharge']):.3g} m3/s has no water at least {boat.min_depth:g} m deep for the boat near the line of the model: measure its discharge at a deeper place, or take it from a gauge")
            continue
        first, last = _longest_run(ok)
        length = float(math.hypot(px[last] - px[first], py[last] - py[first]))
        if length < 2.0 * flow.edge_length:
            warnings.append(f"the {role} with {abs(section['discharge']):.3g} m3/s is only {length:.0f} m wide where the boat can go: measure its discharge by wading or from a bridge")
            continue
        run = slice(first, last + 1)
        across = np.abs(u[run] * normal[0] + v[run] * normal[1])
        crossing = length / boat.transect_speed
        count = 2 * max(int(boat.transect_pairs), int(math.ceil(boat.min_exposure / (2.0 * crossing))))
        out.append({
            "role": role, "discharge": round(abs(float(section["discharge"])), 3), "coords": [(float(px[first]), float(py[first])), (float(px[last]), float(py[last]))],
            "x": float(0.5 * (px[first] + px[last])), "y": float(0.5 * (py[first] + py[last])), "length": round(length, 1),
            "velocity": round(float(across.mean()), 3), "depth_max": round(float(depth[run].max()), 2), "transects": count,
            "exposure": round(count * crossing), "minutes": round(count * crossing / 60.0 + (count - 1) * TURN_MINUTES, 1),
        })
    return out, warnings


def _longest_run(ok: np.ndarray) -> tuple[int, int]:
    """The first and the last index of the longest run of True in *ok*."""
    best, start, best_run = (0, 0), None, -1
    for i, value in enumerate(ok.tolist() + [False]):
        if value and start is None:
            start = i
        elif not value and start is not None:
            if i - start > best_run:
                best, best_run = (start, i - 1), i - start
            start = None
    return best


def launch(flow: FlowField, boat: BoatSettings, access, what: str = "a boat survey") -> tuple[BoatWater, tuple[float, float], list[str]]:
    """The water of the boat, the access point where it is launched, and the warning when that point lies far from water deep enough. Refused without an access point or with one far from the model."""
    if access is None:
        raise SurveyError(f"{what} needs an access point", remedy="Set one point with the role 'access' in the layer access_points of survey-plan.gpkg: the slipway or jetty where the boat is launched.")
    ax, ay = float(access[0]), float(access[1])
    water = BoatWater(flow, boat)
    wet = flow.wet
    reach = math.hypot(float(np.ptp(flow.x[wet])), float(np.ptp(flow.y[wet])))
    _, off = water.nearest(ax, ay)
    if off > max(2000.0, reach):
        raise SurveyError(f"the access point lies {off:.0f} m from water deep enough for the boat", remedy="Move the access point to a slipway or a jetty at the modeled water.")
    warnings = []
    if off > 10.0 * water.cell:
        warnings.append(f"the access point lies {off:.0f} m from water at least {boat.min_depth:g} m deep: the boat is carried or pulled that far")
    return water, (ax, ay), warnings


def days_on_the_water(router: BoatRouter, events: list[dict], sites: list, label: dict, describe, *, survey: str, names: dict | None = None) -> tuple[list, list, list, dict]:
    """The events of :func:`axqua.survey.ground.timetable` as the layers of a survey by boat: ``(route, breaks, timeline, event of each site)``. *describe* ``(site, event)`` names a measurement, *label* the sites, *names* the other steps (:data:`_NAMES` by default); the daily adjustment of the timetable is the launch."""
    names = {**_NAMES, **(names or {})}
    place = lambda site: "access" if site == 0 else label.get(site, "")  # noqa: E731
    when, route, marks, timeline = {}, [], [], []
    for event in sorted(events, key=lambda e: (e["day"], e["start"], e["end"])):
        kind = event["kind"]
        if kind == "measure":
            when[event["site"]] = event
            what = describe(event["site"], event)
        elif kind == "walk":
            for row in router.path_rows(event["from"], event["site"], event["start"], day=event["day"] + 1, order=event["order"], kind="cruise"):
                route.append({**row, "from": place(row["from"]), "to": place(row["to"]), "survey": survey})
            continue
        else:
            what = names.get(kind, kind)
            if kind == "return":
                for row in router.path_rows(event["from"], 0, event["start"], day=event["day"] + 1, order=event["order"], kind="return"):
                    route.append({**row, "from": place(row["from"]), "to": "access", "survey": survey})
            if kind in ("break", "long break"):
                x, y = sites[event["site"]]
                marks.append({"kind": kind, "survey": survey, "day": event["day"] + 1, "at": place(event["site"]), "start": fmt_clock(event["start"]), "end": fmt_clock(event["end"]), "minutes": round(event["end"] - event["start"], 1), "x": x, "y": y})
        timeline.append({"day": event["day"] + 1, "start": fmt_clock(event["start"]), "end": fmt_clock(event["end"]), "what": what, "kind": {"pressure": "launch"}.get(kind, kind)})
    return route, marks, timeline, when


def plan_boat(flow: FlowField, settings: SurveySettings, needs, access, *, sun=None, surveyed_surface=None, still_water: bool = False) -> dict:
    """Plan the survey of the boat from the access point ``(x, y)``, where it is launched.

    *surveyed_surface* marks the nodes whose velocity a drone or a kayak measures at the water surface in the same plan: ``boat.profile_stations`` stations are placed in that water, because only a measured profile turns a surface velocity into one the model can be compared with. *still_water* says that the case is a lake or a reservoir.
    """
    o = settings.boat
    water, (ax, ay), warnings = launch(flow, o, access)
    on_water = water.reachable_nodes(flow, ax, ay)
    deep_enough = max(o.min_depth, target_depth(o))
    base = placement.reachable_mask(flow, deep_enough) & on_water
    slowest = slowest_resolved(o)
    resolved = flow.speed >= slowest
    allowed = base & resolved
    within: dict = {}
    if surveyed_surface is not None and o.profile_stations > 0:
        needs = [*needs, ParameterNeed(PROFILE, points=int(o.profile_stations))]
        within[PROFILE] = np.asarray(surveyed_surface, dtype=bool)
    too_slow = {}
    for need in needs:
        if need.use and need.points > 0:
            mask = placement.rule_mask(flow, need, base)[0] & within.get(need.name, True)
            if mask.any() and not (mask & resolved).any():
                too_slow[need.name] = float(flow.speed[mask].max())
    points = placement.place(flow, needs, allowed, min_spacing=settings.min_spacing, what="station of the boat", within=within)
    warnings += [text for text in points.warnings if text.split(":", 1)[0] not in too_slow]
    for name, fastest in too_slow.items():
        warnings.append(f"{name}: its water is slower than {slowest:.3f} m/s wherever the boat can measure (at most {fastest:.3f} m/s in the model), and the mean of the ADCP does not reach {100 * o.relative_error:g} % of such a velocity within {o.max_station_minutes:g} min: no station. "
                        "Where the water hardly moves, the roughness hardly changes the flow either: calibrate there with water levels, temperatures or concentrations")
    measurable = base.sum()
    slow_share = float((base & ~resolved).sum() / measurable) if measurable else 0.0
    if slow_share > 0.5:
        warnings.append(f"{100 * slow_share:.0f} % of the water the boat can measure is slower than {slowest:.3f} m/s, too slow for a velocity target" + (": in a lake or a reservoir the throughflow moves the water by millimeters per second, and the wind by more" if still_water else ""))
    if PROFILE in within and points.served.get(PROFILE, 0) < o.profile_stations:
        warnings.append(f"{points.served.get(PROFILE, 0)} of {o.profile_stations} velocity profiles could be placed in the water that is surveyed at its surface: the rest of it is shallower than {deep_enough:.2f} m or slower than {slowest:.3f} m/s")
    sections, said = transects(flow, o) if o.boundary_transects else ([], [])
    warnings += said
    if still_water:
        warnings.append("the model of a lake or a reservoir has no wind in its steady run, while the wind moves the water of a lake: measure on a calm day, and note the wind during the survey")

    nodes = list(points.node)
    sites = [(ax, ay)] + [(float(flow.x[n]), float(flow.y[n])) for n in nodes] + [(s["x"], s["y"]) for s in sections]
    minutes = station_minutes(flow.speed[nodes], o) if nodes else np.zeros(0)
    service = np.array([0.0, *(60.0 * minutes), *(60.0 * s["minutes"] for s in sections)])
    router = BoatRouter(water, sites)
    ok = router.reachable()
    lost = [s for k, s in enumerate(sections, start=len(nodes) + 1) if not ok[k]]
    if lost:
        warnings.append(f"{len(lost)} transect{'s' if len(lost) > 1 else ''} cannot be reached on water from the access point: launch the boat a second time there")
    run = walk.order_sites(router.seconds, [k for k in range(1, len(sites)) if ok[k]])
    events = timetable(router, run, service, settings, sun, 1, warnings, pressure_minutes=o.launch_minutes, first="the first station")
    label = {}
    for position, site in enumerate(run, start=1):
        label[site] = f"S{len([s for s in run[:position] if s <= len(nodes)]):02d}" if site <= len(nodes) else f"Q{len([s for s in run[:position] if s > len(nodes)])}"

    def describe(site: int, event: dict) -> str:
        if site <= len(nodes):
            return f"Station {label[site]}: hold the place for {event['end'] - event['start']:.0f} min"
        section = sections[site - len(nodes) - 1]
        return f"Transect {label[site]}: {section['transects']} transects across the {section['role']}"

    route, marks, timeline, when = days_on_the_water(router, events, sites, label, describe, survey="boat")

    top, bottom = unmeasured(flow.depth[nodes], o) if nodes else (np.zeros(0), np.zeros(0))
    stations = []
    for k, node in enumerate(nodes, start=1):
        event = when.get(k)
        purposes = points.purposes[k - 1]
        stations.append({
            "label": label.get(k, ""), "order": run.index(k) + 1 if k in run else 0, "purpose": PROFILE if purposes == [PROFILE] else CALIBRATION,
            "x": sites[k][0], "y": sites[k][1], "depth": round(float(flow.depth[node]), 2), "velocity": round(float(flow.speed[node]), 3), "minutes": round(float(minutes[k - 1]), 1),
            "top": round(float(top[k - 1]), 2), "bottom": round(float(bottom[k - 1]), 2), "target": round(TARGET_HEIGHT * float(flow.depth[node]), 2), "serves": ", ".join(purposes),
            "day": event["day"] + 1 if event else 0, "start": fmt_clock(event["start"]) if event else "", "end": fmt_clock(event["end"]) if event else "",
        })
    stations.sort(key=lambda row: (row["order"] == 0, row["order"]))
    lines = []
    for k, section in enumerate(sections, start=len(nodes) + 1):
        event = when.get(k)
        lines.append({**section, "label": label.get(k, ""), "order": run.index(k) + 1 if k in run else 0, "day": event["day"] + 1 if event else 0, "start": fmt_clock(event["start"]) if event else "", "end": fmt_clock(event["end"]) if event else ""})
    total = lambda kinds: float(sum(e["end"] - e["start"] for e in events if e["kind"] in kinds))  # noqa: E731
    summary = {
        "stations": len(stations), "profiles": sum(PROFILE in row["serves"].split(", ") for row in stations), "transects": len(lines), "transect_runs": int(sum(row["transects"] for row in lines)),
        "station_minutes": round(float(minutes.sum()), 1), "transect_minutes": round(sum(row["minutes"] for row in lines), 1),
        "cruise_minutes": round(total(("walk", "return")), 1), "cruise_length": round(sum(row["length"] for row in route)), "break_minutes": round(total(("break", "long break")), 1),
        "days": (max(e["day"] for e in events) + 1) if events else 0, "start": fmt_clock(min(e["start"] for e in events)) if events else "", "end": fmt_clock(max(e["end"] for e in events)) if events else "",
        "slowest": round(slowest, 4), "slow_share": round(slow_share, 2), "target_depth": round(target_depth(o), 2), "top": round(o.draft + o.blanking, 2),
        "bottom_share": round(1.0 - math.cos(math.radians(o.beam_angle)), 3), "still_water": bool(still_water), "cell": round(water.cell, 2),
    }
    return {"stations": stations, "transects": lines, "route": route, "events": marks, "timeline": timeline, "warnings": warnings, "summary": summary, "launch": (ax, ay)}


__all__ = ["BoatRouter", "BoatWater", "CALIBRATION", "INFLOW", "OUTFLOW", "TARGET_HEIGHT", "days_on_the_water", "launch", "plan_boat", "slowest_resolved", "station_minutes", "target_depth", "transects", "unmeasured"]
