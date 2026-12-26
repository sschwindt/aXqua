"""Command-line entry point: ``axqua``.

Two forms:

* ``axqua <config.yml> [--check|--dry-run]`` - build a full TELEMAC case
  (default; the configuration path is positional).
* ``axqua clip <raster> -b <boundary> -o <out>`` - clip a single raster to a
  region-of-interest polygon, without needing a full configuration.
* ``axqua rating -o <out.csv> --manning <n>|--strickler <Kst> --slope <S0>
  --width <b> [--side-slope <m>] [--bed-elevation <z>] --q <Q...>`` - synthesize a
  normal-flow outflow stage-discharge curve to use as ``boundaries.stage_discharge``.
* ``axqua targets <config.yml> [-o <out.xlsx>] [--force]`` - generate the
  user-fillable ``calibration-target-data.xlsx`` template (hydraulics /
  morphodynamics ground truth + calibration-parameter ranges) for a case.
* ``axqua openfoam <config.yml> [--check] [--cell-size <m>] [--layers <n>]`` -
  build the OpenFOAM (interFoam) free-surface case: a terrain-following
  all-hexahedral mesh, fields seeded from the converged TELEMAC 2D result, and both
  staged dictionary sets. ``--check`` only reports the cell count.
* ``axqua case-status <config.yml> [--check-env] [--full] [--json]`` - report what
  the case can do (implemented / configured / built / run, per solver) and refresh its
  ``MODEL=<SOLVER>_<ENABLED|DISABLED>`` marker files. ``--json`` is what a QGIS plugin
  reads to decide which tabs to show.

Job verbs (see :mod:`axqua.jobcli`), which run work that outlives this shell:

* ``axqua submit <config.yml> --kind <kind>`` - create a persistent job and start
  it detached; prints the job id.
* ``axqua execute <job>`` - run a job synchronously here (the debugging path).
* ``axqua status <JOB_ID>`` / ``cancel`` / ``logs`` / ``list`` / ``profiles``.

``status`` is overloaded, and the argument decides: an existing **path** means the case
(the historic meaning, kept working), while an argument matching the job-id grammar means
the job. The two cannot collide - a job id is never a path.
"""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
from pathlib import Path

from axqua import __version__
from axqua.config import load_config
from axqua.jobcli import parse_args
from axqua.logsetup import setup_logging


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua",
        description="Build the TELEMAC case (TELEMAC-2D/3D, GAIA, hydrology mode) of a "
                    "case file and write the inputs of the HydroBayesCal calibration. "
                    "aXqua covers the entire modeling procedure, from the geodata to the "
                    "calibrated, validated and post-processed model; the other steps "
                    "are commands of their own, for example 'axqua survey', 'axqua "
                    "submit' (runs, mesh convergence studies, calibrations), 'axqua "
                    "validation', 'axqua openfoam', 'axqua hydrology' and 'axqua "
                    "export' (see 'axqua <command> --help'). 'axqua clip' only crops a "
                    "raster to a region of interest.",
    )
    p.add_argument("config", type=Path, help="path to the YAML configuration file")
    p.add_argument("--no-validate-env", action="store_true",
                   help="skip checking that the TELEMAC environment can be sourced")
    p.add_argument("--dry-run", action="store_true",
                   help="launch the solver once after building to validate the case")
    p.add_argument("--check", action="store_true",
                   help="only load and validate the config, then exit")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--version", action="version", version=f"axqua {__version__}")
    return p


