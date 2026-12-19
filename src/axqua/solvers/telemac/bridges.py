"""Bridges and culverts in TELEMAC-2D: the head loss of a deck, of piers and of overtopped abutments.

TELEMAC-2D is a free-surface model: its water column reaches from the bed to the water surface, whatever hangs in between. A bridge deck that the water touches therefore has no effect of its own. aXqua adds it as a head loss in the momentum equation, computed at every time step at the nodes under the deck. The depth and the velocity of the model stay those of the whole column: under a deck in contact with the water, the column includes the space that the deck takes.

**The deck.** With the water depth :math:`h`, the opening height :math:`a` between bed and underside, and the height :math:`t` of the deck that stands in the water (from the underside to the water surface, at most to the top of the deck), the head loss is

.. math:: \\Delta H = K \\frac{U^2}{2g}, \\qquad K = \\frac{f}{C^2}\\,\\frac{t}{h}\\left(\\frac{h}{h-t}\\right)^2 .

:math:`U h/(h-t)` is the velocity in the area that stays open below and above the deck, and :math:`C` is the discharge coefficient of the opening. A deck above the water has :math:`t = 0` and no loss. Two limits show what the formula does:

* In a low opening that the water cannot pass above (:math:`t \\to h`), it becomes the orifice equation :math:`Q = C A \\sqrt{2 g \\Delta H}`, for which HEC-RAS recommends 0.7 to 0.9 and 0.8 for most bridges.
* With the same :math:`C = 0.8` (:math:`1/C^2 = 1.56`) it matches the head loss of submerged decks in the CFD simulations of Collecutt et al. (2022), which a gauged bridge in Queensland confirmed: peak coefficients of 0.40, 0.27 and 0.20 against 0.42, 0.28 and 0.20 for openings of 2, 4 and 6 deck thicknesses.

The factor :math:`f` raises the loss from 0, where the water touches the deck, to its full value where the deck stands 1.6 times its thickness in the water (the depth of the peak in the same study), or 0.8 times the opening height where that is less.

**The piers.** A pier acts by its drag :math:`F = \\tfrac{1}{2} \\rho C_D D h U^2`, with the width :math:`D` across the flow and the drag coefficient of its shape (Lindsey 1938, as used by HEC-RAS). The force is spread over the nodes around the pier. The local velocity of the model is lower than the approach velocity that the coefficient refers to, which the correction of Kramer and Piggott (2016) compensates for.

**The abutments** are terrain: the bed is raised to their top, and water above it flows over them (:mod:`axqua.core.structures`). The mesh resolves the contraction beside them. A discharge coefficient below 1 adds a loss at the crest.

The routines work with both solvers of TELEMAC-2D. The finite elements take the loss through TELEMAC's own term for vertical structures (``USER_DRAGFO``). The finite volumes have no such term (``init_fv.f`` stops with it), so the loss is added to the friction coefficient, as TELEMAC itself does with the drag of vegetation.

References: Collecutt, G., Baeumer, U., Gao, S., Syme, B. (2022), Bridge deck afflux modelling - benchmarking of CFD and SWE codes to real-world data, Hydrology and Water Resources Symposium 2022. Kramer, S.C., Piggott, M.D. (2016), A correction to the enhanced bottom drag parameterisation of tidal turbines, Renewable Energy 92, 385-396. USACE, HEC-RAS Hydraulic Reference Manual, chapter on modeling bridges.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from axqua.config import Config
from axqua.core.structures import ABUTMENT, CEILING, load_structures, pier_drag
from axqua.solvers.telemac.turbulence_fortran import MARKER, is_generated

log = logging.getLogger("axqua")
#: Its warnings are shown with the results of a run (:data:`axqua.jobs.executor.SURFACED_LOGGERS`).
surfaced = logging.getLogger("axqua.bridges")

#: The generated routines: the head loss itself, and the hook of the finite elements.
LOSSES = "axqua_bridges.f"
DRAGFO = "user_dragfo.f"
ROUTINES = (LOSSES, DRAGFO)
#: The routine of TELEMAC-3D, and the folder of the 3D runs of a case with a bridge: TELEMAC compiles every file of the folder, and the routines of 2D and 3D use the variables of their own program.
SOURCE_3D = "user_source.f"
FOLDER_3D = "user_fortran_3d"
#: In TELEMAC-3D, the drag per meter of height is this much larger at the height of the deck than below and above it, so that the water passes there.
DECK_WEIGHT = 20.0

#: Height of the deck in the water with the full loss, in deck thicknesses and in opening heights.
FULL_THICKNESS = 1.6
FULL_OPENING = 0.8
#: The part of the water column that counts as open at least; it bounds the loss where a deck closes the whole column.
OPEN_SHARE = 0.05
#: A deck without a top is never overtopped: its thickness [m].
NO_TOP = 1000.0
#: The opening between the abutments should have this many cells at least.
CELLS_PER_OPENING = 5

DECK_ROW, PIER_ROW, CREST_ROW = 1, 2, 3


@dataclass
class NodeLosses:
    """The table of the generated routine: one row per node and structure."""

    node: list[int] = field(default_factory=list)       # node number from 0
    kind: list[int] = field(default_factory=list)       # DECK_ROW | PIER_ROW | CREST_ROW
    #: Deck: 1 / length [1/m], underside, top, 1/C2. Pier: drag width / area [1/m], 0, top, 0. Crest: K / length [1/m], 0, 0, 0.
    values: list[tuple[float, float, float, float]] = field(default_factory=list)
    owner: list[str] = field(default_factory=list)      # name of the structure

    def add(self, name: str, kind: int, nodes, rate, low=0.0, high=0.0, loss=0.0) -> None:
        rate = np.broadcast_to(np.asarray(rate, dtype=float), np.shape(nodes))
        for n, r in zip(np.asarray(nodes).tolist(), rate.tolist()):
            self.node.append(int(n))
            self.kind.append(kind)
            self.values.append((r, float(low), float(high), float(loss)))
            self.owner.append(name)

    def __len__(self) -> int:
        return len(self.node)


def deck_loss(depth, opening, thickness, coefficient: float):
    """The loss coefficient K of a deck for the velocity head of the whole column; the same formula as in the generated routine."""
    depth = np.maximum(np.asarray(depth, dtype=float), 1e-6)
    opening = np.maximum(opening, 0.0)
    under_water = np.clip(depth - opening, 0.0, thickness)
    ramp = np.maximum(np.minimum(FULL_THICKNESS * np.asarray(thickness, dtype=float),
                                 FULL_OPENING * opening), 1e-3)
    share = np.clip((depth - opening) / ramp, 0.0, 1.0)
    free = np.maximum(depth - under_water, OPEN_SHARE * depth)
    return share / coefficient ** 2 * under_water / depth * (depth / free) ** 2


def crest_loss(coefficient: float) -> float:
    """The loss coefficient at the crest of a broad-crested weir with *coefficient* times the ideal discharge: the flow at the crest is critical, so its velocity head is a third of the energy head that is left."""
    return 3.0 * (coefficient ** (-2.0 / 3.0) - 1.0)


def applies(cfg: Config) -> bool:
    """Whether the case has a structure that acts by a head loss."""
    return bool(_parts(cfg))


def _parts(cfg: Config) -> list:
    if getattr(cfg, "structures", None) is None or cfg.geodata.structures is None:
        return []
    return [s for s in load_structures(cfg)
            if s.mode == CEILING or s.is_drag
            or (s.kind == ABUTMENT and s.z_high is not None and _crest_coefficient(cfg, s) < 1.0)]


def _crest_coefficient(cfg: Config, structure) -> float:
    return float(cfg.structures.abutment_coefficient if structure.coefficient is None
                 else structure.coefficient)


def _node_areas(x, y, triangles) -> np.ndarray:
    t = np.asarray(triangles)
    area = 0.5 * np.abs((x[t[:, 1]] - x[t[:, 0]]) * (y[t[:, 2]] - y[t[:, 0]])
                        - (x[t[:, 2]] - x[t[:, 0]]) * (y[t[:, 1]] - y[t[:, 0]]))
    return np.bincount(t.ravel(), weights=np.repeat(area / 3.0, 3), minlength=len(x))


def flow_direction(cfg: Config, deck, structures) -> tuple[np.ndarray, str]:
    """The flow direction at a bridge as a unit vector, and where it comes from: across the line that joins its abutments, else along the centerline, else across the longer side of the deck."""
    center = np.array(deck.polygon.centroid.coords[0])
    reach = 0.5 * np.hypot(*np.subtract(deck.polygon.bounds[2:], deck.polygon.bounds[:2]))
    beside = sorted((s for s in structures if s.kind == ABUTMENT
                     and s.polygon.distance(deck.polygon) <= max(reach, 1.0)),
                    key=lambda s: s.polygon.distance(deck.polygon.centroid))
    if len(beside) >= 2:
        first = np.array(beside[0].polygon.centroid.coords[0])
        # the abutment on the other side: the one whose direction is most opposed
        def opposed(s):
            v = np.array(s.polygon.centroid.coords[0]) - center
            w = first - center
            return float(v @ w) / max(np.hypot(*v) * np.hypot(*w), 1e-9)
        other = min(beside[1:], key=opposed)
        if opposed(other) < 0:
            across = np.array(other.polygon.centroid.coords[0]) - first
            across = across / np.hypot(*across)
            return np.array([-across[1], across[0]]), "across the line between the abutments"
    if cfg.geodata.channel_centerline is not None:
        from axqua.solvers.telemac.backwater import _centerline

        try:
            line = _centerline(cfg)
        except Exception:                        # noqa: BLE001 - the last rule still holds
            line = None
        if line is not None and line.length > 0:
            s = line.project(deck.polygon.centroid)
            a = np.array(line.interpolate(max(s - 5.0, 0.0)).coords[0])[:2]
            b = np.array(line.interpolate(min(s + 5.0, line.length)).coords[0])[:2]
            if np.hypot(*(b - a)) > 0:
                return (b - a) / np.hypot(*(b - a)), "along the channel centerline"
    corners = np.asarray(deck.polygon.minimum_rotated_rectangle.exterior.coords)[:4]
    sides = [corners[1] - corners[0], corners[2] - corners[1]]
    short = min(sides, key=lambda v: np.hypot(*v))
    return short / np.hypot(*short), "across the longer side of the deck"


def _cross_line(polygon, direction, at=None):
    """The part of *polygon* on the line across the flow through *at* (its centroid)."""
    from shapely.geometry import LineString

    point = polygon.centroid if at is None else at
    reach = 2.0 * np.hypot(*np.subtract(polygon.bounds[2:], polygon.bounds[:2])) + 1.0
    across = np.array([-direction[1], direction[0]]) * reach
    c = np.array(point.coords[0])
    return LineString([c - across, c + across]).intersection(polygon)


def _band(polygon, xy, triangles, direction) -> np.ndarray:
    """The nodes that take the loss of *polygon*: those inside, and those of the elements on its line across the flow, so that a structure narrower than a cell still closes the whole section."""
    import shapely

    inside = shapely.contains_xy(polygon, xy[:, 0], xy[:, 1])
    line = _cross_line(polygon, direction)
    if line.is_empty:
        line = polygon
    near = _near(triangles, xy, line.bounds)
    cells = shapely.polygons(xy[triangles[near]])
    inside[triangles[near[shapely.intersects(line, cells)]].ravel()] = True
    return inside


def _near(triangles, xy, bounds) -> np.ndarray:
    tx, ty = xy[triangles, 0], xy[triangles, 1]
    return np.flatnonzero((tx.max(1) >= bounds[0]) & (tx.min(1) <= bounds[2])
                          & (ty.max(1) >= bounds[1]) & (ty.min(1) <= bounds[3]))


def band_length(mask, xy, triangles, direction) -> np.ndarray:
    """The length along the flow over which the nodes of *mask* act, at each of these nodes [m].

    The loss of a node acts on the area that the node stands for. Along a streamline this is the integral of the function that is 1 at the nodes of the band and falls to 0 at their neighbors. The loss per meter is divided by this length, so that the head loss across the band does not depend on the mesh.
    """
    t = np.asarray(triangles)
    touching = t[mask[t].any(axis=1)]
    direction = np.asarray(direction, dtype=float)
    across = np.array([-direction[1], direction[0]])
    s, n = xy @ across, xy @ direction
    nodes = np.flatnonzero(mask)
    edge = float(np.sqrt(np.median(_triangle_areas(xy, touching))) * 1.5)
    stations = np.arange(s[nodes].min(), s[nodes].max() + 1e-9, 0.2 * edge)
    if len(stations) < 3:
        stations = np.linspace(s[nodes].min() - 0.5 * edge, s[nodes].max() + 0.5 * edge, 5)
    length = np.zeros(len(stations))
    ts, tn, tv = s[touching], n[touching], mask[touching].astype(float)
    for k, station in enumerate(stations):
        hit = (ts.min(1) < station) & (ts.max(1) > station)
        if hit.any():
            length[k] = _transect_integral(ts[hit], tn[hit], tv[hit], station)
    good = length > 0
    if not good.any():
        raise ValueError("the structure has no element of the mesh under it")
    smooth = np.array([length[good & (np.abs(stations - x) <= 0.75 * edge)].mean()
                       if (good & (np.abs(stations - x) <= 0.75 * edge)).any() else np.nan
                       for x in s[nodes]])
    smooth[np.isnan(smooth)] = np.median(length[good])
    out = np.zeros(len(xy))
    out[nodes] = np.maximum(smooth, 0.25 * np.median(length[good]))
    return out


def _triangle_areas(xy, triangles) -> np.ndarray:
    a, b, c = (xy[triangles[:, i]] for i in range(3))
    return 0.5 * np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1])
                        - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))


def _transect_integral(s, n, v, station: float) -> float:
    """The integral of a linear function over the part of each triangle that lies on the line ``s = station``."""
    cuts_n, cuts_v, count = np.zeros((len(s), 2)), np.zeros((len(s), 2)), np.zeros(len(s), int)
    for i, j in ((0, 1), (1, 2), (2, 0)):
        d = s[:, j] - s[:, i]
        with np.errstate(divide="ignore", invalid="ignore"):
            w = (station - s[:, i]) / d
        ok = (np.abs(d) > 1e-12) & (w >= 0.0) & (w <= 1.0) & (count < 2)
        rows = np.flatnonzero(ok)
        cuts_n[rows, count[rows]] = n[rows, i] + w[rows] * (n[rows, j] - n[rows, i])
        cuts_v[rows, count[rows]] = v[rows, i] + w[rows] * (v[rows, j] - v[rows, i])
        count[rows] += 1
    two = count == 2
    return float((np.abs(cuts_n[two, 1] - cuts_n[two, 0]) * cuts_v[two].mean(axis=1)).sum())


def node_losses(cfg: Config, mesh) -> NodeLosses:
    """The nodes of *mesh* that take the head loss of a bridge, with the numbers the routine needs at each of them."""

    structures = load_structures(cfg)
    xy = np.column_stack([np.asarray(mesh.x, float), np.asarray(mesh.y, float)])
    triangles = np.asarray(mesh.triangles)
    bed = np.asarray(mesh.bottom, dtype=float)
    areas = _node_areas(xy[:, 0], xy[:, 1], triangles)
    table = NodeLosses()
    decks = [s for s in structures if s.mode == CEILING]
    directions = {}
    for deck in decks:
        direction, source = flow_direction(cfg, deck, structures)
        directions[id(deck)] = direction
        mask = _band(deck.polygon, xy, triangles, direction)
        if not mask.any():
            log.warning("structure %s covers no mesh point - is it inside the ROI, and is "
                        "the layer in the project CRS?", deck.name)
            continue
        length = band_length(mask, xy, triangles, direction)
        top = deck.z_low + NO_TOP if deck.z_high is None else deck.z_high
        coefficient = float(cfg.structures.deck_coefficient if deck.coefficient is None
                            else deck.coefficient)
        if not 0.3 <= coefficient <= 1.0:
            raise ValueError(f"structure {deck.name!r}: the discharge coefficient of a deck "
                             f"must be between 0.3 and 1, got {coefficient:g}")
        nodes = np.flatnonzero(mask & (bed < top))
        table.add(deck.name, DECK_ROW, nodes, 1.0 / length[nodes], deck.z_low, top,
                  1.0 / coefficient ** 2)
        _report_deck(deck, xy, nodes, bed, areas, length, direction, source, coefficient)
    for pier in (s for s in structures if s.is_drag):
        over = next((d for d in decks if d.polygon.intersects(pier.polygon)), None)
        direction = directions.get(id(over)) if over is not None else None
        if direction is None:
            direction, _ = flow_direction(cfg, pier, structures)
        _add_pier(cfg, table, pier, over, direction, xy, triangles, bed, areas)
    for abutment in structures:
        if abutment.kind != ABUTMENT or abutment.z_high is None:
            continue
        coefficient = _crest_coefficient(cfg, abutment)
        if coefficient >= 1.0:
            continue
        near = min(decks, default=None, key=lambda d: d.polygon.distance(abutment.polygon))
        direction = (directions[id(near)] if near is not None
                     else flow_direction(cfg, abutment, structures)[0])
        mask = _band(abutment.polygon, xy, triangles, direction)
        mask &= bed >= abutment.z_high - 1e-3
        if mask.any():
            length = band_length(mask, xy, triangles, direction)
            nodes = np.flatnonzero(mask)
            table.add(abutment.name, CREST_ROW, nodes, crest_loss(coefficient) / length[nodes])
            log.info("  %s: discharge coefficient %.2f at the crest, on %d nodes",
                     abutment.name, coefficient, len(nodes))
    return table


def _report_deck(deck, xy, nodes, bed, areas, length, direction, source, coefficient) -> None:
    across = xy[nodes] @ np.array([-direction[1], direction[0]])
    below = bed[nodes] < deck.z_low
    log.info("  %s: underside %.2f m a.s.l., %s, discharge coefficient %.2f, on %d nodes "
             "over %.1f m along the flow (direction taken %s)", deck.name, deck.z_low,
             "never overtopped" if deck.z_high is None else f"top {deck.z_high:.2f} m a.s.l.",
             coefficient, len(nodes), float(np.median(length[nodes])), source)
    if not below.any():
        log.warning("%s: the ground lies above the underside of the deck (%.2f m a.s.l.) "
                    "everywhere under it, so no water passes below. Check the elevation.",
                    deck.name, deck.z_low)
        return
    width = float(np.ptp(across[below]))
    cell = float(np.sqrt(2.0 * np.median(areas[nodes][below])))
    if width < CELLS_PER_OPENING * cell:
        log.warning("%s: the opening is about %.1f m wide and the mesh cells there %.1f m. "
                    "Draw a refinement zone with cells of at most %.1f m around the "
                    "bridge, so that at least %d cells lie in the opening.", deck.name,
                    width, cell, max(width, cell) / CELLS_PER_OPENING, CELLS_PER_OPENING)


def _add_pier(cfg, table, pier, deck, direction, xy, triangles, bed, areas) -> None:
    import shapely

    across = np.array([-direction[1], direction[0]])
    outline = np.asarray(pier.polygon.convex_hull.exterior.coords) @ across
    width = float(np.ptp(outline)) if pier.width is None else float(pier.width)
    drag = pier.coefficient or cfg.structures.pier_drag or pier_drag(pier.shape, pier.polygon)
    # over twice the width of the pier: where the mesh is fine enough to resolve the pier,
    # the full force on its own width would stop the flow in it
    around = pier.polygon.buffer(0.5 * width)
    near = _near(triangles, xy, around.bounds)
    hit = near[shapely.intersects(around, shapely.polygons(xy[triangles[near]]))]
    if not hit.size:
        log.warning("structure %s covers no mesh point - is it inside the ROI, and is the "
                    "layer in the project CRS?", pier.name)
        return
    nodes = np.unique(triangles[hit])
    area = float(areas[nodes].sum())
    mask = np.zeros(len(xy), dtype=bool)
    mask[nodes] = True
    length = float(np.median(band_length(mask, xy, triangles, direction)[nodes]))
    # drag over a section wider than the pier: the velocity there against the approach velocity
    blocked = min(drag * width / max(area / length, width), 0.95)
    correction = 4.0 / (1.0 + np.sqrt(1.0 - blocked)) ** 2
    tops = [z for z in (pier.z_high, pier.crest, deck.z_low if deck is not None else None)
            if z is not None]
    top = min(tops) if tops else float(np.max(bed[nodes])) + NO_TOP
    table.add(pier.name, PIER_ROW, nodes, drag * width * correction / area, 0.0, top)
    log.info("  %s: %.2f m wide across the flow, drag coefficient %.2f, on %d nodes "
             "(%.0f m2; factor %.2f for the local velocity)", pier.name, width, drag,
             len(nodes), area, correction)


# --------------------------------------------------------------------------- #
# the generated routines
# --------------------------------------------------------------------------- #


def _dbl(value: float) -> str:
    return f"{float(value):.9E}".replace("E", "D")      # elevations above 1000 m to the millimeter


def _data(name: str, items: list[str], per_line: int, block: int = 60) -> list[str]:
    """DATA statements of *items* in fixed form, in blocks that stay below the limit of continuation lines."""
    lines = []
    for start in range(0, len(items), block):
        part = items[start:start + block]
        lines.append(f"      DATA ({name}(I),I={start + 1},{start + len(part)}) /")
        rows = [part[i:i + per_line] for i in range(0, len(part), per_line)]
        for i, row in enumerate(rows):
            end = "/" if i == len(rows) - 1 else ","
            lines.append("     & " + ",".join(row) + end)
    return lines


def losses_text(table: NodeLosses, three_d: bool = False) -> str:
    """Source of ``AXQ_BRIDGES``, which returns the head loss per meter at every node as a friction coefficient (fixed form). The version for TELEMAC-3D (*three_d*) also returns the underside and the top of the deck above the node."""
    n = len(table)
    program, mesh = ("3D", "MESH=>MESH2D") if three_d else ("2D", "MESH")
    arguments = "CFBRDG,ZLBRDG,ZTBRDG,NDIM" if three_d else "CFBRDG,NDIM"
    heights = ("""      DOUBLE PRECISION, INTENT(INOUT) :: ZLBRDG(NDIM),ZTBRDG(NDIM)
