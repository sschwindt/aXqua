"""A hydrograph through the OpenFOAM model: the part that is computed, the mesh for its highest water, the inflow and outflow tables, and the evaluation of the run. No OpenFOAM is needed."""

from __future__ import annotations

import re
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, box

from axqua.core import errors, selafin
from axqua.core.capabilities import Capability
from axqua.solvers.openfoam import layout, planview, unsteady
from axqua.solvers.openfoam.backend import BACKEND
from axqua.solvers.openfoam.fields import initial_alpha
from axqua.solvers.openfoam.spec import SPEC

# A channel of 40 m by 10 m with its bed at 100 m a.s.l. and a bank of 103 m beyond y = 9 m. Water enters on two lines on the left and leaves on the right.
LEVELS = {0.0: 101.0, 600.0: 101.2, 1200.0: 102.0, 1800.0: 101.4}      # of the 2D result
HYDROGRAPH = "time,Q\n0,4\n600,8\n1200,20\n1800,10\n"


def _result(path, levels=LEVELS, origin=(0.0, 0.0)):
    """An unsteady 2D result with a level water surface at each time, with its lower left corner at *origin*."""
    x, y = (a.ravel() for a in np.meshgrid(np.arange(0, 40.1, 1.0), np.arange(0, 10.1, 1.0)))
    nx, ny = 41, 11
    corner = (np.arange(ny - 1)[:, None] * nx + np.arange(nx - 1)).ravel()
    ikle = np.concatenate([np.column_stack([corner, corner + 1, corner + nx]),
                           np.column_stack([corner + 1, corner + nx + 1, corner + nx])]) + 1
    bed = np.where(y > 9.0, 103.0, 100.0)

    def variables(level):
        depth = np.maximum(level - bed, 0.0)
        wet = depth > 0
        return [("VELOCITY U", "M/S", np.where(wet, level - 100.5, 0.0)), ("VELOCITY V", "M/S", np.zeros(x.size)),
                ("WATER DEPTH", "M", depth), ("FREE SURFACE", "M", bed + depth), ("BOTTOM", "M", bed)]

    path.parent.mkdir(parents=True, exist_ok=True)
    for number, (time, level) in enumerate(levels.items()):
        if number == 0:
            selafin._write_selafin(path, x + origin[0], y + origin[1], ikle, np.zeros(x.size, int), variables(level), title="unsteady", date=(2026, 1, 1, 0, 0, 0), double_precision=True, time=time)
        else:
            selafin.append_frame(path, time, variables(level))
    return path


def _case(tmp_path, *, hydrograph=HYDROGRAPH, names=("main", "side"), boundaries="outflow_condition: elevation, prescribed_elevation: 101.0", result=True, **openfoam):
    import rasterio
    from rasterio.transform import from_origin

    from axqua.config import load_config

    x, y = np.meshgrid(np.arange(-5, 45, 0.25) + 0.125, np.arange(15, -5, -0.25) - 0.125)
    with rasterio.open(tmp_path / "dem.tif", "w", driver="GTiff", height=x.shape[0], width=x.shape[1], count=1, dtype="float32", crs="EPSG:25832", transform=from_origin(-5, 15, 0.25, 0.25)) as dst:
        dst.write(np.where(y > 9, 103.0, 100.0).astype("float32"), 1)
    (tmp_path / "pysource.sh").write_text("# stub\n")
    gpd.GeoDataFrame({"n": [1]}, geometry=[box(0, 0, 40, 10)], crs="EPSG:25832").to_file(tmp_path / "roi.gpkg")
    columns = {"Type (inflow/outflow)": ["inflow", "outflow", "inflow"], "Target flow": [3.0, None, 1.0]}
    if names:
        columns["Name"] = [names[0], "out", names[1]]
    gpd.GeoDataFrame(columns, geometry=[LineString([(0, 0), (0, 6)]), LineString([(40, 0), (40, 10)]), LineString([(0, 6), (0, 10)])], crs="EPSG:25832").to_file(tmp_path / "liquid.gpkg")
    (tmp_path / "hydrograph.csv").write_text(hydrograph)
    given = {"cell_size": 1.0, "n_layers": 8, "domain": "roi", "align_to_flow": "false", "headroom_mode": "fixed", "freeboard": 0.5, "auto_bed_layer": "false", "hydrograph": "true", **openfoam}
    (tmp_path / "case-config.yml").write_text("project: {name: wave, crs_epsg: 25832}\ntelemac: {pysource: pysource.sh}\n"
        "geodata: {dem_initial: dem.tif, boundary: roi.gpkg}\n"
        f"boundaries: {{liquid_boundaries: liquid.gpkg, prescribed_flowrate: 4.0, inflow: hydrograph.csv, {boundaries}}}\n"
        "openfoam: {" + ", ".join(f"{k}: {v}" for k, v in given.items()) + "}\n")
    cfg = load_config(tmp_path / "case-config.yml")
    if result:
        _result(unsteady.result_path(cfg))
    return cfg


