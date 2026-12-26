"""Whether fish find a way through the water, for example up to a weir, over a ramp or through a fishway.

A fish swims from mesh node to mesh node where the water is deep enough. Against the flow it spends strength: the time a stretch takes over the time it could hold that speed (:meth:`axqua.ecohydraulics.fish.Swimmer.effort`). In slow water it recovers. A route is passable when no stretch between two resting places takes more strength than the fish has. The search for the route with the least effort is that of River Architect 2.10.0 (``raster.least_cost_distance`` and ``stranding.py``, BSD-3-Clause; Larrieu et al. 2021, doi 10.1002/eco.2268), which moves fish over a directed graph with a highest speed; the effort with resting places, after the swimming tests of Katopodis and Gervais (2016), is aXqua's.

The velocities of the model are averages over the depth. Near a rough bed the water is slower, and fish use that: :func:`near_bed` gives the flow at the height of the fish from the logarithmic velocity profile. With the mean velocity the result is on the safe side.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from axqua.ecohydraulics.fish import LONG_PASSAGE, REGIONS, SHORT_PASSAGE, Swimmer, allowed_velocity
from axqua.survey.field import FlowField

#: Below this velocity [m/s] fish lose the direction of the flow (Austrian guideline, section 4.2.4.4).
ORIENTATION = 0.3
#: The effort is searched up to this multiple of the strength of the fish: what lies beyond is impassable whatever fish one takes.
HARDEST = 1000.0
#: Effort per meter of way beside that of swimming: without it, a detour with the flow or through still water would be free, and the route would wander.
DETOUR = 1e-4


@dataclass(frozen=True)
class Stretch:
    """A part of the route between two resting places. *effort* is the share of its strength the fish spends on it (above 1: too much)."""

    start: float
    length: float
    velocity: float
    depth: float
    effort: float
    x: float
    y: float


@dataclass
class Route:
    """The best route found, or why there is none."""

    passable: bool
    #: Share of its strength that the hardest stretch takes; infinite without any route.
    effort: float
    nodes: np.ndarray = field(repr=False)
    length: float = 0.0
    stretches: list[Stretch] = field(default_factory=list)
    #: The largest depth [m] and the smallest velocity [m/s] with which start and target are connected at all: with a deeper or slower requirement there is no way.
    limiting_depth: float = 0.0
    limiting_velocity: float = float("nan")
    #: The nodes the fish reaches with its own strength.
    reached: np.ndarray | None = field(default=None, repr=False)
    reason: str = ""

    @property
    def hardest(self) -> Stretch | None:
        return max(self.stretches, key=lambda s: s.effort) if self.stretches else None


def near_bed(flow: FlowField, ks: np.ndarray, height: float) -> FlowField:
    """The flow at *height* [m] above the bed instead of the average over the depth: ``u(z) / U = ln(30 z / ks) / ln(11 h / ks)`` over a rough bed with the roughness *ks* [m] per node. It is never faster than the average, and never slower than a third of it, the reduction that the Austrian guideline (section 4.2.4.3) gives for the layer over a rough bed."""
    ks = np.maximum(np.asarray(ks, dtype=float), 1e-4)
    top = np.log(np.maximum(30.0 * height / ks, 1.0))
    share = np.clip(top / np.log(np.maximum(11.0 * flow.depth / ks, np.e)), 1.0 / 3.0, 1.0)
    return replace(flow, u=flow.u * share, v=flow.v * share, _cache=dict(flow._cache))


@dataclass
class _Graph:
    """The directed edges between passable nodes with the effort of each."""

    start: np.ndarray
    end: np.ndarray
    effort: np.ndarray
    n: int

    def matrix(self):
        from scipy.sparse import coo_matrix

        usable = np.isfinite(self.effort)
        # scipy takes an explicit zero for a missing edge in some of its routines; drifting costs next to nothing instead
        return coo_matrix((np.maximum(self.effort[usable], 1e-12), (self.start[usable], self.end[usable])), shape=(self.n, self.n)).tocsr()


def _edges(flow: FlowField) -> tuple[np.ndarray, np.ndarray]:
    """Every edge of the mesh once per direction."""
    edges = flow.neighbors().tocoo()
    key = np.unique(edges.row.astype(np.int64) * len(flow.x) + edges.col)
    return key // len(flow.x), key % len(flow.x)


def _graph(flow: FlowField, swimmer: Swimmer, passable: np.ndarray) -> _Graph:
    a, b = _edges(flow)
    keep = passable[a] & passable[b]
    a, b = a[keep], b[keep]
    dx, dy = flow.x[b] - flow.x[a], flow.y[b] - flow.y[a]
    length = np.hypot(dx, dy)
    ok = length > 0
    a, b, dx, dy, length = a[ok], b[ok], dx[ok] / length[ok], dy[ok] / length[ok], length[ok]
    u, v = 0.5 * (flow.u[a] + flow.u[b]), 0.5 * (flow.v[a] + flow.v[b])
    along, across = u * dx + v * dy, np.abs(-u * dy + v * dx)
    return _Graph(a, b, swimmer.effort(length, -along, across) + DETOUR * length, len(flow.x))


@dataclass
class _Search:
    """What the fish reaches when no stretch may take more than a limit: one pass per hop between resting places."""

    passes: list[np.ndarray]
    first: np.ndarray       # node -> the pass that reached it (-1: not reached)

    @property
    def reached(self) -> np.ndarray:
        return self.first >= 0


def _search(matrix, starts: np.ndarray, resting: np.ndarray, limit: float) -> _Search:
    """Swim from *starts* as far as possible with at most *limit* between two resting places; at every resting place reached the effort begins again at zero."""
    from scipy.sparse.csgraph import dijkstra

    first = np.full(matrix.shape[0], -1, dtype=np.int32)
    first[starts] = 0
    sources, passes = np.asarray(starts), []
    while len(sources):
        effort, before, _ = dijkstra(matrix, directed=True, indices=sources, min_only=True, limit=limit, return_predecessors=True)
        new = np.isfinite(effort) & (first < 0)
        first[new] = len(passes)
        passes.append(before.astype(np.int32))
        sources = np.flatnonzero(new & resting)
    return _Search(passes, first)


def _trace(search: _Search, target: int) -> np.ndarray:
    """The nodes from the start to *target*. Every pass leads back to one of its sources, which an earlier pass reached."""
    way, node, turn = [target], target, search.first[target]
    while True:
        previous = int(search.passes[turn][node])
        if previous >= 0:
            way.append(previous)
            node = previous
        elif turn == 0:
            return np.array(way[::-1])
        else:
            turn = search.first[node]


def _connected(flow: FlowField, usable: np.ndarray, starts: np.ndarray, targets: np.ndarray) -> bool:
    from axqua.ecohydraulics.stranding import bodies

    body = bodies(flow, usable)
    return bool(np.intersect1d(body[starts][body[starts] >= 0], body[targets][body[targets] >= 0]).size)


def _limiting(flow: FlowField, values: np.ndarray, allowed: np.ndarray, starts, targets, *, largest: bool) -> float:
    """The largest (or smallest) threshold on *values* with which start and target are still connected through the *allowed* nodes; NaN where they never are."""
    levels = np.unique(values[allowed])
    if not largest:
        levels = levels[::-1]
    if not len(levels) or not _connected(flow, allowed, starts, targets):
        return float("nan")
    low, high = 0, len(levels) - 1                      # connected at low
    while low < high:
        middle = (low + high + 1) // 2
        usable = allowed & ((values >= levels[middle]) if largest else (values <= levels[middle]))
        low, high = (middle, high) if _connected(flow, usable, starts, targets) else (low, middle - 1)
    return float(levels[low])


def _stretches(flow: FlowField, nodes: np.ndarray, resting: np.ndarray, swimmer: Swimmer) -> tuple[float, list[Stretch]]:
    """The length of the route, and its stretches between resting places."""
    a, b = nodes[:-1], nodes[1:]
    dx, dy = flow.x[b] - flow.x[a], flow.y[b] - flow.y[a]
    length = np.hypot(dx, dy)
    u, v = 0.5 * (flow.u[a] + flow.u[b]), 0.5 * (flow.v[a] + flow.v[b])
    along, across = (u * dx + v * dy) / length, np.abs(-u * dy + v * dx) / length
    effort = swimmer.effort(length, -along, across)
    station = np.concatenate([[0.0], np.cumsum(length)])
    out, begin = [], None
    for i in range(len(length) + 1):
        moving = i < len(length) and not (resting[a[i]] and resting[b[i]])
        if moving and begin is None:
            begin = i
        ends = begin is not None and (not moving or (i > begin and resting[a[i]]))
        if ends:
            part = slice(begin, i)
            on = nodes[begin:i + 1]
            fastest = on[int(np.argmax(flow.speed[on]))]
            size = float(length[part].sum())
            out.append(Stretch(float(station[begin]), size, float(flow.speed[on].max()), float(flow.depth[on].min()), float(effort[part].sum()), float(flow.x[fastest]), float(flow.y[fastest])))
            begin = i if moving else None
    return float(station[-1]), out


def find_route(flow: FlowField, starts, targets, swimmer: Swimmer, min_depth: float) -> Route:
    """The route from the nodes *starts* to the nodes *targets* whose hardest stretch takes the least strength, for a fish that needs *min_depth* [m]."""
    starts, targets = np.unique(np.asarray(starts, dtype=int)), np.unique(np.asarray(targets, dtype=int))
    deep = flow.depth >= min_depth
    empty = np.zeros(0, dtype=int)
    depth = _limiting(flow, flow.depth, flow.wet, starts, targets, largest=True)
    speed = _limiting(flow, flow.speed, deep, starts, targets, largest=False)
    none = Route(False, float("inf"), empty, limiting_depth=0.0 if np.isnan(depth) else depth, limiting_velocity=speed)
    if np.isnan(depth):
        none.reason = "no water connects the start and the target"
        return none
    if not deep[starts].any() or not deep[targets].any():
        none.reason = f"the water at the {'start' if not deep[starts].any() else 'target'} is nowhere {min_depth:.2f} m deep"
        return none
    if np.isnan(speed):
        none.reason = f"the deepest way has only {depth:.2f} m of water, and the fish needs {min_depth:.2f} m"
        return none
    starts, targets = starts[deep[starts]], targets[deep[targets]]
    resting = deep & (flow.speed <= swimmer.resting)
    matrix = _graph(flow, swimmer, deep).matrix()

    def arrives(limit: float) -> _Search | None:
        search = _search(matrix, starts, resting, limit)
        return search if search.reached[targets].any() else None

    own = _search(matrix, starts, resting, 1.0)
    passable = bool(own.reached[targets].any())
    best = own if passable else arrives(HARDEST)
    if best is None:
        none.reached = own.reached
        none.reason = f"somewhere on every way the fish makes no headway, even at the {swimmer.fastest:.2f} m/s that it holds for 3 seconds"
        return none
    low, high = (0.0, 1.0) if passable else (1.0, HARDEST)
    while high - low > 0.01 * high and high > 1e-3:     # the least strength with which the fish arrives
        middle = 0.5 * (low + high) if low == 0.0 else float(np.sqrt(low * high))
        search = arrives(middle)
        if search is None:
            low = middle
        else:
            best, high = search, middle
    target = int(targets[best.reached[targets]][int(np.argmin(best.first[targets[best.reached[targets]]]))])
    nodes = _trace(best, target)
    length, stretches = _stretches(flow, nodes, resting, swimmer)
    effort = max((s.effort for s in stretches), default=0.0)
    if not passable and effort <= 1.0:                  # only the small cost of the way itself (DETOUR) was too much
        passable, own = True, best
    return Route(passable, effort, nodes, length, stretches, depth, speed, own.reached,
                 "" if passable else f"the hardest stretch takes {effort:.{1 if effort >= 2 else 2}f} times the strength of the fish")


def _fast_part(flow: FlowField, a: np.ndarray, b: np.ndarray, slow: float) -> np.ndarray:
    """The length [m] of the part of each edge from *a* to *b* on which the water is faster than *slow*, with a velocity that changes linearly between two nodes."""
    high, low = np.maximum(flow.speed[a], flow.speed[b]), np.minimum(flow.speed[a], flow.speed[b])
    share = np.where(high <= slow, 0.0, np.where(low >= slow, 1.0, (high - slow) / np.maximum(high - low, 1e-9)))
    return share * np.hypot(flow.x[a] - flow.x[b], flow.y[a] - flow.y[b])


def within_limits(flow: FlowField, starts, targets, region: str) -> tuple[bool, str]:
    """Whether some way keeps the depth and the velocities of the fish *region* (:data:`axqua.ecohydraulics.fish.REGIONS`), and where none does, why. The strength of a certain fish plays no part.

    Water that is not faster than the limit of a long passage may be crossed at any length. Every part of a way that is faster may be as fast as its length allows (:func:`_keeps`). Where no way keeps the limits, the reason is that of the way that avoids fast water as far as possible.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra

    depth, velocities = REGIONS[region]
    slow = velocities[-1]
    deep = flow.depth >= depth
    starts, targets = np.unique(np.asarray(starts, dtype=int)), np.unique(np.asarray(targets, dtype=int))
    if not _connected(flow, deep, starts, targets):
        deepest = _limiting(flow, flow.depth, flow.wet, starts, targets, largest=True)
        return False, f"the deepest way has {0.0 if np.isnan(deepest) else deepest:.2f} m of water, and {depth:.2f} m are needed"
    a, b = _edges(flow)
    keep = deep[a] & deep[b]
    a, b = a[keep], b[keep]
    if _keeps(flow, a, b, starts[deep[starts]], targets, velocities):
        return True, ""
    speed = np.maximum(flow.speed[a], flow.speed[b])
    cost = np.hypot(flow.x[a] - flow.x[b], flow.y[a] - flow.y[b]) * (1e-3 + np.maximum((speed / slow) ** 4 - 1.0, 0.0))
    away, before, _ = dijkstra(coo_matrix((cost, (a, b)), shape=(len(flow.x),) * 2).tocsr(), directed=True, indices=starts[deep[starts]], min_only=True, return_predecessors=True)
    way = [int(targets[np.argmin(np.where(deep[targets], away[targets], np.inf))])]
    while before[way[-1]] >= 0:
        way.append(int(before[way[-1]]))
    on = np.array(way)
    part = _fast_part(flow, on[:-1], on[1:], slow)
    fast = np.flatnonzero(np.diff(np.concatenate([[False], flow.speed[on] > slow, [False]]).astype(int)))
    for begin, end in zip(fast[::2], fast[1::2]):
        length, highest = float(part[max(begin - 1, 0):end].sum()), float(flow.speed[on][begin:end].max())
        if highest > allowed_velocity(region, length):
            return False, f"{highest:.2f} m/s over {length:.3g} m, where {allowed_velocity(region, length):.2f} m/s are allowed"
    return True, ""


