"""Lakes and reservoirs in two dimensions: the flow that a run from a level water surface starts with, and how to tell that the flow of such a run has settled.

Water at rest is a poor start for a lake with a through-flow. The discharge that sets in suddenly pushes a wave through the lake, which runs back and forth between the inflow and the outflow for hours, because a deep and slow lake has almost no friction to damp it. Its height is about ``q / sqrt(g h)`` (q the discharge per meter of width), a few centimeters, but the velocities of the wave are as large as those of the through-flow. :func:`through_flow` is the start without this wave: a velocity field that takes the discharge from the inflow lines to the outflow lines and changes the volume nowhere.

The discharge balance, by which a river run is judged, closes in such a run within minutes, because the level at the outflow holds the volume. The large horizontal eddies need hours to develop, until the friction at the bed balances what the inflow drives. :func:`flow_change` therefore looks at the flow field itself.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("axqua.lake")


def _gradients(x, y, triangles) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Gradients of the three linear shape functions [1/m] and the area [m2] of every triangle."""
    tx, ty = x[triangles], y[triangles]
    twice = (tx[:, 1] - tx[:, 0]) * (ty[:, 2] - ty[:, 0]) - (tx[:, 2] - tx[:, 0]) * (ty[:, 1] - ty[:, 0])
    ahead, behind = [1, 2, 0], [2, 0, 1]
    with np.errstate(divide="ignore", invalid="ignore"):
        gx = (ty[:, ahead] - ty[:, behind]) / twice[:, None]
        gy = (tx[:, behind] - tx[:, ahead]) / twice[:, None]
    return gx, gy, 0.5 * np.abs(twice)


def through_flow(mesh, depth, flows, level_nodes) -> tuple[np.ndarray, np.ndarray]:
    """Velocity components [m/s] at the nodes that take the discharges of the *flows* through water of the given *depth* without changing its volume anywhere.

    *flows* is a list of ``(nodes, discharge)``, positive for an inflow line and negative for an outflow line that takes a discharge. *level_nodes* are the nodes of the outflow lines that hold a water level; they take the rest. Where there are none, the outlets share what flows in, in proportion to their discharges. The field solves ``div(h u) = 0`` with ``u = h^(2/3) grad(phi)``: under one slope of the water surface the velocity grows with the depth to the power of 2/3 (Manning), so the flow keeps to the deep water. There are no eddies in it; those develop during the run. Water without a connection to both an inflow and an outflow stays at rest.
    """
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.sparse.linalg import spsolve

    x, y = np.asarray(mesh.x, dtype=float), np.asarray(mesh.y, dtype=float)
    depth = np.asarray(depth, dtype=float)
    n = depth.size
    u, v = np.zeros(n), np.zeros(n)
    wet = np.asarray(mesh.triangles)[(depth[mesh.triangles] > 0.0).all(axis=1)]
    if wet.size == 0:
        return u, v
    gx, gy, area = _gradients(x, y, wet)
    good = area > 1e-9
    wet, gx, gy, area = wet[good], gx[good], gy[good], area[good]
    mean = depth[wet].mean(axis=1)
    weight = area * mean ** (5.0 / 3.0)
    rows, cols = np.repeat(wet, 3, axis=1).ravel(), np.tile(wet, (1, 3)).ravel()
    values = (weight[:, None, None] * (gx[:, :, None] * gx[:, None, :] + gy[:, :, None] * gy[:, None, :])).ravel()
    matrix = coo_matrix((values, (rows, cols)), shape=(n, n)).tocsr()

    _, body = connected_components(matrix, directed=False)
    used = np.zeros(n, dtype=bool)
    used[wet] = True
    level = np.zeros(n, dtype=bool)
    level[np.asarray(level_nodes, dtype=int)] = True
    level &= used
    source = np.zeros(n)
    for nodes, discharge in flows:
        nodes = np.asarray(nodes, dtype=int)
        nodes = nodes[used[nodes]]
        if nodes.size and discharge:
            share = depth[nodes] ** (5.0 / 3.0)
            source[nodes] += float(discharge) * share / share.sum()
    free = np.zeros(n, dtype=bool)
    for k in np.unique(body[source != 0.0]):                   # the bodies of water are independent of each other
        here = body == k
        if not (level & here).any():
            enters, leaves = source[here & (source > 0.0)].sum(), -source[here & (source < 0.0)].sum()
            if not (enters > 0.0 and leaves > 0.0):
                continue
            outlets = here & (source < 0.0)
            source[outlets] *= enters / leaves
            level[np.flatnonzero(outlets)[0]] = True            # one node fixes the potential, and the balance leaves nothing over for it
        free |= here
    free &= ~level
    if not free.any():
        return u, v
    index = np.flatnonzero(free)
    # the potential is zero at the lines that hold the level and lower where water enters
    phi = np.zeros(n)
    phi[index] = -spsolve(matrix[index][:, index].tocsc(), source[index])
    speed = mean ** (2.0 / 3.0) * area
    total = np.bincount(wet.ravel(), np.repeat(area, 3), n)
    moving = total > 0.0
    for out, g in ((u, gx), (v, gy)):
        out[moving] = np.bincount(wet.ravel(), np.repeat(speed * (phi[wet] * g).sum(axis=1), 3), n)[moving] / total[moving]
    return u, v


#: The share by which the flow of a lake may change if the run were twice as long, which is the tolerance that the mesh study applies to the velocity.
FLOW_TOLERANCE = 0.05