def _clip_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua clip",
        description="Clip a raster to a region-of-interest polygon. The raster is "
                    "cropped in its own grid/CRS by default; if it has no CRS the "
                    "boundary's CRS is assumed and stamped onto the output.",
    )
    p.add_argument("raster", type=Path, help="input raster (GeoTIFF)")
    p.add_argument("-b", "--boundary", type=Path, required=True,
                   help="ROI polygon (shapefile/GeoPackage/...)")
    p.add_argument("-o", "--out", type=Path, required=True, help="output raster path")
    p.add_argument("--epsg", type=int, default=None,
                   help="reproject the raster to this EPSG before clipping "
                        "(default: keep the source CRS)")
    p.add_argument("--all-touched", action="store_true",
                   help="keep pixels touched by the polygon edge (default: center-in)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _rating_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua rating",
        description="Generate a normal-flow (uniform Manning/Strickler) outflow "
                    "stage-discharge curve for a prismatic trapezoidal channel and "
                    "write it as a Q,WSE,depth CSV to use as boundaries.stage_discharge.",
    )
    p.add_argument("-o", "--out", type=Path, required=True, help="output CSV path")
    rough = p.add_mutually_exclusive_group(required=True)
    rough.add_argument("--manning", type=float, help="Manning's n (e.g. 0.03)")
    rough.add_argument("--strickler", type=float, help="Strickler Kst = 1/n (e.g. 33)")
    p.add_argument("--slope", type=float, required=True,
                   help="longitudinal bed slope S0 (m/m, > 0)")
    p.add_argument("--width", type=float, required=True,
                   help="channel bottom width b (m)")
    p.add_argument("--side-slope", type=float, default=0.0,
                   help="bank side slope m = horizontal:vertical (0 = rectangular)")
    p.add_argument("--bed-elevation", type=float, default=0.0,
                   help="outflow bed elevation z (m a.s.l.); WSE = z + normal depth")
    p.add_argument("--q", type=float, nargs="+", required=True,
                   help="discharge(s) m3/s; one (the steady Q) is enough for a steady run")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _run_rating(argv: list[str]) -> int:
    args = parse_args(_rating_parser(), argv, "rating")
    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    log = logging.getLogger("axqua")
    from axqua.rating import generate_stage_discharge

    try:
        out = generate_stage_discharge(
            args.out, args.q, manning=args.manning, strickler=args.strickler,
            slope=args.slope, bottom_width=args.width, side_slope=args.side_slope,
            bed_elevation=args.bed_elevation,
        )
    except Exception as exc:
        log.error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            raise
        return 1
    log.info("wrote stage-discharge rating -> %s", out)
    return 0


def _targets_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua targets",
        description="Generate the calibration-target-data.xlsx template for a case: "
                    "a hydraulics tab (velocities, fluctuations, TKE, depth, bed "
                    "elevation), a morphodynamics tab (grain sizes + DoD targets) - "
                    "both keyed by unique IDs joining a point layer in "
                    "user-sources/geodata/ - and a parameters tab with drop-down "
                    "calibration parameters, min/max test ranges and range tips.",
    )
    p.add_argument("config", type=Path, help="path to the YAML configuration file")
    p.add_argument("-o", "--out", type=Path, default=None,
                   help="output .xlsx (default: ground_truth.targets.file from the "
                        "config, else user-sources/ground-truth/calibration-target-data.xlsx)")
    p.add_argument("--force", action="store_true",
                   help="overwrite an existing (possibly filled-in) template")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _run_targets(argv: list[str]) -> int:
    args = parse_args(_targets_parser(), argv, "targets")
    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    log = logging.getLogger("axqua")
    from axqua.targets import write_target_template

    try:
        cfg = load_config(args.config)
        out = write_target_template(cfg, path=args.out, force=args.force)
    except Exception as exc:
        log.error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            raise
        return 1
    log.info("fill in %s, reference it under ground_truth.targets in %s, then "
             "re-run the build to refresh the calibration CSV + HydroBayesCal config",
             out, args.config)
    return 0


