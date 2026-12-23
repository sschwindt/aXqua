"""Stage 4 - steering files: friction ``.tbl`` and the TELEMAC ``.cas`` (+ GAIA stub).

The friction table lists one row per MATID zone (``<id> <LAW> <coef> NULL``,
terminated by ``END``); node-to-zone linkage is given by the ``FRIC_ID``
variable in the geometry SELAFIN (written in stage 2). HydroBayesCal perturbs the
coefficient column of this table during calibration.

The ``.cas`` is assembled from a small set of building blocks plus user overrides
so the case is reproducible and the prescribed boundary values stay consistent
with the liquid-boundary numbering from stage 3.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path

from axqua.config import Config, class_fractions, outlet_level
from axqua.core.boundaries import line_condition, takes_discharge
from axqua.core.geodata import dataset
from axqua.solvers.telemac.boundary import LiquidBoundary

log = logging.getLogger("axqua")

# friction-law number (LAW OF BOTTOM FRICTION) -> 4-letter name used in the .tbl;
# Colebrook-White is law 6 in TELEMAC-2D (telemac2d.dico; it was listed as 7 here, so
# a law-6 zone was written as MANN and its ks read as a Manning n)
LAW_NAMES = {0: "NOFR", 1: "HAAL", 2: "CHEZ", 3: "STRI", 4: "MANN", 5: "NIKU", 6: "COWH"}
#: Manning value a Colebrook-White row has in its Mdef column (TELEMAC's default of
#: MANNING DEFAULT VALUE FOR COLEBROOK-WHITE LAW); friction_read.f reads that column
#: for COWH rows only, and a row without it fails to read.
COLEBROOK_WHITE_MDEF = 0.02

# TELEMAC-2D TURBULENCE MODEL number -> name
TURB_NAMES = {1: "constant viscosity", 2: "Elder", 3: "k-epsilon",
              4: "Smagorinski", 5: "mixing length", 6: "Spalart-Allmaras"}
# accepted names for an explicit hydrodynamics.turbulence_model
TURB_ALIASES = {
    "constant": 1, "constant-viscosity": 1, "const": 1, "elder": 2,
    "k-epsilon": 3, "k_epsilon": 3, "kepsilon": 3, "k-e": 3, "ke": 3,
    "smagorinski": 4, "smagorinsky": 4, "les": 4,
    "mixing-length": 5, "mixing_length": 5, "mixlength": 5,
    "spalart-allmaras": 6, "spalart_allmaras": 6, "spalart": 6, "sa": 6,
}

# Spalart-Allmaras in TELEMAC-2D (spalart_allmaras.F) takes its length scale from the
# distance to the solid boundaries of the plan and has no source of turbulence at the
# bed. That describes a flow whose turbulence comes from its walls: a channel no wider
# than a few depths, such as a laboratory flume. In a river, wider than ten depths, the
# bed generates the turbulence, and the model would miss it.
SA_MAX_WIDTH_DEPTH = 10.0


def _coerce_turbulence_model(value) -> int | None:
    """Resolve an explicit turbulence setting to a TELEMAC model number, or None
    when it requests auto-selection ("auto"/empty)."""
    if value is None:
        return None
    if isinstance(value, str):
        key = value.strip().lower()
        if key in ("", "auto"):
            return None
        if key in TURB_ALIASES:
            return TURB_ALIASES[key]
        return int(key)                          # a numeric string like "3"
    return int(value)


@dataclass
class FlowScale:
    """Representative depth [m] of the flowing water, with the velocity [m/s] and the wetted width [m] where known, and where the numbers come from."""

    depth: float
    source: str
    velocity: float | None = None
    width: float | None = None


def flow_scale(cfg: Config, mesh=None) -> FlowScale:
    """The depth the turbulence closure is chosen for, best source first.

    1. ``hydrodynamics.turbulence_length_scale``, when the case sets it;
    2. 0.1 m for the overland flow of a hydrology case;
    3. the steady result of the case (``r2d.slf`` in the model folder): the median depth of the wetted nodes, and their median velocity;
    4. the water below ``initialization.water_level`` (needs *mesh*): the median depth of the nodes it fills;
    5. normal flow at the case discharge through the channel cross-sections (:func:`_normal_flow_sections`, needs *mesh*, a centerline and a discharge): the median hydraulic depth A/B, velocity Q/A and wetted width B. Normal flow ignores the backwater of the outflow level, so it can be off by a factor of 1.5 (Inn KB15: 0.57 m against 0.89 m of the steady result); it serves the first build, before any result exists;
    6. ``initialization.prewet_depth``;
    7. 1 m, with a warning.
    """
    h = cfg.hydrodynamics
    if h.turbulence_length_scale is not None:
        return FlowScale(float(h.turbulence_length_scale),
                         "hydrodynamics.turbulence_length_scale")
    if _hydrology(cfg):
        return FlowScale(0.1, "overland flow of the hydrology mode")
    found = _scale_from_result(cfg)
    if found is not None:
        return found
    if mesh is not None and cfg.initialization.water_level is not None:
        import numpy as np

        depth = level_depth(cfg, mesh)
        return FlowScale(float(np.median(depth[depth > 0.0])), "depth below initialization.water_level")
    if mesh is not None:
        try:
            found = _scale_from_normal_flow(cfg, mesh)
        except Exception as exc:                 # noqa: BLE001 - an estimate, not a need
            log.debug("no normal-flow depth for the turbulence choice: %s", exc)
        if found is not None:
            return found
    if cfg.initialization.prewet_depth is not None:
        return FlowScale(float(cfg.initialization.prewet_depth),
                         "initialization.prewet_depth")
    log.warning("no flow depth known for the choice of the turbulence model (no steady "
                "result, no normal flow); assuming 1 m. Set "
                "hydrodynamics.turbulence_length_scale to the typical depth.")
    return FlowScale(1.0, "assumed, no depth known")


def _scale_from_result(cfg: Config) -> FlowScale | None:
    """Median depth and velocity of the wetted nodes of the case's steady result."""
    import numpy as np

    from axqua.core.selafin import SelafinFile

    try:
        path = cfg.model_path(cfg.results_slf)
    except Exception:                            # noqa: BLE001 - bare test configs
        return None
    if not Path(path).is_file():
        return None
    try:
        frame = SelafinFile(path).frame(-1)
        depth = np.asarray(frame["WATER DEPTH"], float)
        if "SCALAR VELOCITY" in frame:
            vel = np.asarray(frame["SCALAR VELOCITY"], float)
        else:
            vel = np.hypot(np.asarray(frame["VELOCITY U"], float),
                           np.asarray(frame["VELOCITY V"], float))
    except Exception as exc:                     # noqa: BLE001 - unreadable or partial
        log.debug("steady result %s not usable for the flow scale: %s", path, exc)
        return None
    wet = depth > (cfg.wet_depth or 0.01)
    if not wet.any():
        return None
    return FlowScale(float(np.median(depth[wet])),
                     f"median wetted depth of the steady result {Path(path).name}",
                     velocity=float(np.median(vel[wet])),
                     width=_wetted_width(cfg, path, wet))


def _wetted_width(cfg: Config, path, wet) -> float | None:
    """Mean wetted width [m]: the wetted area of a result over the length of the channel centerline."""
    import numpy as np

    from axqua.core.selafin import SelafinFile

    if not getattr(cfg.geodata, "channel_centerline", None):
        return None
    try:
        res = SelafinFile(path)
        tri = np.asarray(res.ikle).reshape(-1, 3)      # 0-based already
        x, y = res.x, res.y
        geometry = Path(cfg.model_path(cfg.geometry_slf))
        if geometry.is_file():                   # double-precision coordinates
            geo = SelafinFile(geometry)
            if geo.npoin == res.npoin:
                x, y = geo.x, geo.y
        tri = tri[np.asarray(wet)[tri].all(axis=1)]
        area = 0.5 * np.abs((x[tri[:, 1]] - x[tri[:, 0]]) * (y[tri[:, 2]] - y[tri[:, 0]])
                            - (x[tri[:, 2]] - x[tri[:, 0]]) * (y[tri[:, 1]] - y[tri[:, 0]]))
        length = _channel_centerline(cfg).length
    except Exception as exc:                     # noqa: BLE001 - a note, not a need
        log.debug("no wetted width from %s: %s", path, exc)
        return None
    return float(area.sum() / length) if length > 0 else None


def _scale_from_normal_flow(cfg: Config, mesh) -> FlowScale | None:
    """Median hydraulic depth, velocity and width of normal flow at the case discharge."""
    import numpy as np

    if not cfg.geodata.channel_centerline:
        return None
    q = _prewet_discharge(cfg)
    if not q:
        return None
    _, _, stage, _, rated, sections = _normal_flow_sections(cfg, mesh, q)
    depth, vel, width = [], [], []
    for j, sec in enumerate(sections):
        if sec is None or not rated[j]:
            continue
        station, bed, _ = sec
        d = np.maximum(stage[j] - bed, 0.0)
        wet = d > 0.0
        if not wet.any():
            continue
        step = float(np.median(np.diff(station))) if station.size > 1 else 0.5
        area, b = float(d.sum() * step), float(wet.sum() * step)
        depth.append(area / b)
        vel.append(q / area)
        width.append(b)
    if not depth:
        return None
    return FlowScale(float(np.median(depth)),
                     f"normal flow at Q={q:g} m3/s through {len(depth)} cross-sections",
                     velocity=float(np.median(vel)), width=float(np.median(width)))


def read_cas_values(path: str | Path, *keywords: str) -> dict[str, str | None]:
    """Values of *keywords* from a steering file (``KEY : value`` or ``KEY = value``, also continued over several lines), ignoring comment lines - one file read/pass for all keywords."""
    wanted = {kw.strip().upper(): kw for kw in keywords}
    found: dict[str, str | None] = dict.fromkeys(keywords)
    lines = Path(path).read_text(errors="replace").splitlines()
    for name, _, _, value in keyword_spans(lines):
        kw = wanted.get(name)
        if kw is not None and found[kw] is None and value:
            found[kw] = value
    return found


def cas_duration(path: str | Path) -> float | None:
    """The ``DURATION`` of a steering file [s]; ``None`` without one."""
    try:
        value = read_cas_values(path, "DURATION")["DURATION"]
    except OSError:
        return None
    try:
        return float(value.replace("D", "E").replace("d", "e")) if value else None
    except ValueError:
        return None


def _hydrology(cfg: Config) -> bool:
    return getattr(cfg, "hydrology_mode", False)


def eddy_viscosity_estimate(cfg: Config) -> float:
    """Depth-averaged turbulent eddy viscosity [m2/s] from the velocity guess.

    Elder-type closure ``nu_t = alpha * u_star * h`` with the shear velocity
    ``u_star ~ 0.1 * U`` (a skin-friction proxy C_f ~ 0.01) and the transverse-mixing
    coefficient ``alpha = 0.6``; ``h`` is the depth of :func:`flow_scale`.
    Used as the constant VELOCITY DIFFUSIVITY (model 1)."""
    u = abs(float(cfg.hydrodynamics.initial_velocity_guess))
    h = flow_scale(cfg).depth
    return max(0.6 * (0.1 * u) * h, 1e-6)


def filter_width(x, y, triangles, mask=None) -> float:
    """Median Smagorinski filter width [m] of the triangles (of the channel, with *mask*).

    TELEMAC-2D's ``smagor.f`` multiplies the strain rate by the integral of the test function of each node, which it takes as the square of the mesh size: a third of the area of the triangles around the node, or twice the area of one triangle on a regular mesh. The width is therefore ``sqrt(2 A)``, which is about 1.5 times the nominal channel size of the anisotropic channel mesh of Inn KB15 and 0.93 times the edge of an equilateral triangle.
    """
    import numpy as np

    tri = np.asarray(triangles)
    if mask is not None:
        sel = np.asarray(mask)[tri].sum(axis=1) >= 2
        if sel.any():
            tri = tri[sel]
    x, y = np.asarray(x, float), np.asarray(y, float)
    area = 0.5 * np.abs((x[tri[:, 1]] - x[tri[:, 0]]) * (y[tri[:, 2]] - y[tri[:, 0]])
                        - (x[tri[:, 2]] - x[tri[:, 0]]) * (y[tri[:, 1]] - y[tri[:, 0]]))
    return float(np.median(np.sqrt(2.0 * area))) if area.size else float("nan")


def _channel_cell_size(cfg: Config, mesh) -> float:
    """Smagorinski filter width [m] of the channel cells (:func:`filter_width`).

    Without a mesh, the effective configured size (:func:`axqua.mesh.nominal_channel_size`, gpkg per-zone sizes and ``mesh.size_scale`` included) stands in for it.
    """
    from axqua.solvers.telemac import mesh as mesh_mod

    if mesh is None:
        return mesh_mod.nominal_channel_size(cfg)
    try:                                         # restrict to channel cells if zoned
        mask = mesh_mod.channel_node_mask(cfg, mesh)
    except Exception:                            # noqa: BLE001 - no channel zones
        mask = None
    width = filter_width(mesh.x, mesh.y, mesh.triangles, mask)
    return width if width == width else mesh_mod.nominal_channel_size(cfg)


def mesh_from_geometry(geometry):
    """The nodes, triangles, bed and roughness of a geometry SELAFIN as a light mesh, or None.

    Enough for :func:`flow_scale` and :func:`_channel_cell_size` where no :class:`axqua.mesh.Mesh` is at hand (the mesh-convergence study).
    """
    import types

    import numpy as np

    from axqua.core.selafin import SelafinFile

    try:
        geo = SelafinFile(geometry)
        frame = geo.frame(0)
    except Exception as exc:                     # noqa: BLE001 - missing or unreadable
        log.debug("no mesh from %s: %s", geometry, exc)
        return None
    tri = np.asarray(geo.ikle).reshape(-1, 3)          # 0-based already
    rough = frame.get("BOTTOM FRICTION")
    return types.SimpleNamespace(
        x=np.asarray(geo.x, float), y=np.asarray(geo.y, float), triangles=tri,
        bottom=np.asarray(frame["BOTTOM"], float) if "BOTTOM" in frame else None,
        roughness=np.asarray(rough, float) if rough is not None else None)


def geometry_filter_width(cfg: Config, geometry) -> float | None:
    """:func:`filter_width` of the channel cells of a geometry SELAFIN, or None."""
    mesh = mesh_from_geometry(geometry)
    if mesh is None:
        return None
    width = _channel_cell_size(cfg, mesh)
    return width if width == width and width > 0 else None


