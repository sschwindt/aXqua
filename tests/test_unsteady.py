"""Unsteady (hydrograph) build tests: control-section parsing, the quasi-steady
telemac2d case hotstarted from the steady result, GAIA bedload/suspended coupling,
and the hydrograph-driven telemac3d case. No solver is involved (the steering
keywords are validated against the shipped dico separately)."""

from __future__ import annotations

import numpy as np
import pytest

from axqua import boundary, selafin, threed, unsteady
from axqua.boundary import LiquidBoundary


def _cli_row(code, n_global, rank, comment):
    c = code
    return (f"{c[0]} {c[1]} {c[2]}  0.000 0.000 0.000 0.000  2  0.000 0.000 0.000  "
            f"{n_global:>10}  {rank:>10}   # {comment}")


def _write_case_fixtures(cfg, *, hydrograph=True):
    """A minimal built case: geometry.slf, r2d.slf, boundaries.cli, the serialized
    liquid boundaries, and a (varying) inflow hydrograph CSV."""
    x = np.array([0.0, 4.0, 0.0, 4.0])
    y = np.array([0.0, 0.0, 4.0, 4.0])
    ikle = np.array([[1, 2, 3], [2, 4, 3]])
    ipobo = np.array([1, 2, 4, 3])
    selafin.write_geometry(cfg.model_path(cfg.geometry_slf), x=x, y=y, ikle=ikle,
                           ipobo=ipobo, bottom=np.zeros(4))
    selafin.write_initial_state(cfg.model_path(cfg.results_slf), x=x, y=y, ikle=ikle,
                                ipobo=ipobo, depth=np.ones(4), title="fake steady")

    rows = [_cli_row(boundary.INFLOW, 1, 1, "inflow"),
            _cli_row(boundary.INFLOW, 2, 2, "inflow"),
            _cli_row(boundary.WALL, 3, 3, ""),
            _cli_row(boundary.OUTFLOW_ELEV, 4, 4, "outflow"),
            _cli_row(boundary.OUTFLOW_ELEV, 5, 5, "outflow")]
    cfg.model_path(cfg.boundary_cli).write_text("\n".join(rows) + "\n")

    liquids = [LiquidBoundary(1, "inflow", 2), LiquidBoundary(2, "outflow", 2)]
    boundary.dump_liquid_boundaries(liquids, cfg.model_path(cfg.liquid_boundaries_json))

    qvals = [40, 40, 70, 50, 40] if hydrograph else [40, 40]
    inflow_csv = cfg.config_dir / "hydrograph.csv"
    inflow_csv.write_text("t,Q\n" + "".join(f"{i},{v}\n" for i, v in enumerate(qvals)))
    cfg.boundaries.inflow = inflow_csv


def test_write_control_sections(tmp_path):
    """Contiguous inflow/outflow node runs in the .cli become node-id sections."""
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    path = unsteady.write_control_sections(cfg)
    lines = path.read_text().splitlines()
    assert lines[1] == "2 -1"                      # 2 sections, node-id mode
    assert lines[2] == "inflow_1" and lines[3] == "1 2"    # nodes 1..2
    assert lines[4] == "outflow_1" and lines[5] == "4 5"   # nodes 4..5


def test_a_boundary_that_wraps_the_cli_is_one_control_section(tmp_path):
    """The walk along the contour may start inside a liquid boundary; a single node left at
    the start was a section of its own, on which TELEMAC stopped."""
    cfg = _cfg(tmp_path)
    tags = ["inflow", "", "outflow", "outflow", "", "inflow", "inflow"]
    codes = {"inflow": boundary.INFLOW, "outflow": boundary.OUTFLOW_ELEV, "": boundary.WALL}
    cfg.model_path(cfg.boundary_cli).write_text("".join(
        _cli_row(codes[tag], 10 + r, r, tag) + "\n" for r, tag in enumerate(tags, 1)))
    lines = unsteady.write_control_sections(cfg).read_text().splitlines()
    assert lines[1:] == ["2 -1", "inflow_1", "16 11", "outflow_1", "13 14"]
    # a lone node is no section
    tags = ["outflow", "outflow", "", "inflow", "", ""]
    cfg.model_path(cfg.boundary_cli).write_text("".join(
        _cli_row(codes[tag], 10 + r, r, tag) + "\n" for r, tag in enumerate(tags, 1)))
    lines = unsteady.write_control_sections(cfg).read_text().splitlines()
    assert lines[1:] == ["1 -1", "outflow_1", "11 12"]