def _surface_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua surface",
        description="Turn the CAD surfaces of a case into the geodata the rest of the "
                    "workflow expects: a DEM from the bed parts, an ROI polygon from "
                    "their coverage, liquid-boundary lines from the inlet/outlet "
                    "patches, structure footprints with crests from the walls, and "
                    "roughness zones from the materials. Runs automatically as stage 0 "
                    "of a build; this verb is for inspecting the result first.",
    )
    p.add_argument("config", type=Path, help="path to the YAML configuration file")
    p.add_argument("--force", action="store_true",
                   help="rebuild even when the artifacts are newer than the CAD parts")
    p.add_argument("--json", dest="as_json", action="store_true",
                   help="emit the artifacts as JSON - what a QGIS plugin reads to "
                        "offer the CAD-derived geodata before a build is spent")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _run_surface(argv: list[str]) -> int:
    args = parse_args(_surface_parser(), argv, "surface")
    from axqua import jobcli, surface_stage
    from axqua.core.errors import ConfigError

    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    log = logging.getLogger("axqua")
    if args.as_json:
        # Narration to stderr so stdout carries the document alone.
        jobcli._setup_logging(args)

    try:
        cfg = load_config(args.config)
        if not cfg.surfaces.active:
            # Raised rather than returned, so it goes out through the same envelope and
            # the same exit code as every other configuration error. It used to return
            # a bare 2, which collides with EXIT_CONFIG only by coincidence.
            raise ConfigError(
                f"{args.config} declares no surfaces block with parts - nothing to "
                "derive", subject="surfaces",
                remedy="See the CAD drawings part of docs/usage/case-setup.rst.")
        cfg.ensure_dirs()
        produced = surface_stage.run(cfg, force=args.force)
    except Exception as exc:
        return jobcli.fail("surface", exc, as_json=args.as_json, verbose=args.verbose)

    if args.as_json:
        return jobcli.emit("surface", {
            "skipped": bool(produced.skipped),
            "artifacts": {name: (str(path) if path else None) for name, path in (
                ("dem", produced.dem), ("roi", produced.roi),
                ("liquid_boundaries", produced.liquid_boundaries),
                ("structures", produced.structures),
                ("roughness_zones", produced.roughness_zones),
                ("roughness_table", produced.roughness_table))},
            "paths": [str(p) for p in produced.paths()],
            "reports": produced.reports,
        }, as_json=True)
    for path in produced.paths():
        log.info("wrote %s", path)
    log.info("inspect these in QGIS, then build the case with `axqua %s`", args.config)
    return 0


def _georef_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua georef",
        description="Propose the transform that places CAD-local STL geometry on the "
                    "map, by matching its footprint against a georeferenced DXF of the "
                    "same structure. Reports the scale, the rotation candidates and "
                    "the translation for you to check, and prints the config block to "
                    "paste - it changes nothing on its own.",
    )
    p.add_argument("--stl", type=Path, required=True,
                   help="an STL part, ideally the one covering the whole structure")
    p.add_argument("--dxf", type=Path, default=None,
                   help="the georeferenced drawing of the same structure (not needed "
                        "when --control-point pairs are given)")
    p.add_argument("--layer", action="append", default=None,
                   help="restrict the drawing to this layer (repeatable); without it "
                        "the extent is the whole sheet, title block included")
    p.add_argument("--list-layers", action="store_true",
                   help="list the drawing's layers with their feature counts and exit")
    p.add_argument("--rotation", type=float, default=None,
                   help="pick one of the reported rotation candidates [degrees]")
    p.add_argument("--control-point", action="append", default=None,
                   metavar="CADX,CADY:MAPX,MAPY",
                   help="a point identified in both the CAD and the map, repeatable. "
                        "Two of them fix the transform exactly and bypass the "
                        "bounding-box match entirely - which is what a drawing sheet "
                        "holding several views needs. --dxf is then optional.")
    p.add_argument("--dz", type=float, default=0.0,
                   help="vertical shift [m], if the drawing's datum differs")
    p.add_argument("--json", dest="as_json", action="store_true",
                   help="emit the proposed transform as JSON")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _run_georef(argv: list[str]) -> int:
    args = parse_args(_georef_parser(), argv, "georef")
    from axqua import georef, jobcli

    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    log = logging.getLogger("axqua")
    if args.as_json:
        jobcli._setup_logging(args)

    try:
        if args.list_layers:
            layers = list(georef.dxf_layers(args.dxf))
            if args.as_json:
                return jobcli.emit("georef.layers",
                                   [{"layer": n, "features": c} for n, c in layers],
                                   as_json=True)
            for name, count in layers:
                log.info("%8d  %s", count, name)
            return 0
        if args.control_point:
            result = georef.match_control_points(args.stl, args.control_point,
                                                 dz=args.dz)
            georef.log_control_points(args.stl, result)
        else:
            result = georef.log_match(georef.match(
                args.stl, args.dxf, layers=args.layer, rotation_deg=args.rotation,
                dz=args.dz))
    except Exception as exc:
        return jobcli.fail("georef", exc, as_json=args.as_json, verbose=args.verbose)

    if args.as_json:
        transform = result.transform
        return jobcli.emit("georef", {
            "verdict": result.verdict,
            "message": result.message,
            "recommendation": result.recommendation,
            "transform": {"scale": transform.scale,
                          "rotation_deg": transform.rotation_deg,
                          "dx": transform.dx, "dy": transform.dy, "dz": transform.dz},
            "rotation_candidates": list(result.rotation_candidates),
            "config_block": result.as_yaml(),
        }, as_json=True)
    return 0 if result.verdict == "match" else 1