""" if three_d else "")
    no_deck = ("""        ZLBRDG(N) = 1.D30
        ZTBRDG(N) = 1.D30
""" if three_d else "")
    deck = ("""          ZLBRDG(N) = LOWSTR(I)
          ZTBRDG(N) = TOPSTR(I)
""" if three_d else "")
    columns = list(zip(*table.values))
    data = _data("NODSTR", [str(i + 1) for i in table.node], 6)
    data += _data("KINSTR", [str(k) for k in table.kind], 20)
    for name, column in zip(("RATSTR", "LOWSTR", "TOPSTR", "CDSTR"), columns):
        data += _data(name, [_dbl(v) for v in column], 3)
    body = "\n".join(data)
    return f"""{MARKER} head loss of bridges and culverts
!     Written by aXqua (axqua.solvers.telemac.bridges) for TELEMAC-{program}.
!     CFBRDG is the head loss of decks, piers and crests as a friction
!     coefficient CF, so that 0.5*CF*U*|U|/H is the force per mass:
!     DECK : K = F/C**2 * T/H * (H/(H-T))**2, CF = K*H/L
!     PIER : CF = CD*D*HW/A
!     CREST: CF = K*H/L
!     T height of the deck in the water, L length along the flow,
!     HW height of the pier in the water, A area of its nodes.
!
      SUBROUTINE AXQ_BRIDGES({arguments})
