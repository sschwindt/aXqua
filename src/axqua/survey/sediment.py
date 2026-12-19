"""A survey of the riverbed sediment: grain sizes of the whole bed, samples of the fine sediment, and elevations that show a change of the bed.

A simulation of sediment transport needs two things from the field.

**The grain sizes of the whole riverbed.** The flow sorts the sediment: coarse stones stay where the current is strong, fine sediment settles where it is weak. The plan therefore sorts the wetted bed into three equal shares of weak, medium and strong current by the bed shear stress of the steady run, adds the dry riverbed beside the water, and gives every one of them at least one sampling place; the others are dealt by area. Places in different roughness zones come first, because the roughness of a zone follows from its grain size. On dry bed, photos are evaluated by an algorithm (GRAINet, Lang et al. 2021, for example), and stones are counted at some of the same places to check it; photos through water do not work, so in water the stones are counted by hand. 400 stones determine the median grain size to within about 10 %, 100 stones have nearly twice this error (Bunte and Abt 2001, RMRS-GTR-74).

**A second point in time.** A calibration of sediment transport compares a change with a change. Three kinds of second survey are offered:

* ``points``: elevations at fixed points with a DGPS, measured before and after a flood;
* ``dem``: a second terrain model;
* ``fines``: the share of fine sediment in samples from the same places. It is the only choice for a riverbed that stays in place, such as with ``fine_sediment``.

An elevation difference counts only where it is larger than what the errors of both surveys can produce, ``1.96 sqrt(s1^2 + s2^2)`` at 95 % (Lane et al. 2003, Wheaton et al. 2010), **and** where points on ground that cannot have moved (a road, a bridge, a wall) show no difference. The check points are no formality: a DGPS that was set up differently in the two surveys shifts all elevations by the same amount, which looks like erosion or deposition over the whole reach and is none.
"""

from __future__ import annotations

import numpy as np

from axqua.survey import placement, walk
from axqua.survey.field import FlowField
from axqua.survey.rounds import clock_of, plan_round, round_numbers
from axqua.survey.settings import SurveySettings
from axqua.survey.temperature import _deal

GRAINS, FINES, ELEVATION = "grain size", "fine sediment", "elevation"
#: Label prefix of every kind of place.
PREFIX = {GRAINS: "G", FINES: "F", ELEVATION: "Z"}
PHOTO, COUNT, CHECKED, GRAB = "photo", "stone count", "photo and stone count", "grab sampler from a boat"
CURRENTS = ("weak current", "medium current", "strong current", "dry riverbed")
DRY = 3
#: The first stop of a round that compares elevations; its label is the access point.
CHECK_STOP = "Check points on stable ground near the"
#: Two-sided 95 % of a normal distribution.
Z95 = 1.96
#: Shallowest water that counts as wetted riverbed [m].
MIN_DEPTH = 0.05
#: The bed roughness where the case gives none [m].
DEFAULT_KS = 0.1
#: The plan asks for walkable areas where less than this share of the dry riverbed is in reach and the rest is larger than this area [m2].
REACHED_SHARE, WORTH_NAMING = 0.5, 200.0
#: A plan without a boat says so where more than this share of the wetted bed is out of reach by hand.
OUT_OF_HAND = 0.3


def level_of_detection(first: float, second: float) -> float:
    """The smallest elevation difference [m] that the errors (one standard deviation) of two surveys do not explain, at 95 %."""
    return Z95 * float(np.hypot(first, second))


def sample_mass(largest_mm: float) -> float:
    """The mass of a sediment sample [kg] whose largest grain has *largest_mm*: that grain may have 0.1 % of the mass up to 32 mm, 1 % up to 64 mm and 5 % above (Church et al. 1987, after Bunte and Abt 2001)."""
    share = 0.001 if largest_mm <= 32.0 else 0.01 if largest_mm <= 64.0 else 0.05
    return np.pi / 6.0 * (largest_mm / 1000.0) ** 3 * 2650.0 / share


def bed_shear_stress(flow: FlowField, ks) -> np.ndarray:
    """The bed shear stress of the result [N/m2] after the logarithmic law for a rough bed. Where the stones are about as large as the water is deep, the law has no meaning and the ratio is held at its limit."""
    from axqua.mesh_validity import KAPPA

    ratio = np.maximum(11.0 * np.maximum(flow.depth, 1e-3) / np.asarray(ks, dtype=float), np.e)
    return 1000.0 * (KAPPA * flow.speed / np.log(ratio)) ** 2