def _status_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua status",
        description="Report what this case can do, and write its "
                    "MODEL=<SOLVER>_<ENABLED|DISABLED> marker files. Each capability "
                    "is reported on three axes: implemented (does axqua support "
                    "it for that solver), configured (does this case ask for it), and "
                    "built/run (do the artifacts exist).",
    )
    p.add_argument("config", type=Path, help="path to the YAML configuration file")
    p.add_argument("--check-env", action="store_true",
                   help="also probe whether each solver's environment can be sourced "
                        "on THIS machine (spawns a shell per solver)")
    p.add_argument("--full", action="store_true",
                   help="print the full marker tables instead of the short summary")
    p.add_argument("--no-write", action="store_true",
                   help="report only; do not write the marker files")
    p.add_argument("--json", dest="as_json", action="store_true",
                   help="emit the capability matrix as JSON - what a QGIS plugin reads "
                        "to decide which tabs to show")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _run_status(argv: list[str]) -> int:
    args = parse_args(_status_parser(), argv, "case-status")
    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    from axqua import jobcli
    from axqua.core.capabilities import CaseStatus

    if args.as_json:
        # Narration to stderr so stdout carries the document alone.
        jobcli._setup_logging(args)
    try:
        cfg = load_config(args.config)
        status = CaseStatus.collect(cfg, check_env=args.check_env)
    except Exception as exc:
        return jobcli.fail("case-status", exc, as_json=args.as_json,
                           verbose=args.verbose)

    written = [] if args.no_write else [str(p) for p in status.write_markers()]
    if args.as_json:
        payload = status.as_dict()
        payload["markers"] = written
        return jobcli.emit("case-status", payload, as_json=True)
    print(status.render() if args.full else "\n".join(status.summary()))
    for path in written:
        print(f"wrote {Path(path).name}")
    return 0


def _openfoam_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua openfoam",
        description="Build the OpenFOAM (interFoam) free-surface case for a reach: a "
                    "terrain-following all-hexahedral mesh written straight to "
                    "constant/polyMesh (no snappyHexMesh), fields seeded from the "
                    "converged TELEMAC 2D result, and the two staged dictionary sets "
                    "for the spin-up and production runs.",
    )
    p.add_argument("config", type=Path, help="path to the YAML configuration file")
    p.add_argument("--check", action="store_true",
                   help="report the cell count the current settings would produce, "
                        "then exit without building")
    p.add_argument("--hotstart", type=Path, default=None,
                   help="2D result to seed from (default: the case's own r2d.slf)")
    p.add_argument("--pre-run", dest="pre_run", action="store_true", default=None,
                   help="run TELEMAC first to produce the seed (the default; see "
                        "openfoam.pre_run)")
    p.add_argument("--no-pre-run", dest="pre_run", action="store_false",
                   help="never start TELEMAC: seed from an existing r2d.slf if there "
                        "is one, else build cold under a flat lid")
    p.add_argument("--cell-size", type=float, default=None,
                   help="override openfoam.cell_size [m] for this build")
    p.add_argument("--layers", type=int, default=None,
                   help="override openfoam.n_layers for this build")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _run_openfoam(argv: list[str]) -> int:
    args = parse_args(_openfoam_parser(), argv, "openfoam")
    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    log = logging.getLogger("axqua")
    from axqua.solvers.openfoam import build_case, estimate_cells, load_hotstart, summarise

    try:
        cfg = load_config(args.config)
        if args.cell_size is not None:
            # a spacing named here wins over cell_size_factor, which it was ignored for
            cfg.openfoam.cell_size = args.cell_size
            cfg.openfoam.cell_size_factor = None
        if args.layers is not None:
            cfg.openfoam.n_layers = args.layers
        # An explicit --hotstart is the user naming the seed, so no pre-run is run
        # or needed; otherwise find or produce one.
        seed = args.hotstart
        if seed is None and not args.check:
            from axqua.prerun import ensure_seed

            result = ensure_seed(cfg, enabled=args.pre_run)
            for line in result.summary():
                log.info("%s", line)
            seed = result.path
        state = load_hotstart(cfg, seed)
        if args.check:
            n = estimate_cells(cfg, state=state)
            from axqua.solvers.openfoam.mesh import plan_spacing

            log.info("a %g m lattice with %d layers gives about %s cells",
                     plan_spacing(cfg), cfg.openfoam.n_layers, f"{n:,}")
            return 0
        art = build_case(cfg, state=state)
    except Exception as exc:
        log.error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            raise
        return 1
    for line in summarise(art):
        log.info("%s", line)
    log.info("run it with  python cases/<your-case>/openfoam_run.py")
    return 0