!
      USE BIEF
      USE DECLARATIONS_SPECIAL
      USE DECLARATIONS_TELEMAC{program}, ONLY : H,ZF,{mesh}
!
      IMPLICIT NONE
!
      INTEGER, INTENT(IN) :: NDIM
      DOUBLE PRECISION, INTENT(INOUT) :: CFBRDG(NDIM)
{heights}!
      INTEGER, PARAMETER :: NSTR = {n}
      INTEGER I,N
      INTEGER NODSTR(NSTR),KINSTR(NSTR),LOCSTR(NSTR)
      DOUBLE PRECISION RATSTR(NSTR),LOWSTR(NSTR),TOPSTR(NSTR)
      DOUBLE PRECISION CDSTR(NSTR)
      DOUBLE PRECISION HN1,SURF,OPNG,THCK,TWET,RAMP,SHRE,FREE,RKSTR
      LOGICAL DEJA
      INTRINSIC MIN,MAX
      SAVE DEJA,LOCSTR
      DATA DEJA /.FALSE./
!     NODES OF THE WHOLE MESH, NOT OF A SUBDOMAIN
{body}
!
      IF(.NOT.DEJA) THEN
        DO I=1,NSTR
          LOCSTR(I) = GLOBAL_TO_LOCAL_POINT(NODSTR(I),MESH)
        ENDDO
        DEJA = .TRUE.
        WRITE(LU,*) 'AXQUA: HEAD LOSS OF BRIDGES, NODES: ',NSTR
      ENDIF
