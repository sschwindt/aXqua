"""Bridge decks and culvert roofs in the three-dimensional mesh.

A deck is a horizontal structure with water or air below it and, in a flood, water above it. In the mesh it is a gap: the layers of a column are placed so that one level lies on the underside of the deck and one on its top, and the cells between the two are taken out. Their faces become no-slip walls of the patch ``structures``. The opening below the deck is then computed as what it is: a free surface while the water stays below the underside, flow under pressure when it touches it, and flow over the deck when the water stands above its top. Nothing about the discharge through the opening is assumed, so this mode needs no coefficient, in contrast to the head loss that stands for a deck in a depth-averaged model.

Three situations, decided for each deck by the top of the model at its place:

* the top of the model stays **below the underside**: the deck is above everything the model computes and is left out, which the build says with the clearance;
* the top of the model lies **between underside and top**: the deck closes the opening up to the top of the model, and water cannot pass over it;
* the top of the model lies **above the deck**: the gap has water or air on both sides. In a two-phase model, the top is raised there to the freeboard above the deck.

The levels of a mesh point belong to the point and not to a column, so neighboring columns share them and the mesh stays conformal. Beside the deck, the levels return to their ordinary distribution over a distance that limits their additional slope to :data:`LEVEL_SLOPE`.

Piers and abutments under a deck are closed up to the top of the deck and not up to the top of the model, so water that flows over the deck also flows over them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

from axqua.core.structures import CEILING, SOLID

log = logging.getLogger("axqua")

#: The largest additional slope of a mesh level beside a deck, and of the raised top of the model.
LEVEL_SLOPE = 0.2
#: The fewest layers below a deck, in the gap of the deck itself, and above it.
LEAST_LAYERS = (3, 1, 3)
#: A column belongs to a deck that covers at least this share of it.
COVERED_SHARE = 0.5


@dataclass
class Deck:
    """One deck on the lattice of a model that it touches."""

    name: str
    z_low: float
    z_high: float | None            # None: the top of the model lies below the top of the deck
    columns: np.ndarray             # (n_columns,) bool: covered by the deck
    closed: np.ndarray              # (n_columns,) bool: a pier or abutment stands below it here
    vertices: np.ndarray            # ids of the plan vertices of the covered columns
    layers: tuple[int, int] = (0, 0)    # the layers [first, last) that are taken out

    @property
    def overflowed(self) -> bool:
        return self.z_high is not None


@dataclass
class Cut:
    """What the decks change in the mesh: its levels, and the cells that are taken out."""

    levels: np.ndarray              # (NV, n_layers + 1)
    removed: np.ndarray             # (n_columns, n_layers) bool
    decks: list[Deck] = field(default_factory=list)


def ceilings(structures) -> list:
    return [s for s in structures if s.mode == CEILING]


def solids_under(structures):
    """``(solids outside every deck, solids under a deck)`` as two geometries, or ``None``.

    The part of a pier or an abutment under a deck is closed by the deck itself (:func:`place`), because it ends at the deck and water can flow over it.
    """
    from shapely.ops import unary_union

    solids = [s.polygon for s in structures if s.mode == SOLID]
    if not solids:
        return None, None
    solid = unary_union(solids)
    roofs = [s.polygon for s in ceilings(structures)]
    if not roofs:
        return solid, None
    roof = unary_union(roofs)
    outside, under = solid.difference(roof), solid.intersection(roof)
    return (None if outside.is_empty else outside), (None if under.is_empty or under.area <= 0 else under)


def _squares(grid) -> np.ndarray:
    import shapely

    from axqua.solvers.openfoam.mesh import column_corner_vertices

    return shapely.polygons(grid.vert_xy[column_corner_vertices(grid)])


def _covered(polygon, squares: np.ndarray, dx: float) -> np.ndarray:
    """The columns of a deck. One that is narrower than a cell takes every column it touches, or it would have gaps that let the flow through."""
    import shapely

    touched = np.zeros(squares.size, dtype=bool)
    touched[shapely.STRtree(squares).query(polygon, predicate="intersects")] = True
    share = np.zeros(squares.size)
    share[touched] = shapely.area(shapely.intersection(squares[touched], polygon)) / dx ** 2
    narrow = polygon.buffer(-0.5 * dx).is_empty
    return share > 1e-6 if narrow else share >= COVERED_SHARE


def place(structures, grid, bed: np.ndarray, lid: np.ndarray, *, freeboard: float | None, floor: float, notes: list[str]) -> tuple[list[Deck], np.ndarray]:
    """Find the decks that the model touches and raise its top where water can flow over one.

    *freeboard* is the height of air above the water, or ``None`` under a rigid lid, whose top is the water surface itself and is never raised. *floor* [m] is the smallest height of a column. Returns the decks and the elevation of the top at every plan vertex.
    """
    import shapely

    from axqua.solvers.openfoam.mesh import column_corner_vertices

    roofs = ceilings(structures)
    if not roofs:
        return [], lid
    squares, corners = _squares(grid), column_corner_vertices(grid)
    solid = solids_under(structures)[1]
    blocked = np.zeros(squares.size, dtype=bool)
    if solid is not None:
        # every column the solid touches, as for a solid structure elsewhere: a half-covered column must not leave a gap
        blocked[shapely.STRtree(squares).query(solid, predicate="intersects")] = True
    lid = np.array(lid, dtype=float)
    decks = []
    for roof in roofs:
        columns = _covered(roof.polygon, squares, grid.dx)
        # terrain above the deck buries it: there is no opening and nothing to take out
        columns &= bed[corners].mean(axis=1) < (roof.z_high if roof.z_high is not None else roof.z_low)
        if not columns.any():
            notes.append(f"deck {roof.name!r} lies outside the model or in the terrain and has no effect")
            continue
        vertices = np.unique(corners[columns])
        top = lid[vertices]
        if np.median(top) <= roof.z_low + 1e-6 or not (top > roof.z_low + 1e-6).any():
            notes.append(f"deck {roof.name!r}: its underside ({roof.z_low:.2f} m a.s.l.) is {roof.z_low - float(np.median(top)):.2f} m above the top of the model, so the water does not reach it and it is left out")
            continue
        overflowed = roof.z_high is not None and float(np.median(top)) > roof.z_high
        target = (roof.z_high if overflowed else roof.z_low) + (max(freeboard, floor) if overflowed and freeboard is not None else floor)
        lid = np.maximum(lid, target - LEVEL_SLOPE * np.maximum(_distance(grid, vertices) - grid.dx, 0.0)) if freeboard is not None else lid
        lid[vertices] = np.maximum(lid[vertices], target)
        decks.append(Deck(name=roof.name, z_low=float(roof.z_low), z_high=float(roof.z_high) if overflowed else None, columns=columns, closed=columns & blocked, vertices=vertices))
    return decks, lid


def _distance(grid, vertices: np.ndarray) -> np.ndarray:
    """Distance of every plan vertex from the nearest vertex of a deck [m]."""
    from scipy.spatial import cKDTree

    return cKDTree(grid.vert_xy[vertices]).query(grid.vert_xy)[0]


def _share_layers(heights: tuple[float, float, float], n_layers: int, least: tuple[int, int, int]) -> tuple[int, int, int]:
    """Distribute the layers of a column over the opening, the deck and the water above it, in proportion to their heights."""
    heights, least = np.maximum(heights, 0.0), np.asarray(least)
    count = np.maximum(np.floor(n_layers * heights / heights.sum()).astype(int), least)
    while count.sum() < n_layers:           # the part with the thickest layers gets the next one
        count[np.argmax(np.where(least > 0, heights / np.maximum(count, 1), -1.0))] += 1
    while count.sum() > n_layers:           # the part that can spare one with the least harm
        cost = np.where(count > least, heights / np.maximum(count - 1, 1), np.inf)
        count[np.argmin(cost)] -= 1
    return tuple(int(c) for c in count)


def layers_needed(decks: list[Deck]) -> int:
    """The fewest layers of a column that has every part of a deck."""
    return max((LEAST_LAYERS[0] + LEAST_LAYERS[1] + (LEAST_LAYERS[2] if deck.overflowed else 0) for deck in decks), default=0)


def cut(decks: list[Deck], grid, bed: np.ndarray, lid: np.ndarray, levels: np.ndarray, *, bed_layer: float | None, expansion: float, floor: float, notes: list[str]) -> Cut:
    """Place the levels on the undersides and tops of *decks* and mark the cells between them.

    *levels* are the ordinary levels of every plan vertex (``(NV, n_layers + 1)``), which stay as they are away from the decks.
    """
    from axqua.solvers.openfoam.mesh import column_corner_vertices, sigma_levels

    corners = column_corner_vertices(grid)
    n_layers = levels.shape[1] - 1
    height = levels[:, -1] - bed
    removed = np.zeros((grid.n_columns, n_layers), dtype=bool)
    shifted, total = np.zeros_like(levels), np.zeros(bed.size)
    owner = np.full(bed.size, -1)
    shapes = []
    for number, deck in enumerate(decks):
        inside, z_top = deck.vertices, deck.z_high
        clearance = deck.z_low - bed
        free = deck.columns & ~deck.closed & (clearance[corners].min(axis=1) >= floor)
        deck.closed = deck.columns & ~free
        over = levels[inside, -1] - z_top if deck.overflowed else np.zeros(inside.size)
        thick = (z_top - deck.z_low) if deck.overflowed else float(np.median(levels[inside, -1])) - deck.z_low
        below = np.unique(corners[free]) if free.any() else inside
        least = (LEAST_LAYERS[0], LEAST_LAYERS[1], LEAST_LAYERS[2] if deck.overflowed else 0)
        n1, n2, n3 = _share_layers((float(np.median(np.maximum(clearance[below], floor))), max(thick, 1e-3), float(np.median(over))), n_layers, least)
        deck.layers = (n1, n1 + n2)

        # where the two levels lie at every vertex, as shares of its column; away from the openings each part keeps a quarter of its ordinary thickness
        m1, m2, m3 = (0.25 * n / n_layers for n in (n1, n2, n3))
        p1 = np.clip((deck.z_low - bed) / height, m1, 1.0 - m2 - m3)
        exact = np.zeros(bed.size, dtype=bool)
        if free.any():
            exact[below] = True
            p1[exact] = (clearance / height)[exact]
        if deck.overflowed:
            p2 = np.clip((z_top - bed) / height, p1 + m2, 1.0 - m3)
            p2[inside] = ((np.maximum(z_top, bed + floor) - bed) / height)[inside]      # the top is exact, unless the terrain reaches it
            loose = inside[~exact[inside]]                                               # below it nothing is left, so the level of the underside only has to lie between
            p1[loose] = np.minimum(p1[loose], p2[loose] * n1 / (n1 + n2))
        else:
            p2 = np.ones(bed.size)
        lower = sigma_levels(p1 * height, n1, bed_layer=bed_layer, expansion=expansion) * p1[:, None]
        gap = p1[:, None] + (p2 - p1)[:, None] * (np.arange(1, n2 + 1) / n2)
        upper = p2[:, None] + (1.0 - p2)[:, None] * (np.arange(1, n3 + 1) / n3) if n3 else np.zeros((bed.size, 0))
        target = bed[:, None] + height[:, None] * np.hstack([lower, gap, upper])
        target[:, -1] = levels[:, -1]

        shift = float(np.abs(target[inside] - levels[inside]).max())
        reach = max(3.0 * grid.dx, shift / LEVEL_SLOPE)
        x = np.clip(_distance(grid, inside) / reach, 0.0, 1.0)
        weight = 1.0 - x * x * (3.0 - 2.0 * x)
        shapes.append((target, weight))
        owner[inside] = number

        removed[np.ix_(free, np.arange(n_layers))] |= (np.arange(n_layers) >= n1) & (np.arange(n_layers) < n1 + n2)
        removed[np.ix_(deck.closed, np.arange(n_layers))] |= np.arange(n_layers) < n1 + n2
        _note(deck, grid, int(free.sum()), n_layers, n3, notes)

    for number, (target, weight) in enumerate(shapes):
        weight = np.where(owner >= 0, (owner == number).astype(float), weight)
        shifted += weight[:, None] * target
        total += weight
    share = np.minimum(total, 1.0)
    out = shifted / np.maximum(total, 1.0)[:, None] + (1.0 - share)[:, None] * levels
    out[:, 0], out[:, -1] = bed, levels[:, -1]
    if (np.diff(out, axis=1) <= 0).any():
        raise ValueError("the levels of the mesh beside a bridge deck cross each other: the deck is too close to the bed or to the top of the model for the number of layers (openfoam.n_layers)")
    return Cut(levels=out, removed=removed, decks=decks)


def _note(deck: Deck, grid, n_free: int, n_layers: int, n_above: int, notes: list[str]) -> None:
    area = n_free * grid.dx ** 2
    above = (f", {n_above} layers above it, so water can flow over it" if deck.overflowed
             else "; the top of the model ends at it, so water cannot flow over it")
    notes.append(f"deck {deck.name!r}: underside at {deck.z_low:.2f} m a.s.l., opening of {area:.0f} m2 in plan with {deck.layers[0]} of {n_layers} layers below it{above}")
    if deck.closed.any():
        notes.append(f"deck {deck.name!r}: {int(deck.closed.sum())} column(s) below it are closed by piers, abutments or terrain")
    if not n_free:
        log.warning("deck %r has no opening: the terrain or the abutments reach its underside everywhere", deck.name)
        notes.append(f"deck {deck.name!r} has no opening below it")


def take_out(removed: np.ndarray, points: np.ndarray, internal, bed_faces, top_faces, sides: dict, cell_column: np.ndarray, cell_layer: np.ndarray, cell_centres: np.ndarray):
    """Take the cells *removed* ``(n_columns, n_layers)`` out of a raw face list.

    A face between a cell that stays and one that goes becomes a wall; a face of cells that go disappears, and so do the points nobody uses any more (``checkMesh`` counts those as an error). Cells that are cut off from the main body, for example a pocket behind a closed opening, go as well: a closed pocket has no pressure reference. Returns the lists in the same form, the new wall faces, the mask of the cells that stay, and the number of cut-off cells.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    own, nei, quads = internal
    keep = ~removed.ravel()
    joined = keep[own] & keep[nei]
    graph = coo_matrix((np.ones(int(joined.sum()), dtype=np.int8), (own[joined], nei[joined])), shape=(keep.size, keep.size))
    body = connected_components(graph, directed=False)[1]
    main = np.bincount(body[keep]).argmax()
    lost = int((keep & (body != main)).sum())
    keep &= body == main

    number = np.cumsum(keep) - 1
    both = keep[own] & keep[nei]
    one = keep[own] ^ keep[nei]
    wall_owner = np.where(keep[own[one]], own[one], nei[one])
    faces = [quads[both], quads[one]]
    kept_faces = {}
    for name, (f, o) in {"bed": bed_faces, "top": top_faces, "side": (sides["quads"], sides["owner"])}.items():
        stays = keep[o]
        kept_faces[name] = (f[stays], number[o[stays]], stays)
        faces.append(f[stays])

    used = np.zeros(points.shape[0], dtype=bool)
    for f in faces:
        used[f.ravel()] = True
    point = np.cumsum(used) - 1
    renumber = lambda name: (point[kept_faces[name][0]], kept_faces[name][1])  # noqa: E731
    side_quads, side_owner = renumber("side")
    new_sides = {"quads": side_quads, "owner": side_owner, "midpoint": sides["midpoint"][kept_faces["side"][2]]}
    return (points[used], (number[own[both]], number[nei[both]], point[quads[both]]), renumber("bed"), renumber("top"), new_sides, (point[quads[one]], number[wall_owner]),
            keep, lost, cell_column[keep], cell_layer[keep], cell_centres[keep])
