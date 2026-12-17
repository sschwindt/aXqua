"""Walking through a river: how long it takes from one point to another, and along which line.

Wading is not symmetric. With the current a surveyor is pushed along; against it every step costs more the deeper the water is, and above the wading limit there is no way at all. On a dry bank one walks at ease. The plan therefore does not connect its points by straight lines. It lays a raster over the reach, gives every step between two neighboring cells the time it takes in that direction, and finds the fastest walk with Dijkstra's algorithm on the directed graph of those steps:

* a step on land at the land speed, where land can be walked on: within the bank strip along the wetted edge (1 m by default) and inside the walkable areas the user draws;
* a step in water with the current, or across it, at the speed with the current;
* a step against the current at the speed of its depth class, weighted by how directly it goes upstream (the cosine of the angle between the step and the flow);
* no step into water that cannot be waded (too deep, or too fast for its depth).

The fastest walk between two points upstream of each other therefore leaves the water, follows the bank and enters again, and the order of the points (an asymmetric traveling-salesman tour from the access point and back, improved by moving and reversing parts of it) runs with the current wherever it can.

**Dry ground is not walked on, with two exceptions.** Terrain beside a river is often next to impassable (riparian forest, riprap, steep banks, private land), and the model knows nothing about it. A surveyor therefore walks on land only within the bank strip, ``ground.bank_strip`` meters from the wetted edge of the result the plan rests on, and inside the polygons of the layer ``walkable_areas`` of ``survey-plan.gpkg`` (paths, gravel bars, meadows). On the raster the strip is the ring of cells around the water, so it is never narrower than one cell. This holds for dry ground inside the model, a gravel bar for instance, as much as for ground outside it.

A site on land that is not connected to the water this way, typically an access point set on a road, is joined to the nearest ground that is by a straight line walked at the land speed (:attr:`WalkGrid.links`); the plan warns of a long one, because nothing says that the line can be walked.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from axqua.survey.field import FlowField, SurveyError
from axqua.survey.schedule import fmt_clock
from axqua.survey.settings import GroundSettings

#: Slower than this the water has no direction that matters for walking [m/s].
STILL = 0.05
#: The raster takes in walkable areas this far around the wetted reach and the sites [m].
AREA_REACH = 150.0
#: A straight line from a site to ground that can be walked on is worth a warning from this length on [m].
LONG_LINK = 10.0
#: Water beyond a channel that cannot be crossed is worth a warning from this share of the water that can be waded.
UNREACHED_SHARE = 0.05
KMH = 1.0 / 3.6


@dataclass
class Crossing:
    """A way between two points that the walking raster does not know: a bridge the user drew, or the change from one access point to another by road (``transfer``)."""

    start: tuple[float, float]
    end: tuple[float, float]
    seconds: float
    name: str = ""
    transfer: bool = False

    @property
    def length(self) -> float:
        return float(np.hypot(self.end[0] - self.start[0], self.end[1] - self.start[1]))


@dataclass
class WalkGrid:
    x0: float
    y0: float
    cell: float
    nx: int
    ny: int
    depth: np.ndarray           # (ny, nx)
    u: np.ndarray
    v: np.ndarray
    water: np.ndarray           # wet cells of the model
    passable: np.ndarray
    graph: object               # csr matrix of step times [s] between the cells that can be walked on: row and column n stand for the cell nodes[n]
    nodes: np.ndarray           # the cells of the graph
    node_of: np.ndarray         # the row of a cell in the graph, -1 for a cell that cannot be walked on
    strip: float = 0.0          # the width of the bank strip that was asked for [m]
    strip_walked: float = 0.0   # the width the raster walks on: whole cells, at least one ring of them [m]
    links: list = field(default_factory=list)    # (x, y, length [m]) of the sites joined to the walkable ground by a straight line
    crossings: dict = field(default_factory=dict)       # (row, row) of the graph -> the Crossing between the two cells

    def cell_of(self, x: float, y: float) -> int:
        ix = int(np.clip((x - self.x0) // self.cell, 0, self.nx - 1))
        iy = int(np.clip((y - self.y0) // self.cell, 0, self.ny - 1))
        return iy * self.nx + ix

    def center(self, index) -> tuple[np.ndarray, np.ndarray]:
        index = np.asarray(index)
        return self.x0 + (index % self.nx + 0.5) * self.cell, self.y0 + (index // self.nx + 0.5) * self.cell

    def node(self, index: int) -> int:
        """The row of the cell *index* in the graph. A cell that was made passable after the raster was built has none."""
        node = int(self.node_of[index])
        if node < 0:
            raise SurveyError("a point of the plan lies on ground that the walking raster does not hold")
        return node

    def nearest_passable(self, x: float, y: float) -> int:
        index = self.cell_of(x, y)
        if self.passable.flat[index]:
            return index
        cells = np.flatnonzero(self.passable.ravel())
        if not len(cells):
            raise SurveyError("no ground of the reach can be walked on or waded: all of it is water deeper or faster than the wading limits", remedy="Plan at a lower discharge, raise the wading limits, or choose an airborne or a kayak survey.")
        cx, cy = self.center(cells)
        return int(cells[np.argmin(np.hypot(cx - x, cy - y))])


def against_speed(ground: GroundSettings, depth: np.ndarray) -> np.ndarray:
    """The walking speed straight against the current at *depth* [m/s]."""
    speed = np.full(np.shape(depth), float(ground.speed_with_current))
    for deeper, value in sorted(ground.speed_against_current):
        speed = np.where(np.asarray(depth) > float(deeper), float(value), speed)
    return speed * KMH


def build_grid(flow: FlowField, ground: GroundSettings, sites_xy, *, walkable=None, crossings=(), max_cells: int = 2_500_000, min_cell: float = 1.0, margin: float = 30.0) -> WalkGrid:
    """The raster of walking times around the wetted reach and the *sites_xy* ``[(x, y), ...]``. *walkable* is the union of the polygons in which dry ground can be walked on (a shapely geometry), or None. The *crossings* join their two ends in both directions, whatever lies between them."""
    from scipy.ndimage import distance_transform_edt
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    crossings = list(crossings)
    n_sites = len(sites_xy)
    sites_xy = [*sites_xy, *(end for crossing in crossings for end in (crossing.start, crossing.end))]
    wet = flow.wet
    xs = np.concatenate([flow.x[wet] if wet.any() else flow.x, [p[0] for p in sites_xy]])
    ys = np.concatenate([flow.y[wet] if wet.any() else flow.y, [p[1] for p in sites_xy]])
    x0, x1, y0, y1 = xs.min() - margin, xs.max() + margin, ys.min() - margin, ys.max() + margin
    if walkable is not None and walkable.is_empty:
        walkable = None
    if walkable is not None:                      # room for the areas, as far as they lie around the reach: a meadow of a square kilometer must not coarsen the raster
        ax0, ay0, ax1, ay1 = walkable.bounds
        x0, y0 = max(min(x0, ax0 - margin), x0 - AREA_REACH), max(min(y0, ay0 - margin), y0 - AREA_REACH)
        x1, y1 = min(max(x1, ax1 + margin), x1 + AREA_REACH), min(max(y1, ay1 + margin), y1 + AREA_REACH)
    # Cells of 1 m where the reach allows it: the strip along the wetted edge is as wide as that. Only the cells that can be walked on enter the graph, so
    # the fine raster costs little.
    cell = max(float(min_cell), float(np.sqrt((x1 - x0) * (y1 - y0) / max_cells)))
    nx, ny = int(np.ceil((x1 - x0) / cell)), int(np.ceil((y1 - y0) / cell))
    gx, gy = np.meshgrid(x0 + (np.arange(nx) + 0.5) * cell, y0 + (np.arange(ny) + 0.5) * cell)
    # The plans of two kinds of survey lay the same raster over the reach: the fields on it are sampled once.
    key = (float(x0), float(y0), float(cell), nx, ny)
    if flow._cache.get("raster", (None,))[0] != key:
        flow._cache["raster"] = (key, tuple(a.reshape(ny, nx) for a in flow.sample(gx.ravel(), gy.ravel())))
    depth, u, v, inside = flow._cache["raster"][1]
    water = inside & (depth > flow.wet_depth)
    speed = np.hypot(u, v)
    # Dry ground can be walked on within the bank strip and inside the walkable areas, and nowhere else. The strip is measured from the cells in water and is
    # at least the ring of cells around them; a cell that holds a wet node of the model belongs to it too (a measurement point at the very edge of the water).
    node_cell = np.zeros((ny, nx), dtype=bool)
    wet_here = (flow.x >= x0) & (flow.x < x0 + nx * cell) & (flow.y >= y0) & (flow.y < y0 + ny * cell) & wet
    node_cell[((flow.y[wet_here] - y0) // cell).astype(int), ((flow.x[wet_here] - x0) // cell).astype(int)] = True
    strip = float(ground.bank_strip)
    rings = max(int(np.floor(strip / cell + 0.5)), 1)          # the rings of cells around the water that the strip covers
    reach = (rings + 0.5) * cell                               # between the centers: max(strip + 0.5 cell, 1.5 cell), counted in whole cells
    away = distance_transform_edt(~water) * cell if water.any() else np.full((ny, nx), np.inf)
    on_land = ~water & ((away <= reach) | node_cell)
    on_land &= ~_river_goes_on(flow, on_land & ~inside, gx, gy, 2.0 * reach + flow.edge_length)
    if walkable is not None:
        import shapely

        area = shapely.buffer(walkable, 0.5 * cell)          # a cell the area reaches into counts
        bx0, by0, bx1, by1 = area.bounds
        near = ~water & ~on_land & (gx >= bx0) & (gx <= bx1) & (gy >= by0) & (gy <= by1)
        if near.any():
            on_land[near] = shapely.contains_xy(area, gx[near], gy[near])
    passable = (water & ground.wadeable(depth, speed)) | on_land
    v_land, v_with = ground.speed_land * KMH, ground.speed_with_current * KMH
    v_against = against_speed(ground, depth)
    index = np.arange(nx * ny).reshape(ny, nx)
    # Each step is computed for the pairs of cells that can be walked on and no others: a raster of millions of cells holds a few percent of them.
    is_water, fu_all, fv_all, against_all = water.ravel(), u.ravel(), v.ravel(), np.broadcast_to(v_against, (ny, nx)).ravel()
    rows, cols, times = [], [], []
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        a = (slice(max(0, -dy), ny - max(0, dy)), slice(max(0, -dx), nx - max(0, dx)))
        b = (slice(max(0, dy), ny - max(0, -dy)), slice(max(0, dx), nx - max(0, -dx)))
        ok = passable[a] & passable[b]
        if abs(dx) + abs(dy) == 2:
            # no cutting the corner of water that cannot be waded
            ok &= passable[a[0], b[1]] & passable[b[0], a[1]]
        length = cell * float(np.hypot(dx, dy))
        ia, ib = index[a][ok], index[b][ok]
        wa, wb = is_water[ia], is_water[ib]
        both = wa & wb
        fu = np.where(both, 0.5 * (fu_all[ia] + fu_all[ib]), np.where(wb, fu_all[ib], fu_all[ia]))
        fv = np.where(both, 0.5 * (fv_all[ia] + fv_all[ib]), np.where(wb, fv_all[ib], fv_all[ia]))
        fs = np.hypot(fu, fv)
        cosine = np.where(fs > STILL, (dx * fu + dy * fv) / (np.hypot(dx, dy) * np.where(fs > STILL, fs, 1.0)), 1.0)
        slow = np.where(both, np.minimum(against_all[ia], against_all[ib]), np.where(wb, against_all[ib], against_all[ia]))
        wading = np.where(cosine >= 0, v_with, v_with + (slow - v_with) * (-cosine))
        pace = np.where(wa | wb, wading, v_land)
        rows.append(ia)
        cols.append(ib)
        times.append(length / pace)
    rows, cols, times = np.concatenate(rows), np.concatenate(cols), np.concatenate(times)
    # The graph holds the cells that can be walked on and the cells of the sites, which may lie on ground that cannot.
    site_cells = [int(np.clip((y - y0) // cell, 0, ny - 1)) * nx + int(np.clip((x - x0) // cell, 0, nx - 1)) for x, y in sites_xy]
    member = passable.ravel().copy()
    member[site_cells] = True
    nodes = np.flatnonzero(member)
    node_of = np.full(nx * ny, -1, dtype=np.int32)
    node_of[nodes] = np.arange(len(nodes), dtype=np.int32)
    rows, cols, count = node_of[rows], node_of[cols], len(nodes)
    # A site on land that the strip and the areas do not connect to water a surveyor can stand in is joined to the nearest ground that is, by a straight line.
    links, extra = [], ([], [], [])
    _, part = connected_components(coo_matrix((times, (rows, cols)), shape=(count, count)).tocsr(), directed=False) if count else (0, np.zeros(0, dtype=int))
    joined = np.zeros(int(part.max()) + 1 if count else 0, dtype=bool)
    joined[part[(water & passable).ravel()[nodes]]] = True
    targets = nodes[joined[part] & passable.ravel()[nodes]] if count else nodes
    if len(targets):
        tx, ty = x0 + (targets % nx + 0.5) * cell, y0 + (targets // nx + 0.5) * cell
        for number, ((x, y), here) in enumerate(zip(sites_xy, site_cells)):
            # the end of a bridge may be drawn above water that cannot be waded; a site there is left alone
            if (water.flat[here] and number < n_sites) or (passable.flat[here] and joined[part[node_of[here]]]):
                continue
            distance = np.hypot(tx - x, ty - y)
            nearest = int(np.argmin(distance))
            seconds = float(distance[nearest]) / v_land
            passable.flat[here] = True
            a, b = int(node_of[here]), int(node_of[targets[nearest]])
            extra[0].extend((a, b))
            extra[1].extend((b, a))
            extra[2].extend((seconds, seconds))
            links.append((float(x), float(y), float(distance[nearest])))
    ways = {}
    for number, crossing in enumerate(crossings):
        a, b = (int(node_of[site_cells[n_sites + 2 * number + end]]) for end in (0, 1))
        if a != b and (a, b) not in ways or a != b and crossing.seconds < ways[a, b].seconds:      # a bridge between two access points: the faster way counts
            ways[a, b] = ways[b, a] = crossing
    for (a, b), crossing in ways.items():
        extra[0].append(a)
        extra[1].append(b)
        extra[2].append(max(crossing.seconds, 1.0))          # a time of zero would be no edge
    graph = coo_matrix((np.concatenate([times, extra[2]]), (np.concatenate([rows, extra[0]]).astype(np.int64), np.concatenate([cols, extra[1]]).astype(np.int64))), shape=(count, count)).tocsr()
    return WalkGrid(x0=float(x0), y0=float(y0), cell=float(cell), nx=nx, ny=ny, depth=depth, u=u, v=v, water=water, passable=passable, graph=graph, nodes=nodes, node_of=node_of, strip=strip, strip_walked=rings * cell, links=links, crossings=ways)


def _river_goes_on(flow: FlowField, cells: np.ndarray, gx: np.ndarray, gy: np.ndarray, reach: float) -> np.ndarray:
    """The *cells* outside the model that lie beyond an inflow or an outflow in water. The model ends there and the river does not: without this the strip along the wetted edge would lead around the end of the water, and the plan would cross a river of any depth on dry ground."""
    out = np.zeros(cells.shape, dtype=bool)
    open_edges, other_edges = flow.open_water_edges()
    if not len(open_edges) or not cells.any():
        return out
    import shapely

    def lines(edges):
        return shapely.multilinestrings(shapely.linestrings(np.stack([flow.x[edges], flow.y[edges]], axis=2)))

    river = lines(open_edges)
    x0, y0, x1, y1 = river.bounds
    near = np.flatnonzero((cells & (gx >= x0 - reach) & (gx <= x1 + reach) & (gy >= y0 - reach) & (gy <= y1 + reach)).ravel())
    points = shapely.points(gx.ravel()[near], gy.ravel()[near])
    to_river = shapely.distance(points, river)
    near, points, to_river = near[to_river <= reach], points[to_river <= reach], to_river[to_river <= reach]
    # beside the model, along a wall or a dry bank, the nearest edge of the outline is none of the inflow or the outflow, and the strip stays
    to_bank = shapely.distance(points, lines(other_edges)) if len(other_edges) and len(points) else np.full(len(points), np.inf)
    out.flat[near[to_river <= to_bank + 1e-6]] = True
    return out


def link_warnings(grid: WalkGrid, *, several: bool = False) -> list[str]:
    """What to say about a site that only a straight line joins to the ground that can be walked on. With *several* access points or crossings the place is named."""
    return [f"{f'the access point or the end of a crossing at {x:.0f}, {y:.0f}' if several else 'the access point'} lies {distance:.0f} m from ground the plan can walk on (the strip of {grid.strip_walked or grid.strip:g} m along the wetted edge and the walkable areas): the plan takes the straight line between them; draw a walkable area where the way there is another"
            for x, y, distance in grid.links if distance > LONG_LINK]


def transfers(access_points, ground: GroundSettings) -> list[Crossing]:
    """The changes between the *access_points* ``[(x, y), ...]`` by road, each taking the time of the settings."""
    points = [(float(x), float(y)) for x, y in access_points]
    return [Crossing(points[i], points[j], float(ground.bank_change_minutes) * 60.0, transfer=True) for i in range(len(points)) for j in range(i + 1, len(points))]


def unreached(grid: WalkGrid, flow: FlowField, x: float, y: float) -> dict:
    """The water that can be waded but not reached from ``(x, y)``: its ``area`` [m2], its ``share`` of all water that can be waded, and ``place``, a point on dry ground beside its largest part from where it can be reached (None where there is none)."""
    from scipy.sparse.csgraph import connected_components

    ok = _reachable_rows(grid, x, y)
    wade = (grid.water & grid.passable).ravel()[grid.nodes]
    total, missed = int(wade.sum()), wade & ~ok
    out = {"area": float(missed.sum()) * grid.cell ** 2, "share": float(missed.sum()) / total if total else 0.0, "place": None}
    if not missed.any():
        return out
    _, part = connected_components(grid.graph, directed=False)
    largest = int(np.argmax(np.bincount(part[missed])))
    dry = (part == largest) & ~grid.water.ravel()[grid.nodes]
    if dry.any():
        cx, cy = grid.center(grid.nodes[dry])
        mx, my = grid.center(grid.nodes[missed & (part == largest)])
        nearest = int(np.argmin(np.hypot(cx - mx.mean(), cy - my.mean())))
        out["place"] = (float(cx[nearest]), float(cy[nearest]))
    return out


def unreached_warnings(grid: WalkGrid, flow: FlowField, x: float, y: float) -> list[str]:
    """What to say about water that can be waded but lies beyond a channel that cannot: before this warning the plan left it out without a word."""
    missed = unreached(grid, flow, x, y)
    if missed["share"] < UNREACHED_SHARE:
        return []
    place = f", for example near {missed['place'][0]:.0f}, {missed['place'][1]:.0f}" if missed["place"] else ""
    return [f"the river cannot be crossed on foot at this discharge: {100 * missed['share']:.0f} % of the water that can be waded ({missed['area']:.0f} m2) cannot be reached and gets no measurement; "
            f"add an access point on the other bank{place}, or draw the bridge that leads there in the layer crossings"]


def _reachable_rows(grid: WalkGrid, x: float, y: float) -> np.ndarray:
    """Whether a surveyor can walk from ``(x, y)`` to a cell of the graph and back, per row."""
    from scipy.sparse.csgraph import dijkstra

    start = grid.node(grid.nearest_passable(x, y))
    there = dijkstra(grid.graph, directed=True, indices=start)
    back = dijkstra(grid.graph.T.tocsr(), directed=True, indices=start)
    return np.isfinite(there) & np.isfinite(back)


def reachable_nodes(grid: WalkGrid, flow: FlowField, x: float, y: float) -> np.ndarray:
    """The mesh nodes a surveyor can walk to from ``(x, y)`` and back."""
    ok = np.zeros(grid.nx * grid.ny, dtype=bool)
    ok[grid.nodes] = _reachable_rows(grid, x, y)
    ok = ok.reshape(grid.ny, grid.nx)
    ix = np.clip(((flow.x - grid.x0) // grid.cell).astype(int), 0, grid.nx - 1)
    iy = np.clip(((flow.y - grid.y0) // grid.cell).astype(int), 0, grid.ny - 1)
    inside = (flow.x >= grid.x0) & (flow.x < grid.x0 + grid.nx * grid.cell) & (flow.y >= grid.y0) & (flow.y < grid.y0 + grid.ny * grid.cell)
    return ok[iy, ix] & inside


class Router:
    """The walking times between the sites of a plan and the lines of the walks. Site 0 is the access point."""

    def __init__(self, grid: WalkGrid, sites_xy) -> None:
        from scipy.sparse.csgraph import dijkstra

        self.grid = grid
        self.xy = [(float(x), float(y)) for x, y in sites_xy]
        self.cells = [grid.node(grid.nearest_passable(x, y)) for x, y in self.xy]      # rows of the graph
        n = len(self.cells)
        self.seconds = np.full((n, n), np.inf)
        self._previous: list[np.ndarray] = []
        for i, cell in enumerate(self.cells):
            distance, previous = dijkstra(grid.graph, directed=True, indices=cell, return_predecessors=True)
            self.seconds[i] = distance[self.cells]
            self._previous.append(previous.astype(np.int32))

    def reachable(self, start: int = 0) -> np.ndarray:
        """The sites a surveyor can walk to from *start* and back."""
        return np.isfinite(self.seconds[start]) & np.isfinite(self.seconds[:, start])

    def line(self, i: int, j: int) -> list[tuple[float, float]]:
        """The walk from site *i* to site *j* as coordinates, from the one to the other."""
        rows = self._rows(i, j)
        return self._coords(rows, i, j) if rows else [self.xy[i], self.xy[j]]

    def _rows(self, i: int, j: int) -> list[int]:
        """The rows of the graph from site *i* to site *j*; empty where no walk leads there."""
        previous, rows = self._previous[i], [self.cells[j]]
        while rows[-1] != self.cells[i]:
            before = int(previous[rows[-1]])
            if before < 0:
                return []
            rows.append(before)
        return rows[::-1]

    def _coords(self, rows: list[int], i: int | None, j: int | None) -> list[tuple[float, float]]:
        """The centers of the cells *rows*, with the site itself at the end that is one (*i*, *j*; None at an end that is none)."""
        cx, cy = self.grid.center(self.grid.nodes[np.asarray(rows)])
        coords = list(zip(cx.tolist(), cy.tolist()))
        if len(coords) == 1:
            coords *= 2
        if i is not None:
            coords[0] = self.xy[i]
        if j is not None:
            coords[-1] = self.xy[j]
        return _simplify(coords, 0.4 * self.grid.cell)

    def road_minutes(self, i: int, j: int) -> float:
        """How much of the way from *i* to *j* is a change to another access point by road [min]."""
        rows = self._rows(i, j)
        ways = (self.grid.crossings.get(pair) for pair in zip(rows, rows[1:]))
        return sum(way.seconds for way in ways if way is not None and way.transfer) / 60.0

    def parts(self, i: int, j: int) -> list[dict]:
        """The way from *i* to *j* cut where the surveyors change to another access point by road: ``{"coords", "by_road", "minutes", "in_water"}`` per part, in order. A way without such a change is one part."""
        rows = self._rows(i, j)
        changes = [k for k, pair in enumerate(zip(rows, rows[1:])) if pair in self.grid.crossings and self.grid.crossings[pair].transfer]
        if not changes:
            return [{"coords": self.line(i, j), "by_road": False, "minutes": self.seconds[i, j] / 60.0, "in_water": self.wet_share(i, j)}]
        out, first = [], 0
        for k in [*changes, len(rows) - 1]:
            walked = rows[first:k + 1]
            if len(walked) > 1:
                seconds = float(np.asarray(self.grid.graph[walked[:-1], walked[1:]]).sum())
                wet = self.grid.water.ravel()[self.grid.nodes[np.asarray(walked[1:])]]
                out.append({"coords": self._coords(walked, i if first == 0 else None, j if k == len(rows) - 1 else None), "by_road": False, "minutes": seconds / 60.0, "in_water": float(wet.mean())})
            if k < len(rows) - 1:
                out.append({"coords": self._coords(rows[k:k + 2], None, None), "by_road": True, "minutes": self.grid.crossings[rows[k], rows[k + 1]].seconds / 60.0, "in_water": 0.0})
            first = k + 1
        return out

    def path_rows(self, i: int, j: int, start: float, **row) -> list[dict]:
        """The way from *i* to *j* as rows of the layer ``walk_paths``, beginning at *start* [min]: one row per part. The part by road belongs to nobody who walks and has no length, because the road is not known."""
        out, now = [], float(start)
        for part in self.parts(i, j):
            own = {**row, "from": i, "to": j, "start": fmt_clock(now), "minutes": round(part["minutes"], 1), "length": round(length(part["coords"]), 1), "in_water": round(part["in_water"], 2), "coords": part["coords"]}
            out.append({**own, "who": "road", "kind": "road", "length": None} if part["by_road"] else own)
            now += part["minutes"]
        return out

    def wet_share(self, i: int, j: int) -> float:
        """The share of the walk from *i* to *j* that is in water."""
        previous, cell, wet, count = self._previous[i], self.cells[j], 0, 0
        while cell != self.cells[i] and cell >= 0:
            wet += bool(self.grid.water.flat[self.grid.nodes[cell]])
            count += 1
            cell = int(previous[cell])
        return wet / count if count else 0.0


def _simplify(coords, tolerance: float):
    if len(coords) < 3:
        return coords
    from shapely.geometry import LineString

    if coords[0] == coords[-1] and len(set(coords)) < 2:
        return coords[:2]
    return [tuple(c) for c in LineString(coords).simplify(tolerance).coords]


def length(coords) -> float:
    a = np.asarray(coords, dtype=float)
    return float(np.hypot(*np.diff(a, axis=0).T).sum()) if len(a) > 1 else 0.0


def tour_seconds(seconds: np.ndarray, order, start: int = 0) -> float:
    """The walking time of the closed tour ``start, order..., start``."""
    if not len(order):
        return 0.0
    path = [start, *order, start]
    return float(seconds[path[:-1], path[1:]].sum())


def order_sites(seconds: np.ndarray, sites, start: int = 0, *, passes: int = 25) -> list[int]:
    """The order in which to visit *sites* from *start* and back: nearest neighbor first, then improved by moving single sites and short runs and by reversing parts, as long as that shortens the walk. The times are not symmetric, so a reversal is judged by the whole tour."""
    left = list(sites)
    order: list[int] = []
    here = start
    while left:
        nxt = min(left, key=lambda s: seconds[here, s])
        order.append(nxt)
        left.remove(nxt)
        here = nxt
    best = tour_seconds(seconds, order, start)
    n = len(order)
    for _ in range(passes):
        improved = False
        for run in (1, 2, 3):
            for i in range(0, n - run + 1):
                part, rest = order[i:i + run], order[:i] + order[i + run:]
                pieces = (part, part[::-1]) if run > 1 else (part,)
                # the best place for this run; the order changes only after all its places are judged, so that no trial mixes two orders
                trials = (rest[:j] + piece + rest[j:] for j in range(len(rest) + 1) if j != i for piece in pieces)
                cost, trial = min(((tour_seconds(seconds, t, start), t) for t in trials), key=lambda item: item[0], default=(best, order))
                if cost < best - 1e-6:
                    order, best, improved = trial, cost, True
        for i in range(n - 1):
            for j in range(i + 2, n + 1):
                trial = order[:i] + order[i:j][::-1] + order[j:]
                cost = tour_seconds(seconds, trial, start)
                if cost < best - 1e-6:
                    order, best, improved = trial, cost, True
        if not improved:
            break
    return order


def split_tour(seconds: np.ndarray, order, service, parts, start: int = 0) -> list[list[int]]:
    """Cut the tour *order* into runs of work (walking to a site plus *service* there). *parts* is their number, for runs of about equal work, or one weight per run: teams of three and of one surveyor get three quarters and one quarter of the work."""
    weights = [1.0] * max(1, int(parts)) if np.isscalar(parts) else [max(float(w), 0.0) for w in parts]
    weights = weights[:max(1, len(order))] or [1.0]
    if sum(weights) <= 0:
        weights = [1.0] * len(weights)
    parts = len(weights)
    if parts == 1:
        return [list(order)]
    share = np.cumsum(weights) / float(sum(weights))
    load, here = [], start
    for site in order:
        load.append(seconds[here, site] + service[site])
        here = site
    total = float(np.sum(load))
    out, current, done = [], [], 0.0
    for site, work in zip(order, load):
        remaining_sites = len(order) - sum(len(p) for p in out) - len(current)
        remaining_parts = parts - len(out)
        if current and len(out) < parts - 1 and (done + 0.5 * work >= total * share[len(out)] or remaining_sites <= remaining_parts - 1):
            out.append(current)
            current = []
        current.append(site)
        done += work
    out.append(current)
    return [part for part in out if part]


def deal_tour(seconds: np.ndarray, order, service, parts: int, start: int = 0) -> list[list[int]]:
    """Deal the sites of the tour *order* to *parts* surveyors who work side by side: every next site goes to the surveyor who can be done with it first. The surveyors leapfrog along the tour and stay close to each other, so that one DGPS rover can follow them."""
    parts = max(1, min(int(parts), len(order)))
    runs: list[list[int]] = [[] for _ in range(parts)]
    clock, here = [0.0] * parts, [start] * parts
    for site in order:
        who = min(range(parts), key=lambda k: (clock[k] + seconds[here[k], site], k))
        clock[who] += seconds[here[who], site] + service[site]
        here[who] = site
        runs[who].append(site)
    return [run for run in runs if run]


__all__ = ["Crossing", "Router", "WalkGrid", "against_speed", "build_grid", "deal_tour", "length", "link_warnings", "order_sites", "reachable_nodes", "split_tour", "tour_seconds", "transfers", "unreached", "unreached_warnings"]