!
      DO N=1,NDIM
        CFBRDG(N) = 0.D0
{no_deck}      ENDDO
!
      DO I=1,NSTR
        N = LOCSTR(I)
        IF(N.LT.1.OR.N.GT.NDIM) CYCLE
        HN1 = H%R(N)
        IF(HN1.LT.1.D-3) CYCLE
        SURF = ZF%R(N) + HN1
        IF(KINSTR(I).EQ.{DECK_ROW}) THEN
          IF(SURF.LE.LOWSTR(I)) CYCLE
          OPNG = MAX(LOWSTR(I)-ZF%R(N),0.D0)
          THCK = TOPSTR(I) - MAX(LOWSTR(I),ZF%R(N))
          IF(THCK.LE.0.D0) CYCLE
          TWET = MIN(HN1-OPNG,THCK)
          RAMP = MAX(MIN({_dbl(FULL_THICKNESS)}*THCK,
     &                   {_dbl(FULL_OPENING)}*OPNG),1.D-3)
          SHRE = MIN((HN1-OPNG)/RAMP,1.D0)
          FREE = MAX(HN1-TWET,{_dbl(OPEN_SHARE)}*HN1)
          RKSTR = SHRE*CDSTR(I)*TWET/HN1*(HN1/FREE)**2
          CFBRDG(N) = CFBRDG(N) + RKSTR*HN1*RATSTR(I)
{deck}        ELSEIF(KINSTR(I).EQ.{PIER_ROW}) THEN
          CFBRDG(N) = CFBRDG(N)
     &      + RATSTR(I)*MAX(MIN(SURF,TOPSTR(I))-ZF%R(N),0.D0)
        ELSE
          CFBRDG(N) = CFBRDG(N) + RATSTR(I)*HN1
        ENDIF
      ENDDO