def test_load_hydrograph_rejects_constant(tmp_path):
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg, hydrograph=False)
    with pytest.raises(ValueError, match="single/constant discharge"):
        unsteady.load_hydrograph(cfg)


def test_build_unsteady_case_hotstarts_from_steady(tmp_path):
    """The unsteady2d case continues from r2d.slf, drives Q(t) from the liquid file,
    uses quasi-steady corrections + control sections, and writes a distinct result."""
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    s = unsteady.build_unsteady_case(cfg)
    txt = s.cas.read_text()

    assert f"PREVIOUS COMPUTATION FILE : {cfg.results_slf}" in txt
    assert "INITIAL TIME SET TO ZERO : YES" in txt
    assert f"LIQUID BOUNDARIES FILE : {cfg.liquid_boundaries_file}" in txt
    assert "DURATION :" in txt and "NUMBER OF TIME STEPS" not in txt
    assert "NUMBER OF CORRECTIONS OF DISTRIBUTIVE SCHEMES : 2" in txt
    assert f"SECTIONS INPUT FILE : {cfg.control_sections_file}" in txt
    assert f"RESULTS FILE : {cfg.results_unsteady_slf}" in txt   # not r2d.slf
    assert s.cas.name == cfg.unsteady_cas_file
    assert s.n_inflows == 1 and s.n_outflows == 1
    # the liquid file carries Q(1) for the inflow and SL(2) for the outflow
    header = s.liquid_boundaries.read_text().splitlines()[1].split()
    assert header == ["T", "Q(1)", "SL(2)"]


def test_build_unsteady_case_couples_gaia_bedload_and_suspended(tmp_path):
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    cfg.morphodynamics.enabled = True
    cfg.morphodynamics.bedload = True
    cfg.morphodynamics.suspended_load = True
    cfg.morphodynamics.sediment_classes = [{"diameter": 0.0008, "density": 2650}]

    # exercise the extended morphodynamic capacities on the 2D unsteady run
    cfg.morphodynamics.morphological_factor = 10.0
    cfg.morphodynamics.secondary_currents = True
    cfg.morphodynamics.active_layer_thickness = 0.1
    cfg.morphodynamics.prescribed_solid_discharges = [0.0, 0.0006]

    s = unsteady.build_unsteady_case(cfg)
    cas = s.cas.read_text()
    assert "COUPLING WITH : 'GAIA'" in cas
    assert f"GAIA STEERING FILE : {cfg.gaia_cas}" in cas
    gaia = s.gaia_cas.read_text()
    assert "BED LOAD FOR ALL SANDS : YES" in gaia
    assert "BED-LOAD TRANSPORT FORMULA FOR ALL SANDS : 1" in gaia
    assert "SUSPENSION FOR ALL SANDS : YES" in gaia
    # GAIA needs its own geometry + boundary files even in coupled mode
    assert f"GEOMETRY FILE : {cfg.geometry_slf}" in gaia
    assert f"BOUNDARY CONDITIONS FILE : {cfg.boundary_cli}" in gaia
    # the new bed-process capacities
    assert "MORPHOLOGICAL FACTOR : 10" in gaia
    assert "SLOPE EFFECT : YES" in gaia
    assert "SECONDARY CURRENTS : YES" in gaia
    assert "ACTIVE LAYER THICKNESS : 0.1" in gaia
    assert "PRESCRIBED SOLID DISCHARGES : 0;0.0006" in gaia


def test_build_unsteady_3d_case_couples_gaia(tmp_path):
    """GAIA is coupled to the 3D hydrograph run too, sharing one GAIA steering file."""
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    cfg.morphodynamics.enabled = True
    cfg.morphodynamics.bedload = True
    cfg.morphodynamics.morphological_factor = 5.0
    cfg.morphodynamics.sediment_classes = [{"diameter": 0.0008, "density": 2650}]

    s = unsteady.build_unsteady_3d_case(cfg)
    cas = s.cas.read_text()
    assert "COUPLING WITH : 'GAIA'" in cas
    assert f"GAIA STEERING FILE : {cfg.gaia_cas}" in cas
    assert s.gaia_cas is not None
    gaia = s.gaia_cas.read_text()
    assert "BED LOAD FOR ALL SANDS : YES" in gaia
    assert "MORPHOLOGICAL FACTOR : 5" in gaia


