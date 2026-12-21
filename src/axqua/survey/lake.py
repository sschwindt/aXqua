"""Water temperature in a lake or a reservoir: thermistor chains, temperature profiles from the boat, and the Secchi depth.

In a lake the temperature changes with the height above the bed more than from place to place. In summer warm water lies on cold water, and the layer between them, the metalimnion, where the temperature changes by 1 deg C per meter or more, moves with the wind and the season. A model of these layers (``stratification``) is calibrated against profiles, so the plan measures profiles:

* **Thermistor chains** (``temperature.chains``): loggers on a line anchored on the bed. The first stands at the deepest point of the lake, where one station sees most of the layering (de Eyto et al. 2016, NETLAKE factsheet 010), and the others are spread over the deep water. One more chain stands in front of every outflow (``temperature.outflow_chains``), because the height from which an outflow draws its water sets the temperature it releases. The chains record over the whole period the model computes.
* **Profiles from the boat** (``temperature.casts``), spread over the lake: a probe lowered to 1 m above the bed and read at the heights of :func:`profile_heights`, and the **Secchi depth** at the same place. The heat model takes from it how fast the light fades with the depth: ``heat.light_extinction`` = 1.7 / Secchi depth (Poole and Atkins 1929).
* **A logger in every inflow**, whose temperature is an input of the model, as in a river (:func:`axqua.survey.temperature.boundary_points`).

The heights of the sensors follow the lake profile form of the EPA (Baker et al. 1997): readings at the surface, at 1.5 and 2 m, then every meter to 15 m and every 5 m to 50 m from the surface, and one 1 m above the bottom; where the water is at most 3 m deep, every 0.5 m. Beyond 50 m the plan reads every 10 m, an assumption. Through the metalimnion the form asks for readings every meter, which the schedule has down to 15 m. aXqua gives the heights above the bed at the water level of the model, because heights count from the bed (the user's rule); the top sensor stays :data:`TOP_SENSOR` under the water surface, so that waves do not lift it out.

Everything is reached by the boat of the plan (:mod:`axqua.survey.boat`): from the access point, over water at least ``boat.min_depth`` deep. An inflow too shallow for the boat is reached by wading or from the bank, without a route and a time, as in a river.
"""

from __future__ import annotations

import numpy as np

from axqua.survey import placement, walk
from axqua.survey.boat import BoatRouter, days_on_the_water, launch
from axqua.survey.field import FlowField
from axqua.survey.ground import timetable
from axqua.survey.schedule import fmt_clock
from axqua.survey.settings import SurveySettings
from axqua.survey.temperature import INFLOW, OUTFLOW, REACH, boundary_points

#: What a point of the plan is for, besides :data:`axqua.survey.temperature.INFLOW`, ``OUTFLOW`` and ``REACH``.
DEEPEST = "deepest point"
#: How a point is measured.
CHAIN, PROFILE, LOGGER = "chain", "profile", "logger"
#: The top sensor of a chain and the first reading of a profile stay this far under the water surface [m].
TOP_SENSOR = 0.5
#: The lowest reading lies this high above the bed [m] (EPA).
ABOVE_BED = 1.0
#: Water at most this deep is read every 0.5 m (EPA) [m].
SHALLOW_SITE = 3.0
#: Two readings are at least this far apart [m]: the step of the EPA where the water is shallow.
MIN_GAP = 0.5
#: A chain in front of an outflow stands within this many mesh nodes of it.
OUTFLOW_NODES = 15
#: The extra chains stand in water at least this share of the deepest.
DEEP_SHARE = 0.5
#: The profiles from the boat are read in water at least this share of the deepest: farthest-point sampling would put them at the shallow edge.
CAST_SHARE = 0.3
#: Light extinction [1/m] = this / Secchi depth [m] (Poole and Atkins 1929).
SECCHI_FACTOR = 1.7
#: What the timetable of a temperature survey by boat calls its other steps.
_NAMES = {"pressure": "Launch the boat and test the probe"}
#: The water of every point, for the layer ``temperature_points``.
WATER = "lake"


def profile_heights(depth: float) -> list[float]:
    """The heights above the bed of the sensors of a chain or the readings of a profile in water *depth* deep [m], from the bed up: the EPA lake profile (see the module) at the water level of the model.

    The form of the EPA names the surface without a depth and ends at 50 m; the top sensor at :data:`TOP_SENSOR` under the surface and a sensor every 10 m below 50 m are assumptions of aXqua."""
    depth = float(depth)
    if depth < TOP_SENSOR + ABOVE_BED:
        return [round(0.5 * depth, 2)]
    lowest = depth - ABOVE_BED - MIN_GAP
    if depth <= SHALLOW_SITE:
        from_top = [float(d) for d in np.arange(TOP_SENSOR, lowest + 1e-9, 0.5)]
    else:
        from_top = [d for d in (TOP_SENSOR, 1.5, *range(2, 16), *range(20, 51, 5), *range(60, int(depth) + 1, 10)) if d <= lowest]
    return sorted({round(depth - d, 2) for d in from_top} | {ABOVE_BED})


