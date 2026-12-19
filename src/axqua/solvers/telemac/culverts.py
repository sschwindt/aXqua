"""Culverts narrower than the mesh, with TELEMAC's own culvert function.

A culvert under a road embankment is often narrower than one cell, so the mesh cannot resolve its opening. TELEMAC joins two nodes instead: it takes the discharge at the inlet from the water levels at both ends and adds it at the outlet. aXqua writes the file for it (``CULVERTS DATA FILE``) from the lines of the structures layer (:data:`axqua.core.structures.PIPE`). The function exists in TELEMAC-2D with both kernels and in TELEMAC-3D.

One node for each end is not enough: the water level dips at a single node that loses the whole discharge, and the culvert then conveys far less than its law gives for the water levels around it (55 % in a flume with cells of 1.5 m, 98 % with six nodes). So each end is a group of nodes, and the opening is divided among the pairs.

The second law of TELEMAC (``OPTION FOR CULVERTS : 2``, after Bodhaine, 1968) is used, because its discharge is continuous from free surface flow to a full pipe. The first law drops to zero where the inlet just fills. For a circular section the second law jumps as well, so a pipe is written as a rectangle with the same height, the same full area and the same friction loss when it flows full.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from axqua.config import Config
from axqua.core.structures import PIPE, blanking_area, covered_mask, load_structures

log = logging.getLogger("axqua")

FILE = "culverts.txt"
REPORT = "culvert-report.csv"
MARKER = "aXqua generated: culverts."
#: Share of the new discharge in each time step: TELEMAC's own value against eddies and oscillations at the two nodes.
RELAXATION = 0.2
#: An end of the culvert may lie this many cells away from the node that stands for it.
REACH_CELLS = 2.0
#: Most node pairs of one culvert (each is one line of the file and of the listing).
MAX_PAIRS = 24


@dataclass
class Culvert:
    """One culvert as a rectangle, between two groups of nodes of the mesh (0-based, joined in pairs)."""

    name: str
    nodes: tuple[tuple[int, ...], tuple[int, ...]]
    inverts: tuple[float, float]    # [m a.s.l.]
    width: float                    # of the rectangle [m]
    height: float                   # [m]
    length: float                   # [m]
    manning: float                  # of the rectangle
    coefficient: float              # C = 1/sqrt(entrance + exit loss)
    direction: float                # from the first to the second end [degrees]

    @property
    def losses(self) -> tuple[float, float]:
        """Loss coefficients of the entrance and the exit. The exit loses the whole velocity head."""
        return max(1.0 / self.coefficient ** 2 - 1.0, 0.0), 1.0

    def strip(self) -> tuple[float, float]:
        """Width and Manning coefficient of the part of one pair: an equal share of the opening, with the friction loss of the whole one (a narrow strip has a smaller hydraulic radius)."""
        width = self.width / len(self.nodes[0])
        ratio = (width * (self.width + self.height)) / (self.width * (width + self.height))
        return width, self.manning * ratio ** (2.0 / 3.0)

    def lines(self) -> list[str]:
        """The lines of the culvert in TELEMAC's file (:data:`COLUMNS`), one for each pair."""
        entrance, leaving = self.losses
        width, manning = self.strip()
        values = (*(f"{v:.5f}" for v in (entrance, entrance, leaving, leaving, width, self.height)),
                  0, "0.0", *(f"{z:.4f}" for z in self.inverts),
                  # no valve; flow type 5 (short culvert) off, which would jump to type 6
                  "0.0", "0.0", "0.0", "1.0", "0.0",
                  f"{self.height:.5f}", f"{manning:.6f}", f"{self.length:.3f}", 0,
                  "0.0", "0.0", f"{self.direction:.3f}", f"{self.direction:.3f}", 0)
        rest = " ".join(str(v) for v in values)
        return [f"{i + 1} {j + 1} {rest}" for i, j in zip(*self.nodes)]


COLUMNS = ("I1 I2 CE1 CE2 CS1 CS2 LRG HAUT1 CLP LBUS Z1 Z2 CV C56 CV5 C5 CT HAUT2 FRIC LENGTH "
           "CIRC D1 D2 A1 A2 AA")


def rectangle(diameter: float, manning: float) -> tuple[float, float, float]:
    """Width, height and Manning coefficient of the rectangle that stands for a pipe: the same height and full area, and the same friction loss in full flow."""
    width = math.pi * diameter / 4.0
    ratio = (width * diameter / (2.0 * (width + diameter))) / (diameter / 4.0)
    return width, diameter, manning * ratio ** (2.0 / 3.0)