def select_turbulence_model(cfg: Config, mesh=None, *,
                            scale: FlowScale | None = None) -> tuple[int, str]:
    """Pick the TELEMAC-2D turbulence model from the cell size and the flow depth.

    An explicit ``hydrodynamics.turbulence_model`` (int or name) is honored; Spalart-Allmaras is checked by :func:`spalart_allmaras_note`. A hydrology case uses a constant viscosity. Otherwise :func:`turbulence_pick_for_dx` decides from the Smagorinski filter width of the channel cells (:func:`_channel_cell_size`) and the depth of :func:`flow_scale`. Returns ``(model_number, rationale)``.
    """
    explicit = _coerce_turbulence_model(cfg.hydrodynamics.turbulence_model)
    if explicit is not None:
        why = f"configured explicitly: {TURB_NAMES.get(explicit, explicit)}"
        if explicit == 6:
            note = spalart_allmaras_note(cfg, scale or flow_scale(cfg, mesh))
            if note:
                why += f"; {note}"
        return explicit, why
    if _hydrology(cfg):
        # overland flow a few centimeters deep on cells of meters resolves no
        # turbulence length scale; a transport model would only add a stiff solve
        return 1, ("hydrology mode: constant eddy viscosity for overland flow, whose "
                   "depth is far below the cell size")
    return turbulence_pick_for_dx(cfg, _channel_cell_size(cfg, mesh),
                                  scale=scale or flow_scale(cfg, mesh))


def turbulence_pick_for_dx(cfg: Config, dx: float, *,
                           scale: FlowScale | None = None) -> tuple[int, str]:
    """The automatic choice for a Smagorinski filter width *dx* [m], ignoring an explicit ``hydrodynamics.turbulence_model``.

    A depth-averaged model never resolves eddies smaller than the depth: they are three-dimensional, and the turbulence the bed generates is always modeled. What a fine mesh can resolve are the horizontal eddies from the depth scale up, such as the shear layer at a bar edge.

    * **Smagorinski LES (4)** once the filter width is no more than ``hydrodynamics.les_depth_ratio`` (1) depths: the mesh resolves the horizontal eddies, and a RANS closure would damp the eddies it resolves. The Smagorinski viscosity scales with the cell size, so its results change with the mesh by design. :mod:`axqua.solvers.telemac.turbulence_fortran` adds the turbulence generated at the bed, which TELEMAC's ``smagor.f`` lacks (depth-averaged LES, Hinterberger et al. 2007).
    * **k-epsilon (3)** on coarser meshes: no eddy is resolved, and the depth-averaged k-epsilon model of TELEMAC (Rastogi and Rodi production at the bed, ``kepsil.f``) models all of the turbulence. Its viscosity does not depend on the cell size, so a mesh convergence study measures the mesh alone. It is solved with GMRES (``keps_solver``), reset on nodes shallower than ``keps_shallow_depth`` and its length scale kept at most ``keps_length_limit`` depths (a generated ``corvis.f``); without these it diverged on the wetting and drying Inn KB15 meshes.

    Spalart-Allmaras is never chosen automatically (see :data:`SA_MAX_WIDTH_DEPTH`). Used by the mesh-convergence validity check to ask what the choice *would* be at a refinement while the study keeps the model of the baseline. Returns ``(model_number, rationale)``.
    """
    scale = scale or flow_scale(cfg)
    depth = scale.depth
    ratio = float(getattr(cfg.hydrodynamics, "les_depth_ratio", 1.0))
    depths = dx / depth if depth > 0 else float("inf")
    tail = (f"filter width {dx:.2f} m = {depths:.2f} x the depth {depth:.2f} m "
            f"({scale.source})")
    if depths <= ratio:
        return 4, ("Smagorinski LES with turbulence from the bed: the cells resolve "
                   f"horizontal eddies from the depth scale up; {tail}")
    return 3, ("k-epsilon: the cells are larger than the depth, so the depth-averaged "
               f"RANS closure models all of the turbulence; {tail}")


def spalart_allmaras_note(cfg: Config, scale: FlowScale) -> str:
    """Warning text for Spalart-Allmaras in 2D where it misses the bed turbulence ('' where it fits).

    TELEMAC-2D's Spalart-Allmaras takes its length scale from the distance to the solid boundaries and has no production at the bed. It fits a flow bounded by walls, a channel no wider than :data:`SA_MAX_WIDTH_DEPTH` depths; a wider reach is a river, where the bed generates the turbulence.
    """
    if scale.width is not None and scale.depth > 0:
        aspect = scale.width / scale.depth
        if aspect <= SA_MAX_WIDTH_DEPTH:
            return ""
        text = (f"the reach is {aspect:.0f} depths wide (width {scale.width:.1f} m, "
                f"depth {scale.depth:.2f} m), a river")
    else:
        text = "the width of the reach is not known"
    note = (f"Spalart-Allmaras in TELEMAC-2D has no turbulence from the bed and takes "
            f"its length scale from the distance to the walls; {text}. It suits a flume "
            f"no wider than {SA_MAX_WIDTH_DEPTH:.0f} depths, not a river: use 'auto' "
            "(k-epsilon, or Smagorinski LES on fine meshes)")
    log.warning(note)
    return note


def _friction_rows(cfg: Config) -> list[tuple[int, int, float, str]]:
    """Return the friction zones as (fric_id, law, coefficient, name) rows.

    Priority: explicit ``friction.zones`` (MATID scheme) > the roughness zones
    (``geodata.roughness_zones`` + ``roughness_table``: one row per Zone ID with
    its ks under ``friction.roughness_law``, default NIKU) > a single default zone.
    """
    if cfg.friction.zones:
        return [(z.matid, z.law, z.coefficient, z.name)
                for z in sorted(cfg.friction.zones, key=lambda z: z.matid)]
    if cfg.geodata.roughness_zones is not None and cfg.geodata.roughness_table is not None:
        from axqua.solvers.telemac.mesh import read_roughness_table

        table = read_roughness_table(cfg.geodata.roughness_table)
        return [(zid, cfg.friction.roughness_law, ks, f"roughness zone {zid}")
                for zid, ks in sorted(table.items())]
    return [(1, cfg.friction.default_law, cfg.friction.default_coefficient, "default")]


def _telemac_script(cfg: Config):
    """The script a run of the case enters, as :meth:`SolverEnvironment.from_config`."""
    telemac = getattr(cfg, "telemac", None)
    gpu = getattr(telemac, "on_gpu", False)
    environment = getattr(telemac, "gpu_environment" if gpu else "environment", None)
    return (getattr(environment, "setup_script", None)
            or getattr(telemac, "gpu_pysource" if gpu else "pysource", None))


def fv_turbulence(cfg: Config) -> bool:
    """Whether the case's TELEMAC runs every turbulence model in finite volumes.

    TELEMAC as released accepts only constant viscosity there; aXqua's changes run them
    all (:func:`axqua.core.installation.telemac_fv_turbulence`); ``False`` when unknown.
    """
    from axqua.core.installation import telemac_fv_turbulence

    return telemac_fv_turbulence(_telemac_script(cfg))


def fv_wall_friction(cfg: Config) -> bool:
    """Whether the case's TELEMAC applies friction on lateral boundaries with finite volumes.

    Every TELEMAC release refuses it; the fork of aXqua (branch ``axqua-fv``) applies the
    log-law wall stress of the finite elements in its finite-volume kernels. Told from the
    sources of the installation whose script a run enters, ``telemac.environment.setup_script``
    or else ``telemac.pysource`` as in :meth:`SolverEnvironment.from_config`
    (:func:`axqua.core.installation.telemac_fv_wall_friction`); ``False`` when unknown.
    """
    from axqua.core.installation import telemac_fv_wall_friction

    return telemac_fv_wall_friction(_telemac_script(cfg))


def _global_friction(cfg: Config) -> tuple[int, float]:
    """Effective (LAW OF BOTTOM FRICTION, FRICTION COEFFICIENT) for the .cas.

    With a FRICTION DATA FILE the per-zone laws/coefficients come from the .tbl;
    these globals just need to be consistent, so reuse the first .tbl row."""
    rows = _friction_rows(cfg)
    return rows[0][1], rows[0][2]


def write_friction_tbl(cfg: Config) -> Path:
    """Write the FRICTION DATA FILE (.tbl), one row per friction zone.

    Zones come from ``friction.zones`` (MATID) or, failing that, from the
    roughness zones (Zone ID -> ks via ``roughness_table``) so the rows match the
    geometry's per-node ``FRIC_ID``."""
    lines = [
        "* Friction data file generated by axqua",
        "* Bed roughness laws: NOFR | HAAL | CHEZ | STRI | MANN | NIKU | COWH",
        "* Columns: Fric_ID  BottomLaw  Coefficient  Mdef",
        "*",
    ]
    for fric_id, law_num, coef, name in _friction_rows(cfg):
        if law_num not in LAW_NAMES:
            raise ValueError(f"friction zone {fric_id} ({name}): no friction law "
                             f"{law_num}; TELEMAC-2D knows {sorted(LAW_NAMES)}")
        law = LAW_NAMES[law_num]
        # data rows carry only numeric columns; names go in a '*' comment
        lines.append(f"* zone {fric_id}: {name}")
        mdef = f"\t{COLEBROOK_WHITE_MDEF}" if law == "COWH" else ""
        lines.append(f"{fric_id}\t{law}\t{coef:.4f}{mdef}\tNULL")
    lines.append("END")
    path = cfg.model_path(cfg.friction_tbl)
    path.write_text("\n".join(lines) + "\n")
    return path


def _liquid_node_mask(cfg: Config, mesh, kind: str, tol: float | None = None):
    """Boundary nodes at the ``inflow`` / ``outflow`` liquid line(s) of the case."""
    import numpy as np
    from shapely.geometry import Point
    from shapely.ops import unary_union

    from axqua.solvers.telemac import boundary as bnd

    on_boundary = np.asarray(mesh.ipobo) > 0
    lines = bnd.liquid_lines(cfg).get(kind)
    if lines is None:
        return on_boundary          # untagged: allow the whole outer boundary
    geom = unary_union(lines)
    if tol is None:
        tol = 2.0 * float(getattr(cfg.mesh, "floodplain_size", 1.0) or 1.0)
    idx = np.flatnonzero(on_boundary)
    # dtype matters: an empty list comprehension yields a float array, which cannot
    # index (this fires on a mesh whose ipobo is not set, e.g. one built in a test)
    close = np.array([geom.distance(Point(mesh.x[i], mesh.y[i])) <= tol for i in idx],
                     dtype=bool)
    out = np.zeros(len(mesh.x), dtype=bool)
    out[idx[close]] = True
    return out if out.any() else on_boundary


def spill_elevations(mesh, seed_mask):
    """Per-node **spill elevation** relative to the seed nodes: the lowest water
    level at which the node is hydraulically connected to them.

    This is Barnes et al.'s *priority flood* run on the mesh graph: starting from
    the seed nodes, the elevation of every node is raised to the highest bed it
    must cross on the cheapest path to a seed, i.e.

    .. math:: S_i = \\min_{\\text{paths } i \\to \\text{seed}} \\; \\max_{j \\in \\text{path}} z_j

    So ``S_i == z_i`` on ground that drains freely to a seed node, and ``S_i > z_i``
    behind a rim, where ``S_i`` is the elevation of the lowest saddle that must be
    overtopped. Seeded from the *outflow* it answers "can water here get out?";
    seeded from the *inflow*, "could the flow ever have got here?" - the pair defines
    the through-flowing corridor used by :func:`write_initial_conditions`.
    """
    import heapq

    import numpy as np
    from scipy.sparse import coo_matrix

    z = np.asarray(mesh.bottom, dtype=float)
    n = z.size
    t = np.asarray(mesh.triangles)
    e0 = np.concatenate([t[:, 0], t[:, 1], t[:, 2]])
    e1 = np.concatenate([t[:, 1], t[:, 2], t[:, 0]])
    rows = np.concatenate([e0, e1])
    cols = np.concatenate([e1, e0])
    adj = coo_matrix((np.ones(rows.size, dtype=np.int8), (rows, cols)),
                     shape=(n, n)).tocsr()
    indptr, indices = adj.indptr, adj.indices

    spill = np.full(n, np.inf)
    done = np.zeros(n, dtype=bool)
    heap = []
    for i in np.flatnonzero(seed_mask):
        spill[i] = z[i]
        heap.append((z[i], int(i)))
    heapq.heapify(heap)
    while heap:
        s, i = heapq.heappop(heap)
        if done[i]:
            continue
        done[i] = True
        for k in range(indptr[i], indptr[i + 1]):
            j = int(indices[k])
            if done[j]:
                continue
            cand = s if z[j] < s else z[j]
            if cand < spill[j]:
                spill[j] = cand
                heapq.heappush(heap, (cand, j))
    # nodes disconnected from any outlet can never drain at all
    spill[~np.isfinite(spill)] = np.inf
    return spill


def _channel_centerline(cfg: Config):
    """The channel centerline as a single LineString in the project CRS."""
    from shapely.ops import linemerge, unary_union

    gdf = dataset(cfg).centerline_frame()
    merged = unary_union(gdf.geometry.values)
    line = linemerge(merged) if merged.geom_type == "MultiLineString" else merged
    if line.geom_type == "MultiLineString":          # disjoint parts: take longest
        line = max(line.geoms, key=lambda g: g.length)
    return line


def _centerline_arclength(cfg: Config, mesh):
    """Per-node arc length: the along-reach distance of the nearest channel-
    centerline vertex, used to order channel nodes from upstream to downstream."""
    import numpy as np
    from scipy.spatial import cKDTree

    line = _channel_centerline(cfg)
    n = max(2, int(line.length / 2.0))
    sline = np.linspace(0.0, line.length, n)
    cpts = np.array([[line.interpolate(d).x, line.interpolate(d).y] for d in sline])
    _, idx = cKDTree(cpts).query(np.column_stack([mesh.x, mesh.y]))
    return sline[idx]


def _node_roughness(cfg: Config, mesh):
    """Per-node Nikuradse ``ks`` [m], from the roughness zones when available.

    ``mesh.roughness`` holds the ``geodata.roughness_table`` value of the zone each
    node falls in (set by :func:`axqua.mesh.interpolate_roughness`). Without
    roughness zones the lateral-boundary roughness is converted to an equivalent ks,
    the same fallback :func:`axqua.rating.synthesize_outflow_rating_from_section`
    uses.
    """
    import numpy as np

    from axqua.rating import ks_from_friction

    if getattr(mesh, "roughness", None) is not None:
        ks = np.asarray(mesh.roughness, dtype=float)
        usable = np.isfinite(ks) & (ks > 0)
        if usable.any():   # fill any gap with the median of the usable values
            return np.where(usable, ks, float(np.median(ks[usable])))
    law, coef = cfg.friction.boundary_law, cfg.friction.boundary_coefficient
    ks = ks_from_friction(law, coef)
    if ks is None:
        raise ValueError(f"friction.boundary_law {law} has no Nikuradse ks; give "
                         "roughness zones or a Strickler/Manning/Nikuradse law")
    return np.full(mesh.x.shape, ks)


