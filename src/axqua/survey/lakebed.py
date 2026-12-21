"""The sediment of a lake or a reservoir: grab samples of the bed, sediment traps, the turbidity of the inflows and outflows, and a second survey of the bed.

A lake or a reservoir catches the sediment of its inflows: the coarse part settles where an inflow enters, the fine part spreads and settles on the deep bed, partly transported there by turbid water that flows along the bed. A simulation of it needs from the field:

* **The fine sediment that enters and leaves** (the user's minimum for workflow III): a turbidity logger in every inflow and in front of every outflow, recording over the whole period, and ``sediment.water_samples`` water samples beside each, whose concentration turns the turbidity into a concentration. That relation holds only for the site and the range of conditions sampled (Rasmussen et al. 2009, USGS TM 3-C4), so the samples are taken at low and at high discharge.
* **The bed**: ``sediment.samples`` grab samples from the boat, spread over the position and the depth of the bed that the boat reaches, and over the roughness zones. Their grain sizes and the dry density of the deposit are inputs of the sediment model.
* **What settles**: ``sediment.traps`` sediment traps anchored on the bed, the first at the deepest point, where fine sediment collects, the next in front of each inflow, and the others spread over the deep water. They are emptied on a later trip; the dry mass over the area of the opening and the time is the deposition. Bloesch and Burns (1980, Schweizerische Zeitschrift für Hydrologie 42: 15-55) reviewed the shape and placement of traps.
* **A second point in time** (``sediment.second_survey``): the same depths sounded again (``points``), a second bathymetry (``dem``), or the grab samples taken again at the same places (``fines``). A difference of two soundings counts only where it is larger than what both can produce. IHO S-44 Edition 6.0.0 (Table 1) gives the largest total vertical uncertainty of a sounding at 95 % as ``sqrt(a^2 + (b d)^2)`` at the depth ``d``, with ``a`` and ``b`` per order (:data:`IHO_ORDERS`); for two surveys of the same order the level of detection is ``sqrt(2)`` times that. Even a Special Order survey shows a change only from about 0.36 m on in 5 m of water, which a reservoir fills in years rather than in one season; the traps measure what settles in weeks.

Everything is reached by the boat (:mod:`axqua.survey.boat`); a turbidity point in water too shallow for the boat is reached by wading or from the bank, without a route and a time.
"""

from __future__ import annotations

import math

import numpy as np

from axqua.survey import placement, walk
from axqua.survey.boat import BoatRouter, days_on_the_water, launch
from axqua.survey.field import FlowField
from axqua.survey.ground import timetable
from axqua.survey.lake import DEEP_SHARE, DEEPEST
from axqua.survey.schedule import fmt_clock
from axqua.survey.sediment import DEFAULT_KS, ELEVATION, GRAB, GRAINS, _features, bed_shear_stress
from axqua.survey.settings import SurveySettings
from axqua.survey.temperature import INFLOW, OUTFLOW, REACH, boundary_points

TRAP, TURBIDITY = "sediment trap", "turbidity"
#: How each kind of place is measured.
METHODS = {GRAINS: GRAB, TRAP: "trap anchored on the bed", TURBIDITY: "logger and water samples", ELEVATION: "echo sounder"}
#: Label prefix of every kind of place.
PREFIX = {GRAINS: "G", TRAP: "S", TURBIDITY: "T", ELEVATION: "Z"}
#: ``a`` [m] and ``b`` of the total vertical uncertainty of each order of IHO S-44 Edition 6.0.0, Table 1.
IHO_ORDERS = {"exclusive": (0.15, 0.0075), "special": (0.25, 0.0075), "1a": (0.5, 0.013), "1b": (0.5, 0.013), "2": (1.0, 0.023)}
#: What the layer ``sediment_points`` calls the bed of a lake.
WATER = "lake"
#: What the timetable of a sediment survey by boat calls its daily step.
_NAMES = {"pressure": "Launch the boat and check the echo sounder at a known depth"}


def tvu(order: str, depth) -> np.ndarray:
    """The largest total vertical uncertainty of a sounding at 95 % [m] in water *depth* deep after IHO S-44 Edition 6.0.0."""
    a, b = IHO_ORDERS[order]
    return np.hypot(a, b * np.asarray(depth, dtype=float))


def detectable_change(order: str, depth) -> np.ndarray:
    """The smallest change of the bed that two soundings of the same *order* show at 95 % [m]."""
    return math.sqrt(2.0) * tvu(order, depth)