def node_areas(flow: FlowField) -> np.ndarray:
    """The area every mesh node stands for [m2]."""
    t = flow.triangles
    area = 0.5 * np.abs((flow.x[t[:, 1]] - flow.x[t[:, 0]]) * (flow.y[t[:, 2]] - flow.y[t[:, 0]]) - (flow.x[t[:, 2]] - flow.x[t[:, 0]]) * (flow.y[t[:, 1]] - flow.y[t[:, 0]]))
    return np.bincount(t.ravel(), weights=np.repeat(area / 3.0, 3), minlength=len(flow.x))


def dry_riverbed(flow: FlowField, bar_height: float) -> np.ndarray:
    """The dry nodes that belong to the riverbed: at most *bar_height* above the nearest water, and joined to the water by ground that is as low. Land behind a dike is neither."""
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    wet = flow.wet
    if not wet.any() or wet.all() or not bar_height > 0:
        return np.zeros(len(flow.x), dtype=bool)
    level = (flow.bed + flow.depth)[wet]
    _, near = cKDTree(np.column_stack([flow.x[wet], flow.y[wet]])).query(np.column_stack([flow.x, flow.y]))
    low = ~wet & (flow.bed <= level[near] + float(bar_height))
    inside = np.flatnonzero(wet | low)
    _, part = connected_components(flow.neighbors()[inside][:, inside], directed=False)
    beside_water = np.zeros(len(flow.x), dtype=bool)
    beside_water[inside] = np.isin(part, np.unique(part[wet[inside]]))
    return low & beside_water


def classify(flow: FlowField, stress: np.ndarray, dry: np.ndarray, area: np.ndarray) -> np.ndarray:
    """The class of every node (an index into :data:`CURRENTS`, -1 elsewhere): the wetted bed in three parts of equal area by bed shear stress, and the dry riverbed."""
    out = np.full(len(flow.x), -1)
    wet = np.flatnonzero(flow.wet & (flow.depth >= MIN_DEPTH))
    if len(wet):
        order = wet[np.argsort(stress[wet], kind="stable")]
        share = np.cumsum(area[order]) - 0.5 * area[order]
        out[order] = np.minimum((3.0 * share / max(float(area[order].sum()), 1e-9)).astype(int), 2)
    out[dry] = DRY
    return out


def _features(flow: FlowField) -> np.ndarray:
    """What places are spread over: the plan position, and the roughness zone, so that a zone without a place attracts the next one."""
    xy = np.column_stack([flow.x, flow.y])
    extent = max(float(np.ptp(xy, axis=0).max()), 1.0)
    columns = [(xy - xy.min(axis=0)) / extent]
    if flow.zone is not None:
        zones = np.unique(flow.zone)
        if 1 < len(zones) <= 50:
            columns.append((flow.zone[:, None] == zones[None, :]).astype(float))
    return np.column_stack(columns)