def test_build_3d_cas_hydrostatic_variant(tmp_path):
    """add3d.py's flux-convergence case: hydrostatic solver (no pressure-Poisson
    keywords), forced step count + listing period, cumulated-flowrate printouts."""
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    s = threed.build_3d_cas(cfg, non_hydrostatic=False, n_time_steps=30_000,
                            listing_period=100, out_name="hotstart3d_hydrostatic.cas",
                            results3d_name="r3d-hydrostatic.slf",
                            results2d_name="r3d-2d-hydrostatic.slf")
    txt = s.cas.read_text()
    assert s.cas.name == "hotstart3d_hydrostatic.cas"
    assert s.non_hydrostatic is False and s.n_time_steps == 30_000
    assert "NON-HYDROSTATIC VERSION : NO" in txt
    assert "PPE" not in txt                      # pressure-Poisson keywords dropped
    assert "NUMBER OF TIME STEPS : 30000" in txt
    assert "LISTING PRINTOUT PERIOD : 100" in txt
    assert "PRINTING CUMULATED FLOWRATES : YES" in txt
    assert "3D RESULT FILE : r3d-hydrostatic.slf" in txt


def test_build_unsteady_3d_case(tmp_path):
    """The 3D unsteady case reuses the hydrograph forcing on a distinct cas/result."""
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    s = unsteady.build_unsteady_3d_case(cfg)
    txt = s.cas.read_text()
    assert s.cas.name == threed.cas3d_name(cfg, "-unsteady")
    assert "NON-HYDROSTATIC VERSION : YES" in txt
    assert f"LIQUID BOUNDARIES FILE : {cfg.liquid_boundaries_file}" in txt
    assert f"3D RESULT FILE : {cfg.results3d_unsteady_slf}" in txt
    # the step count spans the hydrograph duration (clamped to the builder's floor)
    assert s.n_time_steps * s.time_step >= s.duration
    assert s.liquid_boundaries.exists()


def _cfg(tmp_path):
    from axqua.config import (
        Boundaries, Calibration, Config, Friction, Geodata, GroundTruth,
        Hydrodynamics, Initialization, MeshConfig, Morphodynamics, TelemacEnv,
    )

    model = tmp_path / "model"
    model.mkdir(exist_ok=True)
    dummy = tmp_path / "dummy"
    dummy.write_text("")
    return Config(
        name="unsteady-test", crs_epsg=25832, config_dir=tmp_path,
        preprocessing_dir=tmp_path, model_dir=model, postprocessing_dir=tmp_path,
        calibration_dir=tmp_path,
        telemac=TelemacEnv(pysource=dummy),
        geodata=Geodata(dem_initial=dummy, boundary=dummy),
        boundaries=Boundaries(liquid_boundaries=dummy, outflow_condition="elevation",
                              prescribed_elevation=373.5),
        initialization=Initialization(),
        mesh=MeshConfig(), friction=Friction(), hydrodynamics=Hydrodynamics(),
        morphodynamics=Morphodynamics(), ground_truth=GroundTruth(),
        calibration=Calibration(),
    )


# --------------------------------------------------------------------------- #
# the unsteady job: it writes the case from the steady result, then runs it
# --------------------------------------------------------------------------- #

def _launched(monkeypatch):
    """Record what the TELEMAC backend would launch."""
    from axqua.solvers.telemac import backend

    calls = []
    monkeypatch.setattr(backend.TelemacBackend, "_launch",
                        lambda self, cfg, **kw: calls.append(kw) or "launched")
    return backend.TelemacBackend(), calls


def test_the_unsteady_job_writes_the_case_it_runs(tmp_path, monkeypatch):
    """Up to 1.5.1 it ran the file of the preprocessing: from the dry start, into r2d.slf."""
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    old = cfg.model_path(cfg.unsteady_cas_file)
    old.write_text("PREVIOUS COMPUTATION FILE : initial-conditions.slf\n"
                   "RESULTS FILE : r2d.slf\n")
    backend, calls = _launched(monkeypatch)
    assert backend._run_unsteady(cfg) == "launched"
    txt = old.read_text()
    assert f"PREVIOUS COMPUTATION FILE : {cfg.results_slf}" in txt
    assert f"RESULTS FILE : {cfg.results_unsteady_slf}" in txt
    (call,) = calls
    assert call["cas_file"] == cfg.unsteady_cas_file
    assert call["duration"] == pytest.approx(4.0)     # the progress bar spans the hydrograph