def _table(text, patch, entry):
    """The pairs of the table *entry* of *patch* in a field file."""
    block = re.search(rf"{patch}\s*\{{(.*?)\}}", text, re.S).group(1)
    pairs = re.search(rf"{entry}\s+table \((.*)\);", block).group(1)
    return np.array([[float(v) for v in pair.split()] for pair in re.findall(r"\(([^()]*)\)", pairs)])


def test_a_file_of_several_times_reads_back_frame_by_frame(tmp_path):
    result = selafin.SelafinFile(_result(tmp_path / "r2d-unsteady.slf"))
    assert result.times == list(LEVELS)
    for index, level in enumerate(LEVELS.values()):
        assert result.frame(index)["FREE SURFACE"][0] == pytest.approx(level)
    with pytest.raises(ValueError, match="the frame to add has"):
        selafin.append_frame(result.path, 2400.0, [("WATER DEPTH", "M", np.zeros(result.npoin))])


def test_the_computed_part_is_cut_out_of_the_hydrograph(tmp_path):
    window = unsteady.window_of(_case(tmp_path, hydrograph_start=300, hydrograph_end=1500))
    assert window.times == [300.0, 600.0, 1200.0, 1500.0]
    assert window.discharge == pytest.approx([6.0, 8.0, 20.0, 15.0])
    assert (window.first, window.highest, window.length) == pytest.approx((6.0, 20.0, 1200.0))
    assert window.write_interval == pytest.approx(1200 / unsteady.DEFAULT_RESULTS)
    # the first stage holds the first discharge and comes before the window
    tables = window.inlet_tables({"inlet-1": 3.0, "inlet-2": 1.0})
    assert tables["inlet-1"][0] == (0.0, pytest.approx(4.5)) and tables["inlet-1"][1] == (30.0, pytest.approx(4.5))
    assert tables["inlet-1"][3] == (930.0, pytest.approx(15.0)) and tables["inlet-2"][3][1] == pytest.approx(5.0)
    assert window.hydrograph_time(window.solver_time(1200.0)) == pytest.approx(1200.0)


def test_columns_of_the_inflow_lines_become_tables_of_their_patches(tmp_path):
    cfg = _case(tmp_path, hydrograph="time,Q main,Q side\n0,3,1\n900,3,9\n1800,3,1\n")
    tables = unsteady.window_of(cfg).inlet_tables({"inlet-1": 3.0, "inlet-2": 1.0})
    assert [q for _, q in tables["inlet-1"]] == pytest.approx([3, 3, 3, 3])
    assert [q for _, q in tables["inlet-2"]] == pytest.approx([1, 1, 9, 1])


@pytest.mark.parametrize("change, message", [
    ({"hydrograph": "time,Q\n0,4\n600,4\n"}, "constant discharge"),
    ({"hydrograph_start": 100, "hydrograph_end": 2000}, "outside the hydrograph"),
    ({"hydrograph": "time,Q left,Q right\n0,3,1\n900,3,9\n"}, "cannot be assigned to the inflow lines")])
def test_a_hydrograph_that_does_not_fit_the_case_is_refused(tmp_path, change, message):
    with pytest.raises(errors.ConfigError, match=message):
        unsteady.window_of(_case(tmp_path, **change))


@pytest.mark.parametrize("settings, message", [({"hydrograph_start": -5}, "cannot be negative"), ({"hydrograph_start": 50, "hydrograph_end": 20}, "later than"), ({"hydrograph_write_interval": 0}, "must be > 0")])
def test_impossible_settings_are_refused_when_the_case_is_read(tmp_path, settings, message):
    with pytest.raises(ValueError, match=message):
        _case(tmp_path, **settings).openfoam.validate()