def _run_build(argv: list[str] | None) -> int:
    args = parse_args(_build_parser(), argv, "build")
    level = logging.DEBUG if args.verbose else logging.INFO
    setup_logging(level=level)            # console now; compound logfile once config loads
    log = logging.getLogger("axqua")

    try:
        cfg = load_config(args.config)
        setup_logging(cfg.model_path(cfg.log_file), level=level)  # -> <model_dir>/axqua.log
        if args.check:
            cfg.validate()
            log.info("config OK: case '%s', model_dir=%s", cfg.name, cfg.model_dir)
            return 0
        # here, not at the top: the pipeline brings NumPy and pandas, which made every command slow to start, `axqua cancel` from QGIS among them (3 s on the Windows test computer, 2026-11-11)
        from axqua import pipeline

        art = pipeline.run(
            cfg, validate_env=not args.no_validate_env, dry_run=args.dry_run
        )
    except Exception as exc:  # surface a clean message, full trace in verbose mode
        log.error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            raise
        return 1

    log.info("done. Produced case in %s", cfg.model_dir)
    for name in ("geometry_slf", "boundary_cli", "friction_tbl", "initial_conditions",
                 "cas_file", "hydrology_cas", "unsteady_cas", "liquid_boundaries",
                 "gaia_cas", "ground_truth", "calibration_csv", "hbc_config"):
        value = getattr(art, name)
        if value:
            log.info("  %-16s %s", name, value)
    if cfg.hydrology_mode:
        log.info("next: axqua submit %s --kind hydrology", args.config)
    else:
        log.info("next: cd %s && python bal_telemac.py --config %s",
                 cfg.model_dir, cfg.hbc_config)
    return 0


def _run_clip(argv: list[str]) -> int:
    args = parse_args(_clip_parser(), argv, "clip")
    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    log = logging.getLogger("axqua")
    from axqua.dem import clip_to_roi

    try:
        out = clip_to_roi(
            args.raster, args.boundary, args.out,
            target_epsg=args.epsg, all_touched=args.all_touched,
        )
    except Exception as exc:
        log.error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            raise
        return 1
    log.info("clipped %s -> %s", args.raster, out)
    return 0


def _migrate_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="axqua migrate",
        description="Rewrite a case config in the current schema. Loading a config "
                    "already applies every compatibility mapping (a `percolation:` "
                    "block becomes `gain_lose:`, `work_dir` becomes "
                    "`preprocessing_dir`, and so on); this writes the result back, so "
                    "the deprecation warnings stop and the file says what axqua "
                    "actually read. NOTE that comments are not preserved - the config "
                    "is written from the loaded schema, so a comment cannot survive an "
                    "edit it no longer describes. Keep the annotated original if you "
                    "want the prose (cases/case-template/case-config.yml has it all).",
    )
    p.add_argument("config", type=Path, help="path to the YAML configuration file")
    p.add_argument("-o", "--out", type=Path, default=None,
                   help="write here (default: print to stdout)")
    p.add_argument("--in-place", action="store_true",
                   help="overwrite the config, keeping a .bak copy beside it")
    p.add_argument("--to-case", action="store_true",
                   help="write an .axq-case file beside the config (or to --out): the "
                        "same case without the settings that describe this computer, "
                        "which belong to its profile ('axqua profile'). The original "
                        "file is left as it is. An .axq-case file of that name that "
                        "exists already is not replaced unless --out names it. For a "
                        "config that is an .axq-case file itself, this is --in-place.")
    p.add_argument("-v", "--verbose", action="store_true")
    return p