def discharge(culvert: Culvert, upstream: float, downstream: float) -> tuple[float, str]:
    """Discharge [m3/s] and kind of flow for the water levels at both ends (positive from the first to the second): TELEMAC's second law as it is used here."""
    if upstream < downstream:
        q, kind = discharge(replace(culvert, inverts=culvert.inverts[::-1]), downstream, upstream)
        return -q, kind
    z1, z2 = culvert.inverts
    if upstream <= max(z1, z2):
        return 0.0, "dry"
    b, d = culvert.width, culvert.height
    middle = 0.5 * (z1 + z2)

    def flow(area, head, radius):
        friction = 19.62 * culvert.length * culvert.manning ** 2 / radius ** (4.0 / 3.0)
        return area * math.sqrt(19.62 * max(head, 0.0) / (sum(culvert.losses) + friction))

    h1, h2 = upstream - z1, downstream - z2
    full = b * d / (2.0 * (b + d))
    if h1 < 1.5 * d and h2 <= d:
        if h2 > 2.0 / 3.0 * h1:
            mean = 0.5 * (upstream + downstream) - middle
            return flow(b * max(downstream - middle, 0.0), upstream - downstream,
                        mean * b / (2 * mean + b)), "free surface"
        depth = upstream - middle
        mean = 5.0 / 6.0 * depth
        return flow(b * 2.0 / 3.0 * depth, depth / 3.0, mean * b / (2 * mean + b)), "free surface"
    if h2 <= d:
        head = upstream - (z2 + d)
        return flow(b * d, head if head > 0 else upstream - downstream, full), "full, free outlet"
    return flow(b * d, upstream - downstream, full), "full, submerged outlet"


def _boundary_nodes(triangles) -> np.ndarray:
    edges = np.sort(np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]]), axis=1)
    unique, count = np.unique(edges, axis=0, return_counts=True)
    return np.unique(unique[count == 1])


def find(cfg: Config, mesh) -> list[Culvert]:
    """The culverts of the case on *mesh* (``x``, ``y``, ``triangles``, ``bottom``)."""
    from scipy.spatial import cKDTree

    if cfg.geodata.structures is None or not cfg.structures.enabled:
        return []
    structures = load_structures(cfg)
    pipes = [s for s in structures if s.mode == PIPE]
    if not pipes:
        return []
    xy, triangles = np.column_stack([mesh.x, mesh.y]), np.asarray(mesh.triangles)
    bed = np.asarray(mesh.bottom, dtype=float)
    usable = np.ones(len(xy), dtype=bool)
    usable[_boundary_nodes(triangles)] = False
    others = [s for s in structures if s.mode != PIPE]
    if others:
        usable &= ~covered_mask(others, xy, triangles=triangles, min_area=blanking_area(cfg))
    index = np.flatnonzero(usable)
    tree = cKDTree(xy[index])
    corners = xy[triangles]
    sides = np.linalg.norm(corners - np.roll(corners, 1, axis=1), axis=2)
    cell = np.zeros(len(xy))
    np.maximum.at(cell, triangles.ravel(), np.repeat(sides.max(axis=1), 3))

    found = []
    for pipe in pipes:
        ends = [np.asarray(pipe.spine.coords[k][:2], dtype=float) for k in (0, -1)]
        manning = float(cfg.structures.culvert_manning)
        if pipe.height is None:
            width, height, manning = rectangle(pipe.width, manning)
        else:
            width, height = pipe.width, pipe.height
        groups, inverts = [], []
        for end, word in zip(ends, ("first", "last")):
            distance, nearest = tree.query(end)
            size = float(cell[index[nearest]])
            if distance > REACH_CELLS * size:
                raise ValueError(
                    f"culvert {pipe.name!r}: no open ground of the mesh near the {word} point of its "
                    f"line ({end[0]:.1f}, {end[1]:.1f}). Draw the line from the water on one side of "
                    "the embankment to the water on the other side, inside the model outline.")
            near = index[tree.query_ball_point(end, max(size, distance * 1.001))]
            # the deepest node beside the end: the ones at the foot of an embankment lie on its slope
            deepest = int(near[np.argmin(bed[near])])
            inverts.append(float(bed[deepest]) if pipe.z_low is None else float(pipe.z_low))
            group = index[tree.query_ball_point(xy[deepest], max(size, pipe.width))]
            group = group[(bed[group] <= inverts[-1] + 0.5 * height) | (group == deepest)]
            order = np.argsort(np.linalg.norm(xy[group] - xy[deepest], axis=1), kind="stable")
            groups.append(group[order][:MAX_PAIRS])
        if set(groups[0]) & set(groups[1]):
            raise ValueError(f"culvert {pipe.name!r} is too short for the cells of the mesh: both ends "
                             "fall on the same nodes. Refine the mesh around it.")
        count = min(len(g) for g in groups)
        along = (ends[1] - ends[0]) / np.linalg.norm(ends[1] - ends[0])
        # joined in their order across the culvert, so that no pair crosses another
        nodes = tuple(tuple(int(n) for n in g[:count][np.argsort(xy[g[:count]] @ [-along[1], along[0]],
                                                                  kind="stable")]) for g in groups)
        one = Culvert(
            pipe.name, nodes, tuple(inverts), width, height, float(pipe.spine.length), manning,
            cfg.structures.deck_coefficient if pipe.coefficient is None else pipe.coefficient,
            math.degrees(math.atan2(ends[1][1] - ends[0][1], ends[1][0] - ends[0][0])))
        _check(pipe, one, xy, bed, cell)
        found.append(one)
    return found