#: bounds on the per-transect bed slope used for the normal-depth seed [-]
PREWET_SLOPE_LIMITS = (0.002, 0.03)


def _prewet_discharge(cfg: Config) -> float | None:
    """Discharge the normal-depth pre-wet is sized for, or None if unavailable.

    ``workflow.resolve_discharge`` raises when a case has neither a prescribed
    flowrate nor an inflow series; the seed then falls back to constant mode rather
    than failing the build, since a hotstart state only has to be a starting point.
    """
    from axqua.workflow import resolve_discharge

    try:
        return float(resolve_discharge(cfg))
    except Exception as exc:
        log.debug("no discharge for the normal-depth pre-wet (%s); "
                  "falling back to the constant-depth seed", exc)
        return None


def _normal_flow_sections(cfg: Config, mesh, discharge):
    """Normal-flow stage of the channel cross-sections along the centerline.

    Every ``initialization.prewet_bin_spacing`` meters along the channel centerline a
    perpendicular transect of ``prewet_transect_half_width`` half-width is cut,
    sampled at 0.5 m, clipped to the ``*channel*`` mesh zones and given the bed and
    Nikuradse ``ks`` of the nearest mesh node. Its normal stage at *discharge* comes
    from :func:`axqua.rating.stage_for_discharge`, with the local bed slope from the
    gradient of the smoothed transect thalwegs.

    Returns ``(centers, thalweg, stage, slope, rated, sections)``: arc lengths of the
    transects, smoothed thalweg, normal stage (interpolated over transects that could
    not be rated and kept above the thalweg), local slope, the mask of rated
    transects and per transect ``(station, bed, ks)`` or None.
    """
    import numpy as np
    import shapely
    from scipy.spatial import cKDTree

    from axqua.rating import stage_for_discharge

    init = cfg.initialization
    line = _channel_centerline(cfg)
    channel = dataset(cfg).channel_union()
    spacing = float(init.prewet_bin_spacing)
    half = float(init.prewet_transect_half_width)
    sample = 0.5

    bottom = np.asarray(mesh.bottom, dtype=float)
    ks_node = _node_roughness(cfg, mesh)
    tree = cKDTree(np.column_stack([mesh.x, mesh.y]))
    offsets = np.arange(-half, half + sample, sample)

    centers = np.arange(spacing / 2.0, max(line.length, spacing), spacing)
    sections: list[tuple | None] = []
    thalweg = np.full(centers.size, np.nan)
    for j, c in enumerate(centers):
        p = line.interpolate(c)
        a = line.interpolate(max(0.0, c - 2.0))
        b = line.interpolate(min(line.length, c + 2.0))
        tx, ty = b.x - a.x, b.y - a.y
        norm = float(np.hypot(tx, ty)) or 1.0
        nx, ny = -ty / norm, tx / norm            # left normal to the centerline
        px, py = p.x + nx * offsets, p.y + ny * offsets
        inside = np.asarray(shapely.contains(channel, shapely.points(px, py)))
        if inside.sum() < 10:                     # transect barely meets the channel
            sections.append(None)
            continue
        _, idx = tree.query(np.column_stack([px[inside], py[inside]]))
        sections.append((offsets[inside], bottom[idx], ks_node[idx]))
        thalweg[j] = float(bottom[idx].min())

    good = np.isfinite(thalweg)
    if good.sum() < 2:
        raise ValueError(
            "the channel centerline yields no usable cross-section for the "
            "normal-depth pre-wet (check geodata.channel_centerline against "
            "geodata.mesh_zones)"
        )
    thalweg = np.interp(centers, centers[good], thalweg[good])
    # smooth the thalweg profile before differentiating it: a raw per-transect
    # minimum is pitted, and its gradient would be noise
    k = 2
    thalweg = np.convolve(np.pad(thalweg, k, mode="edge"),
                          np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
    slope = np.clip(np.abs(np.gradient(thalweg, centers)), *PREWET_SLOPE_LIMITS)

    stage = np.full(centers.size, np.nan)
    for j, sec in enumerate(sections):
        if sec is None:
            continue
        station, bed, ks = sec
        stage[j] = stage_for_discharge(discharge, station=station, bed=bed, ks=ks,
                                       slope=float(slope[j]))
    ok = np.isfinite(stage)
    if not ok.any():
        raise ValueError("no cross-section along the centerline could be rated for "
                         f"Q={discharge:g} m3/s")
    rated = ok.copy()
    stage = np.interp(centers, centers[ok], stage[ok])
    stage = np.maximum(stage, thalweg)
    return centers, thalweg, stage, slope, rated, sections


def _normal_depth_prewet_depth(cfg: Config, mesh, mask, discharge):
    """Pre-wet water depth from the **normal-flow stage of the real cross-sections**.

    Every ``initialization.prewet_bin_spacing`` meters along the channel centerline a
    perpendicular transect of ``prewet_transect_half_width`` half-width is cut,
    sampled at 0.5 m, clipped to the ``*channel*`` mesh zones and given the bed and
    Nikuradse ``ks`` of the nearest mesh node. The transect's **normal stage** at the
    case *discharge* follows from :func:`axqua.rating.stage_for_discharge` (the
    same Keulegan conveyance inversion that builds the outflow rating), with the local
    bed slope taken from the gradient of the transect thalwegs - not one slope for the
    whole reach, which is wrong where the local gradient varies by a factor of four.

    The seeded surface is then

    .. math:: wl(s) = z_{thalweg}(s) + f \\cdot (z_{normal}(s) - z_{thalweg}(s))

    with the fill factor ``initialization.prewet_fill`` (< 1 by design), and the depth
    is ``max(wl - bed, 0)`` on the channel nodes.

    Why a *conveyance* stage rather than the older "low bed percentile + a fixed
    depth": on a braided reach that percentile sits well above the thalweg, so the
    seeded surface lands above the surface the run converges to and floods bar tops
    and bank shelves. That water then has nowhere to go - a 2D model has neither
    infiltration nor evaporation - and it survives as immobile film for the whole run.
    Referencing the stage that actually conveys the discharge removes the cause.
    """
    import numpy as np

    init = cfg.initialization
    centers, thalweg, stage, slope, ok, _ = _normal_flow_sections(cfg, mesh, discharge)
    bottom = np.asarray(mesh.bottom, dtype=float)

    fill = float(init.prewet_fill)
    wl_bin = thalweg + fill * (stage - thalweg)
    s_node = _centerline_arclength(cfg, mesh)
    wl = np.interp(s_node, centers, wl_bin)
    depth = np.where(mask, np.maximum(wl - bottom, 0.0), 0.0)
    log.info("  normal-depth pre-wet: %d cross-sections, normal depth over thalweg "
             "%.2f m mean (Q=%.3f m3/s, slope %.4f..%.4f), seeded at fill %.2f "
             "-> %.2f m mean over thalweg",
             int(ok.sum()), float(np.mean(stage - thalweg)), discharge,
             float(slope.min()), float(slope.max()), fill,
             float(np.mean(wl_bin - thalweg)))
    return depth


def _longitudinal_prewet_depth(s_node, bottom, mask, depth_val, bed_percentile=25.0):
    """Pre-wet water depth from a *longitudinally smoothed thalweg* profile.

    Channel nodes are binned along the reach (arc length *s_node*); a low percentile
    of the bed per bin (the thalweg, robust to pits) is smoothed and interpolated
    into a target water surface ``wl(s) = thalweg(s) + depth_val``. The depth is
    ``max(wl - bottom, 0)`` on channel nodes (dry elsewhere): laterally near-flat per
    cross-section, following the reach gradient, ~``depth_val`` over the low-flow
    channel and tapering to 0 up the banks. Referencing the thalweg (not the section
    mean, which the high banks inflate) keeps the seeded surface close to the steady
    profile, so the hotstart drains only a little before converging - while still
    removing the jagged surface / channel-edge "dam" of a constant-depth seed that
    diverges on steep bathymetry.
    """
    import numpy as np

    s_ch, bed_ch = s_node[mask], bottom[mask]
    span = float(s_ch.max() - s_ch.min()) or 1.0
    nbins = int(np.clip(span / 5.0, 8, 400))             # ~5 m longitudinal bins
    edges = np.linspace(s_ch.min(), s_ch.max() + 1e-9, nbins + 1)
    which = np.clip(np.digitize(s_ch, edges) - 1, 0, nbins - 1)
    centers = 0.5 * (edges[:-1] + edges[1:])
    binbed = np.full(nbins, np.nan)
    for b in range(nbins):                               # per-bin thalweg (percentile)
        sel = bed_ch[which == b]
        if sel.size:
            binbed[b] = np.percentile(sel, bed_percentile)
    valid = ~np.isnan(binbed)
    binbed = np.interp(centers, centers[valid], binbed[valid])
    # moving-average smoothing along the reach (~1/25 of its length)
    k = max(1, nbins // 25)
    binbed = np.convolve(np.pad(binbed, k, mode="edge"),
                         np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
    wl = np.interp(s_node, centers, binbed) + depth_val
    return np.where(mask, np.maximum(wl - bottom, 0.0), 0.0)


def write_initial_conditions(cfg: Config, mesh) -> Path:
    """Write the hotstart SELAFIN that pre-wets the channel for a stable start.

    Seeds WATER DEPTH on the ``*channel*`` mesh-zone nodes (zero velocity, dry
    elsewhere) on the geometry's own mesh; TELEMAC reads it as the PREVIOUS
    COMPUTATION FILE (see :func:`write_cas`) so the run continues from a pre-wetted
    channel instead of advancing the wetting front from a dry bed.

    The seeded water surface comes from ``initialization.prewet_mode``:

    * ``normal-depth`` (default): the normal-flow stage of the real cross-sections at
      the case discharge, scaled by ``prewet_fill``
      (:func:`_normal_depth_prewet_depth`). The seeded surface then tracks the surface
      the run converges to, so no water is laid down above it.
    * ``constant``: the older longitudinally smoothed "low bed percentile +
      ``prewet_depth``" surface (:func:`_longitudinal_prewet_depth`). Also the
      automatic fallback when there is no centerline or no discharge to size the
      normal depth with - a plain constant depth would make the seeded surface as
      jagged as the bed and leave a depth "dam" at every channel/floodplain edge,
      which diverges at t=0 on steep terrain.

    Whatever the mode, nodes that would receive less than
    ``initialization.prewet_min_depth`` are left dry: a feathered seed margin has
    no flow worth hotstarting and is exactly what turns into stagnant film.

    **Drainable seeding** (``initialization.drainable_prewet``, on by default): the
    depth is measured from the node's *spill* elevation (:func:`spill_elevations`)
    rather than from the bed, so no water is ever seeded below the rim of a closed
    depression. Seeding a bowl the flow would never fill leaves a pond that cannot
    drain - TELEMAC-2D has no infiltration or evaporation - and it survives to the
    end of the run as a stagnant, wrongly wetted alcove or side channel. Referencing
    the spill elevation removes exactly that water and nothing else: on ground that
    drains freely the spill elevation *is* the bed, so the open channel is seeded
    unchanged.
    """
    import numpy as np

    from axqua.solvers.telemac import mesh as mesh_mod
    from axqua.core import selafin

    init = cfg.initialization
    depth_val = float(init.prewet_depth)
    mask = mesh_mod.channel_node_mask(cfg, mesh)
    discharge = _prewet_discharge(cfg)
    depth = how = None
    if init.prewet_mode == "normal-depth" and cfg.geodata.channel_centerline is not None \
            and discharge is not None:
        try:
            depth = _normal_depth_prewet_depth(cfg, mesh, mask, discharge)
            how = (f"normal-depth surface at Q={discharge:g} m3/s, "
                   f"fill {init.prewet_fill:g}")
        except Exception as exc:  # noqa: BLE001 - a seed is only a starting state
            # A reach too short to section, or a centerline that misses the channel
            # zones, must not fail the build: fall back to the older seed and say so.
            log.warning("  normal-depth pre-wet unavailable (%s: %s); falling back to "
                        "the constant-depth seed", type(exc).__name__, exc)
    if depth is None and cfg.geodata.channel_centerline is not None:
        s_node = _centerline_arclength(cfg, mesh)
        depth = _longitudinal_prewet_depth(s_node, mesh.bottom, mask, depth_val)
        how = "smoothed longitudinal surface"
    elif depth is None:
        depth = np.where(mask, depth_val, 0.0)
        how = "constant depth (no centerline)"
    # WATER TABLE under the porous patch. Computed from the seeded surface just built
    # (the plane needs the channel level at each internal line) and re-applied AFTER
    # both filters below: a groundwater-fed pool is not trapped seed water, and the
    # filters exist precisely to remove water that has no source. This one has one.
    # Without it such a pool stays dry for the whole run - it sits on a bar ABOVE the
    # channel, so no surface flow can ever reach it.
    supported = np.zeros(depth.shape, dtype=float)
    if cfg.percolation.water_table == "phreatic":
        from axqua.solvers.telemac import watertable

        plane = watertable.fit_phreatic_plane(cfg, mesh, surface=mesh.bottom + depth)
        if plane is not None:
            patch = watertable.patch_node_mask(cfg, mesh)
            supported = watertable.water_table_depth(plane, mesh, patch)
            area = _nodal_areas(mesh)
            log.info("  %s", watertable.describe(plane, mesh, patch, area))
            how += ", water table"

    floor = float(init.prewet_min_depth)
    if floor > 0.0:
        thin = (depth > 0.0) & (depth < floor)
        if thin.any():
            log.info("  dropped %d seeded nodes thinner than the %.2f m floor "
                     "(a feathered seed margin becomes stagnant film)",
                     int(thin.sum()), floor)
            depth = np.where(thin, 0.0, depth)
        how += f", >= {floor:g} m"
    if cfg.initialization.drainable_prewet:
        bottom = np.asarray(mesh.bottom, dtype=float)
        tol = float(cfg.initialization.drainable_tolerance)
        # Seed only ground that drains FREELY to the outflow, i.e. whose spill
        # elevation is its own bed (within *tol*, a DEM-noise allowance). Anywhere
        # behind a rim is left dry.
        #
        # Merely being *connected* at the seeded level is not enough: such a column
        # drains only down to the rim and the remainder then stays put for the whole
        # run, because a 2D model has neither infiltration nor evaporation. On this
        # case that residue is ~314 m3 - which is precisely the ~322 m3 of water
        # found standing still at under 2 cm/s in the previous result. Under-seeding
        # a genuine channel pool costs nothing by comparison: the flow refills it
        # within seconds of the start.
        spill = spill_elevations(mesh, _liquid_node_mask(cfg, mesh, "outflow"))
        free = spill <= bottom + tol
        drainable = np.where(free, depth, 0.0)
        seeded = depth > 0.01
        dropped = int((seeded & ~free).sum())
        residue = float(np.maximum(spill - bottom, 0.0)[free & (drainable > 0.01)].sum())
        log.info("  drainable seeding (tol %.3f m): dropped %d of %d seeded nodes "
                 "(%.1f%% of the seeded depth-sum) that sit behind a rim and could "
                 "never drain; residual trapped depth-sum %.2f m",
                 tol, dropped, int(seeded.sum()),
                 100.0 * (1.0 - drainable.sum() / max(depth.sum(), 1e-9)), residue)
        depth = drainable
        how += ", drainable"

    # re-impose the water table: whatever the filters removed, ground below the bar's
    # phreatic surface is genuinely wet and stays seeded to it
    if supported.any():
        raised = supported > depth
        if raised.any():
            log.info("  water table: restored %d node(s) the seed filters had emptied "
                     "(%.1f m3) - a groundwater-fed pool has a source, so the "
                     "drainable and min-depth filters must not apply to it",
                     int(raised.sum()),
                     float(((supported - depth)[raised] * _nodal_areas(mesh)[raised]).sum()))
        depth = np.maximum(depth, supported)

    # MANDATORY, and applied after every filter: TELEMAC's DEBIMP distributes the
    # prescribed discharge over the inflow section by scaling a velocity profile with
    # Q/Q1, Q1 proportional to the integral of H along that section. A dry inflow
    # gives Q1 = 0 and the run aborts at t=0 with "DEBIMP: PROBLEM ON BOUNDARY
    # NUMBER n". The seed filters above have no reason to keep that section wet - the
    # normal-depth seed reaches its shallowest exactly at the upstream end, and both
    # the min-depth floor and the drainable test can then empty it - so the inflow
    # plug is re-imposed here, the same one write_dry_start_conditions lays down.
    plug = _inflow_plug_mask(cfg, mesh)
    if plug is not None:
        seed = float(init.dry_start_depth)
        short = plug & (depth < seed)
        if short.any():
            log.info("  inflow plug: raised %d node(s) within %.1f m of the inflow to "
                     "%.2f m (DEBIMP aborts on a dry inflow cross-section)",
                     int(short.sum()), _inflow_plug_extent(cfg), seed)
            depth = np.where(short, seed, depth)
            how += ", inflow plug"

    path = cfg.model_path(cfg.ic_slf)
    selafin.write_initial_state(
        path, x=mesh.x, y=mesh.y, ikle=mesh.triangles + 1, ipobo=mesh.ipobo,
        depth=depth, title=f"{cfg.name} initial conditions",
        bottom=_bed_for_gaia(cfg, mesh),
    )
    area = _nodal_areas(mesh)
    seeded = depth > 0.0
    log.info("  pre-wet %d/%d channel nodes (%s): %.0f m2 wetted, %.0f m3 seeded, "
             "mean depth %.2f m, max %.2f m -> %s",
             int(seeded.sum()), mask.size, how, float(area[seeded].sum()),
             float((depth * area).sum()),
             float(depth[seeded].mean()) if seeded.any() else 0.0,
             float(depth.max()), path.name)
    return path


def _nodal_areas(mesh):
    """Per-node share of the mesh area [m2] (a third of each incident triangle)."""
    import numpy as np

    xy = np.column_stack([mesh.x, mesh.y])
    tri = xy[mesh.triangles]
    twice = ((tri[:, 1, 0] - tri[:, 0, 0]) * (tri[:, 2, 1] - tri[:, 0, 1])
             - (tri[:, 2, 0] - tri[:, 0, 0]) * (tri[:, 1, 1] - tri[:, 0, 1]))
    elem = np.abs(twice) / 2.0
    area = np.zeros(mesh.x.size, dtype=float)
    np.add.at(area, mesh.triangles.ravel(), np.repeat(elem / 3.0, 3))
    return area


def _inflow_plug_extent(cfg: Config) -> float:
    """How far from the inflow line(s) the water plug reaches [m]."""
    init = cfg.initialization
    if init.dry_start_extent is not None:
        return float(init.dry_start_extent)
    return (max(cfg.mesh.channel_size, cfg.mesh.floodplain_size)
            * cfg.mesh.size_scale * 5.0)


def _inflow_plug_mask(cfg: Config, mesh):
    """Boolean (NPOIN,) flag of the nodes forming the inflow water plug, or None
    when the case has no inflow line."""
    import numpy as np
    from shapely import contains_xy

    from axqua.solvers.telemac import boundary

    try:
        inflow = boundary.liquid_lines(cfg).get("inflow")
    except Exception as exc:  # noqa: BLE001 - a seed must not fail on a bad layer
        log.debug("no inflow plug (%s: %s)", type(exc).__name__, exc)
        return None
    if inflow is None:
        return None
    extent = _inflow_plug_extent(cfg)
    return np.asarray(contains_xy(inflow.buffer(extent), mesh.x, mesh.y), dtype=bool)


def _drop_plug_on_structures(cfg: Config, mesh, plug):
    """Take the plug off the nodes a structure stands on.

    The seed is a uniform *depth*, so a node whose bed has been raised to a crest gets
    that depth on top of the crest. Measured on munich-vsf the moment the wall
    footprints became solid: 142 plug nodes lifted to bed 3.70-3.80 m had a free
    surface at 3.90-4.00 m while the plug beside them sat at 2.46 m. Releasing a 1.5 m
    perched column at t = 0 diverged the propagation step inside the first time step,
    with GRACJG residuals climbing from 1e-5 to NaN.

    The structures are the same ones the bed raise uses, tested the same way, so the
    two cannot disagree about which nodes are on a wall.
    """
    import numpy as np

    try:
        from axqua.core.structures import (blanking_area, covered_mask,
                                           load_structures)

        structures = load_structures(cfg)
    except Exception as exc:  # noqa: BLE001 - a seed must not fail on a bad layer
        log.debug("no structures for the inflow plug (%s: %s)", type(exc).__name__, exc)
        return plug
    if not structures:
        return plug
    xy = np.column_stack([mesh.x, mesh.y])
    covered = covered_mask(structures, xy, triangles=mesh.triangles,
                           min_area=blanking_area(cfg))
    dropped = int((plug & covered).sum())
    if dropped:
        log.info("  inflow plug: %d node(s) dropped, they stand on a structure and "
                 "would have the seed depth on top of its crest", dropped)
    return plug & ~covered


def _nodes_at_liquid_lines(cfg: Config, mesh):
    """Nodes of the outer boundary at an inflow or outflow line. Unlike :func:`_liquid_node_mask`, a missing line is not replaced by the whole boundary, which would let water in below a dam."""
    import numpy as np
    from shapely import distance, points

    from axqua.solvers.telemac import boundary

    found = np.zeros(mesh.x.size, dtype=bool)
    edge = np.flatnonzero(np.asarray(mesh.ipobo) > 0)
    tolerance = 2.0 * float(cfg.mesh.floodplain_size or 1.0) * float(cfg.mesh.size_scale)
    for kind, line in boundary.liquid_lines(cfg).items():
        if kind in ("inflow", "outflow") and line is not None and edge.size:
            found[edge] |= distance(points(mesh.x[edge], mesh.y[edge]), line) <= tolerance
    return found


def level_depth(cfg: Config, mesh):
    """Water depth of every node [m] below a level surface at ``initialization.water_level``.

    Only ground that the water reaches from the inflow and outflow lines at this level is filled (:func:`spill_elevations`): the terrain below a dam and a hollow behind a ridge often lie lower than the water level and still stay dry. Where no line touches the water, it is filled from the deepest node.
    """
    import numpy as np

    level = float(cfg.initialization.water_level)
    bottom = np.asarray(mesh.bottom, dtype=float)
    below = bottom < level
    if not below.any():
        from axqua.core.errors import ConfigError

        raise ConfigError(f"the water level at the start ({level:g} m a.s.l.) is below the whole bed, whose lowest point is at {bottom.min():.2f} m a.s.l.", subject="initialization.water_level",
                          remedy="Enter the level in the height system of the terrain model.")
    seeds = below & _nodes_at_liquid_lines(cfg, mesh)
    if not seeds.any():
        seeds = np.zeros(bottom.size, dtype=bool)
        seeds[int(np.argmin(bottom))] = True
    return np.where(below & (spill_elevations(mesh, seeds) < level), level - bottom, 0.0)


def write_level_start(cfg: Config, mesh, outflow_level: float | None = None, liquids=(), inflow_q: float = 0.0) -> Path:
    """Write the initial state of a lake, a reservoir or an impounded reach: a level water surface at ``initialization.water_level`` (:func:`level_depth`).

    The water already takes the discharge *inflow_q* [m3/s] of the *liquids* (the liquid boundaries of the build) from the inflow lines that it reaches to the outflow lines (:func:`axqua.solvers.telemac.lake.through_flow`), because an inflow into water at rest would send a wave through the lake that takes hours to die away. Without them it is at rest.

    A tributary that enters above this level keeps the filled stretch at its inflow line, as in the dry start, because TELEMAC cannot let a discharge in through a dry section. An inflow line that the water reaches needs none: it would only lift the nodes at the banks above the level.
    """
    import numpy as np
    from shapely import contains_xy

    from axqua.core import selafin
    from axqua.solvers.telemac import boundary
    from axqua.solvers.telemac.lake import through_flow

    level = float(cfg.initialization.water_level)
    depth = level_depth(cfg, mesh)
    area = _nodal_areas(mesh)
    filled = depth > 0.0
    log.info("  water up to %.2f m a.s.l.: %.0f m2, %.0f m3, mean depth %.2f m, at most %.2f m", level,
             float(area[filled].sum()), float((depth * area).sum()), float((depth * area).sum() / area[filled].sum()), float(depth.max()))
    hollow = (np.asarray(mesh.bottom, float) < level) & ~filled
    if hollow.any():
        log.info("  %.0f m2 of ground below this level stay dry, because the water cannot reach them from the inflow and outflow lines", float(area[hollow].sum()))
    if outflow_level is not None and abs(outflow_level - level) > 0.01:
        log.warning("  the run starts with a water level of %.2f m a.s.l., but the outflow line prescribes %.2f m a.s.l.: the difference runs through the model as a wave and has to die away first",
                    level, outflow_level)
    seed, extent = float(cfg.initialization.dry_start_depth), _inflow_plug_extent(cfg)
    inflow = boundary.liquid_lines(cfg).get("inflow")
    for line in getattr(inflow, "geoms", [inflow] if inflow is not None else []):
        near = _drop_plug_on_structures(cfg, mesh, np.asarray(contains_xy(line.buffer(extent), mesh.x, mesh.y), dtype=bool))
        if near.any() and depth[near].max() < seed:
            log.info("  an inflow line lies above this level: filled %d node(s) within %.1f m of it to a depth of %.2f m, so that the discharge can enter", int(near.sum()), extent, seed)
            depth = np.where(near, seed, depth)
    flows = inflow_shares(liquids, inflow_q) | {index: -q for index, q in outlet_shares(cfg, liquids, inflow_q).items()}
    holding = [node for lb in liquids if lb.index not in flows for node in lb.nodes]
    u, v = through_flow(mesh, np.where(filled, depth, 0.0), [(lb.nodes, flows[lb.index]) for lb in liquids if lb.index in flows], holding)
    speed = np.hypot(u, v)
    if speed.any():
        log.info("  the run starts with the flow from the inflow to the outflow in this water: median %.3f m/s, at most %.2f m/s", float(np.median(speed[filled])), float(speed.max()))
    path = cfg.model_path(cfg.ic_slf)
    selafin.write_initial_state(path, x=mesh.x, y=mesh.y, ikle=mesh.triangles + 1, ipobo=mesh.ipobo, depth=depth, velocity_u=u, velocity_v=v,
                                title=f"{cfg.name} level water surface", bottom=_bed_for_gaia(cfg, mesh))
    return path


def write_dry_start_conditions(cfg: Config, mesh) -> Path | None:
    """Write the DRY-START initial-conditions SELAFIN: a thin water plug only on the
    nodes near the inflow line(s), dry everywhere else.

    A fully dry bed (``ZERO DEPTH``) makes TELEMAC's DEBIMP abort at a prescribed-Q
    inflow ("PROBLEM ON BOUNDARY ... CHECK THE WATER DEPTHS"): with no water at the
    boundary the discharge cannot be distributed. So instead of pre-wetting the whole
    channel, we wet *only* a strip within ``dry_start_extent`` of the inflow line(s)
    to ``dry_start_depth`` (deep enough to keep the inflow subcritical) and leave the
    rest of the domain dry. TELEMAC continues from this file and the flow wets the
    reach from the inflow. Returns the path, or ``None`` when there is no inflow line
    (the caller then uses the analytical dry initial condition).
    """
    import numpy as np

    from axqua.core import selafin

    plug = _inflow_plug_mask(cfg, mesh)
    if plug is None:
        return None
    plug = _drop_plug_on_structures(cfg, mesh, plug)
    seed = float(cfg.initialization.dry_start_depth)
    depth = np.where(plug, seed, 0.0)
    extent = _inflow_plug_extent(cfg)
    path = cfg.model_path(cfg.ic_slf)
    selafin.write_initial_state(
        path, x=mesh.x, y=mesh.y, ikle=mesh.triangles + 1, ipobo=mesh.ipobo,
        depth=depth, title=f"{cfg.name} dry start (inflow plug)",
        bottom=_bed_for_gaia(cfg, mesh),
    )
    log.info("  dry start: seeded %d/%d inflow-plug nodes to %.2f m (within %.1f m of "
             "the inflow), dry elsewhere -> %s",
             int(plug.sum()), plug.size, seed, extent, path.name)
    return path


def _bed_for_gaia(cfg: Config, mesh):
    """The bed for a previous-computation file when GAIA is coupled, else None: TELEMAC
    with GAIA stops without it, and without GAIA the file stays as it was."""
    if not cfg.morphodynamics.enabled:
        return None
    return getattr(mesh, "bottom", None)


def inflow_shares(liquids: list[LiquidBoundary], inflow_q: float) -> dict[int, float]:
    """Discharge [m3/s] of every inflow line by its number: its own where every inflow line has one, otherwise a share of the total *inflow_q* by the number of its nodes."""
    inflows = [b for b in liquids if b.kind == "inflow"]
    if inflows and all(b.discharge is not None for b in inflows):
        return {b.index: float(b.discharge) for b in inflows}
    nodes = sum(b.n_nodes for b in inflows) or 1
    return {b.index: inflow_q * b.n_nodes / nodes for b in inflows}


def outlet_shares(cfg: Config, liquids: list[LiquidBoundary], inflow_q: float) -> dict[int, float]:
    """Discharge [m3/s, positive] of every outflow line that takes a discharge (:func:`axqua.core.boundaries.takes_discharge`), by its number: its own (``Target flow``), otherwise, by the number of its nodes, a share of what the inflow lines bring in and the other outlets leave. The shares are those of a lake whose outlets release what flows in."""
    takers = [b for b in liquids if b.kind == "outflow" and takes_discharge(line_condition(cfg, b))]
    rest = sum(inflow_shares(liquids, inflow_q).values()) - sum(b.discharge for b in takers if b.discharge is not None)
    nodes = sum(b.n_nodes for b in takers if b.discharge is None) or 1
    return {b.index: float(b.discharge) if b.discharge is not None else max(rest, 0.0) * b.n_nodes / nodes for b in takers}


def _prescribed_arrays(cfg: Config, liquids: list[LiquidBoundary],
                       inflow_q: float, outflow_wse: float | dict | None
                       ) -> tuple[str, str, str]:
    """Build PRESCRIBED FLOWRATES / ELEVATIONS / VELOCITY PROFILES, ordered by
    liquid-boundary index. Unused slots get a harmless placeholder.

    A free (Neumann) outflow prescribes nothing, so its elevation slot is a
    placeholder; ``stage_discharge`` / ``elevation`` instead prescribe *outflow_wse*. An
    outflow line that takes a discharge has it as a negative flowrate (:func:`outlet_shares`).

    *inflow_q* is the **total** reach discharge. When each inflow boundary has
    its **own** ``LiquidBoundary.discharge`` (per-line values from the layer's flow
    column, e.g. two upstream inflows of 1.6 and 0.8 m3/s), those are prescribed
    directly. Otherwise *inflow_q* is distributed across the inflow boundaries in
    proportion to their node count (a width/conveyance proxy) so the total prescribed
    inflow stays *inflow_q* - prescribing the full Q on each would multiply the
    supplied discharge and flood the domain.

    *outflow_wse* is one level for every outflow line, or ``{index: level}`` where the
    outflow lines of a hydrology case have conditions of their own; each line is free
    or not by its own condition (:func:`axqua.core.boundaries.line_condition`).
    """
    shares, taken = inflow_shares(liquids, inflow_q), outlet_shares(cfg, liquids, inflow_q)
    flow, elev, prof = [], [], []
    for lb in sorted(liquids, key=lambda b: b.index):
        if lb.kind == "inflow":
            flow.append(f"{shares[lb.index]:.4f}")
            elev.append("0.")                   # ignored for an inflow boundary
            prof.append("4")                    # ~ proportional to sqrt(depth)
        elif lb.index in taken:
            flow.append(f"{0.0 - taken[lb.index]:.4f}")
            elev.append("0.")
            prof.append("4")
        else:
            flow.append("0.")                   # ignored for an outflow boundary
            wse = (outflow_wse.get(lb.index) if isinstance(outflow_wse, dict)
                   else outflow_wse)
            free = outlet_level(line_condition(cfg, lb)) is None
            elev.append("0." if free or wse is None else f"{wse:.4f}")
            prof.append("1")                    # constant normal profile
    return ";".join(flow), ";".join(elev), ";".join(prof)


def write_liquid_boundaries(cfg: Config, liquids: list[LiquidBoundary],
                            inflow, outflow_wse_fn=None, *, n_tracers: int = 1) -> Path:
    """Write the TELEMAC liquid-boundaries (hydrograph) file for the unsteady run.

    One column per liquid boundary, in boundary-index order: ``Q(i)`` for inflows
    (the total reach discharge at each time split across the inflow boundaries by
    node share, exactly as the steady prescribed flowrates, or the hydrograph of each
    line where the table has one, ``inflow.lines``) and ``SL(i)`` for
    prescribed-elevation outflows (``outflow_wse_fn(Q)`` - the rating-curve stage at
    that discharge). A free (Neumann) outflow prescribes nothing and gets no column. An outflow line that takes a discharge gets a column ``Q(i)`` with negative values where its discharge changes: from its own column in the table (``inflow.outlets``), or as its share of the inflow where it has no discharge of its own. Otherwise TELEMAC keeps the constant value of the steering file.
    Where the series has water temperatures (``inflow.temperatures``), one column
    ``TR(i,1)`` per inflow line follows (``TR(i,m)`` for each of *n_tracers* temperatures, which all enter alike). Where it has suspended sediment (``inflow.concentrations``, kg/m3), the column of GAIA's suspended class follows, the tracer after those of the steering file. The first column is the time ``T`` in seconds. *outflow_wse_fn* may be ``{index:
    callable}`` where the outflow lines of a hydrology case have conditions of their own.
    """
    import numpy as np

    # a level comes from the file only where the outflow prescribes one that the file
    # can give: not for a free outflow, and not for a hydrology outlet on TELEMAC's
    # stage-discharge curve, whose level TELEMAC takes from the curve itself
    def has_level(lb) -> bool:
        return outlet_level(line_condition(cfg, lb)) not in (None, "curve")

    def level_of(lb, qt) -> float:
        fn = (outflow_wse_fn.get(lb.index) if isinstance(outflow_wse_fn, dict)
              else outflow_wse_fn)
        return fn(qt) if fn else 0.0

    ordered = sorted(liquids, key=lambda b: b.index)
    inflows = [b for b in ordered if b.kind == "inflow"]
    # the outlets that take a discharge: from the table, constant (no column), or sharing what the others leave of the inflow
    released = getattr(inflow, "outlets", None) or {}
    takers = [b for b in ordered if b.kind == "outflow" and takes_discharge(line_condition(cfg, b))]
    sharing = [b for b in takers if b.index not in released and b.discharge is None]
    constant = sum(b.discharge for b in takers if b.index not in released and b.discharge is not None)
    varying = {*released, *(b.index for b in sharing)}
    per_line = bool(inflows) and all(b.discharge is not None for b in inflows)
    disch_total = sum(b.discharge for b in inflows) if per_line else 0.0
    inflow_nodes = sum(b.n_nodes for b in inflows) or 1
    times = inflow.times_s
    q = np.asarray(inflow.discharge, dtype=float)
    if times is None or len(times) < 2:          # degenerate: hold a constant value
        times = np.array([0.0, 3600.0])
        q = np.array([q[-1], q[-1]])

    own = getattr(inflow, "lines", None)
    temps = getattr(inflow, "temperatures", None)
    conc = getattr(inflow, "concentrations", None)
    header = ["T"] + [f"Q({lb.index})" if lb.kind == "inflow" or lb.index in varying else f"SL({lb.index})"
                      for lb in ordered if lb.kind == "inflow" or lb.index in varying or has_level(lb)]
    units = ["s"] + ["m3/s" if c.startswith("Q") else "m" for c in header[1:]]
    if temps:
        # the water temperature is TELEMAC's tracer 1 (WAQTEL's thermal process)
        header += [f"TR({lb.index},{m})" for m in range(1, n_tracers + 1) for lb in inflows]
        units += ["degC"] * (n_tracers * len(inflows))
    if conc:
        # GAIA's suspended class follows the tracers of the steering file (lecdon_telemac2d.f)
        first = (n_tracers if temps else 0) + 1
        header += [f"TR({lb.index},{first})" for lb in inflows]
        units += ["kg/m3"] * len(inflows)
    lines = ["# liquid-boundaries hydrograph generated by axqua", " ".join(header),
             " ".join(units)]
    for k, (t, qt) in enumerate(zip(np.asarray(times, dtype=float), q)):
        row = [f"{t:.1f}"]
        for lb in ordered:
            if lb.kind == "inflow":
                # split the total hydrograph value qt by the per-line discharge ratio
                # when available, else by node share (matching the steady prescription)
                if own:                         # a hydrograph of its own
                    row.append(f"{own[lb.index][k]:.4f}")
                elif per_line and disch_total > 0:
                    row.append(f"{qt * lb.discharge / disch_total:.4f}")
                else:
                    row.append(f"{qt * lb.n_nodes / inflow_nodes:.4f}")
            elif lb.index in released:
                row.append(f"{0.0 - released[lb.index][k]:.4f}")             # 0.0 - 0.0 is written without a sign
            elif lb.index in varying:
                rest = qt - constant - sum(values[k] for values in released.values())
                row.append(f"{0.0 - max(rest, 0.0) * lb.n_nodes / sum(b.n_nodes for b in sharing):.4f}")
            elif has_level(lb):
                row.append(f"{level_of(lb, qt):.4f}")
        if temps:
            row += [f"{temps[lb.index][k]:.4f}" for lb in inflows] * n_tracers
        if conc:
            row += [f"{conc[lb.index][k]:.6f}" for lb in inflows]
        lines.append(" ".join(row))
    path = cfg.model_path(cfg.liquid_boundaries_file)
    path.write_text("\n".join(lines) + "\n")
    return path


def _region_coords(region) -> list[tuple[float, float]]:
    """Exterior vertices of a source region, without the closing duplicate."""
    return [(float(x), float(y)) for x, y in list(region.polygon.exterior.coords)[:-1]]


def write_source_regions(cfg: Config, regions: list) -> Path:
    """Write the TELEMAC ``SOURCE REGIONS DATA FILE`` (``source-regions.txt``).

    Format (``read_source_data.f``): ``#`` comment lines; per region a header line
    ``X(i)   Y(i)`` followed by one ``x y`` vertex pair per line; a ``#`` comment
    line terminates each region block. The region order defines TELEMAC's region
    numbering and must match the order of ``WATER DISCHARGE OF SOURCES`` in the
    ``.cas`` (both come from the same *regions* list here). TELEMAC assigns every
    mesh node inside a polygon to its region and spreads the region discharge
    uniformly over the enclosed area (``telemac2d_init.F`` / ``prosou.f``).

    **No blank lines, and no line may start with a space or tab.**
    ``read_source_data.f`` skips leading whitespace with a ``GO TO 2`` that jumps
    back onto ``2 CONTINUE`` - which re-runs ``IDEB=1``. Any whitespace-only line
    reaching that block therefore loops forever: the solver spins at 100% CPU
    right after ``RESCUE : SPALART ALLMARAS``, with no error, no time step and no
    end (only ``MAXIMUM NUMBER OF TIME STEPS``, unused here, would ever stop it).
    Hence the ``#`` block terminators rather than blank separator lines.
    """
    lines = ["# axqua: internal source/sink regions (losing-gaining reach)"]
    for i, region in enumerate(regions, start=1):
        lines += [
            (f"# region {i}: {region.name} ({region.discharge:+g} m3/s, "
             f"{region.area:.0f} m2)"),
            f"X({i})   Y({i})",
        ]
        lines += [f"{x:.3f} {y:.3f}" for x, y in _region_coords(region)]
        lines.append("#")   # terminates the block; never a blank line (see above)
    path = cfg.model_path(cfg.source_regions_file)
    path.write_text("\n".join(lines) + "\n")
    return path


def write_cas(cfg: Config, liquids: list[LiquidBoundary],
              inflow_q: float, outflow_wse: float | None = None,
              gaia_cas: str | None = None,
              previous_computation: str | None = None,
              turbulence_model: int | None = None,
              unsteady: bool = False, liquid_boundaries_file: str | None = None,
              duration: float | None = None, out_name: str | None = None,
              results_name: str | None = None,
              n_distributive_corrections: int | None = None,
              sections_input: str | None = None, sections_output: str | None = None,
              hotstart_note: str | None = None,
              source_regions: "list | None" = None,
              extra_block: list[str] | None = None,
              printouts: str | None = None,
              printout_periods: tuple[int, int] | None = None,
              regime_label: str | None = None,
              finite_volumes: bool | None = None,
              needs_fortran: bool = False) -> Path:
    """Write a TELEMAC-2D steering (.cas) file.

    The default (``unsteady=False``, ``out_name=None``) writes the **steady** initial
    run to ``cfg.cas_file`` (``steady2d.cas``). With ``unsteady=True`` and a
    ``liquid_boundaries_file`` it writes a hydrograph-driven run (Q(t)/SL(t) read
    from that file, total time from ``duration``) - the pipeline emits it as
    ``unsteady2d.cas`` when the inflow has a varying series, and
    :mod:`axqua.solvers.telemac.unsteady` writes the recommended one hotstarted from the steady
    result.

    *turbulence_model* is the resolved TELEMAC model number (see
    :func:`select_turbulence_model`); when None it is selected from the config here.

    When *previous_computation* is given the case is continued from that SELAFIN -
    the flow field is read from it instead of the analytical INITIAL CONDITIONS, with
    the clock reset to zero. This is either the pre-wetted/dry-start hotstart from
    :func:`write_initial_conditions` (the steady run) or the converged **steady result**
    the unsteady run continues from; *hotstart_note* overrides the comment line.

    *results_name* overrides the RESULTS FILE (so an unsteady run continued from the
    steady ``r2d.slf`` writes to a distinct file rather than clobbering its own input).
    *n_distributive_corrections* emits ``NUMBER OF CORRECTIONS OF DISTRIBUTIVE
    SCHEMES`` (the developers' >=2 recommendation for quasi-steady runs).
    *sections_input* / *sections_output* wire the CONTROL SECTIONS keywords so the run
    reports the flux across each open boundary (see :func:`axqua.unsteady`).
    *source_regions* (a :class:`axqua.boundary.InternalSourceRegion` list) adds
    the internal losing/gaining exchange - as SOURCE REGIONS keywords referencing
    the file written by :func:`write_source_regions`, or, in ``percolation.mode:
    fortran``, as the FORTRAN FILE + RAIN keywords for the generated USER_RAIN
    routine (see :mod:`axqua.solvers.telemac.fortran`).

    *needs_fortran* names the ``FORTRAN FILE`` folder for a routine the caller wrote into
    it (the heat exchange) where nothing else of the case names it.

    *extra_block* lines are added before the user overrides (the keywords of a
    hydrology run, :mod:`axqua.solvers.telemac.hydrology`); *printouts* replaces the
    graphic printout variables, *printout_periods* the graphic and listing periods in
    steps, and *regime_label* the regime named in the title. *finite_volumes*
    overrides ``hydrodynamics.finite_volumes`` (a hydrology run chooses its kernel).
    """
    h = cfg.hydrodynamics
    fv = h.finite_volumes if finite_volumes is None else bool(finite_volumes)
    flow, elev, prof = _prescribed_arrays(cfg, liquids, inflow_q, outflow_wse)
    n_liquid = len(liquids)
    regime = regime_label or ("unsteady" if unsteady else "steady")
    if turbulence_model is None:
        turbulence_model = select_turbulence_model(cfg, None)[0]
    # finalize the turbulence model up front (the finite volumes of TELEMAC as released
    # accept only model 1) so the graphic-printout list and every block below agree on
    # the same model.
    turb_model = turbulence_model
    if fv and turb_model != 1 and not fv_turbulence(cfg):
        # init_fv.f of every release rejects ITURB>=2 ('TURBULENCE MODEL NOT TAKEN INTO
        # ACCOUNT'); aXqua's changes to TELEMAC (installed by default) run them all.
        log.warning("finite volumes accept only TURBULENCE MODEL 1 (constant "
                    "viscosity) in TELEMAC as released; overriding the selected model %d "
                    "(%s). TELEMAC installed with aXqua's changes runs every model in "
                    "finite volumes", turb_model, TURB_NAMES.get(turb_model, "?"))
        turb_model = 1
    # K (TKE) and E (its dissipation) only exist for the k-epsilon model (3); request
    # them as graphic outputs there so the results carry the turbulence fields too.
    # K,E for k-epsilon; the eddy viscosity D for LES, whose viscosity depends on
    # the mesh and the bed term (axqua.solvers.telemac.turbulence_fortran)
    printvars = (printouts or "U,V,S,B,H,M,Q,F") + {3: ",K,E", 4: ",D"}.get(turb_model, "")
    # the suspended classes of GAIA are TELEMAC-2D tracers after the user's, and GAIA's own
    # results file holds no concentration (its dictionary lists CSi, nomvar_gaia.f of v9.1
    # defines none): without the tracers here the suspended sediment, the inflow's included,
    # is in no result. T* is every tracer (TELEMAC-2D user manual, chapter 9).
    if (gaia_cas and cfg.morphodynamics.suspended_classes
            and "T*" not in printvars.split(",")):
        printvars += ",T*"
    graphic_period, listing_period = printout_periods or (h.graphic_printout_period,
                                                          h.listing_printout_period)

    if previous_computation:
        # since TELEMAC release 9.0 the boolean COMPUTATION CONTINUED keyword is
        # gone; supplying PREVIOUS COMPUTATION FILE alone triggers the continuation.
        initial_conditions = [
            hotstart_note or "/ pre-wetted hotstart (channel seeded with water; see axqua)",
            f"PREVIOUS COMPUTATION FILE : {previous_computation}",
            "INITIAL TIME SET TO ZERO : YES",
        ]
    else:
        initial_conditions = [f"INITIAL CONDITIONS : '{cfg.initialization.initial_conditions}'"]

    # how the run is bounded. A hydrograph run uses DURATION (seconds). For the steady
    # march, NUMBER OF TIME STEPS bounds a FIXED-step run - but it does NOT bound a
    # VARIABLE TIME-STEP run (the CFL-driven dt is unknown a priori, so TELEMAC needs a
    # simulated DURATION; with NUMBER OF TIME STEPS the run never terminates). So cap a
    # variable-step run by DURATION = n_time_steps * time_step; the steady-state
    # auto-stop ends it at equilibrium well before this generous fallback.
    if duration is not None:
        duration_line = f"DURATION : {duration:.1f}"
    elif h.variable_timestep:
        # explicit hydrodynamics.duration decouples the simulated time from the small
        # CFL start step; else fall back to n_time_steps * time_step.
        sim_duration = h.duration if h.duration is not None else h.n_time_steps * h.time_step
        duration_line = f"DURATION : {sim_duration:.1f}"
    else:
        duration_line = f"NUMBER OF TIME STEPS : {h.n_time_steps}"

    lines: list[str] = [
        "/" + "-" * 68,
        f"/ TELEMAC2D steering file generated by axqua for case '{cfg.name}'",
        f"/ regime: {regime}",
        "/" + "-" * 68,
        f"TITLE : '{cfg.name} {regime}'",
        "/",
        "/ INPUT / OUTPUT FILES",
        f"GEOMETRY FILE : {cfg.geometry_slf}",
        f"BOUNDARY CONDITIONS FILE : {cfg.boundary_cli}",
        *([f"LIQUID BOUNDARIES FILE : {liquid_boundaries_file}"]
          if (unsteady and liquid_boundaries_file) else []),
        f"RESULTS FILE : {results_name or cfg.results_slf}",
        # control sections: report the flux across each open boundary (verifies
        # Q_in(t) vs Q_out(t) for the unsteady run) - see axqua.unsteady.
        *([f"SECTIONS INPUT FILE : {sections_input}",
           f"SECTIONS OUTPUT FILE : {sections_output}"]
          if (sections_input and sections_output) else []),
        "MASS-BALANCE : YES",
        # M = scalar velocity (sqrt(u^2+v^2)); written so the results carry
        # SCALAR VELOCITY directly, which HydroBayesCal reads as a calibration QoI.
        # K,E (TKE + dissipation) are appended for the k-epsilon model (see above).
        f"VARIABLES FOR GRAPHIC PRINTOUTS : '{printvars}'",
        "PRINTING CUMULATED FLOWRATES : YES",
        "/",
        "/ TIME",
        f"TIME STEP : {h.time_step}",
        # CFL-adaptive marching: with VARIABLE TIME-STEP the TIME STEP above is just
        # the initial/maximum, and TELEMAC shrinks it to hold DESIRED COURANT NUMBER
        # (essential on the fine channel mesh, where a fixed 1 s step is unstable).
        *(["VARIABLE TIME-STEP : YES",
           f"DESIRED COURANT NUMBER : {h.courant}"]
          if h.variable_timestep else []),
        duration_line,
        f"GRAPHIC PRINTOUT PERIOD : {graphic_period}",
        f"LISTING PRINTOUT PERIOD : {listing_period}",
        # OPT-IN steady-state auto-stop (off by default, steady run only). TELEMAC's
        # steady.f stops when |X - X_prev| over two CONSECUTIVE TIME STEPS falls below
        # STOP CRITERIA - an ABSOLUTE per-step change. With VARIABLE TIME-STEP the dt is
        # tiny, so this triggers during a slow transient (still-filling reach) long
        # before the fluxes balance; convergence is judged by the flux balance instead
        # (axqua.flux_convergence). Only emit it for a steady, FIXED-step run.
        *(["STOP IF A STEADY STATE IS REACHED : YES",
           f"STOP CRITERIA : {h.stop_criteria}"]
          if (h.stop_if_steady and not unsteady and not h.variable_timestep) else []),
        "/",
    ]

    # numerics: finite elements (default) vs finite volumes ------------------
    if fv:
        lines += [
            "/ NUMERICS (finite volumes: robust for transcritical wetting/drying;",
            "/ explicit scheme -> time step is CFL-bound via VARIABLE TIME-STEP above)",
            "EQUATIONS : 'SAINT-VENANT FV'",
            f"FINITE VOLUME SCHEME : {h.finite_volume_scheme}",        # 5 = HLLC
            f"FINITE VOLUME SCHEME SPACE ORDER : {h.fv_space_order}",  # 2 = MUSCL
        ]
    else:
        lines += [
            "/ NUMERICS (finite elements)",
            "ADVECTION : YES",
            "TREATMENT OF THE LINEAR SYSTEM : 2",
            # LINEAR elements for H and U,V - required by the distributive advection
            # scheme 14 (else TELEMAC stops on quasi-bubble/quadratic elements).
            f"DISCRETIZATIONS IN SPACE : {h.discretizations_in_space}",
            "SCHEME FOR ADVECTION OF VELOCITIES : 14",
            f"MAXIMUM NUMBER OF ITERATIONS FOR ADVECTION SCHEMES : {h.max_advection_iterations}",
            f"NUMBER OF SUB-ITERATIONS FOR NON-LINEARITIES : {h.advection_sub_iterations}",
            # predictor-corrector (distributive) schemes need >=2 corrections per step
            # for a well-converged QUASI-STEADY march (TELEMAC2d manual 7.2.1); the
            # unsteady run sets this, the steady run leaves it at the solver default.
            *([f"NUMBER OF CORRECTIONS OF DISTRIBUTIVE SCHEMES : {n_distributive_corrections}"]
              if n_distributive_corrections is not None else []),
            # more-implicit depth/velocity update (0.80 > the explicit 0.55 default)
            # keeps the wetting front from oscillating into divergence.
            f"IMPLICITATION FOR DEPTH : {h.implicitation:.2f}",
            f"IMPLICITATION FOR VELOCITY : {h.implicitation:.2f}",
            "MASS-LUMPING ON H : 1.",
            "MASS-LUMPING ON VELOCITY : 1.",
            # a preconditioned solver (2 + PRECONDITIONING 2) converges where the
            # plain conjugate gradient (1) stalls on the ill-conditioned fine,
            # high-aspect channel-mesh system ('GRACJG EXCEEDING MAXIMUM ITERATIONS')
            f"SOLVER : {h.solver}",
            f"PRECONDITIONING : {h.preconditioning}",
            f"SOLVER ACCURACY : {h.solver_accuracy}",
            "MAXIMUM NUMBER OF ITERATIONS FOR SOLVER : 200",
        ]

    # constant eddy viscosity for model 1 (incl. the forced FV case): honor an
    # explicit value, else estimate it from the velocity guess (Elder closure).
    diffusivity = (h.velocity_diffusivity if h.velocity_diffusivity is not None
                   else eddy_viscosity_estimate(cfg) if turb_model == 1 else None)

    # generated turbulence routines (axqua.solvers.telemac.turbulence_fortran): the
    # bed turbulence of depth-averaged LES (smagor.f), the k-epsilon reset on shallow
    # and dry nodes (corvis.f); routines of another model are removed
    from axqua.solvers.telemac import bridges, culverts, gaia_coupling, turbulence_fortran

    with_bridges = bridges.generated(cfg)         # written by the build, from the mesh
    turb_fortran = turbulence_fortran.write_routines(cfg, turb_model)
    # suspended sediment in the finite volumes: TELEMAC's coupling, corrected
    with_sediment = gaia_coupling.write_routines(cfg, fv) is not None and bool(gaia_cas)

    lines += [
        "/",
        "/ STABILITY CONTROLS",
        # damps free-surface instabilities over steep bed gradients (default 1.0)
        f"FREE SURFACE GRADIENT COMPATIBILITY : {h.free_surface_gradient_compat}",
        # clip H/U/V/T so a local spike can't cascade to NaN; a divergence guard.
        # config-driven (hydrodynamics.control_of_limits) so switching it off for
        # a diagnosis is reproducible rather than a hand-edit lost on rebuild.
        *(["CONTROL OF LIMITS : YES",
           "LIMIT VALUES : -1000;9000;-1000;1000;-1000;1000;-1000;1000"]
          if h.control_of_limits else ["/ CONTROL OF LIMITS disabled via config"]),
    ]
    # tidal flats: FE needs the explicit wetting/drying treatment; FV handles dry
    # fronts intrinsically (the HLLC Riemann solver), so this block is FE-only.
    if not fv:
        lines += [
            "/",
            "/ TIDAL FLATS",
            "TIDAL FLATS : YES",
            "CONTINUITY CORRECTION : YES",
            "OPTION FOR THE TREATMENT OF TIDAL FLATS : 1",
            "TREATMENT OF NEGATIVE DEPTHS : 2",
            # leave H unclipped so drying is handled by the treatment above, not by a
            # hard depth clip that would inject mass and destabilize the wetting front.
            f"H CLIPPING : {'YES' if h.h_clipping else 'NO'}",
        ]

    if n_liquid:
        lines += [
            "/",
            "/ BOUNDARY CONDITIONS",
            f"PRESCRIBED FLOWRATES : {flow}",
            f"PRESCRIBED ELEVATIONS : {elev}",
            f"VELOCITY PROFILES : {prof}",
            f"OPTION FOR LIQUID BOUNDARIES : {';'.join(['1'] * n_liquid)}",
        ]
    else:
        lines += ["/", "/ BOUNDARY CONDITIONS: none, a closed domain"]

    if (cfg.gain_lose.active and cfg.gain_lose.implementation == "fortran"
            and source_regions):
        # percolation via a generated USER_RAIN routine (see axqua.fortran):
        # depth-limited withdrawal over the patch, mass-exact reinjection at the
        # gaining line. PLUIE needs RAIN OR EVAPORATION active (base rate 0; the
        # routine assigns the nodal rates itself), and the compiled routine comes
        # from the FORTRAN FILE folder. NO SOURCE REGIONS keywords here - the
        # exchange must not be double-counted.
        tags = ", ".join(f"{r.name} {r.discharge:+g}" for r in source_regions)
        lines += [
            "/",
            f"/ INTERNAL SOURCES / SINKS via USER_RAIN percolation ({tags} m3/s)",
            f"FORTRAN FILE : '{cfg.user_fortran_dir}'",
            "RAIN OR EVAPORATION : YES",
            "RAIN OR EVAPORATION IN MM PER DAY : 0.",
        ]
    elif source_regions:
        # internal source/sink REGIONS for a losing-gaining reach: a 2D model has
        # no subsurface, so surface water that leaves through a losing line and
        # returns through a gaining line is a withdrawal (-Q) and an injection (+Q),
        # each spread by TELEMAC over the mesh nodes inside a polygon region
        # (SOURCE REGIONS DATA FILE; Q/area as a depth rate - far gentler per node
        # than point sources). One discharge value per region also keeps the steering
        # file inside DAMOCLES' 72-column line buffer, which a point source per node
        # would overflow. No source velocity is prescribed, so the exchange takes the
        # local flow velocity. NOTE: never emit ABSCISSAE/ORDINATES OF SOURCES
        # together with the region file - the coordinate route would shadow it
        # (lecdon precedence).
        #
        # TYPE OF SOURCES MUST BE 1 ("normal") FOR REGIONS, never 2 ("Dirac").
        # prosou.f:528 branches on OPTSOU inside the per-node region loop:
        #   OPTSOU=1  SMH(II) += DSCE/AREA_P   -> integrates to exactly DSCE
        #   OPTSOU=2  SMH(II) += DSCE          -> the FULL discharge at EVERY node,
        #                                         i.e. n_nodes x DSCE injected
        # Dirac is only correct for a POINT source (a single node). On the isar-2025
        # 221/326-node regions it would have withdrawn 14.4 and injected 21.2 m3/s
        # against a 2.4 m3/s inflow. OPTSOU=1 is in turn rejected by the finite-volume
        # kernel (prosou message 323), so region sources need the FE kernel.
        qs = ";".join(f"{r.discharge:g}" for r in source_regions)
        tags = ", ".join(f"{r.name} {r.discharge:+g} m3/s over {r.n_nodes} node(s)"
                         f" / {r.area:.0f} m2" for r in source_regions)
        # MAXSCE counts REGIONS, not the nodes they capture: point_telemac2d.f sizes
        # PT_IN_POLY(MAXSCE, NPOIN), so an oversized MAXSCE wastes MAXSCE*NPOIN ints
        # (721 on a 231k-node mesh = 666 MB) for nothing. MAXIMUM NUMBER OF POINTS FOR
        # SOURCES REGIONS (MAXPTSCE, default 10) must in turn cover the polygon with
        # the most vertices (the region file drops the closing duplicate, matching
        # write_source_regions) or TELEMAC overruns its array - and also the region
        # COUNT, since PTS_REG is allocated MAXPTSCE but indexed by region number.
        max_vertices = max(len(_region_coords(r)) for r in source_regions)
        lines += [
            "/",
            "/ INTERNAL SOURCES / SINKS (losing-gaining reach, spread over regions):",
            f"/ {tags}",
            f"SOURCE REGIONS DATA FILE : {cfg.source_regions_file}",
            f"MAXIMUM NUMBER OF SOURCES : {len(source_regions)}",
            ("MAXIMUM NUMBER OF POINTS FOR SOURCES REGIONS : "
             f"{max(max_vertices, len(source_regions), 10)}"),
            f"WATER DISCHARGE OF SOURCES : {qs}",
            "TYPE OF SOURCES : 1",
        ]
        # finite_volumes lives on cfg.hydrodynamics, not on cfg - reading it off cfg
        # made this guard dead code (getattr always fell back to False).
        if fv:
            log.warning(
                "internal source REGIONS need TYPE OF SOURCES 1, which the "
                "finite-volume kernel rejects (prosou: 'ONLY SOURCES WITH DIRAC "
                "OPTION'). Set hydrodynamics.finite_volumes: false, or the run will "
                "abort at the first time step.")

    culvert_lines = culverts.steering_lines(cfg.model_dir)
    if culvert_lines and any(ln.startswith("SOURCE REGIONS DATA FILE") for ln in lines):
        raise ValueError(
            "a culvert drawn as a line and the exchange of a losing-gaining reach over source "
            "regions cannot be simulated together, because TELEMAC computes all sources of a "
            "simulation in the same way and the two need different ones. Compute the exchange with "
            "the routine of aXqua instead (gain_lose.implementation: fortran).")
    # the gain-lose routine above may have named the folder already
    fortran_named = any(ln.startswith("FORTRAN FILE") for ln in [*lines, *(extra_block or [])])
    lines += [
        "/",
        "/ FRICTION (zonal; coefficients calibrated by HydroBayesCal)",
        f"LAW OF BOTTOM FRICTION : {_global_friction(cfg)[0]}",
        f"FRICTION COEFFICIENT : {_global_friction(cfg)[1]}",
        "FRICTION DATA : YES",
        f"FRICTION DATA FILE : {cfg.friction_tbl}",
        # lateral-boundary (wall) friction: the finite-volume kernel of every TELEMAC
        # release aborts on it ('WALL FRICTION NOT TAKEN INTO ACCOUNT'), so with finite
        # volumes it is written only for an installation that applies it (aXqua's fork)
        *([f"LAW OF FRICTION ON LATERAL BOUNDARIES : {cfg.friction.boundary_law}",
           f"ROUGHNESS COEFFICIENT OF BOUNDARIES : {cfg.friction.boundary_coefficient}"]
          if not fv or fv_wall_friction(cfg) else []),
        "/",
        "/ INITIAL CONDITIONS",
        *initial_conditions,
        "/",
        f"/ TURBULENCE ({TURB_NAMES.get(turb_model, turb_model)})",
        "DIFFUSION OF VELOCITY : YES",
        # turbulence closure resolved by select_turbulence_model (or configured).
        # VELOCITY DIFFUSIVITY is the constant eddy viscosity for model 1 (the only
        # model the finite volumes of TELEMAC as released accept); for model 1 it defaults to the velocity-guess
        # estimate when not set explicitly.
        f"TURBULENCE MODEL : {turb_model}",
        # loosen the turbulence-transport solver accuracy from TELEMAC's 1e-9 default
        # (unreachable in the 50-iteration cap while the dry-start domain is still
        # ill-conditioned -> the transient "GRACJG: EXCEEDING MAXIMUM ITERATIONS 50"
        # warning); 1e-6 is plenty for k/epsilon and converges in fewer iterations.
        *([f"ACCURACY OF K : {h.turbulence_solver_accuracy}",
           f"ACCURACY OF EPSILON : {h.turbulence_solver_accuracy}",
           # raise the k-epsilon solve budget (default 50 is too few on the
           # ill-conditioned dry-start domain) without relaxing the accuracy above.
           f"MAXIMUM NUMBER OF ITERATIONS FOR K AND EPSILON : {h.max_keps_iterations}",
           # GMRES: the k-epsilon system is not symmetric (config.keps_solver)
           f"SOLVER FOR K-EPSILON MODEL : {h.keps_solver}"]
          if turb_model == 3 else []),
        *([f"ACCURACY OF SPALART-ALLMARAS : {h.turbulence_solver_accuracy}",
           # the Spalart-Allmaras transport solve shares the k-epsilon iteration
           # budget keyword; TELEMAC's default 50 is too few on an ill-conditioned
           # (dry-start / thin-film) domain - the "GRACJG: EXCEEDING MAXIMUM
           # ITERATIONS 50" storm - so raise it here too.
           f"MAXIMUM NUMBER OF ITERATIONS FOR K AND EPSILON : {h.max_keps_iterations}"]
          if turb_model == 6 else []),
        *([f"VELOCITY DIFFUSIVITY : {diffusivity:g}"] if diffusivity is not None else []),
        # depth-averaged LES: alpha u* h of the bed turbulence on top of the
        # Smagorinski viscosity; k-epsilon: reset on nodes shallower than the floor
        *(["/ depth-averaged LES: user_fortran smagor.f adds the bed turbulence "
           f"alpha u* h, alpha = {float(h.les_bed_coefficient):g}"]
          if turb_fortran and turb_model == 4 else []),
        *(["/ k-epsilon: user_fortran corvis.f resets k, epsilon and the viscosity "
           f"on nodes shallower than {float(h.keps_shallow_depth):g} m and keeps the "
           f"turbulent length at most {float(h.keps_length_limit):g} depths"]
          if turb_fortran and turb_model == 3 else []),
        # bridges: the finite elements take the head loss through this term, which the
        # finite volumes refuse; they take it through the friction (user_fortran corvis.f)
        *(["/ bridges: user_fortran axqua_bridges.f adds the head loss of decks and piers",
           *([] if fv else ["VERTICAL STRUCTURES : YES"])] if with_bridges else []),
        *(["/ suspended sediment: user_fortran prep_advection_gaia.f and fv_balance.f are",
           "/ those of the TELEMAC installation with a corrected coupling"] if with_sediment else []),
        *([f"FORTRAN FILE : '{cfg.user_fortran_dir}'"]
          if (turb_fortran or needs_fortran or with_bridges or with_sediment)
          and not fortran_named else []),
        *culvert_lines,
    ]

    if cfg.morphodynamics.enabled and gaia_cas:
        # COUPLING WITH : 'GAIA' internally couples the sediment solver; GAIA declares
        # its own tracers for suspended load, so no manual NUMBER OF TRACERS is needed.
        lines += ["/", "/ MORPHODYNAMICS (GAIA - bedload / suspended load)",
                  "COUPLING WITH : 'GAIA'",
                  f"GAIA STEERING FILE : {gaia_cas}"]
        # GAIA runs at every hydraulic step: TELEMAC v9.1.1 has no COUPLING PERIOD FOR GAIA (only one for TOMAWAC), and its steering-file reader stops at an unknown keyword, which every coupled run did until 2026-10-31
        if cfg.morphodynamics.coupling_period != 1:
            log.warning("morphodynamics.coupling_period %s is ignored: TELEMAC couples "
                        "GAIA at every time step", cfg.morphodynamics.coupling_period)

    if extra_block:
        lines += extra_block

    if h.extra_keywords:
        lines += ["/", "/ USER OVERRIDES"]
        for key, value in h.extra_keywords.items():
            lines.append(f"{key} : {value}")

    lines.append("&ETA")
    path = cfg.model_path(out_name or cfg.cas_file)
    path.write_text("\n".join(fit_columns(lines)) + "\n")
    return path


def write_hotstart_cas(cfg: Config, duration: float,
                       out_name: str = "hotstart2d.cas",
                       results_name: str | None = None) -> Path:
    """Derive a hotstart steering file from the *built* steady case.

    Rewrites ``cfg.cas_file`` (``steady2d.cas``) as a continuation run: the initial
    conditions block is switched from the pre-wetted/dry-start seed to
    ``PREVIOUS COMPUTATION FILE : <results_slf>`` (the steady run's own result), the
    results file is renamed so the run does not clobber its hotstart input, and
    ``DURATION`` is capped at *duration* - the simulated time the initial run needed
    to reach a sustained boundary-flux balance (``flux_convergence.find_steady_window``).
    Everything else - notably the constant ``PRESCRIBED FLOWRATES`` /
    ``PRESCRIBED ELEVATIONS`` - is kept unchanged, so the hotstart drives the
    same steady Q and downstream H as the initial run. *results_name* names the
    results file (default ``<results stem>-hotstart.slf``).
    """
    steady_cas = cfg.model_path(cfg.cas_file)
    duration_s = float(math.ceil(duration)) if duration > 0 else float(duration)
    results = Path(cfg.results_slf)
    hot_results = results_name or f"{results.stem}-hotstart{results.suffix}"

    out_lines: list[str] = []
    have_previous = have_duration = False
    for line in steady_cas.read_text().splitlines():
        s = line.strip()
        if s.startswith("TITLE"):
            title = s.split(":", 1)[1].strip().strip("'")
            out_lines.append(f"TITLE : '{title} hotstart'")
        elif s.startswith("RESULTS FILE"):
            out_lines.append(f"RESULTS FILE : {hot_results}")
        elif s.startswith("DURATION"):
            out_lines.append(f"DURATION : {duration_s}")
            have_duration = True
        elif s.startswith("PREVIOUS COMPUTATION FILE FORMAT"):
            continue  # re-emitted right after the file line below
        elif s.startswith("PREVIOUS COMPUTATION FILE"):
            out_lines += [f"PREVIOUS COMPUTATION FILE : {cfg.results_slf}",
                          "PREVIOUS COMPUTATION FILE FORMAT : 'SERAFIN'"]
            have_previous = True
        elif s.startswith("INITIAL CONDITIONS") and not have_previous:
            # analytical (dry) initial conditions -> switch to the continuation
            out_lines += [f"PREVIOUS COMPUTATION FILE : {cfg.results_slf}",
                          "PREVIOUS COMPUTATION FILE FORMAT : 'SERAFIN'",
                          "INITIAL TIME SET TO ZERO : YES"]
            have_previous = True
        elif s.startswith("/ pre-wetted hotstart") or s.startswith("/ dry start"):
            out_lines.append("/ continuation of the steady initial run "
                             "(end time from the boundary-flux balance)")
        else:
            out_lines.append(line)

    if not have_previous:
        raise ValueError(
            f"{steady_cas} has neither PREVIOUS COMPUTATION FILE nor INITIAL "
            "CONDITIONS - cannot derive a hotstart continuation from it.")
    if not have_duration:
        # fixed-step steady case: DURATION still terminates the run (TELEMAC derives
        # the step count from it), so append it rather than touching the step keywords
        out_lines.insert(len(out_lines) - 1, f"DURATION : {duration_s}")

    path = cfg.model_path(out_name)
    path.write_text("\n".join(fit_columns(out_lines)) + "\n")
    log.info("hotstart steering file %s (DURATION : %s s, continues %s -> %s)",
             path.name, duration_s, cfg.results_slf, hot_results)
    return path


# GAIA graphic output: velocities/depth/free-surface/bottom for context plus the
# morphodynamic quantities - bed evolution (E), bed shear stress (TOB) and the mean
# grain size (M) needed to interpret bed change and calibrate against a DoD.
_GAIA_DEFAULT_PRINTOUTS = "'U,V,S,H,B,E,TOB,M'"


def _gaia_printouts(m) -> str:
    """GAIA's results of a case that names none: :data:`_GAIA_DEFAULT_PRINTOUTS`, and the mass of every cohesive class in the uppermost layer of the bed [kg/m2] (``1M<n>``, the classes of mud numbered on their own), which is what a turbidity current leaves in a reservoir."""
    muds = sum(1 for c in m.classes if m.class_type(c) == "CO")
    if not muds:
        return _GAIA_DEFAULT_PRINTOUTS
    return _GAIA_DEFAULT_PRINTOUTS[:-1] + "".join(f",1M{k}" for k in range(1, muds + 1)) + "'"


def _fractions(classes) -> list[str]:
    """CLASSES INITIAL FRACTION, one value per class, summing to 1 within GAIA's 1e-8 (``lecdon_gaia.f`` stops otherwise): normalized and rounded to 10 decimals, the largest class taking the rounded remainder, so that a class of fraction 0 stays 0. Fractions that are no composition raise (:func:`axqua.config.class_fractions`, which the case check asks too)."""
    values = class_fractions(classes)
    total = sum(values)
    shares = [round(v / total, 10) for v in values]
    largest = max(range(len(shares)), key=shares.__getitem__)
    shares[largest] = round(1.0 - sum(v for k, v in enumerate(shares) if k != largest), 10)
    return [f"{v:.10g}" for v in shares]


#: The columns of a steering-file line that DAMOCLES reads (``damoc.f``: ``LONGLI = 72``).
STEERING_COLUMNS = 72

_KEY_LINE = re.compile(r"^(?P<key>[^:=/&*'\"][^:=]*?)\s*(?P<sep>[:=])\s*(?P<value>.*)$")
_NOT_A_KEYWORD = ("/", "*", "&", "#")


def _split_values(text: str) -> list[str]:
    """The values of a list ``a;b;'c;d'``, split at the semicolons outside quotes."""
    out, current, quote = [], "", None
    for ch in text:
        if quote:
            current += ch
            quote = None if ch == quote else quote
        elif ch in "'\"":
            current, quote = current + ch, ch
        elif ch == ";":
            out.append(current.strip())
            current = ""
        else:
            current += ch
    out.append(current.strip())
    return out


def _keyword(key: str, values: list[str], sep: str = ":") -> list[str]:
    """``KEY : v1;v2;...`` on one line where it fits in :data:`STEERING_COLUMNS`, else the key on its own line and the values on as many lines as they take, each ending with ``;`` but the last: DAMOCLES reads the values of a keyword over several lines and drops whatever lies beyond column 72."""
    line = f"{key} {sep} {';'.join(values)}"
    if len(line) <= STEERING_COLUMNS:
        return [line]
    out, current = [f"{key} {sep}"], ""
    for value in values:
        # a line that another follows ends with ';', which has to fit as well
        if current and len(current) + len(value) + 2 > STEERING_COLUMNS:
            out.append(current + ";")
            current = value
        else:
            current = f"{current};{value}" if current else value
    out.append(current)
    if any(len(text) > STEERING_COLUMNS for text in out):
        log.warning("a value of %s is longer than the %d columns TELEMAC reads: %s",
                    key, STEERING_COLUMNS, max(out, key=len))
    return out


def fit_line(line: str) -> list[str]:
    """*line* on as many lines as DAMOCLES needs to read all of it (:func:`_keyword`); comments and lines that fit stay as they are."""
    if len(line) <= STEERING_COLUMNS or line.lstrip().startswith(_NOT_A_KEYWORD):
        return [line]
    match = _KEY_LINE.match(line.strip())
    if match is None:
        log.warning("a steering-file line is longer than the %d columns TELEMAC reads: %s",
                    STEERING_COLUMNS, line)
        return [line]
    return _keyword(match["key"].strip(), _split_values(match["value"]), match["sep"])


def fit_columns(lines: list[str]) -> list[str]:
    """Every line of a steering file through :func:`fit_line`."""
    return [part for line in lines for part in fit_line(line)]


def keyword_spans(lines: list[str]):
    """``(KEY, first, stop, value)`` of each keyword of a steering file given as lines: KEY in upper case, ``lines[first:stop]`` the lines it is written on, *value* its values joined. A keyword continues on the next line while its value is empty or ends with ``;``, as DAMOCLES reads it."""
    i = 0
    while i < len(lines):
        text = lines[i].strip()
        match = None if text.startswith(_NOT_A_KEYWORD) else _KEY_LINE.match(text)
        if match is None:
            i += 1
            continue
        value, stop = match["value"].strip(), i + 1
        while (not value or value.endswith(";")) and stop < len(lines):
            more = lines[stop].strip()
            if not more or more.startswith(_NOT_A_KEYWORD) or _KEY_LINE.match(more):
                break
            value += more
            stop += 1
        yield match["key"].strip().upper(), i, stop, value
        i = stop


def set_keyword(text: str, key: str, value: str, *, append: bool = False) -> str:
    """*text* of a steering file with *key* set to *value*, on all the lines the old value took and within the columns TELEMAC reads. A missing keyword raises, or with *append* is added at the end."""
    lines = text.splitlines()
    for name, first, stop, _ in keyword_spans(lines):
        if name == key.strip().upper():
            lines[first:stop] = fit_line(f"{key} : {value}")
            break
    else:
        if not append:
            raise ValueError(f"keyword {key!r} not found in the base steering file")
        lines += fit_line(f"{key} : {value}")
        return "\n".join(lines) + "\n"
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def continued_keywords(path: str | Path) -> set[str]:
    """The keywords (upper case) a steering file writes on more than one line."""
    lines = Path(path).read_text(errors="replace").splitlines()
    return {name for name, first, stop, _ in keyword_spans(lines) if stop - first > 1}


def _without(lines: list[str], keys: set[str]) -> list[str]:
    """*lines* without the keywords in *keys* (upper case) and their value lines: a keyword the case names in ``extra_keywords`` is written once, as the case gives it."""
    out, skipping = [], False
    for line in lines:
        key = line.split(":", 1)[0].strip().upper() if ":" in line else None
        if key is not None and not line.startswith("/"):
            skipping = key in keys
        elif not skipping or line.startswith("/"):
            skipping = False
        if not skipping:
            out.append(line)
    return out


def gaia_cas_lines(cfg: Config, *, start_file: str | None = None,
                   initial_concentration: float | None = None) -> list[str] | None:
    """The lines of the GAIA steering file (bedload and/or suspended load + bed processes), or None where sediment transport is off.

    Emits a structurally valid GAIA ``.cas`` - referencing the same ``GEOMETRY FILE``
    and ``BOUNDARY CONDITIONS FILE`` as the coupled hydrodynamic run (GAIA needs both
    even in coupled mode) - then enables the transport modes and bed-process
    capacities set on ``cfg.morphodynamics``:

    * ``bedload`` -> ``BED LOAD FOR ALL SANDS : YES`` +
      ``BED-LOAD TRANSPORT FORMULA FOR ALL SANDS`` (``bedload_formula``, 1 = MPM);
    * ``suspended_load`` -> ``SUSPENSION FOR ALL SANDS : YES`` (GAIA transports the
      classes as TELEMAC tracers through the coupling);
    * ``MORPHOLOGICAL FACTOR`` accelerates bed evolution over a hydrograph;
    * ``SLOPE EFFECT`` (+ formula + friction angle) steers bedload down transverse
      bed slopes; ``SECONDARY CURRENTS`` (+ alpha) adds the spiral-flow deviation in
      bends; ``NUMBER OF LAYERS FOR INITIAL STRATIFICATION`` / ``ACTIVE LAYER
      THICKNESS`` set the bed stratigraphy;
    * ``PRESCRIBED SOLID DISCHARGES`` imposes a sediment supply per liquid boundary
      (else GAIA uses its equilibrium inflow).

    The same file is shared by the steady case and by both hydrograph runs
    (``unsteady2d.cas`` / ``unsteady3d.cas``) - see :class:`axqua.config.Morphodynamics`.
    Sediment-transport tuning is otherwise left to the user / calibration (e.g. the
    Shields parameters or class diameters perturbed by HydroBayesCal via ``gaia*``).

    *start_file* names the file of the bed of every node (:mod:`axqua.solvers.telemac.gaia_bed`, the soil zones of a hydrology case); GAIA then takes the thickness, the masses and the cohesive parameters of its layers from it instead of from the layer keywords.

    *initial_concentration* (kg/m3) is the suspended sediment the water holds at the start, the first value of the inflow's series in a hydrograph run: the steady result it starts from contains none, and a model of clear water would first have to fill with sediment from the inflow.
    """
    if not cfg.morphodynamics.enabled:
        return None
    m = cfg.morphodynamics
    classes = m.classes
    diameters = [str(c.get("diameter", 0.001)) for c in classes]
    densities = [str(c.get("density", 2650)) for c in classes]
    shields = [str(c.get("shields", 0.047)) for c in classes]
    # CLASSES TYPE OF SEDIMENT is per class: a class's own type, else the configured one
    types = [f"'{m.class_type(c)}'" for c in classes]

    lines = [
        "/ GAIA steering file generated by axqua",
        "/ (coupled morphodynamics; the driver .cas holds COUPLING WITH : 'GAIA')",
        f"GEOMETRY FILE : {cfg.geometry_slf}",
        f"BOUNDARY CONDITIONS FILE : {cfg.boundary_cli}",
        f"RESULTS FILE : {m.gaia_results_base}.slf",
        f"VARIABLES FOR GRAPHIC PRINTOUTS : {m.graphic_printouts or _gaia_printouts(m)}",
        f"MASS-BALANCE : {'YES' if m.mass_balance else 'NO'}",
        f"MORPHOLOGICAL FACTOR : {m.morphological_factor:g}",
        "/",
        "/ SEDIMENT CLASSES",
        *_keyword("CLASSES TYPE OF SEDIMENT", types),
        *_keyword("CLASSES SEDIMENT DIAMETERS", diameters),
        *_keyword("CLASSES SEDIMENT DENSITY", densities),
        *_keyword("CLASSES SHIELDS PARAMETERS", shields),
        *(_keyword("CLASSES INITIAL FRACTION", _fractions(classes))
          if m.fractions() is not None else []),
        # a class without a value of its own: -9 has GAIA compute it from the diameter, 1000 lets mud settle everywhere
        *(_keyword("CLASSES SETTLING VELOCITIES",
                   [f"{float(c['settling_velocity']):g}" if c.get("settling_velocity") is not None
                    else "-9" for c in classes])
          if any(c.get("settling_velocity") is not None for c in classes) else []),
        *(_keyword("CLASSES CRITICAL SHEAR STRESS FOR MUD DEPOSITION",
                   [f"{float(c['deposition_shear']):g}" if c.get("deposition_shear") is not None
                    else "1000" for c in classes])
          if any(c.get("deposition_shear") is not None for c in classes) else []),
        "/",
        "/ TRANSPORT MODES",
        f"BED LOAD FOR ALL SANDS : {'YES' if m.bedload else 'NO'}",
        *([f"BED-LOAD TRANSPORT FORMULA FOR ALL SANDS : {m.bedload_formula}"]
          if m.bedload else []),
        # suspended sediment is transported as TELEMAC tracers by GAIA (the coupling
        # declares them on the hydro side); needs no NUMBER OF TRACERS in the .cas.
        f"SUSPENSION FOR ALL SANDS : {'YES' if m.suspended_load else 'NO'}",
        *([f"SUSPENSION TRANSPORT FORMULA FOR ALL SANDS : {m.suspension_formula}"]
          if m.suspended_load and m.suspension_formula is not None else []),
        *(["EQUILIBRIUM INFLOW CONCENTRATION : YES"]
          if m.suspended_load and m.equilibrium_inflow else []),
        "/",
        "/ BED PROCESSES",
        f"SLOPE EFFECT : {'YES' if m.slope_effect else 'NO'}",
        *([f"FORMULA FOR SLOPE EFFECT : {m.slope_formula}",
           f"FRICTION ANGLE OF THE SEDIMENT : {m.friction_angle:g}"]
          if m.slope_effect else []),
        f"NUMBER OF LAYERS FOR INITIAL STRATIFICATION : {m.bed_layers}",
        *([f"ACTIVE LAYER THICKNESS : {m.active_layer_thickness:g}"]
          if m.active_layer_thickness is not None else []),
    ]
    # GAIA stops without sand unless the skin friction correction is 0 (lecdon_gaia.f)
    if all(m.class_type(c) == "CO" for c in classes):
        lines.append("SKIN FRICTION CORRECTION : 0")
    # the soil that can erode (hydrology mode): one value per layer of the bed
    per_layer = [("LAYERS INITIAL THICKNESS", m.layer_thickness),
                 ("LAYERS CRITICAL EROSION SHEAR STRESS OF THE MUD", m.mud_erosion_shear),
                 ("LAYERS PARTHENIADES CONSTANT", m.partheniades),
                 ("LAYERS MUD CONCENTRATION", m.mud_concentration)]
    if any(value is not None for _, value in per_layer):
        lines += ["/", "/ THE SOIL THAT CAN ERODE (per layer of the bed)"]
        for key, value in per_layer:
            if value is not None:
                lines += _keyword(key, [f"{float(value):g}"] * max(1, m.bed_layers))
    if start_file is not None:
        lines += ["/", "/ THE BED OF EVERY NODE AT THE START (the soil zones; aXqua writes it)",
                  f"PREVIOUS SEDIMENTOLOGICAL COMPUTATION FILE : {start_file}",
                  "PREVIOUS SEDIMENTOLOGICAL COMPUTATION FILE FORMAT : 'SERAFIND'"]
    if m.secondary_currents:
        # spiral-flow deviation of bedload in bends (needs the driver's secondary
        # currents; the alpha coefficient scales the deviation intensity).
        lines += ["/", "/ SECONDARY CURRENTS (bend-driven bedload deviation)",
                  "SECONDARY CURRENTS : YES",
                  f"SECONDARY CURRENTS ALPHA COEFFICIENT : {m.secondary_currents_alpha:g}"]
    if initial_concentration is not None and m.suspended_classes:
        lines += ["/", "/ THE SUSPENDED SEDIMENT AT THE START (the inflow's first value, kg/m3)",
                  *_keyword("INITIAL SUSPENDED SEDIMENTS CONCENTRATION VALUES",
                            [f"{initial_concentration:g}"] * m.suspended_classes)]
    if m.prescribed_solid_discharges is not None:
        # one value per liquid boundary, same FRONT2 order as PRESCRIBED FLOWRATES.
        lines += ["/", "/ SEDIMENT SUPPLY (per liquid boundary, FRONT2 order)",
                  *_keyword("PRESCRIBED SOLID DISCHARGES",
                            [f"{q:g}" for q in m.prescribed_solid_discharges])]
    # a keyword the case names itself replaces the one written above, so it is written once
    lines = _without(lines, {str(k).strip().upper() for k in m.extra_keywords})
    for key, value in m.extra_keywords.items():
        lines.append(f"{key} : {value}")
    lines.append("&ETA")
    return fit_columns(lines)


def write_gaia_cas(cfg: Config, *, start_file: str | None = None,
                   initial_concentration: float | None = None) -> Path | None:
    """Write the GAIA steering file of :func:`gaia_cas_lines`; None where sediment transport is off."""
    lines = gaia_cas_lines(cfg, start_file=start_file,
                           initial_concentration=initial_concentration)
    if lines is None:
        return None
    m = cfg.morphodynamics
    # a cohesive class is always in suspension (GAIA's lecdon_gaia.f), whatever suspended_load says
    if not (m.bedload or m.suspended_load or m.suspended_classes):
        log.warning("morphodynamics.enabled but neither bedload nor suspended_load is "
                    "on; the GAIA run will transport no sediment")
    path = cfg.model_path(cfg.gaia_cas)
    path.write_text("\n".join(lines) + "\n")
    return path