def _run_migrate(argv: list[str]) -> int:
    args = parse_args(_migrate_parser(), argv, "migrate")
    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    log = logging.getLogger("axqua")
    from axqua.config import dump_config

    from axqua.core import casefile, schema

    if args.to_case and args.in_place:
        log.error("--to-case writes a new file and cannot be combined with --in-place")
        return 2
    if args.to_case and not args.out:
        # Named after the case folder, so a folder of cases is a folder of files that
        # say which reach they are. A variant keeps its own name (case-config-vof.yml
        # becomes case-config-vof.axq-case), since that is what tells variants apart.
        stem = (args.config.resolve().parent.name
                if args.config.name in casefile.LEGACY_NAMES else args.config.stem)
        derived = args.config.with_name(stem + casefile.SUFFIX)
        if derived.resolve() == args.config.resolve():
            # The config is a case file already, so there is no second file to write:
            # it is brought up to date where it is, with the copy --in-place keeps.
            args.in_place = True
        elif derived.exists():
            # A name nobody typed must not cost a file that may have been edited since
            # it was written. Naming it is the way to say that it may be replaced.
            log.error("%s exists already and was left as it is. To replace it, name "
                      "it: -o %s. To keep both, name another file.", derived, derived)
            return 1
        else:
            args.out = derived
    target = args.config if args.in_place else args.out
    # A file of the case type never carries machine settings, however it was asked for.
    portable = bool(args.to_case or (target and casefile.is_case_file(target)))
    try:
        cfg = load_config(args.config)
        # Written relative to where the file will LIVE, not where it came from, so
        # `-o elsewhere/case.yml` does not silently break every relative data path.
        base = Path(target).resolve().parent if target else Path(cfg.config_dir)
        text = dump_config(cfg, base=base, portable=portable)
        moved = schema.strip_machine_fields(_raw_config(args.config)) if portable else []
    except Exception as exc:
        log.error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            raise
        return 1

    if args.in_place:
        backup = args.config.with_suffix(args.config.suffix + ".bak")
        shutil.copy2(args.config, backup)
        args.config.write_text(text)
        log.info("migrated %s (original kept as %s)", args.config, backup.name)
    elif args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text)
        log.info("wrote %s", args.out)
    else:
        print(text, end="")
        return 0
    if moved:
        log.info("left out, because they describe this computer and belong to its "
                 "profile: %s. Run 'axqua profile init' if it has none yet.",
                 ", ".join(moved))
    return 0


def _raw_config(path: Path) -> dict:
    """The config as written, to report which machine settings a case file contained."""
    import yaml
    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}

def _job(name: str):
    """Late-bind a job verb.

    Imported on call rather than at module scope so ``axqua --check`` on a case does
    not pay for the job machinery, and so a broken job module could never stop the build
    commands from working.
    """
    def run(argv: list[str]) -> int:
        from axqua import jobcli
        return getattr(jobcli, name)(argv)
    return run


def _case_cli(name: str, argv: list[str]) -> int:
    """The verbs an editor of a case file uses (:mod:`axqua.casecli`)."""
    from axqua import casecli
    return getattr(casecli, name)(argv)


def _run_calibration(argv: list[str]) -> int:
    """``axqua calibration`` - which zones a calibration would vary (:mod:`axqua.calibrationcli`)."""
    from axqua import calibrationcli
    return calibrationcli.run_calibration(argv)


def _run_survey(argv: list[str]) -> int:
    """``axqua survey`` - plan the field survey a calibration needs (:mod:`axqua.surveycli`)."""
    from axqua import surveycli
    return surveycli.run_survey(argv)


def _run_workflow(argv: list[str]) -> int:
    """``axqua workflow`` - the guided workflows and the state of a case in its own (:mod:`axqua.workflowcli`)."""
    from axqua import workflowcli
    return workflowcli.run_workflow(argv)


def _run_roughness(argv: list[str]) -> int:
    """``axqua roughness`` - a first roughness of the bed from a grain size (:mod:`axqua.roughnesscli`)."""
    from axqua import roughnesscli
    return roughnesscli.run_roughness(argv)


def _run_validation(argv: list[str]) -> int:
    """``axqua validation`` - what a case has for one (:mod:`axqua.validationcli`)."""
    from axqua import validationcli
    return validationcli.run_validation(argv)


def _run_example(argv: list[str]) -> int:
    """``axqua example`` - the example cases (:mod:`axqua.examplecli`)."""
    from axqua import examplecli
    return examplecli.run_example(argv)


def _run_hydrology(argv: list[str]) -> int:
    """``axqua hydrology`` - data and checkup of a hydrology case
    (:mod:`axqua.hydrologycli`)."""
    from axqua import hydrologycli
    return hydrologycli.run_hydrology(argv)


def _run_export(argv: list[str]) -> int:
    """``axqua export`` - results for ParaView and VisIt (:mod:`axqua.exportcli`)."""
    from axqua import exportcli
    return exportcli.run_export(argv)