def test_the_mesh_fits_the_highest_water_and_the_run_starts_from_the_first(tmp_path):
    cfg = _case(tmp_path, hydrograph_start=600)
    art = unsteady.build_case(cfg)
    assert art.case_dir == cfg.openfoam_unsteady_case_dir and art.case_dir.name == "openfoam-unsteady"
    assert not (cfg.openfoam_case_dir / "constant").exists()                  # the steady model is not touched
    mesh = art.mesh
    channel = mesh.grid.vert_xy[:, 1] < 8.5
    assert np.median(mesh.lid[channel]) == pytest.approx(102.5, abs=0.05)     # 102.0 m at the peak and the freeboard
    level_bed = mesh.grid.cell_xy[mesh.cell_column, 1] < 8                    # without the foot of the bank
    water = (initial_alpha(mesh) * planview.Columns.of(mesh).thickness * mesh.grid.dx ** 2)[level_bed].sum()
    assert water == pytest.approx(40 * 8 * 1.2, rel=1e-3)                     # the level 101.2 m at 600 s
    text = (art.case_dir / "0" / "U").read_text()
    main, side = (_table(text, patch, "massFlowRate") for patch in ("inlet-1", "inlet-2"))
    assert main[:, 0] == pytest.approx([0, 30, 630, 1230])
    assert (main[:, 1] + side[:, 1]) / cfg.openfoam.water_density == pytest.approx([8, 8, 20, 10], rel=1e-3)
    control = (art.case_dir / "system" / "stage2-run" / "controlDict").read_text()
    assert re.search(r"endTime\s+1230;", control) and re.search(r"writeInterval\s+24;", control)
    assert any("the outflow holds one water level" in note for note in art.notes)
    assert SPEC.capabilities[Capability.UNSTEADY3D].built(cfg) and not SPEC.capabilities[Capability.UNSTEADY3D].run(cfg)


def test_a_stage_discharge_outflow_follows_the_discharge_that_leaves(tmp_path):
    (tmp_path / "rating.csv").write_text("Q,h\n1,100.5\n10,101.0\n40,102.5\n")
    cfg = _case(tmp_path, boundaries="outflow_condition: stage_discharge, stage_discharge: rating.csv")
    art = unsteady.build_case(cfg)
    alpha = (art.case_dir / "0" / "alpha.water").read_text()
    assert _table(alpha, "outlet-1", "data") == pytest.approx(np.array([[1, 100.5], [10, 101.0], [40, 102.5]]))
    assert "lib_BAW" in (art.case_dir / "system" / "controlDict").read_text()
    assert cfg.openfoam.outflow_boundary == "level"                           # the settings of the case stay
    (tmp_path / "rating.csv").write_text("Q,h\n1,100.5\n10,101.0\n")
    with pytest.raises(errors.ConfigError, match="ends at 10 m3/s and the hydrograph reaches 20"):
        unsteady.build_case(cfg)


def test_the_outflow_follows_the_levels_that_the_case_names(tmp_path):
    """As the 2D run of the hydrograph does, whose result this one starts from; beyond the named discharges the level stays that of the last one."""
    cfg = _case(tmp_path)
    cfg.ecohydraulics.discharges, cfg.ecohydraulics.outflow_levels = [2.0, 15.0], [100.6, 101.8]
    art = unsteady.build_case(cfg)
    table = _table((art.case_dir / "0" / "alpha.water").read_text(), "outlet-1", "data")
    assert np.interp([2, 4, 15, 20], table[:, 0], table[:, 1]) == pytest.approx([100.6, 101.0, 101.8, 101.8], abs=1e-3)
    assert table[0, 0] < 2 and table[-1, 0] >= 1.5 * 20 - 1e-6 and any("follows the levels that the case names" in note for note in art.notes)
    assert cfg.boundaries.stage_discharge is None


def test_the_2d_result_has_to_exist_and_to_cover_the_window(tmp_path):
    cfg = _case(tmp_path, result=False)
    with pytest.raises(errors.ConfigError, match="starts from r2d-unsteady.slf"):
        unsteady.build_case(cfg)
    _result(unsteady.result_path(cfg), {0.0: 101.0, 300.0: 101.1})
    with pytest.raises(errors.ConfigError, match="covers 0 to 300 s"):
        unsteady.build_case(cfg)


def test_a_run_computes_the_window_the_model_was_built_for(tmp_path, caplog):
    cfg = _case(tmp_path, mode="rigid-lid", hydrograph_start=600, hydrograph_end=1200)
    unsteady.build_case(cfg)
    own, window = unsteady.run_config(cfg)
    assert (own.openfoam.mode, own.openfoam.end_time, own.openfoam.write_interval) == ("vof", 630.0, 12.0)
    assert "has changed since the model was built" not in caplog.text
    cfg.openfoam.hydrograph_end = 1800.0
    own, window = unsteady.run_config(cfg)
    assert window.end == 1200.0 and "has changed since the model was built" in caplog.text

    stages = []

    class Runtime:
        def __init__(self, of, **_):
            pass

        def check_mesh(self, case_dir):
            return True, [], ""

        def run_stage(self, case_dir, stage, **kw):
            stages.append((case_dir.name, stage, kw["start_time"], kw["end_time"]))
            return SimpleNamespace(returncode=0)

    import axqua.solvers.openfoam.backend as backend

    original, backend._runtime = backend._runtime, lambda of, device=None: Runtime(of)
    try:
        BACKEND.run(cfg, Capability.UNSTEADY3D, n_processors=1)
    finally:
        backend._runtime = original
    assert stages == [("openfoam-unsteady", "spinup", 0.0, 30.0), ("openfoam-unsteady", "run", 30.0, 630.0)]


