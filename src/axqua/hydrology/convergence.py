"""The mesh study of a case in the hydrology mode (step 8 of workflow IV, agro-hydrology).

The river study (:mod:`axqua.convergence`) runs a steady flow on four meshes and compares the depth and the velocity at points. A storm over a catchment has no steady state, and what a calibration and a decision read off its run are the runoff through the outflow lines and where the water went. So every mesh runs the hydrology run of the case (the same rain, soil and run length) and the meshes are compared on three quantities:

* ``RUNOFF VOLUME``: the volume that left through each outflow line over the run [m3];
* ``PEAK DISCHARGE``: the largest discharge through each outflow line at the listing printouts [m3/s], which come every minute of simulated time on every mesh;
* ``HIGHEST DEPTH``: the highest water depth over all graphic printouts at points on the runoff paths of the case's own hydrology run [m], away from the liquid lines.

The outflow lines are those of the liquid-boundary layer. On every mesh each TELEMAC boundary is assigned to the line of the layer nearest to it, because TELEMAC numbers its boundaries from the south-westernmost node of the outline, which may lie on another stretch of it on another mesh. A case with sediment transport keeps it in every run, and the meshes are then compared on two totals of the catchment as well (the user, 2026-12-23: the workflow has to show how to use it): ``SOIL EROSION``, the mass eroded into suspension over the run [kg], and ``SEDIMENT YIELD``, the mass that left through the liquid lines in suspension and as bed load [kg]. A mesh whose sediment transport becomes unstable (a concentration of -1325 g/l on the mesh 1.3 times coarser than that of the agro-hydrology example, 2026-12-22) is left out and named in the report.

The ladder of meshes (r = 1.3), the verdict after Celik et al. (2008), the resume of finished meshes and the extension by finer ones are those of the river study.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import logging
import math
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("axqua.hydrology.convergence")

#: What the meshes are compared on.
QUANTITIES = ("RUNOFF VOLUME", "PEAK DISCHARGE", "HIGHEST DEPTH")
#: The quantities of the outflow lines (the others are at the points).
LINE_QUANTITIES = ("RUNOFF VOLUME", "PEAK DISCHARGE")
#: What the meshes of a case with sediment transport are compared on besides: totals of the catchment [kg], with their entries in ``sediment-budget.json`` of the hydrology report.
SEDIMENT_QUANTITIES = {"SOIL EROSION": "suspended_eroded_kg", "SEDIMENT YIELD": "out_kg"}
#: The label of a total of the catchment in the report.
WHOLE = "whole catchment"
#: A node is on a runoff path where the case's hydrology run had water at least this deep at some time [m] (as the runoff hatch of the soil survey).
FLOW_DEPTH = 0.02
#: The number of points of the highest depth.
N_POINTS = 20
#: The setting that makes a hydrology run longer.
LENGTH_SETTING = "hydrology.drain_time"


def outflow_lines(cfg) -> list[dict]:
    """The outflow lines of the liquid-boundary layer, in the order of the layer: ``[{"label", "geom"}]``, labeled by the name of a line where the layer has a column of names, else "outflow line <n>". Lines of the same name get a number, "ditch (1)" and "ditch (2)", because runoff is stored and measured by the label. Empty for a closed catchment or a case without the layer."""
    from axqua.core import boundaries
    from axqua.core.geodata import dataset

    if getattr(cfg.boundaries, "liquid_boundaries", None) is None:
        return []
    try:
        gdf = dataset(cfg).liquid_boundaries()
    except (OSError, ValueError, KeyError) as exc:
        log.warning("the liquid-boundary layer cannot be read (%s); the meshes are compared at the points only", exc)
        return []
    type_col = boundaries._type_column(gdf)
    if type_col is None:
        return []
    name_col = next((c for c in gdf.columns if c not in (gdf.geometry.name, type_col)
                     and str(c).strip().lower() in boundaries.NAME_COLUMNS), None)
    out = []
    for _, row in gdf.iterrows():
        if boundaries._is_internal(row[type_col]) or boundaries._normalise_kind(row[type_col]) != "outflow":
            continue
        name = None if name_col is None else row[name_col]
        if name is None or str(name).strip().lower() in ("", "nan", "none"):
            name = f"outflow line {len(out) + 1}"
        out.append({"label": str(name).strip(), "geom": row.geometry})
    names = [line["label"].lower() for line in out]
    for i, line in enumerate(out):
        if names.count(names[i]) > 1:
            line["label"] += f" ({names[:i + 1].count(names[i])})"
    return out


def _outline_edges(ikle: np.ndarray) -> list[tuple[int, int]]:
    """The node pairs of the outline of a triangle mesh: the edges of one triangle only."""
    tri = np.asarray(ikle, dtype=int)
    edges = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
    unique, counts = np.unique(edges, axis=0, return_counts=True)
    return [tuple(map(int, e)) for e in unique[counts == 1]]


def _edge_lengths(x, y, ikle) -> np.ndarray:
    tri = np.asarray(ikle, dtype=int)
    edges = np.unique(np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1), axis=0)
    return np.hypot(x[edges[:, 0]] - x[edges[:, 1]], y[edges[:, 0]] - y[edges[:, 1]])


def _geometry(path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    from axqua.core import selafin

    data = selafin.read_slf(path, frame=0)
    return np.asarray(data["x"], float), np.asarray(data["y"], float), np.asarray(data["ikle"], int)


def boundaries_of_lines(cli, x, y, ikle, lines: list[dict]) -> list[tuple[dict, int]]:
    """The outflow boundaries of a mesh in TELEMAC's numbering, each with the place in *lines* (:func:`outflow_lines`) of the line of the layer nearest to its middle node."""
    import shapely

    from axqua.solvers.telemac.boundary import numbered_lines

    out = []
    for b in numbered_lines(cli, x, y, _outline_edges(ikle)):
        if b["kind"] != "outflow" or not lines:
            continue
        middle = b["nodes"][len(b["nodes"]) // 2]
        point = shapely.Point(x[middle], y[middle])
        out.append((b, int(np.argmin([line["geom"].distance(point) for line in lines]))))
    return out


def line_series(listing, cli, geometry, lines: list[dict]) -> tuple[np.ndarray, list[np.ndarray]]:
    """The times [s, from 0] and the discharge [m3/s, positive out] through each line of *lines* at the printouts of the listing *listing*, on the mesh of *geometry* with the boundary conditions *cli*. Two boundaries of one line add up; a line no boundary is assigned to has none."""
    from axqua.solvers.telemac.sortie import read_sortie

    sortie = read_sortie(listing)
    x, y, ikle = _geometry(geometry)
    t = np.concatenate([[0.0], np.asarray(sortie.time, dtype=float)])
    leaving = [np.zeros_like(t) for _ in lines]
    for b, k in boundaries_of_lines(cli, x, y, ikle, lines):
        j = b["index"] - 1
        if j < sortie.n_boundaries:
            leaving[k] = leaving[k] + np.concatenate([[0.0], -np.asarray(sortie.fluxes[:, j], dtype=float)])
    return t, leaving


def line_runoff(listing, cli, geometry, lines: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """The runoff volume [m3] and the peak discharge [m3/s] through each line of *lines* (:func:`outflow_lines`) in the run of the listing *listing*, on the mesh of *geometry* with the boundary conditions *cli*. A TELEMAC boundary counts for the outflow line of the layer nearest to its middle node; two boundaries of one line add up. A line no boundary is assigned to reads 0."""
    from axqua.hydrology.report import _integrate

    volumes, peaks = np.zeros(len(lines)), np.zeros(len(lines))
    if not lines:
        return volumes, peaks
    t, leaving = line_series(listing, cli, geometry, lines)
    for k, q in enumerate(leaving):
        volumes[k] = _integrate(t, q)
        peaks[k] = float(q.max()) if q.size else 0.0
    return volumes, peaks


def depth_at(result, geometry, points) -> np.ndarray:
    """The highest water depth over all printouts of *result* at *points*, interpolated in the triangles of *geometry* (double precision; the coordinates of a result are single precision)."""
    from axqua.convergence import _interp_on_mesh
    from axqua.hydrology.report import highest_depth

    top = highest_depth(result)
    if top is None:
        raise ValueError(f"{Path(result).name} holds no water depth")
    x, y, ikle = _geometry(geometry)
    if len(top) != len(x):
        raise ValueError(f"{Path(result).name} is not a result on the mesh of {Path(geometry).name}")
    return np.asarray(_interp_on_mesh(x, y, ikle, top, np.asarray(points, float)), dtype=float)


def runoff_points(cfg, n: int = N_POINTS) -> np.ndarray:
    """*n* points on the runoff paths of the case's own hydrology run, at which the meshes are compared on the highest depth: nodes where the water was at least :data:`FLOW_DEPTH` deep at some time, at least as many nodes from a liquid line as a calibration point keeps (the user's rule of 2026-11-04: never evaluate the model close to its boundaries), spread by farthest-point sampling."""
    from axqua.core import errors
    from axqua.hydrology.report import highest_depth

    result = cfg.model_path(cfg.results_hydrology_slf)
    geometry = cfg.model_path(cfg.geometry_slf)
    remedy = ("Run the hydrology simulation of the case first (axqua submit <case> --kind hydrology): "
              "the study compares the meshes at points on the runoff paths of that run.")
    if not Path(result).is_file() or not Path(geometry).is_file():
        raise errors.ConfigError(f"the case has no hydrology result ({Path(result).name})",
                                 subject="hydrology", remedy=remedy)
    top = highest_depth(result)
    x, y, _ = _geometry(geometry)
    if top is None or len(top) != len(x):
        raise errors.ConfigError(f"{Path(result).name} is not a result on the mesh of the case",
                                 subject="hydrology", remedy=remedy)
    wet = top >= FLOW_DEPTH
    if not wet.any():
        raise errors.ConfigError(f"the hydrology run of the case left no water {100 * FLOW_DEPTH:.0f} cm deep anywhere",
                                 subject="hydrology.rainfall",
                                 remedy="Check the rain of the case; a storm that produces no runoff gives the meshes nothing to compare.")
    away = wet
    cli = cfg.model_path(cfg.boundary_cli)
    if Path(cli).is_file():
        from axqua.bayescal import MIN_BOUNDARY_NODES
        from axqua.solvers.telemac.boundary import liquid_boundary_hops

        _, _, hops, _ = liquid_boundary_hops(geometry, cli)
        far = wet & ((hops < 0) | (hops >= MIN_BOUNDARY_NODES))
        if far.sum() >= 3:
            away = far
        else:
            log.warning("fewer than three nodes of the runoff paths lie %d nodes from a liquid line; the points of the highest depth come from all of them", MIN_BOUNDARY_NODES)
    rows = np.flatnonzero(away)
    xy = np.column_stack([x[rows], y[rows]])
    first = int(np.argmax(top[rows]))                     # the deepest runoff first
    picks = [first]
    gap = np.hypot(*(xy - xy[first]).T)
    while len(picks) < min(n, len(rows)):
        nxt = int(np.argmax(gap))
        if gap[nxt] <= 0:
            break
        picks.append(nxt)
        gap = np.minimum(gap, np.hypot(*(xy - xy[nxt]).T))
    return xy[picks]


def sediment_quantities(cfg) -> list[str]:
    """The totals of :data:`SEDIMENT_QUANTITIES` that a study of the case compares: none without sediment transport, and no erosion into suspension where every class moves as bed load."""
    m = getattr(cfg, "morphodynamics", None)
    if m is None or not m.enabled:
        return []
    return [q for q in SEDIMENT_QUANTITIES if q != "SOIL EROSION" or m.suspended_classes]


def sediment_totals(folder: Path, quantities: list[str]) -> dict[str, np.ndarray]:
    """The *quantities* of a finished mesh in *folder*, from the sediment budget its report wrote (the listings of the processors it needs are deleted afterwards)."""
    if not quantities:
        return {}
    path = Path(folder) / "hydrology" / "sediment-budget.json"
    if not path.is_file():
        raise ValueError(f"the run in {Path(folder).name} has no sediment budget ({path.name})")
    budget = json.loads(path.read_text())
    missing = [q for q in quantities if budget.get(SEDIMENT_QUANTITIES[q]) is None]
    if missing:
        raise ValueError(f"the sediment budget of {Path(folder).name} has no value for {', '.join(missing)}")
    return {q: np.array([float(budget[SEDIMENT_QUANTITIES[q]])]) for q in quantities}


def _level(label, folder: Path, lc_like, probes, lines, *, runtime_s, cell_size, scale) -> "object":
    """The :class:`~axqua.convergence.LevelResult` of a finished hydrology run in *folder*."""
    from axqua.convergence import LevelResult
    from axqua.solvers.telemac.sortie import latest_sortie
    from axqua.solvers.telemac.steering import cas_duration

    folder = Path(folder)
    cas = getattr(lc_like, "hydrology_cas_file", "hydrology2d.cas")
    listing = latest_sortie(folder, cas)
    if listing is None:
        raise FileNotFoundError(f"no listing of {cas} in {folder}")
    geometry = folder / getattr(lc_like, "geometry_slf", "geometry.slf")
    result = folder / getattr(lc_like, "results_hydrology_slf", "r2d-hydrology.slf")
    volumes, peaks = line_runoff(listing, folder / getattr(lc_like, "boundary_cli", "boundaries.cli"), geometry, lines)
    x, y, ikle = _geometry(geometry)
    qoi = {"HIGHEST DEPTH": depth_at(result, geometry, probes)}
    if lines:
        qoi = {"RUNOFF VOLUME": volumes, "PEAK DISCHARGE": peaks, **qoi}
    qoi.update(sediment_totals(folder, sediment_quantities(lc_like)))
    try:
        duration = cas_duration(folder / cas)
    except (OSError, ValueError):
        duration = None
    return LevelResult(label=label, cell_size=float(cell_size), n_elem=int(ikle.shape[0]), n_nodes=int(x.size),
                       min_edge=float(_edge_lengths(x, y, ikle).min()), dt=None, runtime_s=runtime_s, qoi=qoi,
                       scale=float(scale), duration=duration)


#: The blocks of a case that decide what a storm does on a mesh, and their entries that do not: the measurements.
_INPUT_BLOCKS = ("hydrology", "friction", "morphodynamics", "hydrodynamics", "initialization", "boundaries", "geodata", "structures", "mesh")
_NO_INPUT = ("hydrology.runoff_records", "hydrology.calibrated_with")
#: A file above this size [bytes] is compared by its size and time instead of its content.
_LARGE_FILE = 200_000_000


def study_inputs(cfg) -> dict[str, str]:
    """The settings of the case and the contents of the files they name, ``{"hydrology.rainfall": ...}``: a finished mesh is used again only where they are the same. Another storm, soil or roughness on the same mesh sizes gives another runoff."""
    out = {}
    for block in _INPUT_BLOCKS:
        part = getattr(cfg, block, None)
        for entry in dataclasses.fields(part) if dataclasses.is_dataclass(part) else ():
            key = f"{block}.{entry.name}"
            if key not in _NO_INPUT:
                text = json.dumps(_described(getattr(part, entry.name)), sort_keys=True, default=str)
                out[key] = text if len(text) <= 80 else hashlib.sha256(text.encode()).hexdigest()[:16]
    return out


def _described(value):
    if isinstance(value, Path):
        return _content(value)
    if dataclasses.is_dataclass(value):
        return {entry.name: _described(getattr(value, entry.name)) for entry in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): _described(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_described(v) for v in value]
        return sorted(items, key=str) if isinstance(value, (set, frozenset)) else items
    return value


def _content(path: Path) -> str:
    """A checksum of a file. That of a layer is taken from its features, because QGIS writes into a GeoPackage when it only opens it, and a shapefile has its columns in another file."""
    if not path.is_file():
        return str(path.name)
    size = path.stat().st_size
    if size > _LARGE_FILE:
        return f"{path.name} {size} {path.stat().st_mtime_ns}"
    if path.suffix.lower() in (".gpkg", ".shp"):
        import geopandas as gpd
        import pyogrio

        found = hashlib.sha256()
        for layer in sorted(str(name) for name, _ in pyogrio.list_layers(path)):
            frame = gpd.read_file(path, layer=layer)
            found.update(layer.encode() + frame.to_csv(index=False).encode())
        return found.hexdigest()[:16]
    found = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            found.update(block)
    return found.hexdigest()[:16]


def make_simulator(cfg, *, base_dir: Path, lines: list[dict], n_processors: int | None = None, inputs: dict[str, str] | None = None):
    """A ``simulate(label, ch, fp, probes, quantities)`` that builds the case at the size of a level (``mesh.size_scale``, as the river study) into its own folder, runs the hydrology run there, reports it (:func:`axqua.hydrology.report.analyze`, into ``<level>/hydrology``) and compares it."""
    from axqua import pipeline
    from axqua.convergence import _slug, _write_level_json
    from axqua.hydrology import report

    base_channel = float(cfg.mesh.channel_size)

    def simulate(label, ch, fp, probes, quantities):
        lc = copy.deepcopy(cfg)
        lc.mesh.size_scale = cfg.mesh.size_scale * (ch / base_channel)
        if n_processors:
            lc.telemac.n_processors = n_processors
        d = Path(base_dir) / _slug(label)
        scratch = Path(tempfile.mkdtemp(prefix=f"axqua-hmc-{_slug(label)}-"))
        lc.preprocessing_dir = scratch
        lc.model_dir = d
        lc.postprocessing_dir = d
        lc.calibration_dir = scratch
        lc.ensure_dirs()
        t0 = time.time()
        try:
            pipeline.run(lc, validate_env=False, dry_run=True, log_to_file=False)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        runtime_s = time.time() - t0
        try:
            report.analyze(lc, out_dir=d / "hydrology")
        except (OSError, ValueError) as exc:        # the comparison reads the listing itself
            log.warning("hydrology report of the mesh '%s' failed: %s", label, exc)
        result = _level(label, d, lc, probes, lines, runtime_s=runtime_s,
                        cell_size=float(cfg.mesh.default_size) * lc.mesh.size_scale, scale=lc.mesh.size_scale)
        _write_level_json(d, result, ch, fp, inputs)
        return result

    return simulate


def run_study(cfg, *, ctx=None, refinement_ratio: float = 1.3, tolerance: float = 0.05,
              n_coarser: int = 1, n_finer: int = 2, max_extra_levels: int = 3,
              auto_extend: bool = False, ncsize: int | None = None, ask=None, on_level=None,
              simulate=None, base_dir: Path | None = None, check=None):
    """Run the mesh study of a case in the hydrology mode and return its :class:`~axqua.convergence.ConvergenceReport`, written to ``<postprocessing>/mesh-convergence`` like the river study's. *simulate* replaces the TELEMAC runs (tests)."""
    from axqua.convergence import ratio_levels, run_mesh_convergence

    lines = outflow_lines(cfg)
    probes = runoff_points(cfg)
    quantities = [q for q in QUANTITIES if lines or q not in LINE_QUANTITIES] + sediment_quantities(cfg)
    base = Path(base_dir) if base_dir else Path(cfg.postprocessing_dir) / "mesh-convergence"
    levels = ratio_levels(cfg, ratio=refinement_ratio, n_coarser=n_coarser, n_finer=n_finer)
    inputs = study_inputs(cfg)
    if simulate is None:
        simulate = make_simulator(cfg, base_dir=base, lines=lines, n_processors=ncsize, inputs=inputs)
    base_channel = float(cfg.mesh.channel_size)

    def load(label, folder):
        try:
            meta = json.loads((Path(folder) / "level.json").read_text())
            return _level(label, folder, cfg, probes, lines, runtime_s=meta.get("runtime_s"),
                          cell_size=float(meta.get("cell_size") or 0.0),
                          scale=float(meta.get("scale") or cfg.mesh.size_scale * float(meta["channel_size"]) / base_channel))
        except (OSError, ValueError, KeyError) as exc:
            log.warning("could not reuse the mesh '%s' (%s); running it again", label, exc)
            return None

    try:
        from axqua.solvers.telemac.steering import cas_duration

        length = cas_duration(cfg.model_path(cfg.hydrology_cas_file))
    except (OSError, ValueError):
        length = None
    log.info("mesh convergence of a catchment: %d outflow line(s), %d points on the runoff paths%s",
             len(lines), len(probes),
             "; the sediment is compared too" if cfg.morphodynamics.enabled else "")
    report = run_mesh_convergence(
        cfg, discharge=math.nan, levels=levels, quantities=quantities, probes=probes,
        tolerance=tolerance, simulate=simulate, base_dir=base, extend_ratio=refinement_ratio,
        max_extra_levels=max_extra_levels, auto_extend=auto_extend, ask=ask, on_level=on_level,
        result_name=getattr(cfg, "results_hydrology_slf", "r2d-hydrology.slf"), check_validity=False,
        run_length=(LENGTH_SETTING, length), balance=lambda folder: (None, None), load_level=load, check=check, inputs=inputs)
    report.lines = {q: [line["label"] for line in lines] for q in quantities if q in LINE_QUANTITIES}
    report.lines.update({q: [WHOLE] for q in quantities if q in SEDIMENT_QUANTITIES})
    return report


def write_readme(folder: Path, report) -> Path:
    """The ``README.md`` of the study folder of a catchment, for readers outside aXqua."""
    folder = Path(folder)
    lines = [line for line in report.lines.get("RUNOFF VOLUME", [])]
    text = [
        "# Mesh convergence study of a catchment" + (f" (case '{report.case}')" if report.case else ""),
        "",
        "This folder documents a grid-independence study of a TELEMAC-2D rainfall-runoff model: the same storm over the same catchment (rain, soil, infiltration after Green-Ampt and run length unchanged) was run on meshes of increasing resolution, to find the coarsest mesh whose runoff does not depend on the cell size. ",
        "",
        "## Summary: mesh-convergence.xlsx",
        "",
        "Start with **`mesh-convergence.xlsx`**: per mesh the cell size, the number of elements and nodes, the shortest edge and the runtime; per quantity the value on every mesh, the relative change between successive meshes, the observed order of convergence and the Grid Convergence Index (GCI) of the finest three meshes (Celik et al. 2008), the verdict and a recommended cell size. `mesh-convergence.txt` is the same summary as text, and `mesh-convergence.png` draws it.",
        "",
        *([f"Meshes {report.failed_text()}.", ""] if report.failed else []),
        "## Quantities",
        "",
        *([f"- runoff volume [m3]: the water that left through each outflow line over the run ({', '.join(lines)}); sheet *values at the lines*;",
           "- peak discharge [m3/s]: the largest discharge through each outflow line, at the listing printouts every minute of simulated time;"] if lines else []),
        f"- highest depth [m]: the highest water depth over all printouts of the run at {len(report.probes)} points on the runoff paths of the case's own hydrology run, away from the liquid lines; sheet *values at the points*"
        + (";" if "SEDIMENT YIELD" in report.quantities else "."),
        *(["- soil erosion [kg]: the mass eroded into suspension over the run, on the whole catchment;"] if "SOIL EROSION" in report.quantities else []),
        *(["- sediment yield [kg]: the mass that left through the liquid lines in suspension and as bed load, all lines together."] if "SEDIMENT YIELD" in report.quantities else []),
        "",
        f"The relative change of a quantity is the L2 norm of its change over the lines or points, divided by that of the finer mesh. Tolerance: {report.tolerance * 100:g} % on the finest mesh.",
        "",
        "Reference: Celik, I. B., Ghia, U., Roache, P. J., Freitas, C. J., Coleman, H., and Raad, P. E. (2008). Procedure for Estimation and Reporting of Uncertainty Due to Discretization in CFD Applications. ASME Journal of Fluids Engineering, 130(7), 078001.",
        "",
        "## Directory contents",
        "",
        "Each mesh has its own folder named after its refinement level (`baseline/`; `coarser_x1_30/` is 1.3 times coarser and `finer_x1_69/` 1.69 times finer than the baseline), a complete TELEMAC-2D model: `level.json` (sizes, counts, runtime), `geometry.slf` (mesh and bed, double precision), `boundaries.cli`, `hydrology2d.cas` (the steering file), `forcing.txt` (rain and evaporation), `r2d-hydrology.slf` (the result), the listing `hydrology2d.cas_<timestamp>.sortie`, and `hydrology/` with the hydrograph and the water balance of the run.",
        "",
    ]
    path = folder / "README.md"
    path.write_text("\n".join(text))
    return path