!
      RETURN
      END
"""


def dragfo_text() -> str:
    """Source of ``USER_DRAGFO``: the head loss for the finite elements (fixed form)."""
    return f"""{MARKER} head loss of bridges, finite elements
!     Written by aXqua (axqua.solvers.telemac.bridges). TELEMAC-2D adds
!     FUDRAG*U to the momentum equation and treats it implicitly
!     (VERTICAL STRUCTURES : YES). Without a bridge it is zero.
!
      SUBROUTINE USER_DRAGFO
     &(FUDRAG,FVDRAG)
!
      USE BIEF
      USE DECLARATIONS_SPECIAL
      USE DECLARATIONS_TELEMAC2D, ONLY : UN,VN,HN
!
      IMPLICIT NONE
!
      TYPE(BIEF_OBJ), INTENT(INOUT) :: FUDRAG,FVDRAG
!
      INTEGER N
      DOUBLE PRECISION UNORM
      INTRINSIC SQRT,MAX
!
      CALL AXQ_BRIDGES(FUDRAG%R,FUDRAG%DIM1)
      DO N=1,FUDRAG%DIM1
        IF(FUDRAG%R(N).GT.0.D0) THEN
          UNORM = SQRT(UN%R(N)**2+VN%R(N)**2)
          FUDRAG%R(N) = -0.5D0*FUDRAG%R(N)*UNORM/MAX(HN%R(N),1.D-3)
        ENDIF
        FVDRAG%R(N) = FUDRAG%R(N)
      ENDDO