def test_the_unsteady_job_can_write_without_running(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    backend, calls = _launched(monkeypatch)
    setup = backend._run_unsteady(cfg, run=False, control_sections=False)
    assert setup.cas.exists() and setup.control_sections is None and not calls


def test_the_unsteady_job_restores_an_interrupted_calibration_first(tmp_path, monkeypatch):
    from axqua import bayescal

    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    seen = []
    monkeypatch.setattr(bayescal, "restore_as_built", lambda cfg: seen.append(
        cfg.model_path(cfg.unsteady_cas_file).exists()) or False)
    _launched(monkeypatch)[0]._run_unsteady(cfg)
    assert seen == [False]                             # before the case is written


def test_the_3d_unsteady_job_runs_the_file_of_build_3d(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    backend, calls = _launched(monkeypatch)
    backend._run_unsteady(cfg, mode_3d=True)
    assert calls[0]["cas_file"] == threed.UNSTEADY3D_CAS
    assert not cfg.model_path(cfg.unsteady_cas_file).exists()


@pytest.mark.parametrize("state, message", [
    ("missing", "no steady result"), ("unreadable", "cannot be read|no time step"),
    ("unsteady", "result of an unsteady run"), ("other mesh", "built again")])
def test_an_unsteady_run_refuses_a_steady_result_it_cannot_continue(tmp_path, state, message):
    from axqua.core import errors

    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    path = cfg.model_path(cfg.results_slf)
    x = np.array([0.0, 4.0, 0.0])
    y = np.array([0.0, 0.0, 4.0])
    if state == "missing":
        path.unlink()
    elif state == "unreadable":
        path.write_bytes(b"not a result")
    elif state == "unsteady":
        data = selafin.read_slf(path)
        selafin.write_initial_state(path, x=data["x"], y=data["y"], ikle=data["ikle"],
                                    ipobo=np.array([1, 2, 4, 3]), depth=np.ones(4),
                                    title="unsteady-test unsteady")
    else:
        selafin.write_initial_state(path, x=x, y=y, ikle=np.array([[1, 2, 3]]),
                                    ipobo=np.array([1, 2, 3]), depth=np.ones(3), title="s")
    with pytest.raises(errors.ConfigError, match=message) as info:
        unsteady.build_unsteady_case(cfg)
    assert "steady simulation" in info.value.remedy
    # the preprocessing writes the case before there is a steady result
    assert unsteady.build_unsteady_case(cfg, require_steady=False).cas.exists()


def test_the_rating_of_the_steady_build_is_not_the_one_of_the_hydrograph(tmp_path, monkeypatch):
    """The one-point curve the steady build computed does not count as the case's own rating."""
    from axqua import hydraulics, rating

    cfg = _cfg(tmp_path)
    cfg.boundaries.outflow_condition = "stage_discharge"
    cfg.boundaries.rating_method = "section"
    own = cfg.preprocessing_path("rating-curve.csv")
    own.write_text("Q,WSE,depth\n40.0,371.0,1.0\n")
    cfg.boundaries.stage_discharge = own

    def build(cfg, points, out):
        out.write_text("Q,WSE\n" + "".join(f"{q},{370 + q / 10}\n" for q in points))
        return out

    monkeypatch.setattr(rating, "synthesize_outflow_rating_from_section", build)
    series = hydraulics.Inflow(times_s=np.arange(2.0), discharge=np.array([2.5, 75.0]),
                               steady_value=39.0)
    unsteady._synthesize_rating(cfg, series)
    assert cfg.boundaries.stage_discharge.name == "rating-curve-unsteady.csv"
    # several points at the same place are a curve of the user
    own.write_text("Q,WSE,depth\n2.0,370.5,0.5\n40.0,371.0,1.0\n")
    cfg.boundaries.stage_discharge = own
    unsteady._synthesize_rating(cfg, series)
    assert cfg.boundaries.stage_discharge == own


def test_a_hydrograph_that_starts_elsewhere_than_the_steady_run_is_reported(tmp_path, caplog):
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    cfg.boundaries.prescribed_flowrate = 40.0
    unsteady.build_unsteady_case(cfg)
    assert "the hydrograph starts at" not in caplog.text
    cfg.boundaries.prescribed_flowrate = 70.0
    unsteady.build_unsteady_case(cfg)
    assert "the hydrograph starts at 40.000 m3/s" in caplog.text


def test_the_outflow_level_of_an_event(tmp_path, caplog):
    """A prescribed level belongs to one discharge. Where the case names the levels of others, the event follows them; otherwise the run says that the level stays."""
    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    cfg.boundaries.outflow_condition, cfg.boundaries.prescribed_flowrate, cfg.boundaries.prescribed_elevation = "elevation", 40.0, 371.0

    def levels():
        rows = unsteady.build_unsteady_case(cfg).liquid_boundaries.read_text().splitlines()
        assert rows[1].split()[-1] == "SL(2)"
        return [float(row.split()[-1]) for row in rows[3:]]

    assert set(levels()) == {371.0} and "the outflow level stays at 371.00 m while the discharge changes from 40 to 70" in caplog.text
    caplog.clear()
    cfg.ecohydraulics.discharges, cfg.ecohydraulics.outflow_levels = [20.0, 60.0], [370.0, 372.0]
    assert levels() == pytest.approx([371.0, 371.0, 372.0, 371.5, 371.0])
    assert "stays at" not in caplog.text and "beyond them the level stays that of the last one" in caplog.text


def test_an_event_of_a_calibrated_case(tmp_path, caplog, monkeypatch):
    """It has the calibrated roughness and outflow level, and starts from the run of the series at its first discharge, like the pools it is compared with."""
    from axqua.solvers.telemac import discharge_series, steering

    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    steering.write_friction_tbl(cfg)
    cfg.boundaries.prescribed_flowrate = 70.0
    values = {"zone1": 0.025, "f.OUTFLOW_OFFSET": 1.31, "VELOCITY DIFFUSIVITY": 0.01}
    monkeypatch.setattr(discharge_series, "finished", lambda cfg: [discharge_series.FlowRun(39.5, "r2d-flow-39p5.slf"), discharge_series.FlowRun(70.0, "r2d-flow-70.slf")])
    setup = unsteady.build_unsteady_case(cfg, parameters=values)
    text = setup.cas.read_text()
    assert "PREVIOUS COMPUTATION FILE : r2d-flow-39p5.slf" in text and "the hydrograph starts at" not in caplog.text
    assert "FRICTION DATA FILE : friction-unsteady.tbl" in text and "\t0.025\t" in cfg.model_path("friction-unsteady.tbl").read_text()
    assert "\t0.0300\t" in cfg.model_path(cfg.friction_tbl).read_text()                     # that of the build stays
    assert {float(row.split()[-1]) for row in setup.liquid_boundaries.read_text().splitlines()[3:]} == {374.81} and "user_sl" not in text
    assert unsteady.calibrated_values(cfg) == pytest.approx(values)
    assert max(len(line) for line in text.splitlines() if not line.startswith("/")) <= 72
    # without the matching run of the series it starts from the steady run and says so; without the option nothing changes
    monkeypatch.setattr(discharge_series, "finished", lambda cfg: [])
    assert "PREVIOUS COMPUTATION FILE : r2d.slf" in unsteady.build_unsteady_case(cfg, parameters=values).cas.read_text()
    assert "with the roughness from before the calibration" in caplog.text
    unsteady.build_unsteady_case(cfg)
    assert unsteady.calibrated_values(cfg) == {} and "friction-unsteady" not in cfg.model_path(cfg.unsteady_cas_file).read_text()


def test_an_event_finds_the_series_although_it_gets_a_rating_curve(tmp_path, monkeypatch):
    """The level of the hydrograph comes from a curve that the build of the event writes. The runs of the series are older than it and still valid."""
    import json

    from axqua import rating
    from axqua.solvers.telemac import discharge_series

    cfg = _cfg(tmp_path)
    _write_case_fixtures(cfg)
    cfg.boundaries.outflow_condition, cfg.boundaries.prescribed_flowrate = "stage_discharge", 70.0

    def curve(cfg, points, *, out):
        out.write_text("Q,WSE\n" + "".join(f"{q},{370 + q / 100}\n" for q in points))
        return out

    monkeypatch.setattr(rating, "synthesize_outflow_rating", curve)
    record = discharge_series.record_path(cfg)
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"signature": discharge_series.signature(cfg, {}), "runs": [{"discharge": 40.0, "result": "r2d-flow-40.slf"}]}))
    cfg.model_path("r2d-flow-40.slf").write_bytes(b"")
    assert unsteady.build_unsteady_case(cfg, parameters={}).previous_computation == "r2d-flow-40.slf"


def test_the_event_of_the_series_is_an_option_of_the_job():
    from axqua.core import errors
    from axqua.jobs.model import UnsteadyOptions
    from axqua.solvers.telemac import backend

    assert UnsteadyOptions().calibrated_values is False
    with pytest.raises(errors.ConfigError, match="not yet available"):
        backend.TelemacBackend()._run_unsteady(None, mode_3d=True, calibrated_values=True)