def plan_sediment(flow: FlowField, settings: SurveySettings, access=None, *, sun=None, walkable=None, more_access=(), crossings=(), ks=None) -> dict:
    s = settings.sediment
    warnings: list[str] = []
    stress = bed_shear_stress(flow, DEFAULT_KS if ks is None else ks)
    area = node_areas(flow)
    dry = dry_riverbed(flow, s.bar_height)
    current = classify(flow, stress, dry, area)
    if not (current >= 0).any():
        return {"points": [], "paths": [], "events": [], "timeline": [], "warnings": ["the result has no wetted riverbed"], "summary": {"points": 0}}

    grid = None
    on_foot = settings.ground.wadeable(flow.depth, flow.speed) | dry
    if access is not None:
        by_road = walk.transfers([tuple(access), *more_access], settings.ground)
        grid = walk.build_grid(flow, settings.ground, [tuple(access)], walkable=walkable, crossings=[*crossings, *by_road])
        warnings += walk.link_warnings(grid, several=bool(more_access or crossings))
        on_foot &= walk.reachable_nodes(grid, flow, access[0], access[1])
        in_reach, beside = float(area[dry & on_foot].sum()), float(area[dry].sum())
        if beside - in_reach > WORTH_NAMING and in_reach < REACHED_SHARE * beside:
            warnings.append(f"about {_round(beside - in_reach)} m² of dry ground lie at most {s.bar_height:g} m above the water and are out of reach in this plan. Where this is a gravel bar, draw it as a walkable area: photos of dry bed are the fastest way to grain sizes")
        current[dry & ~on_foot] = -1                         # nobody can tell from the model whether this is riverbed or a meadow
    else:
        warnings.append("no access point is set: the places are chosen, but no walk and no timetable are planned")

    features = _features(flow)
    spacing = 2.0 * flow.edge_length
    nodes: list[int] = []
    kinds: list[str] = []
    walked: list[bool] = []

    def place(candidates: np.ndarray, count: int, kind: str, by_foot: bool = True) -> int:
        index = np.flatnonzero(candidates)
        picks = placement.spread(features[index], int(count), features[nodes] if nodes else None, xy=np.column_stack([flow.x[index], flow.y[index]]), spacing=spacing)
        nodes.extend(int(index[i]) for i in picks)
        kinds.extend([kind] * len(picks))
        walked.extend([by_foot] * len(picks))
        return len(picks)

    by_hand = on_foot & (flow.depth <= s.count_depth)
    boat_water = flow.wet & (flow.depth > s.count_depth)      # not the shallow margin of a bank that cannot be reached
    present = [c for c in range(len(CURRENTS)) if (current == c).any()]
    for c, n in zip(present, _deal(np.array([area[current == c].sum() for c in present]), max(int(s.samples), 1))):
        if n <= 0:
            warnings.append(f"no grain size is determined in the part of the bed with {CURRENTS[c]}: there are fewer places than kinds of riverbed")
            continue
        inside = current == c
        by_foot = bool((inside & by_hand).any())
        if not by_foot:
            warnings.append(f"the bed with {CURRENTS[c]} is nowhere in water at most {s.count_depth:g} m deep that can be waded from the access point: take its samples from a boat with a grab sampler")
        where = inside & by_hand if by_foot else inside & boat_water if (inside & boat_water).any() else inside
        placed = place(where, n, GRAINS, by_foot)
        if placed < n:
            warnings.append(f"only {placed} of {n} places fit into the bed with {CURRENTS[c]}{' that can be sampled by hand' if by_foot else ''}")
    beyond = flow.wet & (current >= 0) & ~by_hand
    out_of_hand = float(area[beyond].sum() / max(area[flow.wet & (current >= 0)].sum(), 1e-9))
    if s.boat_samples > 0 and boat_water.any():
        place(boat_water & (current >= 0), s.boat_samples, GRAINS, False)
    elif out_of_hand > OUT_OF_HAND and all(walked):
        warnings.append(f"{100 * out_of_hand:.0f} % of the wetted riverbed are too deep, too fast or too far away to be sampled by hand, so the plan determines the grain sizes at the margins and in shallow water only. Plan samples from a boat for the deep channel, or survey at a lower discharge")
    if flow.zone is not None:
        sampled = {int(flow.zone[n]) for n in nodes}
        bed = current >= 0
        missed = [int(z) for z in np.unique(flow.zone[bed]) if z > 0 and int(z) not in sampled and area[bed & (flow.zone == z)].sum() > 0.02 * area[bed].sum()]
        if missed:
            warnings.append(f"no grain size is determined in roughness zone{'s' if len(missed) > 1 else ''} {', '.join(map(str, missed))}: its roughness cannot be checked against the grain size. Plan more places, or add one in the field")

    if s.fine_samples > 0:
        standing = flow.wet & by_hand
        calm = standing & (current == 0)
        if not calm.any() and standing.any():                # no calm water is within reach: the calmest water that is
            calm = standing & (stress <= np.quantile(stress[standing], 0.2))
        if calm.any():
            place(calm, s.fine_samples, FINES)
        else:
            warnings.append("no sample of the fine sediment is planned: no calm water can be reached by wading")

    by_points = s.second_survey == "points"
    if by_points and s.elevation_points > 0:
        inner = on_foot & (current >= 0)
        if flow.hops is not None:
            from axqua.bayescal import MIN_BOUNDARY_NODES

            inner &= ~((flow.hops >= 0) & (flow.hops < MIN_BOUNDARY_NODES))      # no target of a calibration lies there
        parts = [c for c in present if (inner & (current == c)).any()]
        for c, n in zip(parts, _deal(np.ones(len(parts)), int(s.elevation_points)) if parts else []):
            place(inner & (current == c), n, ELEVATION)
    lod_points, lod_dem = level_of_detection(s.dgps_accuracy, s.dgps_accuracy), level_of_detection(s.dem_accuracy, s.dgps_accuracy)
    lod_dems = level_of_detection(s.dem_accuracy, s.dem_accuracy)
    detectable = {"points": lod_points, "dem": lod_dems}.get(s.second_survey)
    checks = int(s.control_points) if detectable is not None else 0
    if detectable is not None and detectable > s.smallest_change:
        warnings.append(f"two surveys of this accuracy show a change of the bed only from {detectable:.2g} m on, and {s.smallest_change:g} m are to be detected. Use a more accurate survey, or choose the fine sediment as the second survey")
    if detectable is not None and not checks:
        warnings.append("no check points on stable ground are planned: without them, an error of the DGPS set-up cannot be told from erosion or deposition")
    if s.second_survey == "none":
        warnings.append("no second survey is planned: the simulated change of the riverbed can then not be compared with a measurement, and the sediment parameters cannot be calibrated")

    photos = [i for i, n in enumerate(nodes) if kinds[i] == GRAINS and current[n] == DRY] if s.photos else []
    counted = set(photos[:max(int(s.photo_checks), 0)])      # the first ones lie farthest from each other
    method = [(CHECKED if i in counted else PHOTO if i in photos else COUNT if walked[i] else GRAB) if kinds[i] == GRAINS else "sample for sieving" if kinds[i] == FINES else "DGPS" for i in range(len(nodes))]
    minutes = {PHOTO: s.photo_minutes, COUNT: s.count_minutes, CHECKED: s.photo_minutes + s.count_minutes, GRAB: 0.0, "sample for sieving": s.fine_minutes, "DGPS": s.elevation_seconds / 60.0}
    sites = [tuple(access) if access is not None else (float(flow.x[nodes[0]]), float(flow.y[nodes[0]]))] + [(float(flow.x[n]), float(flow.y[n])) for n in nodes]
    service = [0.0] + [60.0 * minutes[m] for m in method]
    first = ()
    if checks and access is not None:
        first = (len(sites),)
        sites.append(tuple(access))
        service.append(60.0 * checks * s.control_minutes)
    task = {GRAINS: "Grain size", FINES: "Sample of the fine sediment", ELEVATION: "Elevation"}
    found = plan_round(grid, sites, [*walked, *(True for _ in first)], service, settings, sun, warnings, survey="sediment", first=first,
                       name=lambda position, site: "access point" if site in first else f"{PREFIX[kinds[site - 1]]}{position - len(first):02d}",
                       doing=lambda site: CHECK_STOP if site in first else task[kinds[site - 1]])
    for row in found["timeline"]:
        if row["what"].startswith(CHECK_STOP):
            row["kind"] = "check"

    rows = []
    for position, site in enumerate((site for site in found["order"] if site not in first), start=1):
        i, node = site - 1, nodes[site - 1]
        event = found["when"].get(site)
        rows.append({
            "label": f"{PREFIX[kinds[i]]}{position:02d}", "order": position, "what": kinds[i], "method": method[i], "current": CURRENTS[current[node]],
            "x": sites[site][0], "y": sites[site][1], "depth": round(float(flow.depth[node]), 2) if flow.wet[node] else 0.0, "velocity": round(float(flow.speed[node]), 2) if flow.wet[node] else 0.0,
            "stress": round(float(stress[node]), 2) if flow.wet[node] else 0.0, "zone": int(flow.zone[node]) if flow.zone is not None else 0,
            "reach": "on foot" if walked[i] and (event is not None or grid is None) else "boat", **clock_of(event),
        })
    bed = float(area[current >= 0].sum())
    count = lambda kind: kinds.count(kind)  # noqa: E731
    summary = {
        "points": len(rows), "grain_samples": count(GRAINS), "fine_samples": count(FINES), "elevation_points": count(ELEVATION), "control_points": checks,
        "photos": sum(m in (PHOTO, CHECKED) for m in method), "counts": sum(m in (COUNT, CHECKED) for m in method), "stones": int(s.stones),
        "by_current": {name: sum(kinds[i] == GRAINS and current[n] == c for i, n in enumerate(nodes)) for c, name in enumerate(CURRENTS)},
        "area_share": {name: round(float(area[current == c].sum()) / max(bed, 1e-9), 2) for c, name in enumerate(CURRENTS)},
        "out_of_hand": round(out_of_hand, 2), "sample_mass": round(sample_mass(s.fine_largest_grain), 1), "largest_grain": float(s.fine_largest_grain),
        "second_survey": s.second_survey, "detectable_points": round(lod_points, 3), "detectable_against_dem": round(lod_dem, 3), "detectable": round(detectable, 3) if detectable is not None else None,
        "check_limit": round(detectable / np.sqrt(checks), 3) if checks else None,
        **round_numbers(found), "not_on_foot": int(sum(r["reach"] != "on foot" for r in rows)), "checked": sum(m == CHECKED for m in method),
    }
    if grid is not None:
        summary.update(bank_strip=grid.strip_walked, cell=grid.cell)
    return {"points": rows, "paths": found["paths"], "events": found["marks"], "timeline": found["timeline"], "warnings": warnings, "summary": summary}


def _round(value: float) -> str:
    """An area in words: two significant digits."""
    digits = max(int(np.floor(np.log10(max(value, 1.0)))) - 1, 0)
    return f"{round(value, -digits):,.0f}".replace(",", " ")


__all__ = ["CURRENTS", "ELEVATION", "FINES", "GRAINS", "bed_shear_stress", "classify", "dry_riverbed", "level_of_detection", "node_areas", "plan_sediment", "sample_mass"]