def test_the_evaluation_gives_the_peaks_and_the_water_balance(tmp_path):
    """Three saved states with rising water and discharges that fill the channel exactly as much."""
    cfg = _case(tmp_path, hydrograph_start=600, hydrograph_end=1200)
    art = unsteady.build_case(cfg)
    case_dir, n = art.case_dir, art.mesh.n_cells
    thickness = planview.Columns.load(case_dir).thickness
    column = art.mesh.cell_column
    bottom = art.mesh.cell_bounds[0]
    levels = {30: 101.0, 330: 101.5, 630: 101.3}
    for time, level in levels.items():
        folder = case_dir / f"{time}"
        folder.mkdir()
        alpha = np.clip((level - bottom) / thickness, 0, 1) * (art.mesh.column_bed[column] < 102)
        (folder / "alpha.water").write_text(f"internalField nonuniform List<scalar> {n}\n(\n" + "\n".join(f"{v:.8f}" for v in alpha) + "\n)\n;\n")
        (folder / "U").write_text(f"internalField uniform ({level - 100:.3f} 0 0);\n")
    area = 40 * 9.0
    times = np.arange(0, 631, 10.0)
    q_out = np.interp(times, [0, 30, 630], [8.0, 8.0, 14.0])
    fill = np.where(times > 330, -0.2 * area / 300, np.where(times > 30, 0.5 * area / 300, 0.0))
    for name, values in {"Q_inlet_1": -(q_out + fill) * 0.75, "Q_inlet_2": -(q_out + fill) * 0.25, "Q_outlet_1": q_out}.items():
        folder = case_dir / "postProcessing" / name / "0"
        folder.mkdir(parents=True)
        (folder / "surfaceFieldValue.dat").write_text("# Time value\n" + "\n".join(f"{t:g} {v:.6f}" for t, v in zip(times, values)) + "\n")

    result = unsteady.evaluate(cfg)
    s = result.summary
    assert s["peak_outflow"] == pytest.approx(14.0) and s["peak_outflow_time"] == pytest.approx(1200.0)
    assert s["volume_stored"] == pytest.approx(0.3 * area, rel=0.03)
    assert abs(s["balance_error"]) < 0.01
    frames = selafin.SelafinFile(case_dir / unsteady.RESULT_NAME)
    assert frames.times == pytest.approx([600.0, 900.0, 1200.0])              # seconds of the hydrograph
    highest = selafin.read_slf(case_dir / unsteady.MAXIMUM_NAME)["values"]
    assert highest["FREE SURFACE"].max() == pytest.approx(103.0, abs=0.01)    # the dry bank
    assert np.median(highest["FREE SURFACE"]) == pytest.approx(101.5, abs=0.02)
    table = pd.read_csv(case_dir / unsteady.DISCHARGE_NAME)
    assert table["time_s"].iloc[0] == pytest.approx(570.0) and table["Q_prescribed_m3s"].iloc[-1] == pytest.approx(20.0)
    assert (case_dir / unsteady.FIGURE_NAME).stat().st_size > 10_000
    assert SPEC.capabilities[Capability.UNSTEADY3D].run(cfg)
    assert "the inflow is not accounted for" in result.lines()[1]
    recorded = {}
    ctx = SimpleNamespace(capability=Capability.UNSTEADY3D, record=lambda name, path, **kw: recorded.setdefault(name, path))
    BACKEND.export_qgis_results(cfg, ctx)
    assert recorded["OpenFOAM hydrograph (depth-averaged)"].name == unsteady.RESULT_NAME
    assert recorded["OpenFOAM hydrograph, highest values"].parent == case_dir and unsteady.DISCHARGE_NAME in recorded
    # a new build sets the run and its evaluation aside
    unsteady.build_case(cfg)
    assert not SPEC.capabilities[Capability.UNSTEADY3D].run(cfg) and (case_dir / layout.PREVIOUS_RUN).is_dir()


def test_the_hydrograph_is_a_job_of_the_openfoam_backend():
    from axqua.jobs.model import KIND_META, parse_kind
    from axqua.jobs.workspace import OPENFOAM_GPU_JOB_KINDS, QUEUED_WITH_THE_CASE

    build, run = KIND_META[parse_kind("openfoam-unsteady-build")], KIND_META[parse_kind("openfoam-unsteady")]
    assert (build.verb, run.verb) == ("build", "run")
    assert build.capability is run.capability is Capability.UNSTEADY3D and run.solver == "openfoam"
    assert {"openfoam-unsteady-build", "openfoam-unsteady"} <= QUEUED_WITH_THE_CASE and "openfoam-unsteady" in OPENFOAM_GPU_JOB_KINDS
