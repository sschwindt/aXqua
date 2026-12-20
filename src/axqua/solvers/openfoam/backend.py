"""The OpenFOAM backend: build, run, postprocess, export.

Like its TELEMAC counterpart this is an adapter, not new physics - ``build_case``, the
two-stage run and the discharge report already exist and are what
``openfoam_preprocessing.py`` / ``openfoam_run.py`` call.

**One thing is deliberately absent: the TELEMAC pre-run.** An OpenFOAM case is seeded
from a converged 2D result, and ``prerun.ensure_seed`` produces one - but calling it from
here would make the OpenFOAM backend reach into the TELEMAC backend, which
``tests/test_capabilities.py`` forbids by reading the source, and which would be wrong
even if it were not checked: the two backends are siblings. Orchestration that drives
both belongs above both, so the executor obtains the seed and hands it in - exactly what
``cli._run_openfoam`` already does.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from axqua.core import errors
from axqua.core.capabilities import Capability
from axqua.core.registry import BaseBackend

log = logging.getLogger("axqua.solvers.openfoam.backend")


def _runtime(of, device: str | None = None):
    """The runtime for *device*, ``openfoam.device`` where it is ``None``.

    Where *device* is the case's own, the runtime is made as before there was a GPU
    (the stand-ins of the tests are), and named only where it differs.
    """
    from axqua.solvers.openfoam.runtime import OpenFoamRuntime, device_of

    if device is None or device_of(of, device) == device_of(of):
        return OpenFoamRuntime(of)
    return OpenFoamRuntime(of, device=device)


class OpenFoamBackend(BaseBackend):
    """interFoam two-phase free-surface runs (Foundation OpenFOAM, openfoam.org)."""

    name = "openfoam"

    # -- environment --------------------------------------------------------------
    def check_environment(self, cfg) -> bool:
        from axqua.solvers.openfoam.runtime import OpenFoamRuntime
        try:
            OpenFoamRuntime(cfg.openfoam).check_available()
        except errors.EnvironmentError:
            # says which installation is missing and what to do (a run on the GPU on a
            # computer that names no installation for it): more than False would
            raise
        except Exception as exc:  # noqa: BLE001 - report, never raise
            log.debug("openfoam unavailable: %s: %s", type(exc).__name__, exc)
            # kept for the error of a job, which said only "not available" (2026-12-10)
            self.environment_problem = f"{type(exc).__name__}: {exc}"
            return False
        self.environment_problem = ""
        return True

    # -- build --------------------------------------------------------------------
    def build(self, cfg, capability: Capability | None = None, *, ctx: Any = None,
              hotstart: str | None = None, cell_size: float | None = None,
              layers: int | None = None, seed: Any = None, **_ignored):
        """Mesh the reach and write the case.

        *seed* is the 2D result to hotstart from, supplied by the caller. When it is
        absent the case still builds - cold, under a flat lid - which is the documented
        ``--no-pre-run`` behavior rather than a failure.
        """
        from axqua.solvers.openfoam import case as of_case
        from axqua.solvers.openfoam.hotstart import load_hotstart

        if cell_size is not None:
            # a spacing named for the job wins over cell_size_factor, as in the study
            cfg.openfoam.cell_size = cell_size
            cfg.openfoam.cell_size_factor = None
        if layers is not None:
            cfg.openfoam.n_layers = layers
        if capability is Capability.MORPHODYNAMICS:
            return self._build_sediment(cfg, ctx, hotstart or seed)
        if capability is Capability.UNSTEADY3D:
            from axqua.solvers.openfoam import unsteady

            if ctx is not None:
                ctx.check_cancelled()
            return self._built(unsteady.build_case(cfg), ctx)
        if capability is Capability.WATER_TEMPERATURE:
            from axqua.solvers.openfoam import temperature

            if ctx is not None:
                ctx.check_cancelled()
            return self._built(temperature.build_case(cfg, hotstart=hotstart or seed), ctx)

        source = hotstart or seed
        state = None
        if source is not None:
            try:
                state = load_hotstart(cfg, source)
            except Exception as exc:  # noqa: BLE001
                # A cold build is a worse build, not a failed one, and losing the whole
                # job over an unreadable seed would be the wrong trade.
                log.warning("could not read the hotstart %s (%s: %s); building cold",
                            source, type(exc).__name__, exc)

        if ctx is not None:
            ctx.check_cancelled()
        return self._built(of_case.build_case(cfg, state=state, hotstart=hotstart), ctx)

    @staticmethod
    def _built(artifacts, ctx: Any):
        """Record a built free-surface case with its job."""
        if ctx is not None:
            cells = getattr(getattr(artifacts, "mesh", None), "n_cells", None)
            usable = getattr(getattr(artifacts, "report", None), "usable", None)
            ctx.progress(cells=cells, stage="built", mesh_usable=usable)
            ctx.record("OpenFOAM case", Path(artifacts.case_dir) / "case.foam",
                       kind="file",
                       description="open in ParaView; threshold alpha.water > 0.5")
        return artifacts

    def _build_sediment(self, cfg, ctx: Any, source):
        """The case of the fine sediment simulation. Unlike the free-surface case it
        cannot be built cold: without a 2D result there is no water surface to end
        the model at, so an unreadable result is an error here and not a warning."""
        from axqua.solvers.openfoam import sediment
        from axqua.solvers.openfoam.hotstart import load_hotstart

        state = load_hotstart(cfg, source) if source is not None else None
        if ctx is not None:
            ctx.check_cancelled()
        artifacts = sediment.build_case(cfg, state=state)
        if ctx is not None:
            ctx.progress(cells=artifacts.record.get("n_cells"), stage="built",
                         mesh_usable=True)
            ctx.record("Fine sediment case", Path(artifacts.case_dir) / "case.foam",
                       kind="file", description="open in ParaView")
        return artifacts

    def _run_sediment(self, cfg, ctx: Any, *, iterations=None, check_mesh=True,
                      device=None):
        from axqua.solvers.openfoam import sediment

        sediment.run_case(
            cfg, iterations=iterations, check_mesh=check_mesh, device=device,
            sink=_sink_for(ctx, sediment.SOLVER), show_progress=ctx is None,
            should_stop=ctx.should_stop if ctx is not None else None)
        if ctx is not None:
            ctx.check_cancelled()
        return Path(cfg.fine_sediment_case_dir)

    def _run_temperature(self, cfg, ctx: Any, *, n_processors=None, reconstruct=True,
                         check_mesh=True):
        from axqua.solvers.openfoam import temperature

        temperature.run_case(
            cfg, n_processors=n_processors, check_mesh=check_mesh, reconstruct=reconstruct,
            sink=_sink_for(ctx, temperature.SOLVER), show_progress=ctx is None,
            should_stop=ctx.should_stop if ctx is not None else None)
        if ctx is not None:
            ctx.check_cancelled()
        return Path(cfg.openfoam_temperature_case_dir)

    # -- run ----------------------------------------------------------------------
    def run(self, cfg, capability: Capability | None = None, *, ctx: Any = None,
            n_processors: int | None = None, reconstruct: bool = True,
            check_mesh: bool = True, iterations: int | None = None,
            device: str | None = None, **_ignored):
        """Run interFoam on the built case, or Olsen's solver on the fine sediment case.

        *device* (``cpu`` | ``gpu``) replaces ``openfoam.device`` for this run. On the
        GPU the run is one process, started with the installation built for the GPU,
        which is checked first for what this case needs of it (the library of the BAW
        for an outflow on a rating curve, Olsen's solver for the fine sediment).
        """
        from axqua.core.installation import BAW_LIBRARY
        from axqua.solvers.openfoam import dicts
        from axqua.solvers.openfoam.runtime import device_of

        if capability is Capability.MORPHODYNAMICS:
            return self._run_sediment(cfg, ctx, iterations=iterations,
                                      check_mesh=check_mesh, device=device)
        if capability is Capability.WATER_TEMPERATURE:
            return self._run_temperature(cfg, ctx, n_processors=n_processors,
                                         check_mesh=check_mesh, reconstruct=reconstruct)
        if capability is Capability.UNSTEADY3D:
            # the same two stages, on the case and with the durations of the hydrograph
            from axqua.solvers.openfoam import unsteady

            cfg, _ = unsteady.run_config(cfg)

        case_dir = Path(cfg.openfoam_case_dir)
        if not (case_dir / "constant" / "polyMesh" / "faces").exists():
            raise errors.ConfigError(
                f"no built OpenFOAM case at {case_dir}",
                subject="openfoam",
                remedy="Submit an openfoam-build job first.",
            )
        on = device_of(cfg.openfoam, device)
        runtime = _runtime(cfg.openfoam, device)
        sink = _sink_for(ctx, "interfoam")
        if on == "gpu":
            # before checkMesh: a GPU installation without the boundary condition of
            # the BAW fails only when interFoam reads the outlet
            runtime.check_gpu_build(
                library=BAW_LIBRARY if dicts.uses_rating_outlet(cfg) else None)

        if check_mesh:
            usable, failed, _ = runtime.check_mesh(case_dir)
            if not usable:
                # Starting a solver on a broken mesh wastes the entire run, so this is a
                # refusal rather than a warning.
                raise errors.MeshError(
                    "checkMesh found problems that prevent a run",
                    subject=str(case_dir),
                    remedy="Rebuild the mesh, usually with a coarser cell size or a "
                           "larger lid dilation.",
                    failed_checks=list(failed),
                )
            if failed:
                # A mesh cut from a real DEM routinely carries a few marginal faces at
                # survey steps and seams. That is the terrain, not a meshing fault.
                log.info("checkMesh: runnable, with marginal faces: %s", "; ".join(failed))

        # The ranks of the job, not the number the case was built with: the decomposition has to give each rank its domain, or mpirun stops at once with "Number of processor directories = 1 is not equal to the number of ranks" (found by the mesh study of 2026-10-17, and the same for the MPI ranks option of an openfoam-run job). Each stage splits the case for them where it has to (run_stage), with a dictionary of the run's own where the case's file names another count, so the case's file is never changed.
        nprocs = n_processors if n_processors is not None else cfg.openfoam.n_processors
        if on == "gpu":
            nprocs = 1                       # one GPU per run (runtime.run_stage)

        for stage in dicts.stages(cfg):
            if ctx is not None:
                ctx.check_cancelled()
                ctx.sink.step(f"openfoam:{stage.name}")
            # start_from, not the stage name: a rigid-lid case has ONE stage and it is called "run", but it starts from t=0 like a spin-up does. Keying off the name told the progress bar the run began at spinup_time and it reported a run that was already 8 s in before the first step.
            start = (0.0 if stage.start_from == "startTime"
                     else cfg.openfoam.spinup_time)
            proc = runtime.run_stage(
                case_dir, stage.name, end_time=stage.end_time, start_time=start,
                n_processors=nprocs, cfg=cfg,
                show_progress=ctx is None, sink=sink,
                should_stop=ctx.should_stop if ctx is not None else None)
            if ctx is not None:
                ctx.check_cancelled()
            if proc.returncode != 0:
                raise errors.SolverError(
                    f"interFoam stage {stage.name!r} exited with code "
                    f"{proc.returncode}",
                    subject=str(case_dir),
                    remedy=f"Read {case_dir / cfg.log_file} for the first error.",
                    component="interfoam",
                    return_code=proc.returncode,
                    stage=stage.name,
                )

        if reconstruct and nprocs and nprocs > 1:
            runtime.reconstruct(case_dir)
        return case_dir

    # -- after the run ------------------------------------------------------------
    def postprocess(self, cfg, ctx: Any = None):
        """Reports, and the optional VTK conversion.

        Both are guarded: the run itself has already succeeded by the time this is
        called, and a missing figure is not worth discarding hours of solver time.
        """
        from axqua.solvers.openfoam import report

        if _is_sediment(ctx):
            return self._book_sediment(cfg, ctx)
        if _is_unsteady(ctx):
            return self._evaluate_unsteady(cfg, ctx)
        if _is_temperature(ctx):
            return self._evaluate_temperature(cfg, ctx)
        if _is_mesh_study(ctx) or _is_calibration(ctx):
            return {}                    # the study wrote its own report
        case_dir = Path(cfg.openfoam_case_dir)
        out: dict[str, Any] = {}

        try:
            history, files = report.write_report(cfg, case_dir)
            out["discharge"] = history
            if ctx is not None:
                for path in files:
                    ctx.record(path.name, path,
                               kind="figure" if path.suffix == ".png" else "table")
        except Exception as exc:  # noqa: BLE001
            log.warning("discharge report skipped: %s: %s", type(exc).__name__, exc)

        try:
            # Whether the water ever reached the lid or the lateral wall - i.e. whether
            # the answer was set by a meshing decision rather than by the hydraulics,
            # which nothing else in the output reveals.
            out["surface_freedom"] = report.surface_freedom(cfg, case_dir)
            # ...and, under a rigid lid, whether the mode applied at all. That is a
            # property of the prescribed surface, so it is recorded at build time and
            # read back rather than measured from the result.
            out["lid_applicability"] = report.lid_applicability(cfg, case_dir)
        except Exception as exc:  # noqa: BLE001
            log.debug("surface-freedom report skipped: %s: %s", type(exc).__name__, exc)

        try:
            # The result seen from above, as a file QGIS draws like a 2D result and
            # a finer model can be started from.
            from axqua.solvers.openfoam import planview

            # after a build there is no result yet, which is nothing to report
            if planview.latest_time(case_dir) is not None:
                _, summary = planview.write(cfg, case_dir)
                out["plan_view"] = summary
                if ctx is not None and ctx.manifest is not None:
                    ctx.manifest.summary["depth_averaged"] = summary
        except Exception as exc:  # noqa: BLE001
            log.warning("depth-averaged result skipped: %s: %s",
                        type(exc).__name__, exc)

        if _wants_vtk(ctx, cfg):
            try:
                # with the installation for the processor cores: the conversion
                # needs no GPU, and a finished job must not compete with the next run
                _runtime(cfg.openfoam, "cpu").to_vtk(case_dir, latest=False)
                out["vtk"] = str(case_dir / "VTK")
            except Exception as exc:  # noqa: BLE001
                log.warning("foamToVTK failed: %s: %s", type(exc).__name__, exc)
        return out

    def _evaluate_unsteady(self, cfg, ctx: Any):
        """The result over the hydrograph. Like that of the fine sediment it is what the job was started for, so a run without it fails."""
        from axqua.solvers.openfoam import unsteady

        if ctx.spec.meta.verb != "run":
            return {}
        result = unsteady.evaluate(cfg)
        for path in result.files:
            ctx.record(path.name, path, kind={".png": "figure", ".csv": "table"}.get(path.suffix, "file"))
        if ctx.manifest is not None:
            ctx.manifest.summary["hydrograph"] = result.summary
        if _wants_vtk(ctx, cfg):
            try:
                _runtime(cfg.openfoam, "cpu").to_vtk(cfg.openfoam_unsteady_case_dir, latest=False)
            except Exception as exc:  # noqa: BLE001 - an extra, not the result
                log.warning("foamToVTK failed: %s: %s", type(exc).__name__, exc)
        return {"hydrograph": result.summary}

    def _evaluate_temperature(self, cfg, ctx: Any):
        """The water temperature over the period, which is the result of the job: a run without it fails."""
        from axqua.solvers.openfoam import temperature

        if ctx.spec.meta.verb != "run":
            return {}
        result = temperature.evaluate(cfg)
        for path in result.files:
            ctx.record(path.name, path, kind={".png": "figure", ".csv": "table"}.get(path.suffix, "file"))
        if ctx.manifest is not None:
            ctx.manifest.summary["water_temperature"] = result.summary
        return {"water_temperature": result.summary}

    def _book_sediment(self, cfg, ctx: Any):
        """The bed and the budget of a finished fine sediment run.

        Not guarded like the reports of the free-surface run: this evaluation IS the
        result of the simulation, and a job that ended without it has not produced
        what it was started for. After a build there is nothing to book yet.
        """
        from axqua.solvers.openfoam import sediment

        if ctx.spec.meta.verb != "run":
            return {}
        result = sediment.evaluate(cfg)
        for line in result.lines():
            log.info("%s", line)
        if ctx.manifest is not None:
            ctx.manifest.summary["fine_sediment"] = result.budget
        return {"fine_sediment": result.budget}

    def study(self, cfg, capability=None, *, ctx: Any = None,
              launch_mode: str = "prepare", checkout=None, rebuild: bool = False,
              seed=None, **kwargs):
        """Multi-run investigations: the calibration campaign and the mesh
        convergence study.

        The 2D seed is passed in rather than obtained here: ``axqua.prerun`` imports
        the TELEMAC backend transitively, and this module must not reach into it
        (``tests/test_capabilities.py`` enforces that by reading the source).
        """
        from axqua.core.capabilities import Capability

        if capability is Capability.MESH_CONVERGENCE:
            return self._mesh_convergence(cfg, ctx=ctx, seed=seed, **kwargs)
        if capability is not Capability.CALIBRATION:
            return super().study(cfg, capability, **kwargs)
        if kwargs.pop("validate", False):
            return self._validation(cfg, ctx=ctx, **kwargs)
        if "situations" in kwargs:
            return self._situation_calibration(cfg, ctx=ctx, checkout=checkout,
                                               rebuild=rebuild, **kwargs)
        from axqua.solvers.openfoam.calibration import run_openfoam_calibration
        return run_openfoam_calibration(
            cfg, launch_mode=launch_mode, checkout=checkout, rebuild=rebuild,
            state=seed, ctx=ctx, **kwargs)

    def _situation_calibration(self, cfg, *, ctx: Any = None, situations=(),
                               point_filter=None, prepare_only: bool = False,
                               smoke: bool = False, resume: bool = False,
                               rebuild: bool = False, checkout=None,
                               cell_size_factor: float = 4.0, end_time: float = 600.0,
                               write_interval: float = 20.0, n_avg_timesteps: int = 5,
                               n_processors: int | None = None, **_ignored):
        """The job ``openfoam-calibration``: the situations and their water surfaces come
        from the job's pre-step (:mod:`axqua.openfoam_situations`)."""
        from axqua.solvers.openfoam.calibration import run_openfoam_situation_calibration

        mode = ("prepare" if prepare_only else "smoke" if smoke
                else "resume" if resume else "run")
        code = run_openfoam_situation_calibration(
            cfg, situations, launch_mode=mode, rebuild=rebuild, checkout=checkout,
            cell_size_factor=cell_size_factor, end_time=end_time,
            write_interval=write_interval, n_avg_timesteps=n_avg_timesteps,
            n_processors=n_processors, point_filter=point_filter, ctx=ctx)
        if code != 0:
            raise errors.SolverError(
                f"the calibration driver exited with code {code}",
                subject=str(cfg.calibration_dir),
                remedy="Read the HydroBayesCal output in "
                       "calibration-validation/openfoam/multiflow/.",
                component="hydrobayescal", return_code=code)
        return code

    def _validation(self, cfg, *, ctx: Any = None, situations=(), values=None,
                    point_filter=None, free_surface: bool = False,
                    compare_only: bool = False, cell_size_factor: float = 4.0,
                    end_time: float = 600.0, write_interval: float = 20.0,
                    n_avg_timesteps: int = 5, n_processors: int | None = None,
                    **_ignored):
        """The job ``openfoam-validation`` (:mod:`axqua.solvers.openfoam.validation`)."""
        from axqua.solvers.openfoam.validation import run_validation

        if not situations:
            raise errors.ConfigError("the validation job names no situation",
                                     subject="calibration.validation")
        return run_validation(
            self, cfg, situations[0], values=values or {}, ctx=ctx,
            free_surface=free_surface, compare_only=compare_only,
            cell_size_factor=cell_size_factor, end_time=end_time,
            write_interval=write_interval, n_avg_timesteps=n_avg_timesteps,
            n_processors=n_processors, point_filter=point_filter)

    def _mesh_convergence(self, cfg, *, ctx: Any = None, seed=None,
                          discharge: float | None = None, refinement_ratio: float = 1.3,
                          tolerance: float = 0.05, n_coarser: int = 1, n_finer: int = 2,
                          max_extra_levels: int = 3, auto_extend: bool = False,
                          n_processors: int | None = None, **_ignored):
        """The mesh convergence study of the free-surface model
        (:mod:`axqua.solvers.openfoam.convergence`)."""
        from axqua import convergence
        from axqua.solvers.openfoam import convergence as of_convergence

        report = of_convergence.run_openfoam_mesh_convergence(
            cfg, seed=seed, discharge=discharge, refinement_ratio=refinement_ratio,
            tolerance=tolerance, n_coarser=n_coarser, n_finer=n_finer,
            max_extra_levels=max_extra_levels, auto_extend=auto_extend,
            n_processors=n_processors,
            # never the study's own stdin prompt (see jobs.interaction)
            ask=(ctx.ask if ctx is not None else None),
            on_level=convergence.level_progress(ctx),
            check_cancelled=(ctx.check_cancelled if ctx is not None else None))
        if ctx is not None:
            ctx.progress(levels_done=len(report.levels), levels_total=len(report.levels),
                         converged=bool(getattr(report, "converged", False)))
        convergence.write_study_report(
            report, Path(cfg.postprocessing_dir) / of_convergence.FOLDER,
            of_convergence.STEM, ctx)
        return report

    def extract_objective(self, cfg, ctx: Any = None) -> float | None:
        """The relative inlet/outlet discharge imbalance - what the run is judged on."""
        from axqua.solvers.openfoam import report
        if _is_mesh_study(ctx) or _is_calibration(ctx):
            return None
        if _is_sediment(ctx):
            # how far the sediment budget of the reach is from closing, as a share
            summary = getattr(getattr(ctx, "manifest", None), "summary", {}) or {}
            closure = (summary.get("fine_sediment") or {}).get("closure")
            return float(closure) if closure is not None else None
        if _is_temperature(ctx):
            # the heat that the balance of the model does not account for [K]
            summary = getattr(getattr(ctx, "manifest", None), "summary", {}) or {}
            error = (summary.get("water_temperature") or {}).get("balance_error")
            return abs(float(error)) if error is not None else None
        try:
            history = report.analyse(cfg, Path(cfg.openfoam_case_dir))
        except Exception as exc:  # noqa: BLE001
            log.debug("no discharge history: %s: %s", type(exc).__name__, exc)
            return None
        # Direct attribute access, not getattr(..., None): this read used to name a
        # field DischargeHistory did not define, so it silently returned None for
        # every run. A real attribute means a future rename fails loudly instead.
        value = history.final_imbalance
        return float(value) if value is not None else None

    def describe_results(self, cfg) -> list:
        """What a visualizer can open for this case.

        Cheap by contract: directory listings and the ``0/`` field names, no
        pyvista and no solver launch, because a caller may ask this just to decide
        which figures are available. ``case.foam`` is handed over as-is - VisIt and
        ParaView both read an OpenFOAM case directory natively, so nothing is
        converted here.
        """
        from axqua.postproc.dataset import Dataset

        case_dir = Path(cfg.openfoam_case_dir)
        foam = case_dir / "case.foam"
        if not (case_dir / "constant" / "polyMesh" / "faces").is_file():
            return []
        if not foam.is_file():
            try:
                foam.write_text("")
            except OSError:
                return []

        # The times of the case itself, unless the result is in the processor folders only (a parallel run that was not reconstructed): VisIt and ParaView open the case reconstructed unless told otherwise, and a reconstructed case without a result shows nothing but t = 0 (VisIt 3.5.0, measured 2026-10-18). Such a case is described as decomposed, with the times of its first domain, and the VisIt script opens it so.
        from axqua.solvers.openfoam.layout import Layout, time_folders

        layout = Layout.of(case_dir)
        decomposed = layout.only_in_processor_folders
        times = [value for value, _ in time_folders(layout.folders[0] if decomposed else case_dir)]
        pending = (("the result is in the processor folders of a parallel run, not reconstructed; ParaView reads it with the case type Decomposed Case",)
                   if decomposed else ())

        fields: set[str] = set()
        zero = case_dir / "0"
        if zero.is_dir():
            fields = {f.name for f in zero.iterdir() if f.is_file()}

        try:
            from axqua.solvers.openfoam.polymesh import read_patch_names
            patches = set(read_patch_names(case_dir))
        except Exception as exc:  # noqa: BLE001 - a listing must never raise
            log.debug("could not read patch names: %s: %s", type(exc).__name__, exc)
            patches = set()

        notes = ()
        if cfg.openfoam.mode == "rigid-lid":
            # 0/alpha.water EXISTS in a rigid-lid case, but it is uniformly 1: the
            # domain is water only. Advertising it as a field would let a scene
            # contour alpha = 0.5 and render an empty isosurface - a blank figure
            # that looks like a successful render. What the case actually has is a
            # lid patch carrying the prescribed surface, which is reported below.
            fields.discard("alpha.water")
            # Worth carrying into every figure: under a rigid lid the surface is an
            # input, so a picture of it shows the 2D seed rather than a 3D result.
            notes = ("rigid lid: the free surface is prescribed by the 2D seed, "
                     "not solved",)

        return [Dataset(
            solver="openfoam", kind="openfoam", path=foam,
            times=tuple(sorted(times)), fields=frozenset(fields),
            patches=frozenset(patches),
            vector_fields={"U": ("U_x", "U_y", "U_z")},
            notes=notes + pending, decomposed=decomposed,
        )]

    def export_qgis_results(self, cfg, ctx: Any = None):
        """List what QGIS can open. No PyQGIS, no copies of the case."""
        if ctx is None:
            return []
        if _is_sediment(ctx):
            return self._export_sediment(cfg, ctx)
        if _is_temperature(ctx):
            return self._export_temperature(cfg, ctx)
        if _is_calibration(ctx):
            return []                    # recorded by the calibration and validation
        if _is_mesh_study(ctx):
            from axqua.solvers.openfoam.convergence import FOLDER, STEM

            workbook = Path(cfg.postprocessing_dir) / FOLDER / f"{STEM}.xlsx"
            ctx.record("Mesh-convergence report", workbook, kind="table")
            return [workbook] if workbook.exists() else []
        wave = _is_unsteady(ctx)
        case_dir = Path(cfg.openfoam_unsteady_case_dir if wave else cfg.openfoam_case_dir)
        written: list[Path] = []

        # First what QGIS draws without a conversion: depth and velocity of each
        # column of the lattice, written after the run (planview).
        from axqua.jobs.results import STYLE_DEPTH, STYLE_VELOCITY
        from axqua.solvers.openfoam import unsteady
        from axqua.solvers.openfoam.planview import RESULT_NAME

        plans = (((unsteady.RESULT_NAME, "OpenFOAM hydrograph (depth-averaged)"),
                  (unsteady.MAXIMUM_NAME, "OpenFOAM hydrograph, highest values"))
                 if wave else ((RESULT_NAME, "OpenFOAM result (depth-averaged)"),))
        for name, label in plans:
            plan = case_dir / name
            if plan.exists():
                ctx.record(label, plan, kind="mesh", style=STYLE_DEPTH,
                           variable="WATER DEPTH")
                ctx.record(f"{label} - velocity", plan, kind="mesh", style=STYLE_VELOCITY,
                           variable="SCALAR VELOCITY")
                written.append(plan)

        # what the case asks to offer for ParaView and VisIt (postproc.openfoam_outputs)
        # (an empty list is a choice: nothing for either program)
        outputs = getattr(getattr(cfg, "postproc", None), "openfoam_outputs", None)
        outputs = set(("paraview", "visit") if outputs is None else outputs)
        foam = case_dir / "case.foam"
        if foam.exists() and "paraview" in outputs:
            ctx.record("OpenFOAM case (ParaView)", foam, kind="file")
            written.append(foam)
        control = case_dir / "system" / "controlDict"
        if control.exists() and "visit" in outputs:
            # VisIt opens an OpenFOAM case through its controlDict, not case.foam
            ctx.record("OpenFOAM case (VisIt)", control, kind="file")

        # VTK is what QGIS can actually read; the .foam file needs ParaView. Both are
        # listed, and the plugin picks what it can load.
        vtk_root = case_dir / "VTK"
        if vtk_root.is_dir():
            for pvd in sorted(vtk_root.glob("*.pvd")):
                ctx.record(pvd.stem, pvd, kind="mesh")
                written.append(pvd)
            if not written or vtk_root.glob("*.vtk"):
                for vtk in sorted(vtk_root.rglob("*.vtu"))[:20]:
                    ctx.record(vtk.stem, vtk, kind="mesh")

        for name in ((unsteady.DISCHARGE_NAME, unsteady.FIGURE_NAME) if wave else
                     ("discharge-convergence.csv", "discharge-convergence.png")):
            ctx.record(name, case_dir / name,
                       kind="figure" if name.endswith(".png") else "table")
        return written

    def _export_temperature(self, cfg, ctx: Any):
        """The temperature of the columns over time: depth mean, at the surface, at the bed and the difference of the two."""
        from axqua.solvers.openfoam import temperature

        case_dir = Path(cfg.openfoam_temperature_case_dir)
        result = case_dir / temperature.RESULT_NAME
        if result.exists():
            for label, variable in (("water temperature, depth mean [deg C]", "TEMPERATURE"),
                                    ("water temperature at the surface [deg C]", "TEMP SURFACE"),
                                    ("water temperature at the bed [deg C]", "TEMP BED"),
                                    ("surface minus bed temperature [K]", "TEMP LAYERING")):
                ctx.record(f"OpenFOAM result - {label}", result, kind="mesh", variable=variable)
        ctx.record("Water temperature case (ParaView)", case_dir / "case.foam", kind="file")
        return [result] if result.exists() else []

    def _export_sediment(self, cfg, ctx: Any):
        """The bed as a polygon layer, colored by what the bed takes up."""
        from axqua.solvers.openfoam import sediment

        case_dir = Path(cfg.fine_sediment_case_dir)
        layer = case_dir / sediment.BED_LAYER_NAME
        period = cfg.fine_sediment.period is not None
        ctx.record(
            "Fine sediment at the bed", layer, kind="vector", style="graduated",
            variable="change" if period else "net",
            description=("change of the share of fines in the bed layer over the "
                         "period [-]" if period else
                         "mass the bed takes up per area and day [kg/m2/day]"))
        ctx.record("Sediment budget", case_dir / sediment.BUDGET_NAME, kind="table")
        ctx.record("Fine sediment case (ParaView)", case_dir / "case.foam", kind="file")
        return [layer] if layer.exists() else []


BACKEND = OpenFoamBackend()


def _is_sediment(ctx: Any) -> bool:
    """Whether the job at hand is one of the fine sediment simulation."""
    return getattr(ctx, "capability", None) is Capability.MORPHODYNAMICS


def _is_unsteady(ctx: Any) -> bool:
    """Whether the job at hand is one of a hydrograph."""
    return getattr(ctx, "capability", None) is Capability.UNSTEADY3D


def _is_temperature(ctx: Any) -> bool:
    """Whether the job at hand is one of the water temperature."""
    return getattr(ctx, "capability", None) is Capability.WATER_TEMPERATURE


def _is_mesh_study(ctx: Any) -> bool:
    """Whether the job at hand is the mesh convergence study."""
    return getattr(ctx, "capability", None) is Capability.MESH_CONVERGENCE


def _is_calibration(ctx: Any) -> bool:
    """Whether the job at hand is a calibration or validation: they write their own
    reports, and the case of the production model is not theirs."""
    return getattr(ctx, "capability", None) is Capability.CALIBRATION


def _wants_vtk(ctx: Any, cfg: Any = None) -> bool:
    """VTK conversion is opt-in: it can double the size of an already large case.

    The option of the job decides; without one, the case decides
    (``postproc.openfoam_outputs`` naming ``vtk``), and then the environment.
    """
    if ctx is None:
        return False
    explicit = getattr(getattr(ctx, "options", None), "to_vtk", None)
    if explicit is not None:
        return bool(explicit)
    outputs = getattr(getattr(cfg, "postproc", None), "openfoam_outputs", None) or ()
    if "vtk" in outputs:
        return True
    postprocess = (getattr(ctx, "spec", None) and
                   ctx.spec.environment.get("postprocess")) or []
    return "foamToVTK" in postprocess


def _sink_for(ctx: Any, name: str):
    if ctx is None:
        return None
    from axqua.jobs.events import TeeSink, TextLogSink
    return TeeSink(ctx.sink, TextLogSink(ctx.solver_sink(name)))