def _check(pipe, culvert: Culvert, xy, bed, cell) -> None:
    """Say what was found, and warn about what the user should look at."""
    from scipy.spatial import cKDTree

    log.info("  %s: inverts %.2f and %.2f m a.s.l., discharge coefficient %.2f, Manning %.3f, "
             "%d node(s) at each end", pipe.summary(), *culvert.inverts, culvert.coefficient,
             culvert.manning, len(culvert.nodes[0]))
    stations = np.linspace(0.0, pipe.spine.length, 41)
    points = np.array([pipe.spine.interpolate(s).coords[0][:2] for s in stations])
    ridge = float(bed[cKDTree(xy).query(points)[1]].max())
    roof = max(culvert.inverts) + culvert.height
    if ridge < roof:
        log.warning("%s: the ground along the culvert reaches %.2f m a.s.l., which is below its roof "
                    "(%.2f m). Water then also flows where the embankment should be. Draw the "
                    "embankment as a structure with its crest level if the terrain model does not "
                    "contain it.", pipe.name, ridge, roof)
    for group, invert in zip(culvert.nodes, culvert.inverts):
        node = min(group, key=lambda n: bed[n])
        if bed[node] > invert + 0.5 * culvert.height:
            log.warning("%s: the bed at node %d (%.2f m a.s.l.) lies more than half the height of the "
                        "culvert above its invert (%.2f m), so water enters later than in reality. "
                        "Check the terrain model at the opening.", pipe.name, node + 1, bed[node],
                        invert)
        if culvert.width > 3.0 * cell[node]:
            log.warning("%s: the culvert is wider than three cells. Draw it as a polygon with its "
                        "underside (a deck), so that the mesh resolves the opening.", pipe.name)
            break


def is_generated(path: str | Path) -> bool:
    path = Path(path)
    if not path.is_file():
        return False
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.readline().startswith(MARKER)


def write_file(cfg: Config, mesh, model: str | Path | None = None) -> Path | None:
    """Write the culvert file of the case into *model* (its model folder by default), or remove the one of a case without culverts."""
    path = Path(cfg.model_dir if model is None else model) / FILE
    found = find(cfg, mesh)
    if not found:
        if is_generated(path):
            path.unlink()
        return None
    if path.exists() and not is_generated(path):
        raise ValueError(f"{path} is not aXqua's, and aXqua writes the culverts of this case into a "
                         "file of this name. Move your own file away.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([f"{MARKER} Relaxation, number of culverts",
                               f"{RELAXATION} {sum(len(c.nodes[0]) for c in found)}", COLUMNS,
                               *(line for c in found for line in c.lines())]) + "\n",
                    encoding="ascii")
    log.info("  %d culvert(s) -> %s", len(found), path)
    return path


def steering_lines(model: str | Path) -> list[str]:
    """The keywords of the culverts for a steering file in *model*, for TELEMAC-2D and TELEMAC-3D alike."""
    path = Path(model) / FILE
    if not is_generated(path):
        return []
    count = int(path.read_text(encoding="ascii").splitlines()[1].split()[1])
    return ["/", "/ CULVERTS NARROWER THAN THE MESH", f"NUMBER OF CULVERTS : {count}",
            f"CULVERTS DATA FILE : {FILE}", "OPTION FOR CULVERTS : 2",
            # at the nodes themselves: the default spreads a source over the cells around it,
            # up to the dry slope of the embankment, where TELEMAC-3D then stopped on a
            # negative depth (the 2D result is the same with both)
            "TYPE OF SOURCES : 2"]


def report(cfg: Config, results, geometry=None, out: Path | None = None) -> list[str]:
    """What each culvert conveys in the last time step of *results*: one line each, and ``culvert-report.csv`` in *out*."""
    from axqua.solvers.telemac.backwater import _fields

    if cfg.geodata.structures is None or not cfg.structures.enabled:
        return []
    x, y, tri, h, _, _, bed, _ = _fields(Path(results), None if geometry is None else Path(geometry))
    level = log.level
    log.setLevel(logging.WARNING + 1)                        # the build said it all
    try:
        found = find(cfg, SimpleNamespace(x=x, y=y, triangles=np.asarray(tri), bottom=bed))
    finally:
        log.setLevel(level)
    rows, lines = [], []
    for c in found:
        first, last = (float(np.mean([bed[n] + h[n] for n in group])) for group in c.nodes)
        q, kind = discharge(c, first, last)
        rows.append([c.name, f"{first:.3f}", f"{last:.3f}", f"{q:.4f}", kind])
        lines.append(f"{c.name}: {abs(q):.2f} m3/s{' against the direction of its line' if q < 0 else ''}, "
                     f"{kind} (water levels {first:.2f} and {last:.2f} m a.s.l.)")
    if rows and out is not None:
        import csv

        with open(Path(out) / REPORT, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["culvert", "level_first_end_m", "level_last_end_m", "discharge_m3s", "flow"])
            w.writerows(rows)
    return lines