def _outflow_sites(flow: FlowField, on_water: np.ndarray, min_depth: float) -> list[int]:
    """The deepest node within :data:`OUTFLOW_NODES` nodes of every outflow that the boat reaches."""
    from scipy.spatial import cKDTree

    sections = flow.open_sections()          # all of them, so that a node near an inflow is not counted to an outflow
    if not any(s["discharge"] < 0 for s in sections) or flow.hops is None:
        return []
    ends = np.concatenate([s["nodes"] for s in sections])
    owner = np.concatenate([np.full(len(s["nodes"]), i) for i, s in enumerate(sections)])
    hops = np.asarray(flow.hops)
    near = np.flatnonzero(on_water & flow.wet & (flow.depth >= min_depth) & (hops >= 1) & (hops < OUTFLOW_NODES))
    if not len(near):
        return []
    _, closest = cKDTree(np.column_stack([flow.x[ends], flow.y[ends]])).query(np.column_stack([flow.x[near], flow.y[near]]))
    out = []
    for i, section in enumerate(sections):
        if section["discharge"] >= 0:
            continue
        own = near[owner[closest] == i]
        if len(own):
            out.append(int(own[np.argmax(flow.depth[own])]))
    return out


def plan_lake_temperature(flow: FlowField, settings: SurveySettings, access, *, sun=None) -> dict:
    """Plan the temperature survey of a lake or a reservoir from the access point ``(x, y)``, where the boat is launched: chains, profiles with the Secchi depth, and a logger in every inflow."""
    t, o = settings.temperature, settings.boat
    water, (ax, ay), warnings = launch(flow, o, access, "a temperature survey of a lake")
    on_water = water.reachable_nodes(flow, ax, ay)
    allowed = placement.reachable_mask(flow, o.min_depth) & on_water
    spacing = 2.0 * flow.edge_length
    nodes, methods, roles = [], [], []

    def add(picked, method, role):
        for node in picked:
            nodes.append(int(node))
            methods.append(method)
            roles.append(role)

    if t.chains > 0:
        if allowed.any():
            deepest = int(np.flatnonzero(allowed)[np.argmax(flow.depth[allowed])])
            add([deepest], CHAIN, DEEPEST)
            deep = np.flatnonzero(allowed & (flow.depth >= DEEP_SHARE * flow.depth[deepest]))
            xy = np.column_stack([flow.x[deep], flow.y[deep]])
            add(deep[placement.spread(xy, int(t.chains) - 1, xy[[int(np.flatnonzero(deep == deepest)[0])]], xy=xy, spacing=spacing)], CHAIN, REACH)
            if len(nodes) < t.chains:
                warnings.append(f"{len(nodes)} of {t.chains} chains could be placed in the deep water of the lake")
        else:
            warnings.append(f"the boat reaches no water at least {o.min_depth:g} m deep away from the inflows and outflows: no chain is placed")
    if t.outflow_chains:
        found = _outflow_sites(flow, on_water, o.min_depth)
        outflows = sum(s["discharge"] < 0 for s in flow.open_sections())
        near = OUTFLOW_NODES * flow.edge_length            # a chain this close already shows what the outflow draws, as at the dam of a reservoir
        served = [n for n in found if any(np.hypot(flow.x[n] - flow.x[c], flow.y[n] - flow.y[c]) < near for c in nodes)]
        add([n for n in found if n not in served], CHAIN, OUTFLOW)
        if len(found) < outflows:
            warnings.append(f"{outflows - len(found)} outflow{'s' if outflows - len(found) > 1 else ''} cannot be reached by the boat in water at least {o.min_depth:g} m deep: fix its chain from the dam or the bank")
    if t.casts > 0:
        deepest_water = float(flow.depth[allowed].max()) if allowed.any() else 0.0
        candidates = np.flatnonzero(allowed & (flow.depth >= max(TOP_SENSOR + ABOVE_BED, CAST_SHARE * deepest_water)))
        xy = np.column_stack([flow.x[candidates], flow.y[candidates]])
        taken = np.column_stack([flow.x[nodes], flow.y[nodes]]) if nodes else None
        add(candidates[placement.spread(xy, int(t.casts), taken, xy=xy, spacing=spacing)], PROFILE, REACH)
    by_boat = [True] * len(nodes)
    if t.boundary_loggers:
        boat_water = on_water & (flow.depth >= o.min_depth)
        for node, role, reached in boundary_points(flow, boat_water):
            if role == INFLOW:
                add([node], LOGGER, INFLOW)
                by_boat.append(reached)
        if INFLOW not in roles:
            warnings.append("no inflow with water was found in the result, so no logger is planned for the temperature of the inflow: the model needs it as an input for the whole period")
    if not nodes:
        return {"points": [], "patches": [], "paths": [], "route": [], "events": [], "timeline": [], "warnings": warnings + ["nothing to measure: no chain, no profile and no inflow"], "summary": {"points": 0, "lake": True}, "launch": (ax, ay)}

    heights = [profile_heights(flow.depth[node]) if method != LOGGER else [round(0.5 * float(flow.depth[node]), 2)] for node, method in zip(nodes, methods)]
    sites = [(ax, ay)] + [(float(flow.x[n]), float(flow.y[n])) for n in nodes]
    service = np.array([0.0, *(60.0 * (t.chain_minutes if m == CHAIN else t.cast_minutes if m == PROFILE else t.install_minutes) for m in methods)])
    router = BoatRouter(water, sites)
    ok = router.reachable()
    lost = [k for k in range(1, len(sites)) if by_boat[k - 1] and not ok[k]]
    if lost:
        warnings.append(f"{len(lost)} point{'s' if len(lost) > 1 else ''} cannot be reached on water from the access point: launch the boat a second time there")
    walked = [k for k in range(1, len(sites)) if not by_boat[k - 1]]
    if walked:
        warnings.append(f"{len(walked)} inflow{'s are' if len(walked) > 1 else ' is'} too shallow for the boat: put the logger in by wading or from the bank; the plan has no route and no time for it")
    run = walk.order_sites(router.seconds, [k for k in range(1, len(sites)) if by_boat[k - 1] and ok[k]])
    events = timetable(router, run, service, settings, sun, 1, warnings, pressure_minutes=o.launch_minutes, first="the first point")

    prefix = {CHAIN: "C", PROFILE: "P", LOGGER: "L"}
    label, counts = {}, {}
    for site in [*run, *(k for k in range(1, len(sites)) if k not in run)]:
        method = methods[site - 1]
        counts[method] = counts.get(method, 0) + 1
        label[site] = f"{prefix[method]}{counts[method]:02d}" if method == PROFILE else f"{prefix[method]}{counts[method]}"

    def describe(site: int, event: dict) -> str:
        method, count = methods[site - 1], len(heights[site - 1])
        if method == CHAIN:
            return f"Chain {label[site]}: anchor it with {count} sensors and read a profile beside it"
        if method == PROFILE:
            return f"Profile {label[site]}: {count} heights and the Secchi depth"
        return f"Logger {label[site]}: fix it in the inflow"

    route, marks, timeline, when = days_on_the_water(router, events, sites, label, describe, survey="temperature", names=_NAMES)
    rows = []
    for k, node in enumerate(nodes, start=1):
        event = when.get(k)
        rows.append({
            "label": label[k], "order": run.index(k) + 1 if k in run else 0, "method": methods[k - 1], "role": roles[k - 1], "sensors": len(heights[k - 1]) if methods[k - 1] != PROFILE else 0,
            "heights": ", ".join(f"{h:g}" for h in heights[k - 1]), "water": WATER, "x": sites[k][0], "y": sites[k][1], "depth": round(float(flow.depth[node]), 2), "velocity": round(float(flow.speed[node]), 3),
            "reach": "boat" if by_boat[k - 1] else "wading, or from the bank", "day": event["day"] + 1 if event else 0, "start": fmt_clock(event["start"]) if event else "", "end": fmt_clock(event["end"]) if event else "",
        })
    rows.sort(key=lambda row: (row["order"] == 0, row["order"]))
    total = lambda kinds: float(sum(e["end"] - e["start"] for e in events if e["kind"] in kinds))  # noqa: E731
    chains = [row for row in rows if row["method"] == CHAIN]
    summary = {
        "lake": True, "method": "lake", "points": len(rows), "chains": len(chains), "casts": sum(row["method"] == PROFILE for row in rows), "boundary_points": sum(row["method"] == LOGGER for row in rows),
        "loggers": int(sum(row["sensors"] for row in rows)), "deepest": max((row["depth"] for row in rows if row["role"] == DEEPEST), default=None),
        "readings": int(round(t.campaign_days * 1440.0 / t.interval_minutes)), "cruise_minutes": round(total(("walk", "return")), 1), "cruise_length": round(sum(row["length"] for row in route)),
        "break_minutes": round(total(("break", "long break")), 1), "days": (max(e["day"] for e in events) + 1) if events else 0,
        "start": fmt_clock(min(e["start"] for e in events)) if events else "", "end": fmt_clock(max(e["end"] for e in events)) if events else "", "not_on_foot": 0, "cell": round(water.cell, 2),
    }
    return {"points": rows, "patches": [], "paths": [], "route": route, "events": marks, "timeline": timeline, "warnings": warnings, "summary": summary, "launch": (ax, ay)}


__all__ = ["CHAIN", "DEEPEST", "LOGGER", "PROFILE", "SECCHI_FACTOR", "TOP_SENSOR", "plan_lake_temperature", "profile_heights"]