!
      RETURN
      END
"""


def source_3d_text() -> str:
    """Source of ``USER_SOURCE`` of TELEMAC-3D: the same force as in 2D, spread over the height of the water (fixed form)."""
    return f"""{MARKER} head loss of bridges, TELEMAC-3D
!     Written by aXqua (axqua.solvers.telemac.bridges). The force on a
!     water column is that of TELEMAC-2D, 0.5*CF*UM**2 with the mean
!     velocity UM. Over the height it acts WDECK times stronger where
!     the deck is, so that the water passes below and above the deck.
!     S1U and S1V are implicit sinks: DU/DT = ... - S1U*U.
!
      SUBROUTINE USER_SOURCE
     & (S0U,S0V,S0W,S1U,S1V,S1W,
     &  UN3,VN3,WSN3,WN3,
     &  VOLU,VOLUN,T3,NPOIN3,NTRAC,LT,AT,DT,PRIVE,NONHYD,
     &  NPOIN2,NSCE,ISCE,KSCE,QSCE,USCE,VSCE,MAXSCE)
!
      USE BIEF
      USE DECLARATIONS_SPECIAL
      USE DECLARATIONS_TELEMAC3D, ONLY : Z,NPLAN
!
      IMPLICIT NONE
!
      INTEGER, INTENT(IN)           :: NPOIN3,NTRAC,LT,MAXSCE
      TYPE(BIEF_OBJ), INTENT(IN)    :: UN3,VN3,WSN3,WN3
      TYPE(BIEF_OBJ), INTENT(INOUT) :: S0U,S0V,S1U,S1V,S0W,S1W
      TYPE(BIEF_OBJ), INTENT(INOUT) :: T3
      TYPE(BIEF_OBJ), INTENT(IN)    :: VOLU,VOLUN,PRIVE
      DOUBLE PRECISION, INTENT(IN)  :: AT,DT
      LOGICAL, INTENT(IN)           :: NONHYD
      INTEGER, INTENT(IN)           :: NPOIN2,NSCE
      INTEGER, INTENT(IN)           :: ISCE(NSCE),KSCE(NSCE)
      DOUBLE PRECISION, INTENT(IN)  :: QSCE(NSCE)
      DOUBLE PRECISION, INTENT(IN)  :: USCE(NSCE),VSCE(NSCE)
!
      DOUBLE PRECISION, PARAMETER :: WDECK = {_dbl(DECK_WEIGHT)}
      INTEGER I,K,N
      DOUBLE PRECISION ZDOWN,ZUP,THICK,SHARE,SPEED,SUMU,SUMW,HTOT,COEF
      DOUBLE PRECISION, ALLOCATABLE :: CFB(:),ZLB(:),ZTB(:),WEI(:)
      SAVE CFB,ZLB,ZTB,WEI
      INTRINSIC MIN,MAX,SQRT
!
      IF(.NOT.ALLOCATED(CFB)) THEN
        ALLOCATE(CFB(NPOIN2),ZLB(NPOIN2),ZTB(NPOIN2),WEI(NPLAN))
      ENDIF
!
      CALL AXQ_BRIDGES(CFB,ZLB,ZTB,NPOIN2)
      CALL OS('X=0     ',X=S1U)
      CALL OS('X=0     ',X=S1V)
      S1U%TYPR = 'Q'
      S1V%TYPR = 'Q'
!
      DO I=1,NPOIN2
        IF(CFB(I).LE.0.D0) CYCLE
        SUMU = 0.D0
        SUMW = 0.D0
        HTOT = 0.D0
        DO K=1,NPLAN
          N = (K-1)*NPOIN2+I
          ZDOWN = Z(N)
          ZUP = Z(N)
          IF(K.GT.1) ZDOWN = 0.5D0*(Z(N)+Z(N-NPOIN2))
          IF(K.LT.NPLAN) ZUP = 0.5D0*(Z(N)+Z(N+NPOIN2))
          THICK = MAX(ZUP-ZDOWN,1.D-6)
          SHARE = MAX(MIN(ZUP,ZTB(I))-MAX(ZDOWN,ZLB(I)),0.D0)/THICK
          WEI(K) = 1.D0+(WDECK-1.D0)*MIN(SHARE,1.D0)
          SPEED = SQRT(UN3%R(N)**2+VN3%R(N)**2)
          SUMU = SUMU+SPEED*THICK
          SUMW = SUMW+WEI(K)*SPEED*THICK
          HTOT = HTOT+THICK
        ENDDO
        IF(SUMW.LE.1.D-9) CYCLE
        COEF = 0.5D0*CFB(I)*(SUMU/HTOT)**2/SUMW
        DO K=1,NPLAN
          N = (K-1)*NPOIN2+I
          S1U%R(N) = COEF*WEI(K)
          S1V%R(N) = S1U%R(N)
        ENDDO
      ENDDO
!
      RETURN
      END
