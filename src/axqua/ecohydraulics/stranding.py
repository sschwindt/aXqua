"""Where fish are trapped when the water falls.

Two dangers are told apart. **Pools** lose their connection to the main channel while they still hold water: the main channel is the largest body of water at the lowest discharge, and a body of water without a connection to it, deep enough for the fish, is a trap. This is the method of River Architect (Larrieu et al. 2021, doi 10.1002/eco.2268), on the mesh of the model instead of on rasters, with its step that keeps water in the hollows when the discharge falls (:func:`with_hollows`; section 4.2 of the paper, which the ``stranding.py`` of River Architect 2.10.0 leaves out). Water that is too fast for the fish cuts a place off as well. River Architect 2.10.0 compares the flow against the direction of a step with the swimming speed, and the program of 2021 tests the edges of an octant only, which closes the way of a current in the middle of it; aXqua follows the text of the paper. **Bars that fall dry** strand fish that do not follow the water fast enough: what counts is how fast the level falls there and how far the way to the water is. The evaluation follows the report on hydropeaking measures for the Swiss Federal Office for the Environment (Tonolla, Ed., 2023, chapter 4), its grades the Swiss guideline (BAFU 2017) as printed in Moreira et al. (2019, doi 10.1016/j.scitotenv.2018.12.107; Table 5.3 of the reprint).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from axqua.core.errors import ConfigError
from axqua.ecohydraulics.habitat import grade
from axqua.survey.field import FlowField
from axqua.survey.sediment import node_areas

#: Share of the wetted area that falls dry [%] at which the next grade begins.
DRY_LIMITS = (10.0, 30.0, 40.0, 50.0)
#: Falling rate [cm/min] at which the next grade begins, by day. Larvae: brown trout and grayling.
RATE_LIMITS = {"larval": (0.2, 0.3, 0.4, 0.5), "juvenile grayling": (1.0, 1.2, 2.0, 3.0), "juvenile brown trout": (1.5, 3.0, 4.5, 6.0)}
#: Only shallow water counts for the falling rate: in deeper water the fish have time to leave (0.2 m in the Swiss guideline, and less for larvae).
RATE_DEPTH = 0.20
#: The rate of the reach is this quantile of the rates at the nodes, because steps of the terrain give single rates that do not occur in nature.
RATE_QUANTILE = 0.80
#: The depth from which the falling rate counts has to be at least this multiple of the depth that counts as dry, or there is no fall between the two to measure.
SMALLEST_FALL = 2.0
#: Share of its largest depth above the dry one at which the fall of a shallow node begins. At the highest level the depth wavers a little, so the first or the last largest value says nothing.
FALL_BEGINS = 0.95
#: The water level is extended to a place from this many nodes, the nearest ones with water, by their inverse squared distance (the default of the published method).
WATER_NODES = 12
#: A pool smaller than this [m2] is not reported: single nodes at the edge of the water come and go with the mesh.
SMALLEST_POOL = 1.0


@dataclass(frozen=True)
class Pool:
    """A place from which the fish does not reach the main channel: a body of water without a connection to it, or one behind water that is too *fast* for the fish."""

    discharge: float
    area: float
    depth: float
    x: float
    y: float
    nodes: np.ndarray = field(repr=False)
    fast: bool = False


@dataclass
class Traps:
    """The pools at every discharge, from the highest to the lowest."""

    discharge: np.ndarray
    wetted: np.ndarray
    cut_off: np.ndarray
    pools: list[Pool]
    #: Per node: the highest discharge at which it is cut off; NaN where it never is.
    first: np.ndarray = field(repr=False)
    main: np.ndarray = field(repr=False)
    #: The part of *cut_off* [m2] that is deep enough all the way to the main channel, and lies behind water that is too fast.
    behind: np.ndarray = field(repr=False)

    @property
    def worst(self) -> float:
        """The discharge with the largest area that is cut off; NaN where there is none."""
        return float(self.discharge[int(np.argmax(self.cut_off))]) if self.cut_off.max() > 0 else float("nan")


def bodies(flow: FlowField, deep: np.ndarray) -> np.ndarray:
    """The number of the connected body of water of every node, -1 where *deep* is False."""
    from scipy.sparse.csgraph import connected_components

    out = np.full(len(flow.x), -1, dtype=int)
    inside = np.flatnonzero(deep)
    if len(inside):
        out[inside] = connected_components(flow.neighbors()[inside][:, inside], directed=False)[1]
    return out


def main_channel(flow: FlowField, min_depth: float) -> np.ndarray:
    """The largest connected body of water deeper than *min_depth*."""
    body = bodies(flow, flow.depth > min_depth)
    if body.max() < 0:
        raise ConfigError(f"no water is deeper than {min_depth:g} m at the lowest discharge", subject="ecohydraulics.min_depth", remedy="Enter a smaller depth, or add a higher discharge.")
    area = np.bincount(body[body >= 0], weights=node_areas(flow)[body >= 0])
    return body == int(np.argmax(area))


def with_hollows(flows: dict[float, FlowField], min_depth: float) -> dict[float, FlowField]:
    """The *flows* with the water that stays in the hollows when the discharge falls from the highest one.

    A steady run that starts from a lower discharge has no water in a hollow that only a higher one fills. Where the highest discharge had water, a place is therefore as deep as the water level beside it, extended from the nearest nodes (:data:`WATER_NODES`), or as in the run where that is deeper. The level is that of the river and of the pools of the run. A film that is nowhere *min_depth* [m] deep has no level of its own, unlike in the paper, or it would keep the hollow empty in which it lies.
    """
    from scipy.spatial import cKDTree

    before = flows[max(flows)].wet
    out = {}
    for q, flow in flows.items():
        body = bodies(flow, flow.wet)
        water = np.isin(body, np.unique(body[flow.depth > min_depth])) & (body >= 0)
        hollow = np.flatnonzero(before & ~water)
        depth = flow.depth.copy()
        if len(hollow) and water.any():
            points, level = np.column_stack([flow.x[water], flow.y[water]]), (flow.bed + flow.depth)[water]
            away, near = cKDTree(points).query(np.column_stack([flow.x[hollow], flow.y[hollow]]), k=np.arange(1, min(WATER_NODES, len(level)) + 1))
            weight = 1.0 / np.maximum(away, 1e-6) ** 2
            depth[hollow] = np.maximum(depth[hollow], (level[near] * weight).sum(axis=1) / weight.sum(axis=1) - flow.bed[hollow])
        still = depth <= flow.depth                     # what was added stands still
        out[q] = replace(flow, depth=depth, u=flow.u * still, v=flow.v * still, _cache={"adjacency": flow.neighbors()})
    return out


def _sectors(flow: FlowField) -> tuple[np.ndarray, ...]:
    """Every edge of the mesh once per direction: its nodes from *a* to *b*, its direction [rad], and half the angles to the edges of *a* on both sides of it. Water that flows into this sector takes a fish from *a* to *b*, as the eight octants around a raster cell do in the paper."""
    from axqua.ecohydraulics.routes import _edges

    a, b = _edges(flow)
    angle = np.arctan2(flow.y[b] - flow.y[a], flow.x[b] - flow.x[a])
    order = np.lexsort((angle, a))
    a, b, angle = a[order], b[order], angle[order]
    begin = np.flatnonzero(np.concatenate([[True], a[1:] != a[:-1]]))
    end = np.append(begin[1:], len(a)) - 1
    after = np.diff(angle, append=0.0)
    after[end] = angle[begin] + 2.0 * np.pi - angle[end]
    before = np.roll(after, 1)
    before[begin] = after[end]
    return a, b, angle, 0.5 * before, 0.5 * after


def _passable(flow: FlowField, sectors: tuple[np.ndarray, ...], speed: float) -> np.ndarray:
    """Whether a fish that swims at most at *speed* [m/s] can take each edge of the *sectors*. In water that is not faster it can go anywhere. Faster water takes it along, and by swimming it can only turn away from the direction of the flow by asin(speed / velocity)."""
    a, _, angle, before, after = sectors
    current = flow.speed[a]
    cone = np.arcsin(np.minimum(speed / np.maximum(current, 1e-12), 1.0))
    aside = (np.arctan2(flow.v[a], flow.u[a]) - angle + np.pi) % (2.0 * np.pi) - np.pi
    meets = np.zeros(len(a), dtype=bool)
    for turn in (-2.0 * np.pi, 0.0, 2.0 * np.pi):
        meets |= (aside + turn - cone <= after) & (aside + turn + cone >= -before)
    return (current <= speed) | meets


def _reaching(flow: FlowField, deep: np.ndarray, safe: np.ndarray, sectors: tuple[np.ndarray, ...], speed: float) -> np.ndarray:
    """The nodes from which the fish reaches one of the *safe* nodes through *deep* water."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import breadth_first_order

    a, b = sectors[:2]
    usable = deep[a] & deep[b] & _passable(flow, sectors, speed)
    n, goals = len(deep), np.flatnonzero(safe & deep)
    # from the goals back along the edges, all goals at once from an additional node
    rows, columns = np.concatenate([b[usable], np.full(len(goals), n)]), np.concatenate([a[usable], goals])
    graph = coo_matrix((np.ones(len(rows), dtype=np.int8), (rows, columns)), shape=(n + 1, n + 1)).tocsr()
    out = np.zeros(n + 1, dtype=bool)
    out[breadth_first_order(graph, n, directed=True, return_predecessors=False)] = True
    return out[:n]