def _run_install(argv: list[str]) -> int:
    """``axqua install`` - the simulation programs (:mod:`axqua.installcli`)."""
    from axqua import installcli
    return installcli.run_install(argv)


def _run_docs(argv: list[str]) -> int:
    """``axqua docs`` - where the documentation is (:mod:`axqua.docscli`)."""
    from axqua import docscli
    return docscli.run_docs(argv)


def _run_cleanup(argv: list[str]) -> int:
    """``axqua cleanup`` - files of a case that can go (:mod:`axqua.cleanupcli`)."""
    from axqua import cleanupcli
    return cleanupcli.run_cleanup(argv)


def _run_eco(argv: list[str]) -> int:
    """``axqua eco`` - habitat, stranding and swimming routes of fish (:mod:`axqua.ecocli`)."""
    from axqua import ecocli
    return ecocli.run_eco(argv)


def _run_part(argv: list[str]) -> int:
    """``axqua part`` - an OpenFOAM model of a part of the reach (:mod:`axqua.partcli`)."""
    from axqua import partcli
    return partcli.run_part(argv)


def _run_structures(argv: list[str]) -> int:
    """``axqua structures`` - the layer of the structures, ready to draw in (:mod:`axqua.structurescli`)."""
    from axqua import structurescli
    return structurescli.run_structures(argv)


def _run_blender(argv: list[str]) -> int:
    """``axqua blender`` - a Blender model as the geometry of a case (:mod:`axqua.blendercli`)."""
    from axqua import blendercli
    return blendercli.run_blender(argv)


def _run_profile(argv: list[str]) -> int:
    """``axqua profile`` - late-bound like the job verbs, and for the same reason."""
    from axqua import profilecli
    return profilecli.run_profile(argv)


#: The whole command surface, as a table. A verb is one entry here plus its ``_run_*``;
#: the alternative - ``argparse`` subparsers - cannot express the default form
#: (``axqua <config.yml>``, with no verb at all) without a pre-pass on ``argv[0]``,
#: so the chain would survive the conversion anyway and only the help output would churn.
def _postproc_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="axqua postproc",
        description="Render figures from a case's solver results (VisIt).")
    parser.add_argument("config", type=Path, help="case-config.yml")
    parser.add_argument("--scene", action="append", dest="scenes", default=None,
                        help="scene to render (repeatable); default: postproc.scenes")
    parser.add_argument("--solver", default=None, choices=("openfoam", "telemac"),
                        help="only draw results from this solver")
    parser.add_argument("--backend", default=None, help="override postproc.backend")
    parser.add_argument("--time", default="last",
                        help="'last' (default), 'first', or a time-slider state")
    parser.add_argument("-o", "--out", type=Path, default=None,
                        help="output directory (default: <postprocessing_dir>/figures)")
    parser.add_argument("--list", action="store_true",
                        help="report which scenes are available, and why not")
    parser.add_argument("--script-only", action="store_true",
                        help="write the generated scripts and stop (needs no VisIt)")
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser


def _run_postproc(argv: list[str]) -> int:
    args = _postproc_parser().parse_args(argv)
    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    from axqua.postproc import render as render_mod

    try:
        cfg = load_config(args.config)
        if args.backend:
            cfg.postproc.backend = args.backend
        # an empty postproc.scenes (every box unchecked) is a choice, not "all"
        names = args.scenes if args.scenes else cfg.postproc.scenes

        if args.list:
            for line in render_mod.plan_lines(cfg, names=names, solver=args.solver):
                print(line)
            return 0
        if names is not None and not names:
            print("postproc.scenes asks for no figure: nothing to render.")
            return 0
        return render_mod.render(cfg, names=names, solver=args.solver,
                                 out_dir=args.out, script_only=args.script_only)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("axqua").error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            raise
        return 1


def _run_check_gt(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="axqua check-gt",
        description="Check the compiled ground-truth elevations against the model.")
    parser.add_argument("config", type=Path)
    parser.add_argument("--strict", action="store_true",
                        help="exit non-zero on an error finding")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    setup_logging(level=logging.DEBUG if args.verbose else logging.INFO)
    from axqua.ground_truth_qa import check_ground_truth_elevations, report

    try:
        cfg = load_config(args.config)
        findings = check_ground_truth_elevations(cfg)
        report(findings, strict=args.strict)
        return 1 if (args.strict and any(f.severity == "error" for f in findings)) else 0
    except SystemExit:
        return 1
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("axqua").error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            raise
        return 1