#: From the change between the last two quarters of a run to the change that a run of twice the length would bring. The eddies of a lake approach their final state about with the logarithm of time, and from the middle of the third quarter to that of the fourth the time grows by the factor 7/5, in a run of twice the length by the factor 2. Checked on a made-up reservoir (84,000 m2, 3.2 m deep on average, 20 m3/s) that ran for 8 hours. After 0.5, 2 and 4 hours the estimate was 2.2, 3.2 and 4.2 %, and the run then changed by 2.3, 3.9 and 4.6 %. The waves of a run that began at rest are overestimated by a factor of 2, which is on the safe side.
DOUBLING = math.log(2.0) / math.log(7.0 / 5.0)


@dataclass(frozen=True)
class FlowChange:
    """How much the flow field still changes at the end of a run."""

    window: float               #: a quarter of the run [s]
    speed: float                #: speed of the flow in the last quarter [m/s], root mean square over the volume
    change: float               #: difference between the mean flow of the last two quarters as a share of this speed

    @property
    def doubled(self) -> float:
        """The share by which the flow would change if the run were twice as long."""
        return DOUBLING * self.change

    @property
    def settled(self) -> bool:
        return self.doubled <= FLOW_TOLERANCE

    def describe(self) -> str:
        return (f"a run of twice the length would change the flow by about {100 * self.doubled:.1f} % of its speed ({self.speed:.3f} m/s, root mean square over the volume); "
                f"from the third to the last quarter of this run it changed by {100 * self.change:.1f} %")


def flow_change(result, mesh) -> FlowChange | None:
    """How much the flow of a 2D *result* file still changes at its end. *mesh* gives the node coordinates and triangles, from the geometry file: those of a result are rounded. None where the result has fewer than two time steps per quarter or no moving water.

    The means of the last two quarters are compared and not single time steps, because waves and eddies pass through a flow that is settled on average.
    """
    from axqua.core.selafin import SelafinFile
    from axqua.solvers.telemac.steering import _nodal_areas

    file = SelafinFile(result)
    times = np.asarray(file.times, dtype=float)
    if times.size < 2 or not {"VELOCITY U", "VELOCITY V", "WATER DEPTH"} <= set(file.var_names):
        return None
    quarter = 0.25 * (times[-1] - times[0])
    means = []
    for end in (times[-1] - quarter, times[-1]):
        frames = np.flatnonzero((times > end - quarter) & (times <= end))
        if frames.size < 2:
            return None
        total = np.zeros((2, file.npoin))
        for k in frames:
            values = file.frame(int(k), ["VELOCITY U", "VELOCITY V"])
            total += values["VELOCITY U"], values["VELOCITY V"]
        means.append(total / frames.size)
    depth = np.asarray(file.frame(-1, ["WATER DEPTH"])["WATER DEPTH"], dtype=float)
    volume = _nodal_areas(mesh) * np.maximum(depth, 0.0)

    def size(flow) -> float:
        return float(np.sqrt((volume * (flow ** 2).sum(axis=0)).sum() / volume.sum()))

    if volume.sum() <= 0.0 or not (speed := size(means[1])) > 0.0:
        return None
    return FlowChange(window=float(quarter), speed=speed, change=size(means[1] - means[0]) / speed)


def judge(result, geometry) -> FlowChange | None:
    """:func:`flow_change` of a *result* file on the mesh of a *geometry* file; None where the mesh cannot be read."""
    from axqua.solvers.telemac.steering import mesh_from_geometry

    mesh = mesh_from_geometry(geometry)
    return None if mesh is None else flow_change(result, mesh)


def imbalance(cfg, liquids, inflow_q) -> tuple[float, float] | None:
    """``(entering, leaving)`` [m3/s] where every outflow line takes a given discharge and the sum differs from the inflow: the water level then changes during the whole run. None where a line holds the level or both agree."""
    from axqua.solvers.telemac import steering

    taken = steering.outlet_shares(cfg, liquids, inflow_q)
    if not taken or any(lb.kind == "outflow" and lb.index not in taken for lb in liquids):
        return None
    entering, leaving = sum(steering.inflow_shares(liquids, inflow_q).values()), sum(taken.values())
    return (entering, leaving) if abs(entering - leaving) > 1e-3 * max(entering, leaving) else None


def changing_level(cfg) -> str | None:
    """Why the steady run of a built case cannot become steady, from its prescribed discharges (:func:`imbalance`); None where it can."""
    from axqua.solvers.telemac.boundary import load_liquid_boundaries

    try:
        found = imbalance(cfg, load_liquid_boundaries(cfg.model_path(cfg.liquid_boundaries_json)), cfg.boundaries.prescribed_flowrate or 0.0)
    except (AttributeError, OSError, ValueError, KeyError) as exc:
        log.debug("balance of the liquid boundaries not read: %s: %s", type(exc).__name__, exc)
        return None
    if found is None:
        return None
    return f"the inflow lines bring {found[0]:.3f} m3/s and the outflow lines take {found[1]:.3f} m3/s, so that the water level {'rises' if found[0] > found[1] else 'falls'} during the whole run"


def report(cfg) -> FlowChange | None:
    """Say how much the flow of a lake still changes at the end of its steady run. Only for a case that starts from a level water surface (``initialization.water_level``); the warning reaches the result page of the job."""
    if cfg.initialization.water_level is None:
        return None
    if (reason := changing_level(cfg)) is not None:
        log.warning("The lake does not reach a steady state: %s. For a steady flow, let the outflow lines take what the inflow lines bring (column Target flow), or let one line hold the water level.", reason)
        return None
    found = judge(cfg.model_path(cfg.results_slf), cfg.model_path(cfg.geometry_slf))
    if found is None:
        log.info("  the result has too few time steps to tell whether the flow of the lake has settled: set a smaller hydrodynamics.graphic_printout_period")
    elif found.settled:
        log.info("  the flow of the lake has settled: %s", found.describe())
    else:
        log.warning("The flow of the lake has not settled, although inflow and outflow agree: %s. Set a longer hydrodynamics.duration.", found.describe())
    return found