"""


#: The lines of the generated ``CORVIS`` that add the head loss to the friction coefficient of a finite-volume run.
CORVIS_LINES = """\
!
!     HEAD LOSS OF BRIDGES: THE FINITE VOLUMES TAKE IT THROUGH CF, THE
!     FINITE ELEMENTS THROUGH USER_DRAGFO
!
      IF(EQUA(1:15).EQ.'SAINT-VENANT VF') THEN
        CALL AXQ_BRIDGES(T1%R,MIN(T1%DIM1,CF%DIM1))
        DO N=1,MIN(T1%DIM1,CF%DIM1)
          CF%R(N) = CF%R(N) + T1%R(N)
        ENDDO
      ENDIF
"""


def generated(cfg: Config) -> bool:
    """Whether the Fortran folder of the case holds the head loss that aXqua wrote: the steering file then needs the folder, and a finite-element run the keyword of the vertical structures."""
    return is_generated(Path(cfg.model_path(cfg.user_fortran_dir)) / LOSSES)


def write_routines(cfg: Config, mesh) -> Path | None:
    """Write the routines of the case's bridges into ``<model>/<user_fortran_dir>/``, or remove the generated ones of a case without any. Returns the folder where there are some."""
    folder = Path(cfg.model_path(cfg.user_fortran_dir))
    table = node_losses(cfg, mesh) if applies(cfg) else NodeLosses()
    if not len(table):
        for name in ROUTINES:
            if is_generated(folder / name):
                (folder / name).unlink()
        return None
    folder.mkdir(parents=True, exist_ok=True)
    if cfg.morphodynamics.enabled:
        log.warning("the case has a bridge and a movable bed: the scour that a pier, an "
                    "abutment or a deck under pressure causes is three-dimensional, and "
                    "TELEMAC-2D with GAIA does not compute it. With finite volumes, the "
                    "head loss of the bridge also enters the bed shear stress of GAIA.")
    for name, text in ((LOSSES, losses_text(table)), (DRAGFO, dragfo_text())):
        path = folder / name
        if path.exists() and not is_generated(path):
            raise ValueError(f"{path} is not aXqua's, and the bridge of this case needs a "
                             f"routine of this name. Move your own file away, or add the "
                             f"call of AXQ_BRIDGES to it and remove the bridge from the "
                             f"layer.")
        path.write_text(text, encoding="ascii")
    log.info("  head loss of %d structure(s) on %d nodes -> %s", len(set(table.owner)),
             len(table), folder / LOSSES)
    return folder


def mesh_of(geometry: str | Path):
    """The nodes, triangles and bed of a geometry file, as the functions here take a mesh."""
    from types import SimpleNamespace

    from axqua.core import selafin

    read = selafin.SelafinFile(geometry)
    frame = {k.strip().upper(): v for k, v in read.frame(0).items()}
    return SimpleNamespace(x=read.x, y=read.y, triangles=np.asarray(read.ikle),
                           bottom=np.asarray(frame["BOTTOM"], dtype=float))


def three_d_folder(cfg: Config, model: str | Path) -> str | None:
    """The ``FORTRAN FILE`` folder of a TELEMAC-3D run in *model*, or None when nothing has to be linked in.

    With a bridge in the case, that is :data:`FOLDER_3D`, written here: the head loss for TELEMAC-3D and a copy of the user's own routines in ``user_fortran``. The routines of 2D stay out of it, because they would not compile there. Without a bridge it is ``user_fortran`` where that folder holds something for TELEMAC-3D (:func:`axqua.solvers.telemac.turbulence_fortran.three_d_routines`).
    """
    import shutil

    from axqua.solvers.telemac.turbulence_fortran import generated_2d, three_d_routines

    model = Path(model)
    own = model / "user_fortran"
    target = model / FOLDER_3D
    table = node_losses(cfg, mesh_of(model / cfg.geometry_slf)) if applies(cfg) else NodeLosses()
    if not len(table):
        if is_generated(target / LOSSES):
            shutil.rmtree(target)
        return own.name if three_d_routines(own) else None
    # every check comes before the first change of the folder
    if target.exists() and not is_generated(target / LOSSES):
        raise ValueError(f"{target} exists and is not aXqua's. aXqua writes the head loss "
                         "of the bridges for TELEMAC-3D into a folder of this name.")
    mine = [path for path in (sorted(own.iterdir()) if own.is_dir() else ())
            if path.suffix.lower() in (".f", ".f90") and not path.name.startswith(".")
            and not generated_2d(path)]
    for path in mine:
        if path.name.lower() == SOURCE_3D:
            raise ValueError(f"{path} is a routine that the bridge of this case needs "
                             "itself in TELEMAC-3D. Move your own file away, or remove "
                             "the bridge from the layer.")
    if target.exists():
        shutil.rmtree(target)
    target.mkdir()
    for path in mine:
        shutil.copy2(path, target / path.name)
    (target / LOSSES).write_text(losses_text(table, three_d=True), encoding="ascii")
    (target / SOURCE_3D).write_text(source_3d_text(), encoding="ascii")
    log.info("  head loss of %d structure(s) for TELEMAC-3D -> %s", len(set(table.owner)), target)
    return target.name


# --------------------------------------------------------------------------- #
# the report of a run
# --------------------------------------------------------------------------- #

REPORT = "bridge-report.csv"
#: The water level of the report is the one that this share of the discharge stays below: the very highest node often is a single one in front of a pier or an abutment.
REPORT_SHARE = 0.95


