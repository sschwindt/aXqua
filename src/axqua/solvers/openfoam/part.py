"""A part of the reach as the OpenFOAM model, with its boundaries taken from the 2D result.

TELEMAC computes the whole reach, and OpenFOAM a short part of it around a structure (``openfoam.roi``). The part has boundaries of its own: the places where the water of the 2D result crosses its outline. :func:`crossings` finds them and reads the discharge and the water level there, and :func:`with_own_boundaries` gives them to a build. They are read again at every build, so they follow the discharge of the 2D result, also in a calibration at several discharges. A case that names its own lines (``openfoam.liquid_boundaries``) keeps them.

The outline has to cross the flow where it is calm and goes one way. Where water enters and leaves side by side, the outline cuts through an eddy, and the build says so.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from axqua.core import errors

log = logging.getLogger("axqua")

#: File in the folder of the model with the lines that were found, for a look in QGIS.
LINES_FILE = "part-boundaries.gpkg"
#: A crossing with a smaller share of the discharge through the part is joined with its neighbor, or stays a wall.
MIN_SHARE = 0.01
#: Difference between what enters and what leaves, as a share, above which the build warns.
BALANCE_TOLERANCE = 0.05
#: The discharge through a line is the mean over this many node distances of the 2D result on both sides of it. On the Isar reach, the discharge through single lines across the channel scattered by 2 % (5 % at most) from place to place, and the mean over this band by 1 %.
_SMOOTH = 3.0
#: A point closer to the inflow or the outflow of the part than this many node distances of the 2D result says what the boundary prescribes.
MIN_NODES = 15
#: Points of the 2D result within this many meters and node distances of the outline are used.
_BAND = 6.0


@dataclass(frozen=True)
class Crossing:
    """One place where the water of the 2D result crosses the outline of the part."""

    kind: str                # inflow | outflow
    discharge: float         # m3/s, positive
    level: float             # water level [m a.s.l.], the mean weighted with the discharge
    depth: float             # mean depth [m]
    width: float             # m along the outline
    line: object             # LineString along the outline


@dataclass
class Part:
    """A part of the reach: its outline and where the water of the 2D result crosses it."""

    outline: object                                # Polygon
    crossings: list[Crossing]
    left_out: list[Crossing]                       # of water that dry ground separates from the main flow
    upstream: float | None = None                  # m from the structures, where the outline was drawn around them
    downstream: float | None = None

    @property
    def cuts_an_eddy(self) -> bool:
        """Whether water enters and leaves side by side somewhere."""
        return any(a.kind != b.kind and a.line.distance(b.line) < 1e-6 for i, a in enumerate(self.crossings) for b in self.crossings[i + 1:])


def _signed_runs(q: np.ndarray, wet: np.ndarray) -> list[np.ndarray]:
    """The indices of neighboring wet segments with one direction of flow, on a closed ring."""
    sign = np.where(wet, np.where(q >= 0, 1, -1), 0)
    if not wet.any():
        return []
    change = np.flatnonzero(sign != np.roll(sign, 1))
    start = int(change[0]) if change.size else 0
    order = np.roll(np.arange(sign.size), -start)
    cuts = np.flatnonzero(np.diff(sign[order]) != 0) + 1
    return [run for run in np.split(order, cuts) if sign[run[0]]]


def _join_small(runs: list[np.ndarray], q: np.ndarray, least: float) -> list[np.ndarray]:
    """Runs with a discharge below *least* joined with a neighboring run, the smallest first; one without a neighbor is dropped."""
    runs = list(runs)
    n = q.size
    while runs:
        flows = np.array([abs(q[run].sum()) for run in runs])
        small = int(np.argmin(flows))
        if flows[small] >= least:
            break
        run = runs.pop(small)
        before = next((i for i, other in enumerate(runs) if (other[-1] + 1) % n == run[0]), None)
        after = next((i for i, other in enumerate(runs) if (run[-1] + 1) % n == other[0]), None)
        if before is None and after is None:
            continue
        if before is not None and after is not None and before != after:
            runs[before] = np.concatenate([runs[before], run, runs[after]])
            runs.pop(after)
        elif before is not None:
            runs[before] = np.concatenate([runs[before], run])
        else:
            runs[after] = np.concatenate([run, runs[after]])
    return sorted(runs, key=lambda run: int(run[0]))


def crossings(state, outline, *, wet_depth: float = 0.01, step: float = 0.25) -> list[Crossing]:
    """Where the water of the 2D result *state* crosses the polygon *outline*, along its edge.

    The outline is divided into segments of at most *step* meters. The step does not follow the cell size of the OpenFOAM model, so that all meshes of a convergence study get the same discharge. The depth times the velocity of the 2D result is interpolated to their centers, and its component across the segment is summed up over every stretch with one direction of flow. It is the mean over some node distances on both sides of the line, because the discharge through a single line scatters.
    """
    import shapely
    from scipy.interpolate import LinearNDInterpolator
    from shapely.geometry import LineString
    from shapely.geometry.polygon import orient

    ring = orient(outline).exterior                        # counterclockwise: outside is on the right
    n = max(int(np.ceil(ring.length / step)), 8)
    xy = shapely.get_coordinates(shapely.line_interpolate_point(ring, np.linspace(0.0, ring.length, n + 1)))
    middle, along = (xy[1:] + xy[:-1]) / 2.0, np.diff(xy, axis=0)
    length = np.hypot(*along.T)
    normal = np.column_stack([along[:, 1], -along[:, 0]]) / np.maximum(length, 1e-12)[:, None]

    nodes = np.column_stack([state.x, state.y])
    spacing = float(np.median(state.tree.query(nodes[:: max(len(nodes) // 2000, 1)], k=2)[0][:, 1]))
    near = shapely.dwithin(shapely.points(nodes), ring, max(_BAND * spacing, 2.0 * step))
    if near.sum() < 4:
        return []
    origin = nodes[near].mean(axis=0)
    depth = np.maximum(np.asarray(state.depth, float), 0.0)
    values = np.column_stack([depth, depth * state.u, depth * state.v])[near]
    field = LinearNDInterpolator(nodes[near] - origin, values)
    band = np.array([field(middle - origin + shift * normal) for shift in np.linspace(-_SMOOTH, _SMOOTH, 7) * spacing])
    inside = np.isfinite(band)                             # a line at the edge of the 2D model has water on one side only
    on_line = np.nan_to_num(band[len(band) // 2, :, 0])
    h, qx, qy = (np.where(inside, band, 0.0).sum(axis=0) / np.maximum(inside.sum(axis=0), 1)).T
    q = (qx * normal[:, 0] + qy * normal[:, 1]) * length
    wet = h > wet_depth
    q = np.where(wet, q, 0.0)
    through = 0.5 * np.abs(q).sum()
    if through <= 0.0:
        return []

    from scipy.spatial import cKDTree

    wet_nodes = near & (depth > wet_depth)
    level = np.asarray(state.surface, float)[wet_nodes][cKDTree(nodes[wet_nodes]).query(middle)[1]]
    found = []
    for run in _join_small(_signed_runs(q, wet), q, MIN_SHARE * through):
        flow = float(q[run].sum())
        weight = np.maximum(q[run] * np.sign(flow), 0.0)
        water = np.where(on_line[run] > wet_depth, length[run], 0.0)
        width = float(water.sum())
        found.append(Crossing(
            kind="outflow" if flow > 0 else "inflow", discharge=abs(flow),
            level=float(np.average(level[run], weights=weight)),
            depth=float((on_line[run] * water).sum() / max(width, 1e-9)), width=width,
            line=LineString(np.vstack([xy[run], xy[run[-1] + 1]]))))
    return found


def _lines_at_the_edge(cfg, outline, tolerance: float) -> bool:
    """Whether the outline leaves every inflow and outflow line of the case at its edge, so that these lines serve the part as well."""
    from axqua.core.boundaries import liquid_line_details, liquid_lines

    if cfg.boundaries.liquid_boundaries is None:
        return False
    details = liquid_line_details(cfg)
    lines = [d["geom"] for d in details] if details else list(liquid_lines(cfg).values())
    return bool(lines) and all(line.interpolate(0.5, normalized=True).distance(outline.exterior) <= tolerance for line in lines)


def water_inside(cfg, state, outline):
    """The area inside *outline* that the OpenFOAM model covers: one connected piece, the water with the largest flow."""
    from axqua.solvers.openfoam import mesh as ofmesh

    return ofmesh._domain_polygon(cfg, state, domain=cfg.openfoam.domain, wet_margin=ofmesh.resolve_margin(cfg, state),
                                  wet_depth=cfg.wet_depth, roi=outline)[0]


def inside(cfg, state, outline) -> Part:
    """The :class:`Part` inside the polygon *outline*. The OpenFOAM model is one connected mesh, so only the water with the largest flow belongs to it where dry ground divides the outline."""
    found = crossings(state, outline, wet_depth=cfg.wet_depth)
    footprint = water_inside(cfg, state, outline)
    own = [c.line.interpolate(0.5, normalized=True).distance(footprint) < 1.0 for c in found]
    return Part(outline, [c for c, keep in zip(found, own) if keep], [c for c, keep in zip(found, own) if not keep])


def describe(found: list[Crossing]) -> list[str]:
    """One sentence per crossing."""
    return [f"{c.kind} of {c.discharge:.4g} m3/s over {c.width:.1f} m, {c.depth:.2f} m deep, water level {c.level:.3f} m" for c in found]


def write_lines(found: list[Crossing], path: Path, epsg: int) -> Path:
    """The crossings as a layer with the columns of the liquid boundaries, the inflows first."""
    import geopandas as gpd

    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    gpd.GeoDataFrame(
        {"Name": [f"{c.kind} {i}" for i, c in _numbered(found)], "Type (inflow/outflow)": [c.kind for c in found],
         "Target flow": [c.discharge for c in found], "Water level": [c.level for c in found]},
        geometry=[c.line for c in found], crs=f"EPSG:{epsg}").to_file(path, driver="GPKG", layer="liquid-boundaries")
    return path


def inflow_of(folder: str | Path) -> float | None:
    """The discharge [m3/s] that enters the part built in *folder*, or None where the model there is no part with boundaries from the 2D result."""
    path = Path(folder) / LINES_FILE
    if not path.is_file():
        return None
    import geopandas as gpd

    lines = gpd.read_file(path)
    return float(lines.loc[lines["Type (inflow/outflow)"] == "inflow", "Target flow"].sum())


def _numbered(found: list[Crossing]):
    count = {"inflow": 0, "outflow": 0}
    for crossing in found:
        count[crossing.kind] += 1
        yield count[crossing.kind], crossing


def usable_points(cfg, state, xy, *, distance: float | None = None) -> np.ndarray:
    """Which of the points *xy* a model of a part of the reach can be judged at, as a boolean array.

    They lie in the area the model covers (the water of the part and the margin beside it) and at least *distance* meters from where the water enters and leaves, by default 15 node distances of the 2D result (the user's rule of 2026-11-04 for the TELEMAC model, :data:`axqua.bayescal.MIN_BOUNDARY_NODES`). Every point is usable where the model is the whole reach.
    """
    import shapely

    from axqua.solvers.openfoam import mesh as ofmesh

    xy = np.asarray(xy, float).reshape(-1, 2)
    if not cfg.openfoam.roi or not len(xy):
        return np.ones(len(xy), dtype=bool)
    outline, _ = ofmesh._openfoam_roi(cfg)
    if state is None:
        return shapely.contains_xy(outline, *xy.T)
    keep = shapely.contains_xy(water_inside(cfg, state, outline), *xy.T)
    if distance is None:
        distance = MIN_NODES * state.node_spacing
    for piece in getattr(outline, "geoms", [outline]):
        for end in crossings(state, piece, wet_depth=cfg.wet_depth):
            keep &= shapely.distance(end.line, shapely.points(xy)) >= distance
    return keep


def study_points(cfg, state, n: int = 40) -> np.ndarray:
    """Where the mesh study compares the levels of a model of a part of the reach.

    The measurement points inside the part, and points along the channel where fewer than three of them are usable (:func:`usable_points`). No point stands in a pier or another solid structure. The distance from the inflow and the outflow is cut to a quarter of the part.
    """
    import shapely

    from axqua.convergence import measured_positions
    from axqua.core.geodata import dataset
    from axqua.core.structures import SOLID, load_structures

    solids = shapely.union_all([s.polygon for s in load_structures(cfg) if s.mode == SOLID])

    def free(xy):
        return xy[~shapely.dwithin(shapely.points(xy), solids, 1e-6) & (state.depth[state.tree.query(xy)[1]] > cfg.wet_depth)] if len(xy) else xy

    measured = measured_positions(cfg)
    usable = free(measured[usable_points(cfg, state, measured)])
    if len(usable) >= 3:
        log.info("mesh convergence: %d of %d measurement points lie in the part of the reach that OpenFOAM computes", len(usable), len(measured))
        return usable
    from axqua.solvers.openfoam import mesh as ofmesh

    outline, _ = ofmesh._openfoam_roi(cfg)
    if cfg.geodata.channel_centerline is not None:
        water = water_inside(cfg, state, outline)             # not the outline: its longest branch may be a side channel the model leaves out
        axis = max((line.intersection(water) for line in dataset(cfg)._centerlines()), key=lambda line: line.length)
        axis = max(getattr(axis, "geoms", [axis]), key=lambda line: line.length)
        if axis.length > 0:
            end = min(MIN_NODES * state.node_spacing, 0.25 * axis.length)
            along = shapely.get_coordinates(shapely.line_interpolate_point(axis, end + (np.arange(n) + 0.5) / n * (axis.length - 2.0 * end)))
            points = free(along[usable_points(cfg, state, along, distance=0.0)])
            if len(points) >= 3:
                log.info("mesh convergence: %d points along the centerline of the part, %.0f m from its ends", len(points), end)
                return points
    nodes = np.column_stack([state.x, state.y])
    inside_it = nodes[shapely.contains_xy(outline, *nodes.T)]
    size = np.sqrt(outline.area)
    for distance in (MIN_NODES * state.node_spacing, 0.1 * size, 0.0):
        points = free(inside_it[usable_points(cfg, state, inside_it, distance=distance)])
        if len(points) >= 3:
            return points[np.unique(np.linspace(0, len(points) - 1, n).astype(int))]
    raise errors.GeodataError("no water of the 2D result lies in the outline of the OpenFOAM model", subject="openfoam.roi",
                              remedy="Draw the outline so that it crosses the channel above and below the structure.")


def find(cfg, state) -> Part | None:
    """The :class:`Part` that *cfg* computes with OpenFOAM, or None where it computes the whole reach or has lines of its own."""
    from axqua.solvers.openfoam import mesh as ofmesh

    of = cfg.openfoam
    if not of.roi or of.liquid_boundaries or state is None:
        return None
    outline, _ = ofmesh._openfoam_roi(cfg)
    if outline.geom_type != "Polygon":
        raise errors.GeodataError(
            "the outline of the OpenFOAM model has several parts", subject="openfoam.roi",
            remedy="Draw one polygon around the structure and the channel above and below it.")
    if _lines_at_the_edge(cfg, outline, ofmesh.liquid_line_tolerance(cfg, ofmesh.plan_spacing(cfg))):
        return None
    return inside(cfg, state, outline)


def with_own_boundaries(cfg, state, folder: str | Path, notes: list[str]):
    """*cfg* with the inflow and outflow lines of the part and their discharges and water levels, read off *state*; *cfg* itself where the model is the whole reach or the case names its own lines. What was found is added to *notes*."""
    part = find(cfg, state)
    if part is None:
        (Path(folder) / LINES_FILE).unlink(missing_ok=True)      # of an earlier build as a part
        return cfg
    found = part.crossings
    entering = sum(c.discharge for c in found if c.kind == "inflow")
    leaving = sum(c.discharge for c in found if c.kind == "outflow")
    if not entering or not leaving:
        raise errors.GeodataError(
            "the water of the 2D result does not flow through the outline of the OpenFOAM model"
            + (f" ({'; '.join(describe(found))})" if found else ""), subject="openfoam.roi",
            remedy="Draw the outline so that it crosses the channel above and below the structure.")
    if cfg.openfoam.outflow_boundary == "rating-curve":
        raise errors.ConfigError(
            "the outflow of a part of the reach has the water level of the 2D result, and the stage-discharge relation of the case belongs to another place",
            subject="openfoam.outflow_boundary", remedy="Set 'Outflow boundary' to level, or remove the outline of the OpenFOAM model.")
    notes.append("the model is a part of the reach, and its boundaries come from the 2D result: " + "; ".join(describe(found)))
    difference = entering - leaving
    if abs(difference) > BALANCE_TOLERANCE * max(entering, leaving):
        text = (f"in the 2D result, {entering:.4g} m3/s enter this part and {leaving:.4g} m3/s leave it: the 2D simulation is not steady there, the part contains an exchange with the ground, or the outline crosses the flow at a narrow angle")
        log.warning("%s", text)
        notes.append(text)
    if part.left_out:
        text = "dry ground separates this water from the main flow in the outline, so it is not part of the model: " + "; ".join(describe(part.left_out))
        log.info("%s", text)
        notes.append(text)
    if part.cuts_an_eddy:
        text = "water enters and leaves the part side by side, so the outline cuts through an eddy: move it to a place where all water flows in one direction"
        log.warning("%s", text)
        notes.append(text)
    found.sort(key=lambda c: c.kind != "inflow")            # stable, so each kind keeps its order
    out = copy.copy(cfg)
    out.openfoam = copy.copy(cfg.openfoam)
    out.openfoam.liquid_boundaries = write_lines(found, Path(folder) / LINES_FILE, cfg.crs_epsg)
    if out.openfoam.outlet_stage is None:
        out.openfoam.outlet_stage = {f"outlet-{i}": c.level for i, c in _numbered(found) if c.kind == "outflow"}
    # the discharges are those of the 2D result at this situation already
    out.situation_discharge = None
    return out


# --------------------------------------------------------------------------- #
# an outline around the structures
# --------------------------------------------------------------------------- #


def _cut(piece, axis, station: float, keep):
    """The part of the polygon *piece* that contains *keep*, after a cut across the channel at *station* of its *axis*; *piece* itself where the axis ends before."""
    from shapely.affinity import scale
    from shapely.geometry import LineString
    from shapely.ops import split

    if not 0.0 < station < axis.length:
        return piece
    at = axis.interpolate(station)
    a, b = axis.interpolate(max(station - 2.0, 0.0)), axis.interpolate(min(station + 2.0, axis.length))
    across = np.array([a.y - b.y, b.x - a.x]) / max(a.distance(b), 1e-9)
    reach = piece.length
    line = LineString([np.array([at.x, at.y]) - reach * across, np.array([at.x, at.y]) + reach * across]).intersection(piece)
    if line.is_empty:
        return piece
    chord = min(getattr(line, "geoms", [line]), key=lambda part_of_line: part_of_line.distance(at))
    pieces = split(piece, scale(chord, 1.001, 1.001)).geoms
    return next((p for p in pieces if p.contains(keep.representative_point())), piece)


def around_structures(cfg, state, *, upstream: float | None = None, downstream: float | None = None) -> Part:
    """A :class:`Part` of the reach around the structures of the case.

    The model area is cut across the channel *upstream* and *downstream* [m] of the structures, measured along the centerline. Left open, both are 20 times the water depth or twice the width of the channel beside the structures, whichever is larger, and grow in steps of a quarter, up to twice as long, where the cut would go through an eddy.
    """
    from shapely.ops import unary_union

    from axqua.core.geodata import dataset
    from axqua.core.structures import PIPE, load_structures

    drawn = [s.polygon for s in load_structures(cfg) if s.mode != PIPE]
    if not drawn:
        raise errors.ConfigError(
            "the case has no structure to draw an outline around", subject="geodata.structures",
            remedy="Draw the structures first (button Draw beside the setting Structures), or draw the outline yourself.")
    if cfg.geodata.channel_centerline is None:
        raise errors.ConfigError(
            "the outline is cut across the channel, for which the case needs the channel centerline", subject="geodata.channel_centerline",
            remedy="Select the channel centerline on the page Geodata, or draw the outline yourself.")
    if state is None:
        raise errors.ConfigError(
            "the length of the part follows from the flow of the 2D result, which this case does not have yet", subject="openfoam.roi",
            remedy="Run the steady 2D simulation first, or draw the outline yourself.")
    import shapely

    group, area = unary_union(drawn), dataset(cfg).roi_polygon()
    axis = dataset(cfg).centerline_at(group)
    stations = shapely.line_locate_point(axis, shapely.points(shapely.get_coordinates(group)))
    first, last = float(stations.min()), float(stations.max())
    nodes = shapely.points(state.x, state.y)
    beside = (state.depth > cfg.wet_depth) & shapely.dwithin(nodes, shapely.ops.substring(axis, max(first - 10.0, 0.0), min(last + 10.0, axis.length)), 15.0)
    if not beside.any():
        raise errors.GeodataError("no water of the 2D result reaches the structures", subject="geodata.structures",
                                  remedy="Check the position of the structures against the result of the steady 2D simulation.")
    depth = float(np.percentile(state.depth[beside], 95))
    middle = (first + last) / 2.0
    sides = _cut(_cut(area, axis, middle - 1.0, axis.interpolate(middle)), axis, middle + 1.0, axis.interpolate(middle))
    wide = [c.width for c in inside(cfg, state, sides).crossings]
    length = float(np.ceil(max(20.0 * depth, 2.0 * max(wide, default=0.0)) / 5.0) * 5.0)

    a, b = axis.interpolate(max(middle - 2.0, 0.0)), axis.interpolate(min(middle + 2.0, axis.length))
    forward = float(np.median(state.u[beside])) * (b.x - a.x) + float(np.median(state.v[beside])) * (b.y - a.y) >= 0.0
    best = None
    for factor in (1.0, 1.25, 1.5, 1.75, 2.0):
        up = upstream if upstream is not None else factor * length
        down = downstream if downstream is not None else factor * length
        before, after = (up, down) if forward else (down, up)
        outline = _cut(_cut(area, axis, first - before, group), axis, last + after, group)
        part = inside(cfg, state, outline)
        part.upstream, part.downstream = up, down
        if not part.cuts_an_eddy:
            return part
        best = best or part
        if upstream is not None and downstream is not None:
            break
    return best


__all__ = ["Crossing", "LINES_FILE", "Part", "around_structures", "crossings", "describe", "find", "inflow_of", "inside", "with_own_boundaries", "write_lines"]