def _outflow(flow: FlowField) -> np.ndarray:
    """The nodes at the outflows of the model: a fish that drifts out there with the river is not trapped."""
    out = np.zeros(len(flow.x), dtype=bool)
    for section in flow.open_sections():
        if section["discharge"] < 0:
            out[section["nodes"]] = True
    return out


def traps(flows: dict[float, FlowField], min_depth: float, inside: np.ndarray | None = None, speed: float | None = None) -> Traps:
    """The places from which the fish does not reach the main channel at each discharge (``discharge -> flow``), with the water that stays in hollows (:func:`with_hollows`).

    *min_depth* [m] is the depth the fish needs to swim: it decides more than anything else. *speed* [m/s] is the highest speed at which it swims. With it, a place also counts where the water is deep enough all the way, but so fast that it takes the fish elsewhere (:func:`_passable`; section 4.3 of the paper). *inside* limits the answer to a part of the nodes. Whether a place is cut off is still seen in the whole model.
    """
    order = sorted(flows, reverse=True)
    if len(order) < 2:
        raise ConfigError("the search for pools needs at least two discharges", subject="ecohydraulics.discharges")
    main = main_channel(flows[order[-1]], min_depth)
    flows = with_hollows(flows, min_depth)
    area, sectors = node_areas(flows[order[0]]), _sectors(flows[order[0]]) if speed else None
    wetted, cut, behind, pools = [], [], [], []
    first = np.full(len(area), np.nan)
    for q in order:
        flow = flows[q]
        deep = flow.depth > min_depth
        body = bodies(flow, deep)
        connected = deep & np.isin(body, np.unique(body[main & deep]))
        caught = deep & ~connected
        if sectors is not None:
            caught |= connected & ~_reaching(flow, deep, main | (_outflow(flow) & connected), sectors, float(speed))
        part = bodies(flow, caught)
        found = np.flatnonzero(caught if inside is None else caught & inside)
        found = found[np.argsort(part[found], kind="stable")]
        total = fast = 0.0
        for nodes in np.split(found, np.flatnonzero(np.diff(part[found])) + 1):
            size = float(area[nodes].sum())
            if not len(nodes) or size < SMALLEST_POOL:
                continue
            weight = area[nodes] / size
            pools.append(Pool(q, size, float(flow.depth[nodes].max()), float((flow.x[nodes] * weight).sum()), float((flow.y[nodes] * weight).sum()), nodes, bool(connected[nodes[0]])))
            total += size
            fast += size * bool(connected[nodes[0]])
            first[nodes] = np.where(np.isnan(first[nodes]), q, first[nodes])
        wetted.append(float(area[deep if inside is None else deep & inside].sum()))
        cut.append(total)
        behind.append(fast)
    return Traps(np.array(order, dtype=float), np.array(wetted), np.array(cut), pools, first, main, np.array(behind))