_DISPATCH = {
    "clip": lambda argv: _run_clip(argv),
    "check-gt": lambda argv: _run_check_gt(argv),
    "postproc": lambda argv: _run_postproc(argv),
    "rating": lambda argv: _run_rating(argv),
    "migrate": lambda argv: _run_migrate(argv),
    "targets": lambda argv: _run_targets(argv),
    "surface": lambda argv: _run_surface(argv),
    "georef": lambda argv: _run_georef(argv),
    "openfoam": lambda argv: _run_openfoam(argv),
    "case-status": lambda argv: _run_status(argv),
    "submit": _job("run_submit"),
    "execute": _job("run_execute"),
    "cancel": _job("run_cancel"),
    "logs": _job("run_logs"),
    "list": _job("run_list"),
    "profiles": _job("run_profiles"),
    "profile": lambda argv: _run_profile(argv),
    "install": lambda argv: _run_install(argv),
    "export": lambda argv: _run_export(argv),
    "calibration": lambda argv: _run_calibration(argv),
    "validation": lambda argv: _run_validation(argv),
    "survey": lambda argv: _run_survey(argv),
    "workflow": lambda argv: _run_workflow(argv),
    "roughness": lambda argv: _run_roughness(argv),
    "example": lambda argv: _run_example(argv),
    "hydrology": lambda argv: _run_hydrology(argv),
    "schema": lambda argv: _case_cli("run_schema", argv),
    "case": lambda argv: _case_cli("run_case", argv),
    "check": lambda argv: _case_cli("run_check", argv),
    "docs": lambda argv: _run_docs(argv),
    "cleanup": lambda argv: _run_cleanup(argv),
    "structures": lambda argv: _run_structures(argv),
    "part": lambda argv: _run_part(argv),
    "eco": lambda argv: _run_eco(argv),
    "blender": lambda argv: _run_blender(argv),
}


#: Flags of either ``status`` form that take a separate value. The token after one of
#: them is that value, not the subject of the command - without this,
#: ``axqua status --job-root /scratch JOB-123`` dispatched on ``/scratch``, which exists,
#: and so reported the *case* status of a directory. The dispatch was correct only for
#: as long as nobody put a flag first.
_STATUS_VALUE_FLAGS = {"--job-root", "--timeout"}


def _first_positional(argv: list[str]) -> str:
    """The first token that is a subject rather than a flag or a flag's value."""
    skip = False
    for token in argv:
        if skip:
            skip = False
            continue
        if token.startswith("-"):
            skip = token in _STATUS_VALUE_FLAGS      # --flag=value needs no skip
            continue
        return token
    return ""


def _dispatch_status(argv: list[str]) -> int:
    """``status`` means the case or the job, decided by the argument.

    An existing path is a case configuration - the historic meaning, which keeps every
    script and doc snippet written against it working, with a notice pointing at the new
    spelling - unless it is a job folder (a folder named like a job id) or the
    ``job.json`` inside one. Anything matching the job-id grammar is a job. Neither can
    be mistaken for the other, so there is no guess here, only a rule.
    """
    from axqua.jobs import ids

    first = _first_positional(argv)
    path = Path(first) if first else None
    # a job folder is a job, also before its job.json is written: the Windows MPI test
    # passed one and got "unrecognized arguments: --job-root" from the case form
    # (2026-11-11). A job.json elsewhere is a submit plan, not a job record.
    is_job = path is not None and (
        (path.is_dir() and ids.is_job_id(path.resolve().name))
        or (path.name == "job.json" and path.is_file() and ids.is_job_id(path.resolve().parent.name)))
    if path is not None and path.exists() and not is_job:
        logging.getLogger("axqua").warning(
            "'axqua status <config>' now also accepts a job id; the case form is "
            "spelled 'axqua case-status <config>'. Both work.")
        return _run_status(argv)
    from axqua import jobcli
    return jobcli.run_job_status(argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv:
        if argv[0] == "status":
            return _dispatch_status(argv[1:])
        handler = _DISPATCH.get(argv[0])
        if handler is not None:
            return handler(argv[1:])
    return _run_build(argv)


if __name__ == "__main__":
    sys.exit(main())