def _inflow_fronts(flow: FlowField, allowed: np.ndarray) -> list[int]:
    """The node of *allowed* nearest to the middle of every inflow, the largest inflow first: where the coarse part of its sediment settles."""
    out = []
    for section in sorted(flow.open_sections(), key=lambda s: -s["discharge"]):
        nodes = np.asarray(section["nodes"])
        if section["discharge"] <= 0 or not len(nodes) or not allowed.any():
            continue
        middle = nodes[len(nodes) // 2]
        index = np.flatnonzero(allowed)
        nearest = int(index[np.argmin(np.hypot(flow.x[index] - flow.x[middle], flow.y[index] - flow.y[middle]))])
        if nearest not in out:
            out.append(nearest)
    return out


def plan_lake_sediment(flow: FlowField, settings: SurveySettings, access, *, sun=None, ks=None) -> dict:
    """Plan the sediment survey of a lake or a reservoir from the access point ``(x, y)``, where the boat is launched."""
    s, o = settings.sediment, settings.boat
    water, (ax, ay), warnings = launch(flow, o, access, "a sediment survey of a lake")
    on_water = water.reachable_nodes(flow, ax, ay)
    allowed = placement.reachable_mask(flow, o.min_depth) & on_water
    stress = bed_shear_stress(flow, DEFAULT_KS if ks is None else ks)
    spacing = 2.0 * flow.edge_length
    deepest_water = float(flow.depth[allowed].max()) if allowed.any() else 0.0
    features = np.column_stack([_features(flow), flow.depth / max(deepest_water, 1e-9)])
    nodes: list[int] = []
    whats: list[str] = []
    roles: list[str] = []
    by_boat: list[bool] = []

    def add(picked, what: str, role: str, boat: bool = True) -> int:
        for node in picked:
            nodes.append(int(node))
            whats.append(what)
            roles.append(role)
            by_boat.append(boat)
        return len(picked)

    def spread(candidates: np.ndarray, count: int, what: str, *, xy_only: bool = False) -> int:
        index = np.flatnonzero(candidates)
        if count <= 0 or not len(index):
            return 0
        xy = np.column_stack([flow.x[index], flow.y[index]])
        if xy_only:
            taken = np.column_stack([flow.x[nodes], flow.y[nodes]]) if nodes else None
            return add(index[placement.spread(xy, int(count), taken, xy=xy, spacing=spacing)], what, REACH)
        taken = features[nodes] if nodes else None
        return add(index[placement.spread(features[index], int(count), taken, xy=xy, spacing=spacing)], what, REACH)

    if not allowed.any():
        warnings.append(f"the boat reaches no water at least {o.min_depth:g} m deep away from the inflows and outflows: no sample and no trap is placed")
    else:
        if s.traps > 0:
            deepest = int(np.flatnonzero(allowed)[np.argmax(flow.depth[allowed])])
            add([deepest], TRAP, DEEPEST)
            add(_inflow_fronts(flow, allowed & (np.arange(len(flow.x)) != deepest))[: max(int(s.traps) - 1, 0)], TRAP, INFLOW)
            spread(allowed & (flow.depth >= DEEP_SHARE * deepest_water), int(s.traps) - len(nodes), TRAP, xy_only=True)
            if len(nodes) < s.traps:
                warnings.append(f"{len(nodes)} of {s.traps} sediment traps could be placed in the deep water of the lake")
        placed = spread(allowed, int(s.samples), GRAINS)
        if placed < s.samples:
            warnings.append(f"only {placed} of {s.samples} grab samples fit into the water the boat reaches")
        if flow.zone is not None and placed:
            sampled = {int(flow.zone[n]) for n, what in zip(nodes, whats) if what == GRAINS}
            area = allowed & (flow.zone > 0)
            missed = [int(z) for z in np.unique(flow.zone[area]) if int(z) not in sampled and (area & (flow.zone == z)).sum() > 0.02 * area.sum()]
            if missed:
                warnings.append(f"no grab sample lies in roughness zone{'s' if len(missed) > 1 else ''} {', '.join(map(str, missed))}: plan more samples, or add one in the field")
        if s.second_survey == "points":
            spread(allowed, int(s.elevation_points), ELEVATION, xy_only=True)

    boat_water = on_water & (flow.depth >= o.min_depth)
    for node, role, reached in boundary_points(flow, boat_water):
        add([node], TURBIDITY, role, bool(reached))
    if INFLOW not in roles:
        warnings.append("no inflow with water was found in the result, so no turbidity logger is planned for the sediment that enters: the model needs its concentration as an input for the whole period")

    medians = flow.depth[allowed] if allowed.any() else np.array([0.0])
    median_depth, deepest_depth = float(np.median(medians)), float(medians.max())
    detectable = deepest_detectable = None
    if s.second_survey in ("points", "dem"):
        detectable, deepest_detectable = float(detectable_change(s.survey_order, median_depth)), float(detectable_change(s.survey_order, deepest_depth))
        if detectable > s.smallest_change:
            warnings.append(f"two soundings of IHO order {s.survey_order} show a change of the bed only from {detectable:.2g} m on where the lake is {median_depth:.2g} m deep, and from {deepest_detectable:.2g} m at the deepest point; {s.smallest_change:g} m are to be detected. "
                            "Leave more time between the surveys, use a more accurate order, or rely on the sediment traps for what settles in one season")
    elif s.second_survey == "none":
        warnings.append("no second survey is planned: the simulated deposition can then be compared only with the sediment traps")
    if not nodes:
        return {"points": [], "paths": [], "route": [], "events": [], "timeline": [], "warnings": warnings + ["nothing to measure: no sample, no trap and no inflow"], "summary": {"points": 0, "lake": True}, "launch": (ax, ay)}

    minutes = {GRAINS: s.grab_minutes, TRAP: s.trap_minutes, TURBIDITY: s.turbidity_minutes, ELEVATION: s.elevation_seconds / 60.0}
    sites = [(ax, ay)] + [(float(flow.x[n]), float(flow.y[n])) for n in nodes]
    service = np.array([0.0, *(60.0 * minutes[w] for w in whats)])
    router = BoatRouter(water, sites)
    ok = router.reachable()
    lost = [k for k in range(1, len(sites)) if by_boat[k - 1] and not ok[k]]
    if lost:
        warnings.append(f"{len(lost)} place{'s' if len(lost) > 1 else ''} cannot be reached on water from the access point: launch the boat a second time there")
    walked = [k for k in range(1, len(sites)) if not by_boat[k - 1]]
    if walked:
        warnings.append(f"{len(walked)} turbidity point{'s lie' if len(walked) > 1 else ' lies'} in water too shallow for the boat: fix the logger and take the samples by wading or from the bank; the plan has no route and no time for it")
    run = walk.order_sites(router.seconds, [k for k in range(1, len(sites)) if by_boat[k - 1] and ok[k]])
    events = timetable(router, run, service, settings, sun, 1, warnings, pressure_minutes=o.launch_minutes, first="the first place")

    label, counts = {}, {}
    for site in [*run, *(k for k in range(1, len(sites)) if k not in run)]:
        what = whats[site - 1]
        counts[what] = counts.get(what, 0) + 1
        label[site] = f"{PREFIX[what]}{counts[what]:02d}" if what in (GRAINS, ELEVATION) else f"{PREFIX[what]}{counts[what]}"

    def describe(site: int, event: dict) -> str:
        what, role = whats[site - 1], roles[site - 1]
        if what == GRAINS:
            return f"Sample {label[site]}: take the bed with the grab and describe it"
        if what == TRAP:
            return f"Trap {label[site]}: anchor it on the bed"
        if what == ELEVATION:
            return f"Depth {label[site]}: sound it with the position"
        return f"Logger {label[site]}: fix the turbidity logger in the {'inflow' if role == INFLOW else 'outflow'} and take {s.water_samples} water samples"

    route, marks, timeline, when = days_on_the_water(router, events, sites, label, describe, survey="sediment", names=_NAMES)
    rows = []
    for k, node in enumerate(nodes, start=1):
        event = when.get(k)
        rows.append({
            "label": label[k], "order": run.index(k) + 1 if k in run else 0, "what": whats[k - 1], "method": METHODS[whats[k - 1]], "role": roles[k - 1], "current": WATER,
            "x": sites[k][0], "y": sites[k][1], "depth": round(float(flow.depth[node]), 2), "velocity": round(float(flow.speed[node]), 3), "stress": round(float(stress[node]), 3),
            "zone": int(flow.zone[node]) if flow.zone is not None else 0, "reach": "boat" if by_boat[k - 1] else "wading, or from the bank",
            "day": event["day"] + 1 if event else 0, "start": fmt_clock(event["start"]) if event else "", "end": fmt_clock(event["end"]) if event else "",
        })
    rows.sort(key=lambda row: (row["order"] == 0, row["order"]))
    total = lambda kinds: float(sum(e["end"] - e["start"] for e in events if e["kind"] in kinds))  # noqa: E731
    count = lambda what: sum(row["what"] == what for row in rows)  # noqa: E731
    summary = {
        "lake": True, "method": "lake", "points": len(rows), "grain_samples": count(GRAINS), "traps": count(TRAP), "turbidity_points": count(TURBIDITY),
        "inflows": sum(row["what"] == TURBIDITY and row["role"] == INFLOW for row in rows), "outflows": sum(row["what"] == TURBIDITY and row["role"] == OUTFLOW for row in rows),
        "water_samples": int(s.water_samples) * count(TURBIDITY), "elevation_points": count(ELEVATION), "fine_samples": 0, "control_points": 0,
        "second_survey": s.second_survey, "survey_order": s.survey_order, "median_depth": round(median_depth, 2), "deepest": round(deepest_depth, 2),
        "detectable": round(detectable, 3) if detectable is not None else None, "detectable_deepest": round(deepest_detectable, 3) if deepest_detectable is not None else None,
        "cruise_minutes": round(total(("walk", "return")), 1), "cruise_length": round(sum(row["length"] for row in route)), "break_minutes": round(total(("break", "long break")), 1),
        "days": (max(e["day"] for e in events) + 1) if events else 0, "start": fmt_clock(min(e["start"] for e in events)) if events else "", "end": fmt_clock(max(e["end"] for e in events)) if events else "",
        "not_on_foot": 0, "cell": round(water.cell, 2),
    }
    return {"points": rows, "paths": [], "route": route, "events": marks, "timeline": timeline, "warnings": warnings, "summary": summary, "launch": (ax, ay)}


__all__ = ["IHO_ORDERS", "METHODS", "TRAP", "TURBIDITY", "detectable_change", "plan_lake_sediment", "tvu"]