@dataclass
class FallingWater:
    """What happens on the bars between the highest and the lowest level of an event."""

    #: Wetted area at the highest level, and the part of it that falls dry [m2, %].
    wetted: float
    dry: float
    dry_share: float
    #: Falling rate of the reach [cm/min].
    rate: float
    #: Mean and largest way [m] from the edge of the high water to the water that remains.
    way: float
    longest_way: float
    dry_grade: str
    #: Lifestage -> grade of the falling rate.
    rate_grades: dict[str, str]
    rates: np.ndarray = field(repr=False)
    ways: np.ndarray = field(repr=False)


def _way_to_water(flow: FlowField, high: np.ndarray, low: np.ndarray) -> np.ndarray:
    """The way [m] along the mesh from every node that was under water to the water that remains; NaN where no way leads there."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra

    edges = flow.neighbors().tocoo()
    keep = high[edges.row] & high[edges.col]
    a, b = edges.row[keep], edges.col[keep]
    n = len(flow.x)
    # coo adds up what stands twice, and an inner edge belongs to two triangles: take every edge once
    key = np.unique(a.astype(np.int64) * n + b)
    a, b = key // n, key % n
    graph = coo_matrix((np.hypot(flow.x[a] - flow.x[b], flow.y[a] - flow.y[b]), (a, b)), shape=(n, n)).tocsr()
    way = dijkstra(graph, directed=False, indices=np.flatnonzero(low), min_only=True)
    return np.where(high & np.isfinite(way), way, np.nan)


def falling_water(times, depths, flow: FlowField, *, rate_depth: float = RATE_DEPTH, inside: np.ndarray | None = None) -> FallingWater:
    """Evaluate the fall of the water from the depths at the nodes (one row per time [s]) of an unsteady run. *depths* is an array, or a function that returns the row of a number, so that a long result need not be in memory at once.

    The fall begins with the frame of the largest wetted area and ends with the frame of the smallest one after it. *flow* gives the mesh and the depth that counts as dry. The rate of a node is its mean one from the depth *rate_depth* until it falls dry (:func:`_rate`). *inside* limits the areas and the bars to a part of the nodes; the water that remains may lie outside of it.
    """
    times = np.asarray(times, dtype=float)
    row = depths if callable(depths) else np.asarray(depths, dtype=float).__getitem__
    area, dry_depth = node_areas(flow), flow.wet_depth
    if rate_depth < SMALLEST_FALL * dry_depth:
        raise ConfigError(f"the falling rate cannot be read between {100 * rate_depth:g} cm of water and the {100 * dry_depth:g} cm that count as dry", subject="ecohydraulics.rate_depth", remedy=f"Enter at least {SMALLEST_FALL * dry_depth:g} m, or a smaller depth that counts as dry (hydrodynamics.wet_depth).")
    wetted = np.array([area[row(i) > dry_depth].sum() for i in range(len(times))])
    top = int(np.argmax(wetted))
    bottom = top + int(np.argmin(wetted[top:]))
    if bottom <= top:
        raise ConfigError("the water does not fall in this result: its largest wetted area is at the end", subject="boundaries.inflow", remedy="Simulate the event until the discharge is low again.")
    high, low = row(top) > dry_depth, row(bottom) > dry_depth
    if inside is not None:
        area = np.where(inside, area, 0.0)
        if not (high & inside).any():
            raise ConfigError("the area of the evaluation has no water in this result", subject="ecohydraulics.area")
    zone = high & ~low if inside is None else high & ~low & inside
    rates = np.full(len(area), np.nan)
    dry_nodes = np.flatnonzero(zone)
    fall = np.array([row(i)[dry_nodes] for i in range(top, bottom + 1)], dtype=float)
    for number, node in enumerate(dry_nodes):
        rates[node] = _rate(times[top:bottom + 1], fall[:, number], dry_depth, rate_depth)
    known = np.isfinite(rates)
    rate = _weighted_quantile(rates[known], area[known], RATE_QUANTILE) if known.any() else 0.0
    ways = np.full(len(area), np.nan)
    way = longest = 0.0
    if zone.any() and low.any():
        ways = np.where(zone, _way_to_water(flow, high, low), np.nan)
        known = np.isfinite(ways)
        if known.any():
            # the edge of the high water, also where that is a wall: the nodes from which no neighbor lies farther from the water
            pairs = flow.neighbors().tocoo()
            both = known[pairs.row] & known[pairs.col]
            farthest = np.zeros(len(area))
            np.maximum.at(farthest, pairs.row[both], ways[pairs.col[both]])
            edge = known & (ways >= farthest - 1e-6)
            way, longest = float(ways[edge].mean()), float(ways[known].max())
    share = 100.0 * area[zone].sum() / area[high].sum()
    return FallingWater(float(area[high].sum()), float(area[zone].sum()), float(share), float(rate), way, longest, grade(share, DRY_LIMITS), {name: grade(rate, limits) for name, limits in RATE_LIMITS.items()}, rates, ways)


def _rate(times: np.ndarray, depth: np.ndarray, dry: float, limit: float) -> float:
    """The mean falling rate [cm/min] of a node from the depth *limit* until it is dry. A node that was never that deep is judged from when :data:`FALL_BEGINS` of its largest depth are left: the water may stand at its highest level for hours before it falls."""
    above = np.flatnonzero(depth > dry)
    last = int(above[-1])
    if last + 1 >= len(depth):
        return float("nan")

    def crossing(i: int, level: float) -> float:
        """The time at which the depth falls through *level* between the frames i and i + 1."""
        return times[i] + (times[i + 1] - times[i]) * (depth[i] - level) / (depth[i] - depth[i + 1])

    end = crossing(last, dry)
    top = min(limit, dry + FALL_BEGINS * (float(depth[:last + 1].max()) - dry))
    start = crossing(int(np.flatnonzero(depth[:last + 1] >= top)[-1]), top)
    return 100.0 * (top - dry) / ((end - start) / 60.0) if end > start else float("nan")


def _weighted_quantile(values: np.ndarray, weights: np.ndarray, share: float) -> float:
    order = np.argsort(values)
    total = np.cumsum(weights[order])
    return float(values[order][int(np.searchsorted(total, share * total[-1]))])


def event(base: float, peak: float, *, rise: float, hold: float, fall: float, before: float = 0.0, after: float = 3600.0) -> tuple[np.ndarray, np.ndarray]:
    """Time [s] and discharge [m3/s] of one hydropeaking event: from *base* to *peak* within *rise* seconds, *hold* seconds at the peak, and back within *fall* seconds."""
    if not 0.0 < base < peak:
        raise ConfigError("the peak of the event has to be above its base discharge, and both above zero", subject="ecohydraulics", remedy="Enter the discharges in m3/s.")
    if min(rise, fall) <= 0.0 or min(hold, before, after) < 0.0:
        raise ConfigError("the durations of the event have to be positive", subject="ecohydraulics")
    steps = [0.0, before, before + rise, before + rise + hold, before + rise + hold + fall, before + rise + hold + fall + after]
    flow = [base, base, peak, peak, base, base]
    kept = [i for i in range(len(steps)) if i == 0 or steps[i] > steps[i - 1]]
    return np.array([steps[i] for i in kept]), np.array([flow[i] for i in kept])


__all__ = ["DRY_LIMITS", "FallingWater", "Pool", "RATE_LIMITS", "Traps", "bodies", "event", "falling_water", "main_channel", "traps"]