def _keeps(flow: FlowField, a: np.ndarray, b: np.ndarray, starts: np.ndarray, targets: np.ndarray, velocities) -> bool:
    """Whether a way along the edges *a* to *b* reaches a target with no part that is faster than its length allows. From the slow water reached so far, every fast part is tried with each limit: as fast as a short passage and shorter than that, or as fast as a medium one and no longer than that."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import dijkstra

    n, speed = len(flow.x), flow.speed
    slow = speed <= velocities[-1]
    # scipy takes an explicit zero for a missing edge
    length = np.maximum(_fast_part(flow, a, b, velocities[-1]), 1e-9)
    tries = []
    for highest, longest in ((velocities[0], SHORT_PASSAGE - 1e-6), (velocities[1], LONG_PASSAGE + 1e-6)):
        usable = (speed[a] <= highest) & (speed[b] <= highest)
        tries.append((speed <= highest, coo_matrix((length[usable], (a[usable], b[usable])), shape=(n, n)).tocsr(), longest))
    reached = np.zeros(n, dtype=bool)
    sources = starts
    while len(sources):
        new = np.zeros(n, dtype=bool)
        for allowed, matrix, longest in tries:
            begin = sources[allowed[sources]]
            if len(begin):
                new |= np.isfinite(dijkstra(matrix, directed=True, indices=begin, min_only=True, limit=longest))
        new &= ~reached
        reached |= new
        if reached[targets].any():
            return True
        sources = np.flatnonzero(new & slow)            # only slow water ends a fast part
    return False


__all__ = ["HARDEST", "ORIENTATION", "Route", "Stretch", "find_route", "near_bed", "within_limits"]