def losses_at(table: NodeLosses, depth, bed) -> np.ndarray:
    """The friction coefficient that each row of *table* adds at its node, for the depth and the bed of all nodes: the formula of the generated routine."""
    if not len(table):
        return np.zeros(0)
    node, kind = np.asarray(table.node), np.asarray(table.kind)
    rate, low, top, loss = np.asarray(table.values, dtype=float).T
    h, z = np.asarray(depth, dtype=float)[node], np.asarray(bed, dtype=float)[node]
    k = np.zeros(len(node))
    deck, pier = kind == DECK_ROW, kind == PIER_ROW
    thickness = top[deck] - np.maximum(low[deck], z[deck])
    there = thickness > 0
    k[np.flatnonzero(deck)[there]] = deck_loss(
        h[deck][there], low[deck][there] - z[deck][there], thickness[there], 1.0) \
        * loss[deck][there] * h[deck][there] * rate[deck][there]
    k[pier] = rate[pier] * np.clip(np.minimum(z[pier] + h[pier], top[pier]) - z[pier], 0.0, None)
    crest = kind == CREST_ROW
    k[crest] = rate[crest] * h[crest]
    return np.where(h >= 1e-3, k, 0.0)


@dataclass
class BridgeState:
    """What the flow does at one bridge deck."""

    name: str
    underside: float
    top: float | None
    level: float                 # high water level at the deck (REPORT_SHARE) [m a.s.l.]
    clearance: float             # underside minus that level [m]; negative: under pressure
    pressure_share: float        # share of the discharge that passes where the water touches the deck
    overflow_depth: float        # that level above the top of the deck [m]
    discharge: float             # in the opening and above the deck [m3/s]
    head_loss: float             # of the deck and its piers, mean over the discharge [m]

    def summary(self) -> str:
        loss = f"the head loss of the bridge is {100 * self.head_loss:.1f} cm at {self.discharge:.1f} m3/s"
        if self.clearance > 0:
            return (f"{self.name}: free surface flow, the water stays {self.clearance:.2f} m "
                    f"below the deck; {loss}")
        text = (f"{self.name}: pressure flow, the water reaches {-self.clearance:.2f} m above the "
                f"underside, and {100 * self.pressure_share:.0f} % of the discharge passes where it "
                f"touches the deck; {loss}")
        if self.overflow_depth > 0:
            text += f"; the water flows {self.overflow_depth:.2f} m deep over the deck"
        return text


def report(cfg: Config, results, geometry=None, out: Path | None = None) -> list[BridgeState]:
    """The state of every bridge deck of the case in the last time step of *results*, written to ``bridge-report.csv`` in *out*."""
    from types import SimpleNamespace

    from axqua.solvers.telemac.backwater import _fields

    decks = [s for s in load_structures(cfg) if s.mode == CEILING] if applies(cfg) else []
    if not decks:
        return []
    x, y, tri, h, u, v, bed, _ = _fields(Path(results), None if geometry is None else Path(geometry))
    mesh = SimpleNamespace(x=x, y=y, triangles=np.asarray(tri), bottom=bed)
    level = logging.getLogger("axqua").level
    logging.getLogger("axqua").setLevel(logging.WARNING)      # the build said it all
    try:
        table = node_losses(cfg, mesh)
    finally:
        logging.getLogger("axqua").setLevel(level)
    areas = _node_areas(x, y, mesh.triangles)
    added = losses_at(table, h, bed)
    speed = np.hypot(u, v)
    node, names = np.asarray(table.node), np.asarray(table.owner)
    structures = load_structures(cfg)
    states = []
    for deck in decks:
        mine = (names == deck.name) & (np.asarray(table.kind) == DECK_ROW)
        if not mine.any():
            continue
        under = node[mine]
        wet = under[h[under] > cfg.wet_depth]
        if not wet.size:
            continue
        rate = np.asarray([r[0] for r, m in zip(table.values, mine) if m])[h[under] > cfg.wet_depth]
        # discharge of the area of a node over the length of the band along the flow
        q = h[wet] * speed[wet] * areas[wet] * rate
        # the banks and the abutments keep films of water that say nothing about the deck
        opening = bed[wet] < deck.z_low
        if not opening.any() or not q[opening].sum() > 0:
            continue
        q, surface = q[opening], bed[wet][opening] + h[wet][opening]
        order = np.argsort(surface)
        share = np.cumsum(q[order]) / q.sum()
        highest = float(surface[order][np.searchsorted(share, REPORT_SHARE)])
        touched = surface > deck.z_low
        parts = {deck.name} | {s.name for s in structures if s.is_drag
                               and s.polygon.intersects(deck.polygon)}
        rows = np.isin(names, list(parts))
        power = float((0.5 * added[rows] * speed[node[rows]] ** 3 * areas[node[rows]]).sum())
        total = float(q.sum())
        states.append(BridgeState(
            name=deck.name, underside=deck.z_low, top=deck.z_high, level=highest,
            clearance=deck.z_low - highest,
            pressure_share=float(q[touched].sum() / total),
            overflow_depth=0.0 if deck.z_high is None else max(0.0, highest - deck.z_high),
            discharge=total, head_loss=power / (9.81 * total)))
    for state in states:
        if state.clearance <= 0:
            surfaced.warning(
                "%s is under pressure: %s. The head loss rests on the discharge coefficient "
                "(structures.deck_coefficient or the column Coefficient). Where the bridge "
                "matters for the question of the study, compute it in three dimensions with "
                "OpenFOAM.", state.name, state.summary().split(": ", 1)[1])
    if states and out is not None:
        import csv

        with open(Path(out) / REPORT, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["bridge", "underside_m", "top_m", "water_level_m", "clearance_m",
                        "share_under_pressure", "depth_above_deck_m", "discharge_m3s", "head_loss_m"])
            for s in states:
                w.writerow([s.name, f"{s.underside:.3f}", "" if s.top is None else f"{s.top:.3f}",
                            f"{s.level:.3f}", f"{s.clearance:.3f}", f"{s.pressure_share:.3f}",
                            f"{s.overflow_depth:.3f}", f"{s.discharge:.3f}", f"{s.head_loss:.4f}"])
    return states
